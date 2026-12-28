from collections import Counter
from datetime import timedelta
from functools import partial

import pytest
from flask import request, request_finished

from payables.scheduler import run_due
from tests import test_mobile_submit as submission
from tests.batches import conftest as batches
from tests.batches.test_atomicity import _compete
from tests.mobile_helpers import API, login
from tests.test_authorization import _events
from tests.test_execution import (
    CSRF,
    MORNING,
    NOW,
    _challenge,
    _outcome,
    _post,
    _review,
    _scheduled_review,
    _sign_in,
    _update,
)

client = submission.client
sends = batches.sends


def _pending(client, db, *, scheduled=False):
    web = client.application.test_client()
    _sign_in(web, "operator")
    quote = _scheduled_review(web, db) if scheduled else _review(web)
    submit = _challenge(web, quote)
    path = f"/payments/{quote['payment_id']}/confirm"
    assert _post(web, path, **submit)["status"] == "PENDING_APPROVAL"
    return web, quote, submit


@pytest.fixture
def pending(client, db):
    return _pending(client, db)


def _code(client, headers, quote, *, scheduled=False, enabled=True):
    pid = quote["payment_id"]
    detail = submission._status(
        client, pid, "PENDING_APPROVAL", paused=scheduled and not enabled
    ).json
    assert detail["is_scheduled"] is scheduled
    assert detail["execution_enabled"] is enabled
    assert detail["quote_id"] == quote["quote_id"]
    assert detail["approver_email"] == "approver@clara.test"
    assert detail["viewer_user_id"] == "demo-002"
    assert detail["viewer_email"] == "approver@clara.test"
    assert detail["viewer_role"] == "approver"
    assert detail["requested_date"] == detail["settlement_date"] == "2026-12-24"
    parts = ("principal", "fine", "interest", "amount")
    amounts = [detail[f"{k}_centavos"] for k in parts]
    assert amounts == ["10001", "200", "9", "10210"]
    response = client.post(
        f"{API}/payments/{pid}/code",
        headers=headers,
        json={"action": "approve", "quote_id": detail["quote_id"]},
    )
    assert response.status_code == 200, response.text
    otp = response.json
    now = client.application.config["QUOTE_CLOCK"]()
    assert otp.pop("expires_at_sp") == (now + timedelta(seconds=120)).isoformat()
    form = {
        "action": "approve",
        "challenge_id": otp.pop("challenge_id"),
        "code": otp.pop("mock_code"),
    }
    assert otp == detail
    return form


@pytest.mark.preflight
def test_web_submit_mobile_approval_and_recovery(client, pending, db, sends):
    web, quote, submit = pending
    pid = quote["payment_id"]
    headers = login(client, "approver")
    inbox = client.get(f"{API}/approvals").json
    assert inbox["workspace_id"] == client.get(f"{API}/account").json["workspace_id"]
    assert inbox["signer_user_id"] == "demo-002"
    assert inbox["signer_email"] == "approver@clara.test"
    assert inbox["approvals"] == [
        {
            "kind": "payment",
            "payment_id": pid,
            "requester_email": "operator@clara.test",
            "item_count": 1,
            "total_centavos": "10210",
            "effective_settlement_date": "2026-12-24",
        }
    ]
    approve = _code(client, headers, quote)
    assert approve["challenge_id"] != submit["challenge_id"]
    submission._unreserved(db)
    path = f"{API}/payments/{pid}/confirm"
    assert client.post(path, headers=headers, json=approve).status_code == 200

    # Discard the reply and recover using only the payment ID in a fresh session.
    fresh = client.application.test_client()
    headers = login(fresh, "approver")
    assert fresh.get(f"{API}/approvals").json["approvals"] == []
    submission._status(fresh, pid, "PAID")
    assert web.get(f"/payments/{pid}/approval").json["status"] == "PAID"
    replay = fresh.post(path, headers=headers, json=approve)
    assert replay.json == {
        "payment_id": pid,
        "status": "PAID",
        "schedule_paused": False,
    }
    wrong = "00000" if approve["code"] != "00000" else "00001"
    denied = fresh.post(path, headers=headers, json=approve | {"code": wrong})
    assert (denied.status_code, denied.json["error"]) == (409, "STALE_OTP")
    owner = client.application.test_client()
    denied = owner.post(path, headers=login(owner), json=approve)
    assert (denied.status_code, denied.json["error"]) == (403, "FORBIDDEN")
    assert Counter(
        db.execute("""
            SELECT actor_user_id, accepted, rejection_code FROM boundary_audit_logs
            WHERE action='approve_confirm'
        """)
    ) == {
        ("demo-002", True, None): 2,
        ("demo-002", False, "STALE_OTP"): 1,
        ("demo-001", False, "FORBIDDEN"): 1,
    }
    assert sends == [10210]
    submission._paid(db, quote, submit, approve, origin="web")


