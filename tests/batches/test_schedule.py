from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from flask import request, request_finished

from payables.balances import balance
from payables.calendar import SP
from payables.scheduler import run_due

INTERNAL = "PROVIDER_INTERNAL_ERROR"


def _schedule(run, rule="none", requested="2026-12-24"):
    run.now = datetime(2026, 12, 23, 12, tzinfo=SP)
    run.db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.policy(rule)
    bid = run.review(requested=requested)
    result = run.confirm(bid, run.code(bid)).json
    if rule == "one_approver":
        assert result["status"] == "PENDING_APPROVAL"
        run.login("approver")
        result = run.confirm(bid, run.code(bid, "approve")).json
        run.login("operator")
    assert result["status"] == "SCHEDULED" and result["is_scheduled"]
    assert run.db.execute(
        """SELECT event_name FROM outbox_events WHERE batch_id=%s
           AND event_name IN ('ap_batch_approved','ap_batch_dispatched')""",
        (bid,),
    ).fetchall() == [("ap_batch_approved",)]
    return bid


def _race(run, wait_for_blocked):
    # Hold the original member: worker one must wait for it, worker two for worker one.
    db = run.db
    db.commit()
    with ThreadPoolExecutor(max_workers=2) as pool:
        with db.transaction():
            db.execute("SELECT FROM payments WHERE bill_id='bill-2' FOR UPDATE")
            first = pool.submit(run_due, clock=lambda: run.now)
            blocker = wait_for_blocked(first, db.info.backend_pid)
            second = pool.submit(run_due, clock=lambda: run.now)
            wait_for_blocked(second, blocker)
        first.result(timeout=10)
        second.result(timeout=10)


def _ledger(db):
    return db.execute("""
        SELECT bill_id, is_noon_retry, entry_type, l.amount_centavos
        FROM ledger_entries l JOIN payments USING (company_id,payment_id)
        ORDER BY bill_id, is_noon_retry, entry_type
    """).fetchall()


def _prepare_slot(run, hour):
    bid = _schedule(run, "one_approver")
    run.now = run.now.replace(day=24, hour=8)
    if hour == 12:
        for bill in ("bill-1", "bill-2"):
            run.fault(bill, INTERNAL)
        run_due(clock=lambda: run.now)
        assert (
            run.db.execute("SELECT status FROM payments").fetchall()
            == [("RETRY_SCHEDULED",)] * 2
        )
        run.db.execute("DELETE FROM mock_payment_outcomes")
        run.db.commit()
        run.now = run.now.replace(hour=12)
    return bid


def _released_morning():
    return [
        ("bill-1", False, "HOLD", 10210),
        ("bill-1", False, "RELEASE", 10210),
        ("bill-2", False, "HOLD", 9790),
        ("bill-2", False, "RELEASE", 9790),
    ]


@pytest.mark.parametrize("hour", [8, 12])
@pytest.mark.parametrize("guard", ["missed", "deactivated", "demoted", "requester"])
def test_slot_denied_before_reservation(run, db, sends, hour, guard):
    bid = _prepare_slot(run, hour)
    if guard == "missed":
        run.now = run.now.replace(minute=1)
    elif guard == "requester":
        db.execute("UPDATE users SET active=false WHERE user_id='demo-001'")
    elif guard == "deactivated":
        db.execute("UPDATE companies SET approver_user_id='backup'")
        db.execute("UPDATE users SET active=false WHERE user_id='demo-002'")
    else:
        db.execute("UPDATE users SET role='operator' WHERE user_id='demo-002'")
    db.commit()
    run_due(clock=lambda: run.now)
    assert sends == ([10210, 9790] if hour == 12 else [])
    assert _ledger(db) == (_released_morning() if hour == 12 else [])
    assert db.execute("SELECT count(attempt_id) FROM payments").fetchone() == (
        2 if hour == 12 else 0,
    )
    if hour == 8:
        reason = {
            "missed": "SCHEDULE_WINDOW_MISSED",
            "requester": "REQUESTER_INACTIVE",
        }.get(guard, "INVALID_APPROVER")
        assert (
            db.execute("""
            SELECT status,schedule_paused,rejection_code FROM payments
        """).fetchall()
            == [("SCHEDULED", True, reason)] * 2
        )
        assert db.execute(
            "SELECT status,completed_at_sp FROM payment_batches WHERE batch_id=%s",
            (bid,),
        ).fetchone() == ("SCHEDULED", None)
    else:
        assert db.execute("SELECT status FROM payments").fetchall() == [("FAILED",)] * 2
        assert db.execute(
            """SELECT status,failed_count,paid_centavos FROM payment_batches
               WHERE batch_id=%s AND completed_at_sp IS NOT NULL""",
            (bid,),
        ).fetchone() == ("FAILED", 2, 0)


