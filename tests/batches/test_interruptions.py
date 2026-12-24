from datetime import timedelta

import pytest

from payables import balances, dispatch
from payables.adapter import local_registry
from payables.app import create_app
from payables.db import connect

COMPANY = "clara-demo"
PAY = "/mock-registry/boletos/pay"


def _funds(db, posted, held):
    assert balances.balance(db, COMPANY) == {
        "posted_balance_centavos": posted,
        "active_holds_centavos": held,
        "available_balance_centavos": posted - held,
    }


@pytest.mark.parametrize(
    "interruption", ["release", "start", "first_debit", "PAID", "AMOUNT_CHANGED"]
)
def test_recover_interrupted_batch(
    run, db, database_url, reserved, sends, interruption
):
    run.policy("none")
    bid = run.review()
    form = run.code(bid)
    first, second = reserved(bid, form)
    original = db.execute(
        """SELECT payment_id, attempt_id, idempotency_key FROM payments
           WHERE batch_id=%s ORDER BY bill_id""",
        (bid,),
    ).fetchall()
    _funds(db, 20000, 20000)
    released = run.now
    changed = interruption == "AMOUNT_CHANGED"
    paid = interruption in ("first_debit", "PAID")
    accepted = paid or changed
    registry = local_registry(database_url, COMPANY, lambda: run.now)
    headers = {"X-Dispatch-Owner": first.owner}
    if changed:
        run.fault("bill-1", interruption)
    with run.app.app_context():
        if interruption == "first_debit":
            result = dispatch.send(database_url, registry, COMPANY, first, batch_id=bid)
            assert result["status"] == "PAID"
        elif interruption != "release":
            with connect(database_url) as conn:
                payload, stopped = dispatch.start(conn, COMPANY, first, batch_id=bid)
            assert not stopped and payload["idempotency_key"] == original[0][2]
            if accepted:
                # Drop the HTTP reply without applying it in the dispatching process.
                reply = registry.post(PAY, json=payload, headers=headers)
                assert reply.status_code == 200
                outcome = reply.json.get("rejection_code", reply.json["status"])
                assert outcome == interruption

    if changed:
        _funds(db, 20000, 0)
        assert db.execute(
            """SELECT status, authorization_invalidated_at_sp, completed_at_sp
               FROM payment_batches WHERE batch_id=%s""",
            (bid,),
        ).fetchone() == ("FAILED", released, released)
        assert db.execute(
            """SELECT status, rejection_code FROM payments
               WHERE payment_id=%s""",
            (second.payment_id,),
        ).fetchone() == ("FAILED", "AMOUNT_CHANGED")
    elif interruption == "first_debit":
        _funds(db, 9790, 9790)
    else:
        _funds(db, 20000, 20000)

    app = create_app(database_url)
    app.config.update(TESTING=True, QUOTE_CLOCK=lambda: run.now)
    client = run.login("operator", app.test_client())
    final = "PARTIALLY_SETTLED" if paid else "FAILED"
    expected_sends = [10210] if accepted else []
    status = "FAILED" if changed else "PROCESSING"
    for seconds in (29, 30):
        run.now = released + timedelta(seconds=seconds)
        complete = changed or seconds == 30
        for _ in range(2):
            replay = run.confirm(bid, form, client).json
            assert replay["invalidated"] is changed
            assert replay["status"] == status
            result = run.post(f"/batches/{bid}/reconcile", client).json
            status = final if complete else "PROCESSING"
            assert result["status"] == status
            assert sends == expected_sends
        posted = 9790 if paid else 20000
        _funds(db, posted, 0 if complete else posted)
        assert db.execute(
            """SELECT count(*) FROM outbox_events WHERE batch_id=%s
               AND event_name='ap_batch_completed'""",
            (bid,),
        ).fetchone() == (int(complete),)

    # Resume the old process, including a request already prepared before the fence.
    with run.app.app_context():
        stale = dispatch.send(database_url, registry, COMPANY, second, batch_id=bid)
        assert stale["status"] == "FAILED"
    assert sends == expected_sends
    if interruption == "start":
        denied = registry.post(PAY, json=payload, headers=headers)
        assert denied.status_code == 409
        assert denied.json == {"error": "DISPATCH_FENCED_UNSENT"}

    reason = "AMOUNT_CHANGED" if changed else "DISPATCH_FENCED_UNSENT"
    fenced = ("FENCED_UNSENT", None, released if changed else run.now)
    receipt = ("ACCEPTED", original[0][2], released) if accepted else fenced
    assert db.execute(
        """SELECT payment_id, attempt_id, idempotency_key, decision,
                  mock_request->'payload'->>'idempotency_key', decided_at_sp,
                  status, rejection_code, settled_at_sp
           FROM payments JOIN adapter_acceptance USING (company_id, idempotency_key)
           WHERE batch_id=%s ORDER BY bill_id""",
        (bid,),
    ).fetchall() == [
        (
            *original[0],
            *receipt,
            "PAID" if paid else "FAILED",
            None if paid else reason,
            released if paid else None,
        ),
        (*original[1], *fenced, "FAILED", reason, None),
    ]
    assert db.execute(
        """SELECT p.bill_id, entry_type, l.amount_centavos FROM ledger_entries l
           JOIN payments p USING (company_id, payment_id) WHERE p.batch_id=%s
           ORDER BY p.bill_id, entry_type""",
        (bid,),
    ).fetchall() == sorted(
        [
            ("bill-1", "HOLD", 10210),
            ("bill-1", "DEBIT" if paid else "RELEASE", 10210),
            ("bill-2", "HOLD", 9790),
            ("bill-2", "RELEASE", 9790),
        ]
    )