@pytest.mark.parametrize(
    "scheduled,enabled", [(False, False), (True, True), (True, False)]
)
def test_approval_without_immediate_dispatch(
    client, db, database_url, sends, scheduled, enabled
):
    _, quote, submit = _pending(client, db, scheduled=scheduled)
    pid = quote["payment_id"]
    if not enabled:
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
        db.commit()
    headers = login(client, "approver")
    approve = _code(client, headers, quote, scheduled=scheduled, enabled=enabled)
    confirm = partial(
        client.post, f"{API}/payments/{pid}/confirm", headers=headers, json=approve
    )
    status = "SCHEDULED" if scheduled else "AUTHORIZED"
    paused = scheduled and not enabled
    expected = {"payment_id": pid, "status": status, "schedule_paused": paused}
    result = confirm()
    assert (result.status_code, result.json) == (200, expected)
    if not enabled:
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
        db.commit()
    replay = confirm()
    assert (replay.status_code, replay.json) == (200, expected)
    if paused:
        run_due(database_url, clock=lambda: MORNING)
    submission._status(client, pid, status, paused=paused)
    now = client.application.config["QUOTE_CLOCK"]()
    assert db.execute("""
        SELECT display_status, is_scheduled, schedule_paused, effective_settlement_date,
               approved_by_user_id, approved_at_sp, authorized_at_sp, dispatch_state
        FROM payment_overview
    """).fetchall() == [
        (status, scheduled, paused, NOW.date(), "demo-002", now, now, None)
    ]
    assert db.execute("""
        SELECT action, user_id, challenge_id::text FROM authorization_receipts
        ORDER BY action DESC
    """).fetchall() == [
        ("submit", "demo-001", submit["challenge_id"]),
        ("approve", "demo-002", approve["challenge_id"]),
    ]
    assert [e["payment_id"] for e in _events(db, "ap_payment_submitted")] == [pid]
    assert _events(db, "ap_payment_approved") == [
        {"payment_id": pid, "approver_user_id": "demo-002", "approval_latency_ms": 0}
    ]
    assert not _events(db, "ap_payment_execution_attempted")
    assert sends == []
    submission._unreserved(db)


@pytest.mark.parametrize(
    "scheduled,error", [(False, "STALE_OTP"), (True, "REVIEW_REQUIRED")]
)
def test_enabling_execution_invalidates_mobile_approval(
    client, db, database_url, sends, scheduled, error
):
    _, quote, _ = _pending(client, db, scheduled=scheduled)
    pid = quote["payment_id"]
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    db.commit()
    headers = login(client, "approver")
    approve = _code(client, headers, quote, scheduled=scheduled, enabled=False)
    before = submission._state(db)
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.commit()

    denied = client.post(f"{API}/payments/{pid}/confirm", headers=headers, json=approve)
    assert (denied.status_code, denied.json["error"]) == (409, error)
    assert db.execute(
        """SELECT action, ap_payment_execution_enabled, accepted, rejection_code
           FROM boundary_audit_logs WHERE payment_id=%s AND actor_user_id='demo-002'
             AND action IN ('approve_code', 'approve_confirm', 'reserve') ORDER BY action""",
        (pid,),
    ).fetchall() == [
        ("approve_code", False, True, None),
        ("approve_confirm", True, False, error),
    ]
    if scheduled:
        run_due(database_url, clock=lambda: MORNING)
    submission._status(client, pid, "PENDING_APPROVAL", paused=scheduled)
    assert submission._state(db) == before
    assert not _events(db, "ap_payment_approved")
    assert sends == []
    submission._unreserved(db)


def test_access_lost_after_dispatch_does_not_report_an_unsent_decision(
    client, pending, db, sends
):
    _, quote, submit = pending
    headers = login(client, "approver")
    approve = _code(client, headers, quote)

    def revoke(sender, **kwargs):
        if request.path == "/mock-registry/boletos/pay":
            db.execute(
                "UPDATE users SET email='new@clara.test' WHERE user_id='demo-002'"
            )
            db.commit()

    with request_finished.connected_to(revoke):
        response = client.post(
            f"{API}/payments/{quote['payment_id']}/confirm",
            headers=headers,
            json=approve,
        )
    assert (response.status_code, response.json["error"]) == (401, "UNAUTHORIZED")
    assert sends == [10210]
    submission._paid(db, quote, submit, approve, origin="web")