@pytest.mark.parametrize("hour", [8, 12])
def test_slot_closes_after_first_acceptance(run, db, sends, hour):
    bid = _prepare_slot(run, hour)
    run.now = run.now.replace(second=59)

    def close_slot(sender, **kwargs):
        if request.path == "/mock-registry/boletos/pay":
            run.now = run.now.replace(minute=1, second=0)

    with request_finished.connected_to(close_slot):
        run_due(clock=lambda: run.now)
    noon = hour == 12
    assert sends == ([10210, 9790, 10210] if noon else [10210])
    assert _ledger(db) == sorted(
        (_released_morning() if noon else [])
        + [
            ("bill-1", noon, "DEBIT", 10210),
            ("bill-1", noon, "HOLD", 10210),
            ("bill-2", noon, "HOLD", 9790),
            ("bill-2", noon, "RELEASE", 9790),
        ]
    )
    assert db.execute(
        """SELECT status,decision FROM payments JOIN adapter_acceptance
           USING (company_id,idempotency_key) WHERE is_noon_retry=%s ORDER BY bill_id""",
        (noon,),
    ).fetchall() == [("PAID", "ACCEPTED"), ("FAILED", "FENCED_UNSENT")]
    assert db.execute(
        """SELECT status,paid_count,failed_count,paid_centavos FROM payment_batches
           WHERE batch_id=%s AND completed_at_sp IS NOT NULL""",
        (bid,),
    ).fetchone() == ("PARTIALLY_SETTLED", 1, 1, 10210)


def test_holiday_waits_for_effective_business_day(run, db, sends):
    db.execute("UPDATE companies SET daily_limit_centavos=20012")
    db.execute(
        "INSERT INTO ledger_entries VALUES ('extra','clara-demo',NULL,'FUNDING',12,20012,%s)",
        (run.now,),
    )
    bid = _schedule(run, requested="2026-12-25")
    for day in (25, 26, 27):
        run.now = run.now.replace(day=day, hour=8)
        run_due(clock=lambda: run.now)
    assert sends == [] and not _ledger(db)
    run.now = run.now.replace(day=28, second=59)
    run_due(clock=lambda: run.now)
    result = run.client.get(f"/batches/{bid}").json
    assert result["effective_settlement_date"] == "2026-12-28"
    assert result["status"] == "SETTLED" and result["paid_centavos"] == "20012"
    assert sends == [10222, 9790]


