from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event

import pytest
from flask import request, request_finished, request_started

from payables import balances, dispatch
from payables.adapter import local_registry
from payables.recovery import sweep

COMPANY = "clara-demo"


def _completed(db, bid, status, paid, failed, amount):
    assert db.execute(
        """SELECT status, paid_count, failed_count, paid_centavos FROM payment_batches
           WHERE batch_id=%s AND completed_at_sp IS NOT NULL""",
        (bid,),
    ).fetchone() == (status, paid, failed, amount)
    assert db.execute(
        """SELECT payload->>'status' FROM outbox_events
           WHERE batch_id=%s AND event_name='ap_batch_completed'""",
        (bid,),
    ).fetchall() == [(status,)]


def test_competing_sweeps_settle_late_receipt_once_while_off(
    run, db, database_url, sends
):
    bid = run.review(ids=("bill-1",))
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    run.login("approver")
    run.fault("bill-1", "REGISTRY_TIMEOUT")
    assert run.confirm(bid, run.code(bid, "approve")).json["status"] == "PROCESSING"
    pid, key = db.execute(
        """SELECT payment_id, idempotency_key FROM payments
           JOIN adapter_acceptance USING (company_id, idempotency_key)
           WHERE batch_id=%s AND decision='ACCEPTED'""",
        (bid,),
    ).fetchone()
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    db.execute("UPDATE companies SET ap_payment_execution_enabled=false")
    db.commit()
    run.now += timedelta(minutes=10)
    lookups = []
    competing = None

    def record(sender, **kwargs):
        if request.method == "GET":
            lookups.append(request.path)
            if competing is not None:
                competing.wait()

    def restart():
        sweep(database_url, clock=lambda: run.now)

    with request_started.connected_to(record):
        restart()
        assert lookups == [f"/mock-registry/boletos/status/{key}"]
        assert db.execute(
            """SELECT p.status, b.status FROM payments p JOIN payment_batches b
               USING (company_id, batch_id) WHERE payment_id=%s""",
            (pid,),
        ).fetchone() == ("PROCESSING", "PROCESSING")
        assert balances.balance(db, COMPANY)["active_holds_centavos"] == 10210
        db.execute(
            "INSERT INTO mock_payment_updates (idempotency_key, outcome) VALUES (%s,'PAID')",
            (key,),
        )
        db.commit()
        # Neither sweeper can apply the receipt before both have requested it.
        competing = Barrier(2, timeout=5)
        with ThreadPoolExecutor(max_workers=2) as pool:
            workers = [pool.submit(restart) for _ in range(2)]
            for worker in workers:
                worker.result(timeout=10)
        competing = None
        restart()
        restart()

    assert lookups == [f"/mock-registry/boletos/status/{key}"] * 3
    assert sends == [10210]
    assert db.execute(
        """SELECT entry_type, amount_centavos FROM ledger_entries
           WHERE payment_id=%s ORDER BY entry_type""",
        (pid,),
    ).fetchall() == [("DEBIT", 10210), ("HOLD", 10210)]
    assert db.execute(
        """SELECT event_name FROM outbox_events WHERE batch_id=%s AND event_name IN
           ('ap_payment_timeout_observed','ap_payment_settled') ORDER BY event_name""",
        (bid,),
    ).fetchall() == [("ap_payment_settled",), ("ap_payment_timeout_observed",)]
    _completed(db, bid, "SETTLED", 1, 0, 10210)