def test_assigned_approver_cannot_cancel(client, pending, db, sends):
    _, quote, _ = pending
    pid = quote["payment_id"]
    headers = login(client, "approver")
    _code(client, headers, quote)
    before = submission._state(db)
    challenge = db.execute("SELECT * FROM payment_otp").fetchall()

    denied = client.post(f"{API}/payments/{pid}/cancel", headers=headers, json={})
    assert (denied.status_code, denied.json["error"]) == (403, "FORBIDDEN")
    assert db.execute(
        """SELECT accepted, rejection_code FROM boundary_audit_logs
           WHERE payment_id=%s AND actor_user_id='demo-002' AND action='payment_cancel'""",
        (pid,),
    ).fetchall() == [(False, "FORBIDDEN")]
    assert db.execute("SELECT * FROM payment_otp").fetchall() == challenge
    assert submission._state(db) == before
    assert sends == []
    submission._unreserved(db)


def test_web_and_mobile_confirm_same_approval(
    client, pending, db, sends, wait_for_blocked
):
    _, quote, submit = pending
    headers = login(client, "approver")
    approve = _code(client, headers, quote)
    web = client.application.test_client()
    _sign_in(web, "approver")
    path = f"/payments/{quote['payment_id']}/confirm"
    first, second = _compete(
        db,
        wait_for_blocked,
        partial(web.post, path, data=CSRF | approve),
        partial(client.post, API + path, headers=headers, json=approve),
    )
    assert first.status_code == second.status_code == 200
    assert first.json["status"] == "PAID"
    assert second.json["status"] in ("PROCESSING", "PAID")
    assert sends == [10210]
    submission._paid(db, quote, submit, approve, origin="web")


def test_approver_reconciles_original_attempt_without_resending(
    client, pending, db, sends
):
    _, quote, submit = pending
    pid = quote["payment_id"]
    path = f"{API}/payments/{pid}"
    _outcome(db, "REGISTRY_TIMEOUT")
    headers = login(client, "approver")
    approve = _code(client, headers, quote)
    reply = client.post(f"{path}/confirm", headers=headers, json=approve)
    assert reply.json["status"] == "PROCESSING"
    (key,) = db.execute("SELECT idempotency_key FROM payments").fetchone()
    assert key not in reply.text
    assert key not in submission._status(client, pid, "PROCESSING").text
    _update(db, pid, "PAID")
    client.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(minutes=10)
    reconciled = client.post(f"{path}/reconcile", headers=headers, json={})
    assert reconciled.json["status"] == "PAID"
    assert key not in reconciled.text
    assert sends == [10210]
    submission._paid(
        db,
        quote,
        submit,
        approve,
        origin="web",
        uncertain="REGISTRY_TIMEOUT",
        unknown_count=1,
    )


def test_abandon_code_then_reject_once_with_explicit_reason(client, pending, db, sends):
    web, quote, submit = pending
    pid = quote["payment_id"]
    headers = login(client, "approver")
    path = f"{API}/payments/{pid}"
    approve = _code(client, headers, quote)
    abandoned = client.post(
        f"{path}/invalidate",
        headers=headers,
        json={"challenge_id": approve["challenge_id"]},
    )
    assert abandoned.json["status"] == "PENDING_APPROVAL"
    stale = client.post(f"{path}/confirm", headers=headers, json=approve)
    assert (stale.status_code, stale.json["error"]) == (409, "STALE_OTP")
    reject = partial(client.post, f"{path}/reject", headers=headers)
    for body, error in (
        ({}, "INVALID_FORM"),
        ({"reason": "free text"}, "INVALID_REJECTION_REASON"),
    ):
        denied = reject(json=body)
        assert (denied.status_code, denied.json["error"]) == (400, error)
    submission._status(client, pid, "PENDING_APPROVAL")
    assert reject(json={"reason": "WRONG_PAYEE"}).json["status"] == "REJECTED"
    for reason in ("WRONG_PAYEE", "OTHER"):
        denied = reject(json={"reason": reason})
        assert (denied.status_code, denied.json["error"]) == (
            409,
            "NOT_PENDING_APPROVAL",
        )
    assert client.get(f"{API}/approvals").json["approvals"] == []
    detail = submission._status(client, pid, "REJECTED").json
    assert detail["rejection_code"] == "WRONG_PAYEE"
    assert web.get(f"/payments/{pid}/approval").json["rejection_code"] == "WRONG_PAYEE"
    assert _events(db, "ap_payment_rejected") == [
        {
            "payment_id": pid,
            "approver_user_id": "demo-002",
            "rejection_reason": "WRONG_PAYEE",
        }
    ]
    assert not _events(db, "ap_payment_approved")
    assert db.execute("""
        SELECT action, user_id, challenge_id::text FROM authorization_receipts
    """).fetchall() == [("submit", "demo-001", submit["challenge_id"])]
    assert Counter(
        db.execute("""
            SELECT accepted, rejection_code FROM boundary_audit_logs
            WHERE action='reject' AND actor_user_id='demo-002'
        """)
    ) == {
        (False, "INVALID_FORM"): 1,
        (False, "INVALID_REJECTION_REASON"): 1,
        (True, None): 1,
        (False, "NOT_PENDING_APPROVAL"): 2,
    }
    assert sends == []
    submission._unreserved(db)