@pytest.mark.parametrize("rule,exhausted", [("none", True), ("one_approver", False)])
def test_competing_workers_transfer_one_member_once(
    run, db, sends, wait_for_blocked, rule, exhausted
):
    bid = _schedule(run, rule)
    run.fault("bill-2", INTERNAL)
    run.now = run.now.replace(day=24, hour=7, minute=59, second=59)
    run_due(clock=lambda: run.now)
    assert sends == [] and not _ledger(db)
    assert (
        db.execute("""SELECT status,attempt_id,dispatch_state FROM payments
                         WHERE is_scheduled AND authorized_at_sp IS NOT NULL""").fetchall()
        == [
            ("SCHEDULED", None, None),
            ("SCHEDULED", None, None),
        ]
    )
    run.now = run.now.replace(hour=8, minute=0, second=0)
    _race(run, wait_for_blocked)
    run_due(clock=lambda: run.now)
    original = [
        ("bill-1", False, "DEBIT", 10210),
        ("bill-1", False, "HOLD", 10210),
        ("bill-2", False, "HOLD", 9790),
        ("bill-2", False, "RELEASE", 9790),
    ]
    assert _ledger(db) == original
    assert balance(db, "clara-demo")["available_balance_centavos"] == 9790
    result = run.client.get(f"/batches/{bid}").json
    assert result["status"] == "PROCESSING" and result["paid_centavos"] == "10210"
    assert [item["status"] for item in result["items"]] == ["PAID", "RETRY_SCHEDULED"]
    if not exhausted:
        db.execute("DELETE FROM mock_payment_outcomes")
    # An intermediate commit freeing the active slot must fail, even if both workers serialize.
    db.execute("""
        CREATE FUNCTION check_transfer() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT FROM payments p JOIN ledger_entries l USING (company_id,payment_id)
                JOIN reconciliation_logs r USING (company_id,payment_id)
                WHERE p.supersedes_payment_id=NEW.payment_id AND p.status='PROCESSING'
                  AND l.entry_type='HOLD' AND r.status='CLAIM_ACQUIRED'
                  AND r.attempt_id=p.attempt_id AND r.idempotency_key=p.idempotency_key
            ) THEN RAISE EXCEPTION 'unclaimed noon transfer'; END IF;
            RETURN NEW;
        END $$;
        CREATE CONSTRAINT TRIGGER check_transfer AFTER UPDATE ON payments
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        WHEN (OLD.status='RETRY_SCHEDULED' AND NEW.status='FAILED')
        EXECUTE FUNCTION check_transfer()
    """)
    db.commit()
    run.now = run.now.replace(hour=11, minute=59, second=59)
    run_due(clock=lambda: run.now)
    assert sends == [10210, 9790] and _ledger(db) == original
    run.now = run.now.replace(hour=12, minute=0, second=0)
    _race(run, wait_for_blocked)
    run_due(clock=lambda: run.now)
    assert sends == [10210, 9790, 9790]
    assert _ledger(db) == original + [
        ("bill-2", True, kind, 9790)
        for kind in (("HOLD", "RELEASE") if exhausted else ("DEBIT", "HOLD"))
    ]
    assert db.execute("""
        SELECT p.status,p.rejection_code,n.status,n.rejection_code
        FROM payments p JOIN payments n ON n.supersedes_payment_id=p.payment_id
        WHERE n.is_noon_retry AND n.batch_id=p.batch_id AND n.bill_id=p.bill_id
          AND n.idempotency_key<>p.idempotency_key AND n.attempt_id<>p.attempt_id
          AND n.authorized_terms_hash=p.authorized_terms_hash AND n.review_quote_id=p.review_quote_id
          AND n.authorized_at_sp=p.authorized_at_sp AND n.requester_user_id=p.requester_user_id
          AND n.approved_by_user_id IS NOT DISTINCT FROM p.approved_by_user_id
    """).fetchall() == [
        (
            "FAILED",
            INTERNAL,
            "FAILED" if exhausted else "PAID",
            INTERNAL if exhausted else None,
        )
    ]
    assert db.execute("""
        SELECT status,total_centavos,paid_count,failed_count,paid_centavos
        FROM payment_batches WHERE completed_at_sp IS NOT NULL
    """).fetchall() == [
        ("PARTIALLY_SETTLED", 20000, 1, 1, 10210)
        if exhausted
        else ("SETTLED", 20000, 2, 0, 20000)
    ]
    result = run.client.get(f"/batches/{bid}").json
    assert [item["status"] for item in result["items"]] == [
        "PAID",
        "FAILED" if exhausted else "PAID",
    ]
    assert db.execute("""
        SELECT p.bill_id,r.attempt_number,r.provider_outcome,r.rejection_code
        FROM payments p JOIN reconciliation_logs r USING (company_id,batch_id,bill_id,payment_id,attempt_id,idempotency_key)
        JOIN outbox_events e ON e.batch_id=p.batch_id AND e.payload->>'payment_id'=p.payment_id
          AND e.payload->>'attempt_id'=p.attempt_id AND e.payload->>'rejection_code' IS NOT DISTINCT FROM r.rejection_code
          AND e.event_name=CASE r.status WHEN 'CONFIRMED_PAID' THEN 'ap_payment_settled' ELSE 'ap_payment_failed' END
        WHERE r.status IN ('CONFIRMED_PAID','DEFINITIVE_FAILED') ORDER BY p.bill_id,r.attempt_number
    """).fetchall() == [
        ("bill-1", 1, "PAID", None),
        ("bill-2", 1, "FAILED", INTERNAL),
        ("bill-2", 2, "FAILED", INTERNAL) if exhausted else ("bill-2", 2, "PAID", None),
    ]
    assert dict(
        db.execute(
            """SELECT event_name,count(*) FROM outbox_events WHERE batch_id=%s
           AND event_name IN ('ap_batch_approved','ap_batch_dispatched','ap_batch_completed',
             'ap_payment_submitted','ap_payment_approved','ap_payment_execution_attempted','ap_reconciliation_logged')
           GROUP BY event_name""",
            (bid,),
        ).fetchall()
    ) == {
        "ap_batch_approved": 1,
        "ap_batch_dispatched": 1,
        "ap_batch_completed": 1,
        "ap_payment_submitted": 2,
        **({"ap_payment_approved": 2} if rule == "one_approver" else {}),
        "ap_payment_execution_attempted": 3,
        "ap_reconciliation_logged": 9,
    }


@pytest.mark.parametrize(
    "outcome", ["INVALID_PAYEE_DATA", "REGISTRY_TIMEOUT", "AMBIGUOUS_PROVIDER_ERROR"]
)
def test_no_noon_send_for_refusal_or_unknown(run, db, sends, outcome):
    bid = _schedule(run)
    run.fault("bill-2", outcome)
    run.now = run.now.replace(day=24, hour=8)
    run_due(clock=lambda: run.now)
    run.now = run.now.replace(hour=12)
    run_due(clock=lambda: run.now)
    assert sends == [10210, 9790]
    if outcome == "INVALID_PAYEE_DATA":
        assert run.client.get(f"/batches/{bid}").json["status"] == "PARTIALLY_SETTLED"
        assert _ledger(db)[2:] == [
            ("bill-2", False, "HOLD", 9790),
            ("bill-2", False, "RELEASE", 9790),
        ]
        return
    assert _ledger(db)[2:] == [("bill-2", False, "HOLD", 9790)]
    (key,) = db.execute("""INSERT INTO mock_payment_updates (idempotency_key,outcome)
        SELECT idempotency_key,'PAID' FROM payments WHERE bill_id='bill-2' AND status='PROCESSING'
        RETURNING idempotency_key""").fetchone()
    db.commit()
    assert run.post(f"/batches/{bid}/reconcile").json["status"] == "SETTLED"
    assert db.execute(
        """SELECT idempotency_key,status FROM payments WHERE bill_id='bill-2'"""
    ).fetchall() == [(key, "PAID")]
    assert _ledger(db)[2:] == [
        ("bill-2", False, "DEBIT", 9790),
        ("bill-2", False, "HOLD", 9790),
    ]
    assert sends == [10210, 9790]
