import pytest
from flask import request, request_finished

from payables.scheduler import run_due


@pytest.fixture(autouse=True)
def enable_scheduling(run, db):
    run.now = run.now.replace(day=23, hour=12)
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.policy("none")


@pytest.fixture
def scheduled(run, sends):
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "SCHEDULED"
    assert sends == []
    return bid


def _tick(run, hour):
    run.now = run.now.replace(day=24, hour=hour)
    run_due(clock=lambda: run.now)


def _unreleased(db, bid):
    assert not db.execute(
        """SELECT FROM payments WHERE batch_id=%(bid)s AND attempt_id IS NOT NULL
           UNION ALL SELECT FROM ledger_entries JOIN payments USING (company_id, payment_id)
               WHERE batch_id=%(bid)s
           UNION ALL SELECT FROM outbox_events WHERE batch_id=%(bid)s
               AND event_name='ap_batch_dispatched'""",
        {"bid": bid},
    ).fetchone()


def _paused(db, bid):
    assert (
        db.execute(
            "SELECT status, schedule_paused FROM payments WHERE batch_id=%s", (bid,)
        ).fetchall()
        == [("SCHEDULED", True)] * 2
    )
    _unreleased(db, bid)


@pytest.mark.parametrize("action", ["submit", "approve"])
@pytest.mark.parametrize(
    "stop",
    [
        "UPDATE companies SET ap_scheduled_payments_enabled=false",
        "UPDATE global_flags SET ap_payment_execution_enabled=false",
    ],
)
def test_stop_blocks_issued_code_and_new_authorization(run, db, sends, action, stop):
    if action == "approve":
        run.policy("one_approver")
    bid = run.review()
    if action == "approve":
        assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
        run.login("approver")
    code = run.code(bid, action)
    db.execute(stop)
    db.commit()
    assert run.confirm(bid, code).status_code == 409
    assert run.post(f"/batches/{bid}/code", action=action).status_code == 409
    assert db.execute("SELECT status FROM payment_batches").fetchone() == (
        "PENDING_APPROVAL" if action == "approve" else "DRAFT",
    )
    _unreleased(db, bid)
    assert sends == []


def test_owner_cancels_before_first_release(run, db, scheduled, sends):
    assert run.post(f"/batches/{scheduled}/cancel").json["status"] == "CANCELED"
    _tick(run, 8)
    _tick(run, 12)
    assert db.execute("SELECT status FROM payments").fetchall() == [("CANCELED",)] * 2
    _unreleased(db, scheduled)
    assert sends == []


def _stop_and_reenable(db, switch):
    for value in (False, True):
        db.execute(f"UPDATE {switch}=%s", (value,))
        db.commit()


@pytest.mark.parametrize(
    "switch",
    [
        "global_flags SET ap_scheduled_payments_enabled",
        "companies SET ap_scheduled_payments_enabled",
        "global_flags SET ap_payment_execution_enabled",
        "companies SET ap_payment_execution_enabled",
    ],
)
def test_reenable_does_not_restore_consent(run, db, scheduled, sends, switch):
    _stop_and_reenable(db, switch)
    _tick(run, 8)
    _paused(db, scheduled)
    assert sends == []
    assert run.post(f"/batches/{scheduled}/cancel").json["status"] == "CANCELED"


@pytest.mark.parametrize("reason", ["cheaper_quote", "balance", "daily_limit"])
def test_release_rechecks_whole_batch(run, db, scheduled, sends, reason):
    if reason == "balance":
        # Spend one cent the previous day, leaving the next day's limit untouched.
        code = "00190000330000000000000000000000900000000000000"
        db.execute(
            """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
                   canonical_payment_code, due_date, amount_centavos, fine_centavos,
                   daily_interest_centavos, payee_document, payee_name)
               VALUES ('clara-demo', 'extra', 'boleto', 'typed', %s, %s,
                       '2026-12-23', 1, 0, 0, '00000000000004', 'Paper')""",
            (code, code),
        )
        db.commit()
        other = run.review(ids=("extra",), requested="2026-12-23")
        assert run.confirm(other, run.code(other)).json["status"] == "SETTLED"
    elif reason == "daily_limit":
        db.execute("UPDATE companies SET daily_limit_centavos=19999")
    else:
        db.execute("UPDATE bills SET fine_centavos=199 WHERE bill_id='bill-1'")
    db.commit()
    _tick(run, 8)
    _paused(db, scheduled)
    assert sends == ([1] if reason == "balance" else [])


def _first_release_only(db):
    assert db.execute("""
        SELECT bill_id, entry_type, l.amount_centavos FROM ledger_entries l
        JOIN payments USING (company_id, payment_id) ORDER BY bill_id, entry_type
    """).fetchall() == [
        ("bill-1", "DEBIT", 10210),
        ("bill-1", "HOLD", 10210),
        ("bill-2", "HOLD", 9790),
        ("bill-2", "RELEASE", 9790),
    ]
    assert db.execute("""
        SELECT count(*) FROM outbox_events WHERE event_name='ap_batch_dispatched'
    """).fetchone() == (1,)