def test_acceptance_after_missing_receipt_survives_lease_expiry(
    run, db, database_url, reserved, sends
):
    run.policy("none")
    bid = run.review(ids=("bill-1",))
    (claim,) = reserved(bid, run.code(bid))
    with run.app.app_context():
        payload, stopped = dispatch.start(db, COMPANY, claim, batch_id=bid)
        assert not stopped
        db.commit()
    key = payload["idempotency_key"]
    status_path = f"/mock-registry/boletos/status/{key}"
    missing, resume = Event(), Event()

    def pause(sender, response, **kwargs):
        if request.method == "GET" and request.path == status_path:
            assert response.status_code == 404
            assert response.json == {"error": "NO_RECEIPT"}
            missing.set()
            assert resume.wait(timeout=5)

    registry = local_registry(database_url, COMPANY, lambda: run.now)
    with (
        request_finished.connected_to(pause),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        worker = pool.submit(sweep, database_url, clock=lambda: run.now)
        try:
            assert missing.wait(timeout=5)
            reply = registry.post(
                "/mock-registry/boletos/pay",
                json=payload,
                headers={"X-Dispatch-Owner": claim.owner},
            )
            assert reply.json["idempotency_key"] == key
            assert reply.json["status"] == "PAID"
            run.now += timedelta(seconds=31)
        finally:
            resume.set()
        worker.result(timeout=10)

    assert balances.balance(db, COMPANY)["active_holds_centavos"] == 10210
    assert db.execute(
        "SELECT entry_type FROM ledger_entries WHERE payment_id=%s",
        (claim.payment_id,),
    ).fetchall() == [("HOLD",)]
    for _ in range(2):
        sweep(database_url, clock=lambda: run.now)
    assert sends == [10210]
    assert db.execute(
        """SELECT entry_type, amount_centavos FROM ledger_entries
           WHERE payment_id=%s ORDER BY entry_type""",
        (claim.payment_id,),
    ).fetchall() == [("DEBIT", 10210), ("HOLD", 10210)]
    _completed(db, bid, "SETTLED", 1, 0, 10210)


def test_sweep_cannot_complete_batch_with_pending_member(run, db, database_url):
    bid = run.review(ids=("bill-1",))
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    # Simulate a premature parent transition without authorizing the member.
    db.execute(
        """UPDATE payment_batches SET status='PROCESSING', dispatched_at_sp=%s
           WHERE batch_id=%s""",
        (run.now, bid),
    )
    db.commit()
    sweep(database_url, clock=lambda: run.now)
    assert db.execute(
        """SELECT b.status, b.completed_at_sp, p.status FROM payment_batches b
           JOIN payments p USING (company_id, batch_id) WHERE batch_id=%s""",
        (bid,),
    ).fetchall() == [("PROCESSING", None, "PENDING_APPROVAL")]
    assert not db.execute(
        """SELECT 1 FROM outbox_events WHERE batch_id=%s
           AND event_name='ap_batch_completed'""",
        (bid,),
    ).fetchone()


def test_expired_dispatch_and_reservation_fence_both_late_owners(
    run, db, database_url, reserved, sends
):
    run.policy("none")
    bid = run.review()
    first, second = reserved(bid, run.code(bid))
    registry = local_registry(database_url, COMPANY, lambda: run.now)
    with run.app.app_context():
        payload, stopped = dispatch.start(db, COMPANY, first, batch_id=bid)
        assert not stopped
        db.commit()

    run.now += timedelta(seconds=29)
    sweep(database_url, clock=lambda: run.now)
    assert balances.balance(db, COMPANY)["active_holds_centavos"] == 20000
    run.now += timedelta(seconds=1)
    for _ in range(2):
        sweep(database_url, clock=lambda: run.now)
    _completed(db, bid, "FAILED", 0, 2, 0)
    assert db.execute(
        """SELECT bill_id, decision, decided_at_sp, l.amount_centavos FROM payments p
           JOIN adapter_acceptance USING (company_id, idempotency_key)
           JOIN ledger_entries l USING (company_id, payment_id)
           WHERE p.batch_id=%s AND l.entry_type='RELEASE' ORDER BY bill_id""",
        (bid,),
    ).fetchall() == [
        ("bill-1", "FENCED_UNSENT", run.now, 10210),
        ("bill-2", "FENCED_UNSENT", run.now, 9790),
    ]
    with run.app.app_context():
        stale = dispatch.send(database_url, registry, COMPANY, second, batch_id=bid)
        assert stale["rejection_code"] == "DISPATCH_FENCED_UNSENT"
    assert sends == []
    denied = registry.post(
        "/mock-registry/boletos/pay",
        json=payload,
        headers={"X-Dispatch-Owner": first.owner},
    )
    assert denied.status_code == 409
    assert denied.json == {"error": "DISPATCH_FENCED_UNSENT"}
    assert balances.balance(db, COMPANY)["available_balance_centavos"] == 20000


@pytest.mark.parametrize(
    "first_status,reversal",
    [("FAILED", None), ("PAID", None), ("REVERSED", "before"), ("PAID", "after")],
)
def test_sweep_finishes_batch_with_no_open_members(
    run, db, database_url, reserved, sends, first_status, reversal
):
    run.policy("none")
    bid = run.review()
    first, second = reserved(bid, run.code(bid))

    def reverse():
        db.execute(
            """INSERT INTO mock_payment_updates (idempotency_key, outcome)
               SELECT idempotency_key, 'REVERSED' FROM payments WHERE payment_id=%s""",
            (first.payment_id,),
        )
        db.commit()
        sweep(database_url, clock=lambda: run.now)

    if first_status == "FAILED":
        run.fault("bill-1", "INVALID_PAYEE_DATA")
    registry = local_registry(database_url, COMPANY, lambda: run.now)
    with run.app.app_context():
        dispatch.send(database_url, registry, COMPANY, first, batch_id=bid)
        if reversal == "before":
            reverse()
        run.now += timedelta(seconds=30)
        # Commit the last member's resolution without running the batch finalizer.
        member = dispatch.lock(db, COMPANY, second.payment_id, batch_id=bid)
        dispatch.fence(db, member, run.now, "DISPATCH_FENCED_UNSENT")
        db.commit()
    assert db.execute(
        """SELECT b.status, p.status FROM payments p JOIN payment_batches b
           USING (company_id, batch_id) WHERE batch_id=%s ORDER BY bill_id""",
        (bid,),
    ).fetchall() == [
        ("PROCESSING", first_status),
        ("PROCESSING", "FAILED"),
    ]
    sweep(database_url, clock=lambda: run.now)
    if reversal == "after":
        _completed(db, bid, "PARTIALLY_SETTLED", 1, 1, 10210)
        reverse()
    sweep(database_url, clock=lambda: run.now)
    assert sends == [10210]
    if first_status == "FAILED":
        _completed(db, bid, "FAILED", 0, 2, 0)
    else:
        _completed(db, bid, "PARTIALLY_SETTLED", 1, 1, 10210)
    if reversal:
        assert db.execute(
            """SELECT p.status, l.amount_centavos FROM payments p JOIN ledger_entries l
               USING (company_id, payment_id) WHERE payment_id=%s AND entry_type='REVERSAL'""",
            (first.payment_id,),
        ).fetchall() == [("REVERSED", 10210)]
        assert balances.balance(db, COMPANY)["posted_balance_centavos"] == 20000
