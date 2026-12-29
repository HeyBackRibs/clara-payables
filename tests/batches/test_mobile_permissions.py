from datetime import timedelta

from payables.seed import DEMO_USERS
from tests.batches.test_outcomes import _challenge, _member
from tests.mobile_helpers import API, login


def _denied(client, headers, db, bid, user_id, operation, body, action):
    def state():
        account = client.get(f"{API}/account")
        assert account.status_code == 200
        return (
            db.execute(
                """SELECT challenge_id, expires_at_sp, failures, locked_until_sp
                   FROM payment_otp WHERE batch_id=%s""",
                (bid,),
            ).fetchall(),
            db.execute(
                """SELECT action, user_id, challenge_id FROM authorization_receipts
                   WHERE batch_id=%s ORDER BY action""",
                (bid,),
            ).fetchall(),
            db.execute(
                """SELECT payment_id, attempt_id, status FROM payments
                   WHERE batch_id=%s ORDER BY payment_id""",
                (bid,),
            ).fetchall(),
            account.json,
        )

    before = state()
    response = client.post(
        f"{API}/batches/{bid}/{operation}", headers=headers, json=body
    )
    assert (response.status_code, response.json["error"]) == (403, "FORBIDDEN")
    assert db.execute(
        """SELECT actor_user_id, rejection_code FROM boundary_audit_logs
           WHERE batch_id=%s AND action=%s AND NOT accepted""",
        (bid, action),
    ).fetchall() == [(user_id, "FORBIDDEN")]
    assert state() == before


def test_only_mobile_owner_can_submit(run, mobile_client, db, sends, other_operator):
    bid = run.review()
    path = f"{API}/batches/{bid}"
    headers = login(mobile_client)
    issued = mobile_client.post(
        f"{path}/code", headers=headers, json={"action": "submit"}
    ).json
    challenge = {"challenge_id": issued["challenge_id"]}
    form = {**challenge, "action": "submit", "code": issued["mock_code"]}

    peer = mobile_client.application.test_client()
    args = peer, login(peer, email="operator2@clara.test"), db, bid, "operator-2"
    _denied(*args, "code", {"action": "submit"}, "batch_submit_code")
    _denied(*args, "invalidate", challenge, "batch_invalidate")
    _denied(*args, "confirm", form, "batch_submit_confirm")
    assert run.client.get(f"/batches/{bid}").json["status"] == "DRAFT"

    submitted = mobile_client.post(f"{path}/confirm", headers=headers, json=form)
    assert submitted.json["status"] == "PENDING_APPROVAL"
    assert (
        db.execute(
            """SELECT p.entry_channel, d.entry_channel FROM payments p
           JOIN payment_drafts d USING (company_id, payment_id) WHERE p.batch_id=%s""",
            (bid,),
        ).fetchall()
        == [("mobile", "mobile")] * 2
    )
    scope = mobile_client.get(path).json["cancel_scope"]
    _denied(*args, "cancel", {"cancel_scope": scope}, "batch_cancel")
    _denied(*args, "retry", {}, "batch_retry")
    assert sends == []


def test_mobile_admin_cannot_reconcile_available_result(run, mobile_client, db, sends):
    bid, form = _challenge(run, "approve")
    run.fault("bill-1", "REGISTRY_TIMEOUT")
    assert run.confirm(bid, form).json["status"] == "PROCESSING"
    key = _member(db, bid, "bill-1", 10210, "PROCESSING", timeout=True)
    db.execute(
        "INSERT INTO mock_payment_updates (idempotency_key, outcome) VALUES (%s,'PAID')",
        (key,),
    )
    db.commit()
    run.now += timedelta(minutes=10)
    headers = login(mobile_client, "admin")
    assert mobile_client.get(f"{API}/account").json["active_holds_centavos"] == "10210"
    args = mobile_client, headers, db, bid, DEMO_USERS["admin"][0]
    _denied(*args, "reconcile", {}, "reconcile")
    run.login("admin")
    assert run.client.get(f"/batches/{bid}").json["status"] == "PROCESSING"
    assert run.post(f"/batches/{bid}/reconcile").json["status"] == "SETTLED"
    assert _member(db, bid, "bill-1", 10210, "PAID", timeout=True) == key
    assert sends == [10210, 9790]
