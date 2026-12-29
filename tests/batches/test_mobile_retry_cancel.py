from functools import partial

import pytest

from payables.scheduler import run_due
from payables.seed import DEMO_USERS
from tests.batches.test_atomicity import _compete
from tests.batches.test_charge_payment import TYPED, _save
from tests.batches.test_mobile_submission import _code
from tests.batches.test_outcomes import _member
from tests.batches.test_schedule import INTERNAL, _ledger
from tests.mobile_helpers import API, login


def _schedule_three(run, db, post):
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true, daily_limit_centavos=21999;
    """)
    db.execute(
        "INSERT INTO ledger_entries VALUES ('extra','clara-demo',NULL,'FUNDING',1999,21999,%s)",
        (run.now,),
    )
    db.commit()
    draft = run.post("/drafts").json["draft_id"]
    assert run.post(f"/drafts/{draft}/lookup", payment_code=TYPED).status_code == 200
    third = _save(run, draft, TYPED, "19,99", "2026-12-24")["bill_id"]
    bid = run.review(ids=("bill-1", "bill-2", third))
    submit = _code(post, bid)
    pending = post(f"{API}/batches/{bid}/confirm", json=submit)
    assert pending.json["status"] == "PENDING_APPROVAL"
    run.login("approver")
    approve = run.code(bid, "approve")
    assert run.confirm(bid, approve).json["status"] == "SCHEDULED"
    return bid, third, submit, approve


@pytest.mark.parametrize(
    "cancel_first", [True, False], ids=["cancel-first", "worker-first"]
)
def test_mobile_cancel_competes_with_noon_retry(
    run, mobile_client, db, sends, wait_for_blocked, cancel_first
):
    run.now = run.now.replace(day=23)
    post = partial(mobile_client.post, headers=login(mobile_client))
    bid, unknown, submit, approve = _schedule_three(run, db, post)
    path = f"{API}/batches/{bid}"
    scheduled = mobile_client.get(path).json
    assert scheduled["status"] == "SCHEDULED"
    run.fault("bill-2", INTERNAL)
    run.fault(unknown, "REGISTRY_TIMEOUT")
    run.now = run.now.replace(day=24, hour=8)
    worker = partial(run_due, clock=lambda: run.now)
    worker()
    stale = post(f"{path}/cancel", json={"cancel_scope": scheduled["cancel_scope"]})
    assert (stale.status_code, stale.json["error"]) == (409, "CANCEL_SCOPE_CHANGED")
    morning = mobile_client.get(path).json
    assert morning["cancel_scope"] != scheduled["cancel_scope"]
    assert morning["is_scheduled"] and morning["status"] == "PROCESSING"
    assert {i["bill_id"]: i["status"] for i in morning["items"]} == {
        "bill-1": "PAID",
        "bill-2": "RETRY_SCHEDULED",
        unknown: "PROCESSING",
    }
    paid_key = _member(db, bid, "bill-1", 10210, "PAID")
    held_key = _member(db, bid, unknown, 1999, "PROCESSING", timeout=True)
    assert sorted(sends) == [1999, 9790, 10210]
    db.execute("DELETE FROM mock_payment_outcomes WHERE bill_id='bill-2'")
    run.now = run.now.replace(hour=12)
    cancel = partial(
        post, f"{path}/cancel", json={"cancel_scope": morning["cancel_scope"]}
    )
    first, second = (cancel, worker) if cancel_first else (worker, cancel)
    results = _compete(db, wait_for_blocked, first, second)
    response = results[0 if cancel_first else 1]
    if cancel_first:
        assert response.status_code == 200, response.text
    else:
        assert (response.status_code, response.json["error"]) == (409, "NOT_CANCELABLE")

    # Neither a second pass nor a repeated mobile request can undo the winner.
    worker()
    denied = cancel()
    assert (denied.status_code, denied.json["error"]) == (409, "NOT_CANCELABLE")
    detail = mobile_client.get(path).json
    if cancel_first:
        assert response.json == detail
    assert detail["status"] == "PROCESSING"
    assert "cancel_scope" not in detail
    assert detail["paid_centavos"] == ("10210" if cancel_first else "20000")
    assert {i["bill_id"]: i["status"] for i in detail["items"]} == {
        "bill-1": "PAID",
        "bill-2": "CANCELED" if cancel_first else "PAID",
        unknown: "PROCESSING",
    }
    assert _member(db, bid, "bill-1", 10210, "PAID") == paid_key
    assert _member(db, bid, unknown, 1999, "PROCESSING", timeout=True) == held_key
    assert sends[3:] == ([] if cancel_first else [9790])
    entries = [
        ("bill-1", False, "DEBIT", 10210),
        ("bill-1", False, "HOLD", 10210),
        ("bill-2", False, "HOLD", 9790),
        ("bill-2", False, "RELEASE", 9790),
        (unknown, False, "HOLD", 1999),
    ]
    if not cancel_first:
        entries.extend(
            [("bill-2", True, "DEBIT", 9790), ("bill-2", True, "HOLD", 9790)]
        )
    assert _ledger(db) == sorted(entries)
    assert db.execute(
        """SELECT p.status, a.mock_request->>'outcome', n.status,
                  n.attempt_id<>p.attempt_id, n.idempotency_key<>p.idempotency_key
           FROM payments p JOIN adapter_acceptance a USING (company_id, idempotency_key)
           LEFT JOIN payments n ON n.supersedes_payment_id=p.payment_id
           WHERE p.batch_id=%s AND p.bill_id='bill-2' AND NOT p.is_noon_retry""",
        (bid,),
    ).fetchall() == [
        ("CANCELED", INTERNAL, None, None, None)
        if cancel_first
        else ("FAILED", INTERNAL, "PAID", True, True)
    ]
    assert db.execute(
        """SELECT action, user_id, challenge_id::text FROM authorization_receipts
           WHERE batch_id=%s ORDER BY action""",
        (bid,),
    ).fetchall() == [
        ("approve", DEMO_USERS["approver"][0], approve["challenge_id"]),
        ("submit", DEMO_USERS["operator"][0], submit["challenge_id"]),
    ]
    assert db.execute(
        """SELECT accepted, rejection_code FROM boundary_audit_logs
           WHERE batch_id=%s AND action='batch_cancel' AND actor_user_id=%s
           ORDER BY accepted DESC, rejection_code DESC""",
        (bid, DEMO_USERS["operator"][0]),
    ).fetchall() == [
        (True, None) if cancel_first else (False, "NOT_CANCELABLE"),
        (False, "NOT_CANCELABLE"),
        (False, "CANCEL_SCOPE_CHANGED"),
    ]
    claims = [
        (i["bill_id"], False, "ACCEPTED", "CLAIM_ACQUIRED") for i in morning["items"]
    ]
    if not cancel_first:
        claims.append(("bill-2", True, "ACCEPTED", "CLAIM_ACQUIRED"))
    assert (
        db.execute(
            """SELECT p.bill_id, p.is_noon_retry, a.decision, r.status FROM payments p
           LEFT JOIN adapter_acceptance a USING (company_id, idempotency_key)
           LEFT JOIN reconciliation_logs r
             ON r.company_id=p.company_id AND r.payment_id=p.payment_id
            AND r.attempt_id=p.attempt_id AND r.idempotency_key=p.idempotency_key
            AND r.status='CLAIM_ACQUIRED'
           WHERE p.batch_id=%s ORDER BY p.is_noon_retry, p.bill_id""",
            (bid,),
        ).fetchall()
        == claims
    )
    assert dict(
        db.execute(
            """SELECT event_name, count(*) FROM outbox_events WHERE batch_id=%s
               AND event_name<>'ap_registry_quote_fetched' GROUP BY event_name""",
            (bid,),
        )
    ) == {
        "ap_batch_created": 1,
        "ap_batch_approved": 1,
        "ap_batch_dispatched": 1,
        "ap_payment_submitted": 3,
        "ap_payment_approved": 3,
        "ap_payment_execution_attempted": len(claims),
        "ap_payment_settled": 1 if cancel_first else 2,
        "ap_payment_failed": 1,
        "ap_payment_timeout_observed": 1,
        "ap_reconciliation_logged": len(claims) * 3,
    }
