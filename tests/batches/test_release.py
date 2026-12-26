from datetime import timedelta

import pytest

from payables import dispatch, reservation
from payables.adapter import local_registry
from payables.balances import balance
from payables.db import connect
from payables.decisions import DecisionError


def _failed_unsent(db, bid, total):
    assert db.execute(
        """SELECT status, authorization_invalidated_at_sp IS NOT NULL, paid_centavos,
                  failed_count FROM payment_batches WHERE batch_id=%s""",
        (bid,),
    ).fetchone() == ("FAILED", True, 0, 2)
    assert (
        db.execute("""SELECT decision, rejection_code FROM adapter_acceptance
        JOIN payments USING (company_id,idempotency_key)""").fetchall()
        == [("FENCED_UNSENT", "AMOUNT_CHANGED")] * 2
    )
    assert (
        db.execute("""SELECT entry_type, count(*), sum(amount_centavos) FROM ledger_entries
        WHERE payment_id IS NOT NULL GROUP BY entry_type ORDER BY entry_type""").fetchall()
        == [("HOLD", 2, total), ("RELEASE", 2, total)]
    )
    assert balance(db, "clara-demo")["available_balance_centavos"] == total
    assert (
        db.execute("""SELECT event_name FROM outbox_events
        WHERE event_name IN ('ap_payment_execution_attempted','ap_batch_completed')""").fetchall()
        == [("ap_batch_completed",)]
    )


@pytest.mark.parametrize("started", [False, True])
@pytest.mark.parametrize("equal_total", [False, True])
def test_later_boleto_changes_before_first_acceptance(
    run, db, database_url, reserved, sends, started, equal_total
):
    # Both are overdue. One ppm rounds to zero even over the entire four-day period.
    if equal_total:
        db.execute("""UPDATE bills SET late_terms_verified=true,
            fine_ppm=0, daily_interest_ppm=0 WHERE bill_id='bill-2'""")
    run.now += timedelta(days=1)
    db.execute("UPDATE companies SET daily_limit_centavos=20012")
    db.execute(
        "INSERT INTO ledger_entries VALUES ('extra','clara-demo',NULL,'FUNDING',12,20012,%s)",
        (run.now,),
    )
    run.policy("none")
    bid = run.review(requested="2026-12-25")
    first, second = reserved(bid, run.code(bid))
    registry = local_registry(database_url, "clara-demo", lambda: run.now)
    with run.app.app_context():
        if started:
            with connect(database_url) as conn:
                payload, stopped = dispatch.start(
                    conn, "clara-demo", first, batch_id=bid
                )
                assert not stopped
        if equal_total:
            db.execute("UPDATE bills SET daily_interest_ppm=1 WHERE bill_id='bill-2'")
        else:
            db.execute("UPDATE bills SET fine_centavos=1 WHERE bill_id='bill-2'")
        db.commit()
        if started:
            registry.post(
                "/mock-registry/boletos/pay",
                json=payload,
                headers={"X-Dispatch-Owner": first.owner},
            )
        else:
            dispatch.send(database_url, registry, "clara-demo", first, batch_id=bid)
        dispatch.send(database_url, registry, "clara-demo", second, batch_id=bid)
    assert sends == ([10222] if started else [])
    _failed_unsent(db, bid, 20012)


@pytest.mark.parametrize("recover", [False, True])
def test_cutoff_drift_takes_precedence_over_expired_owner(
    run, db, database_url, reserved, sends, recover
):
    run.now = run.now.replace(hour=17)
    run.policy("none")
    bid = run.review()
    claims = reserved(bid, run.code(bid))
    run.now += timedelta(seconds=31)
    if recover:
        assert run.post(f"/batches/{bid}/reconcile").json["status"] == "FAILED"
    with run.app.app_context():
        registry = local_registry(database_url, "clara-demo", lambda: run.now)
        for claim in claims:
            dispatch.send(database_url, registry, "clara-demo", claim, batch_id=bid)
    assert sends == []
    _failed_unsent(db, bid, 20000)


def test_domain_denial_after_second_real_hold_rolls_back_release(
    run, db, sends, monkeypatch
):
    run.policy("none")
    bid = run.review()
    form = run.code(bid)
    claim = reservation.claim

    def interrupt(conn, member, now, available):
        owner = claim(conn, member, now, available)
        if member["bill_id"] == "bill-2":
            assert conn.execute(
                "SELECT count(*) FROM ledger_entries WHERE entry_type='HOLD'"
            ).fetchone() == (2,)
            raise DecisionError("PAYMENT_RESERVED")
        return owner

    with monkeypatch.context() as patch:
        patch.setattr(reservation, "claim", interrupt)
        denied = run.confirm(bid, form)
    assert (denied.status_code, denied.json["error"]) == (409, "PAYMENT_RESERVED")
    assert sends == []
    assert db.execute(
        "SELECT status,submitted_at_sp FROM payment_batches"
    ).fetchall() == [("DRAFT", None)]
    assert not db.execute("""SELECT FROM payments UNION ALL SELECT FROM authorization_receipts
        UNION ALL SELECT FROM ledger_entries WHERE entry_type <> 'FUNDING'
        UNION ALL SELECT FROM reconciliation_logs UNION ALL SELECT FROM adapter_acceptance
        UNION ALL SELECT FROM outbox_events WHERE event_name IN
        ('ap_payment_submitted','ap_batch_dispatched','ap_batch_approved')""").fetchall()
    assert db.execute("""SELECT accepted,rejection_code FROM boundary_audit_logs
        WHERE action='batch_submit_confirm'""").fetchall() == [
        (False, "PAYMENT_RESERVED")
    ]
    assert run.confirm(bid, form).json["error"] == "STALE_OTP"
    assert run.confirm(bid, run.code(bid)).json["status"] == "SETTLED"
    assert sends == [10210, 9790]