def _denied(client, headers, db, pid, quote_id, form, user, expected):
    path = f"{API}/payments/{pid}"
    before = submission._state(db)
    challenge = db.execute("SELECT * FROM payment_otp").fetchall()
    commands = {
        "code": {"action": "approve", "quote_id": quote_id},
        "confirm": form,
        "reject": {"reason": "DUPLICATE"},
    }
    if user != "demo-001":
        read = client.get(f"{path}/approval")
        assert (read.status_code, read.json["error"]) == expected
        commands["invalidate"] = {"challenge_id": form["challenge_id"]}
        commands["reconcile"] = {}
    for operation, body in commands.items():
        reply = client.post(f"{path}/{operation}", headers=headers, json=body)
        assert (reply.status_code, reply.json["error"]) == expected, operation
    assert Counter(
        db.execute(
            """SELECT action, rejection_code FROM boundary_audit_logs
               WHERE NOT accepted AND actor_user_id=%s""",
            (user,),
        )
    ) == {
        (f"approve_{op}" if op in ("code", "confirm") else op, expected[1]): 1
        for op in commands
    }
    assert db.execute("SELECT * FROM payment_otp").fetchall() == challenge
    assert submission._state(db) == before
    submission._unreserved(db)


def test_only_current_designated_signer_can_decide(client, pending, db, sends):
    web, quote, _ = pending
    pid = quote["payment_id"]
    headers = login(client, "approver")
    approve = _code(client, headers, quote)
    args = db, pid, quote["quote_id"], approve
    forbidden = (403, "FORBIDDEN")
    for role, user in (("operator", "demo-001"), ("admin", "demo-003")):
        actor = client.application.test_client()
        token = login(actor, role)
        assert actor.get(f"{API}/approvals").status_code == 403
        _denied(actor, token, *args, user, forbidden)

    db.execute("""INSERT INTO users (company_id,user_id,email,role,password_hash)
        SELECT company_id,'backup','backup@clara.test',role,password_hash
        FROM users WHERE user_id='demo-002'""")
    db.commit()
    _sign_in(web, "admin")
    _post(web, f"/payments/{pid}/reassign", approver_user_id="backup")
    assert client.get(f"{API}/approvals").json["approvals"] == []
    _denied(client, headers, *args, "demo-002", forbidden)
    backup = client.application.test_client()
    login(backup, "approver", email="backup@clara.test")
    tasks = backup.get(f"{API}/approvals").json["approvals"]
    assert [row["payment_id"] for row in tasks] == [pid]
    assert sends == []


def test_batch_member_never_becomes_an_individual_task(client, db, database_url):
    run = batches.Run(db, database_url)
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    form = run.code(bid, "approve", run.login("approver"))
    headers = login(client, "approver")
    tasks = client.get(f"{API}/approvals").json["approvals"]
    assert [(row["kind"], row["batch_id"], row["item_count"]) for row in tasks] == [
        ("batch", bid, 2)
    ]
    pid, quote_id = db.execute(
        """SELECT payment_id, review_quote_id::text FROM payments
           WHERE batch_id=%s AND bill_id='bill-1'""",
        (bid,),
    ).fetchone()
    missing = (404, "PAYMENT_NOT_FOUND")
    _denied(client, headers, db, pid, quote_id, form, "demo-002", missing)