def test_scheduling_stop_after_first_acceptance_fences_only_unsent_member(
    run, db, scheduled, sends
):
    def stop(sender, **kwargs):
        if request.path == "/mock-registry/boletos/pay":
            db.execute("UPDATE companies SET ap_scheduled_payments_enabled=false")
            db.commit()

    with request_finished.connected_to(stop):
        _tick(run, 8)
    assert sends == [10210]
    assert db.execute("""
        SELECT status, decision FROM payments JOIN adapter_acceptance
        USING (company_id, idempotency_key) ORDER BY bill_id
    """).fetchall() == [("PAID", "ACCEPTED"), ("FAILED", "FENCED_UNSENT")]
    _first_release_only(db)


@pytest.mark.parametrize(
    "late", [False, True], ids=["before-response", "after-timeout"]
)
@pytest.mark.parametrize("outcome", ["PROVIDER_INTERNAL_ERROR", "PAID"])
def test_stop_after_acceptance_allows_resolution_but_not_noon_retry(
    run, db, scheduled, sends, late, outcome
):
    run.fault("bill-2", "REGISTRY_TIMEOUT" if late else outcome)

    def stop(sender, **kwargs):
        if request.path == "/mock-registry/boletos/pay" and sends == [10210, 9790]:
            _stop_and_reenable(db, "companies SET ap_scheduled_payments_enabled")

    if late:
        _tick(run, 8)
        _stop_and_reenable(db, "global_flags SET ap_payment_execution_enabled")
        db.execute(
            """INSERT INTO mock_payment_updates (idempotency_key, outcome)
               SELECT idempotency_key, %s FROM payments
               WHERE bill_id='bill-2' AND status='PROCESSING'""",
            (outcome,),
        )
        db.commit()
        assert run.post(f"/batches/{scheduled}/reconcile").status_code == 200
    else:
        with request_finished.connected_to(stop):
            _tick(run, 8)

    def assert_original_resolved():
        assert sends == [10210, 9790]
        assert db.execute("""
            SELECT status, schedule_paused, rejection_code FROM payments
            WHERE bill_id='bill-2'
        """).fetchall() == [
            ("PAID", True, None)
            if outcome == "PAID"
            else ("RETRY_SCHEDULED", True, outcome)
        ]
        if outcome == "PAID":
            assert run.client.get(f"/batches/{scheduled}").json["status"] == "SETTLED"
            assert db.execute("""
                SELECT entry_type, l.amount_centavos FROM ledger_entries l
                JOIN payments USING (company_id, payment_id)
                WHERE bill_id='bill-2' ORDER BY entry_type
            """).fetchall() == [("DEBIT", 9790), ("HOLD", 9790)]
        else:
            _first_release_only(db)

    assert_original_resolved()
    _tick(run, 12)
    assert_original_resolved()


@pytest.mark.parametrize("stop", ["cancel", "drift", "pause"])
def test_noon_does_not_replace_stopped_retry(run, db, scheduled, sends, stop):
    run.fault("bill-2", "PROVIDER_INTERNAL_ERROR")
    _tick(run, 8)
    assert db.execute("SELECT status FROM payments ORDER BY bill_id").fetchall() == [
        ("PAID",),
        ("RETRY_SCHEDULED",),
    ]
    _first_release_only(db)
    if stop == "cancel":
        assert run.post(f"/batches/{scheduled}/cancel").status_code == 200
    elif stop == "drift":
        db.execute("UPDATE bills SET due_date='2026-12-23' WHERE bill_id='bill-2'")
    else:
        _stop_and_reenable(db, "global_flags SET ap_scheduled_payments_enabled")
    db.commit()
    _tick(run, 12)
    _tick(run, 12)
    expected = {"cancel": "CANCELED", "drift": "FAILED", "pause": "RETRY_SCHEDULED"}
    assert db.execute("SELECT status FROM payments ORDER BY bill_id").fetchall() == [
        ("PAID",),
        (expected[stop],),
    ]
    if stop == "pause":
        assert db.execute(
            "SELECT schedule_paused FROM payments WHERE bill_id='bill-2'"
        ).fetchone() == (True,)
    else:
        assert db.execute(
            "SELECT status, paid_centavos FROM payment_batches"
        ).fetchone() == (
            "PARTIALLY_SETTLED",
            10210,
        )
    assert sends == [10210, 9790]
    _first_release_only(db)
    if stop == "cancel":
        db.execute("DELETE FROM mock_payment_outcomes WHERE bill_id='bill-2'")
        db.commit()
        fresh = run.review(ids=("bill-2",))
        assert fresh != scheduled
        assert run.confirm(fresh, run.code(fresh)).json["status"] == "SETTLED"
        assert sends == [10210, 9790, 9790]
        assert db.execute("""
            SELECT old.batch_id, old.status, p.batch_id, p.status, l.amount_centavos
            FROM payments p JOIN ledger_entries l USING (company_id, payment_id)
            LEFT JOIN payments old ON old.payment_id=p.supersedes_payment_id
            WHERE p.bill_id='bill-2' AND l.entry_type='DEBIT'
        """).fetchall() == [(scheduled, "CANCELED", fresh, "PAID", 9790)]
