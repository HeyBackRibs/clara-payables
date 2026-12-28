from collections import Counter
from datetime import timedelta
from functools import partial

import pytest
from flask import request, request_started

from payables.app import _build_app
from payables.seed import seed
from tests.batches.conftest import Run
from tests.batches.test_atomicity import _compete
from tests.mobile_helpers import API, login
from tests.test_execution import (
    CODE,
    CSRF,
    NOW,
    _challenge,
    _disable_approval,
    _evidence,
    _outcome,
    _post,
    _sign_in,
    _update,
)


@pytest.fixture
def client(db, database_url):
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true;
    """)
    db.commit()
    app = _build_app(database_url, mobile=True)
    app.config.update(TESTING=True, QUOTE_CLOCK=lambda: NOW)
    return app.test_client()


@pytest.fixture
def auto(client):
    _disable_approval(client.application.test_client())
    return client


def _status(client, pid, expected, *, paused=False):
    response = client.get(f"{API}/payments/{pid}/approval")
    assert response.status_code == 200, response.text
    assert (response.json["payment_id"], response.json["status"]) == (pid, expected)
    assert "idempotency_key" not in response.json
    assert response.json["schedule_paused"] is paused
    return response


def _prepare(client, *, enabled=True, **timing):
    headers = login(client)

    def post(path, **fields):
        response = client.post(f"{API}/{path}", headers=headers, json=fields)
        assert response.status_code == 200, response.text
        return response.json

    draft = post("drafts", request_id="ad48551e-6523-4617-a032-248e55e32af1")
    path = f"drafts/{draft['draft_id']}"
    bill = post(f"{path}/lookup", payment_code=CODE)["bill"]
    saved = post(f"{path}/save", payment_code=CODE, expense_details="Supplies", **bill)
    pid = saved["payment_id"]
    _status(client, pid, "DRAFT")
    quote = post(
        f"{path}/quote", canonical_payment_code=CODE, **(timing or {"timing": "now"})
    )
    assert quote["payment_id"] == pid
    otp = post(f"payments/{pid}/code", action="submit", quote_id=quote["quote_id"])
    assert otp["execution_enabled"] is enabled
    assert otp["amount_centavos"] == quote["quote_centavos"] == "10210"
    assert (
        otp["expires_at_sp"]
        == (
            client.application.config["QUOTE_CLOCK"]() + timedelta(seconds=120)
        ).isoformat()
    )
    return (
        headers,
        quote,
        {
            "action": "submit",
            "challenge_id": otp["challenge_id"],
            "code": otp["mock_code"],
        },
    )


def _unreserved(db):
    assert db.execute(
        "SELECT entry_type, amount_centavos FROM ledger_entries"
    ).fetchall() == [("FUNDING", 20000)]
    assert not db.execute("""
        SELECT 1 FROM payments WHERE attempt_id IS NOT NULL
        UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM reconciliation_logs
    """).fetchone()


def _undecided(db):
    _unreserved(db)
    assert db.execute("SELECT status, submitted_at_sp FROM payments").fetchall() == [
        ("DRAFT", None)
    ]
    assert not db.execute("SELECT 1 FROM authorization_receipts").fetchone()
    assert not db.execute("""
        SELECT 1 FROM outbox_events WHERE event_name IN (
            'ap_payment_submitted', 'ap_payment_approved', 'ap_payment_execution_attempted',
            'ap_payment_settled', 'ap_reconciliation_logged')
    """).fetchone()


def _paid(db, quote, submit, approve=None, *, origin="mobile", **evidence):
    pid = quote["payment_id"]
    _evidence(db, pid, **evidence)
    receipts = [("submit", "demo-001", submit["challenge_id"])]
    events = {"ap_payment_submitted": 1}
    if approve:
        receipts.append(("approve", "demo-002", approve["challenge_id"]))
        events["ap_payment_approved"] = 1
    assert (
        db.execute("""
        SELECT action, user_id, challenge_id::text FROM authorization_receipts
        ORDER BY action DESC
    """).fetchall()
        == receipts
    )
    assert (
        dict(
            db.execute("""
            SELECT event_name, count(*) FROM outbox_events
            WHERE event_name IN ('ap_payment_submitted', 'ap_payment_approved') GROUP BY 1
        """)
        )
        == events
    )
    assert db.execute("""
        SELECT entry_channel, requester_user_id, approved_by_user_id, status FROM payments
    """).fetchall() == [(origin, "demo-001", "demo-002" if approve else None, "PAID")]
    assert db.execute("SELECT count(*) FROM adapter_acceptance").fetchone() == (1,)


@pytest.mark.preflight
def test_mobile_submit_then_web_approval(client, db):
    headers, quote, submit = _prepare(client)
    pid = quote["payment_id"]
    result = client.post(f"{API}/payments/{pid}/confirm", headers=headers, json=submit)
    assert result.json == {
        "payment_id": pid,
        "status": "PENDING_APPROVAL",
        "schedule_paused": False,
    }
    _status(client, pid, "PENDING_APPROVAL")
    _unreserved(db)
    web = client.application.test_client()
    _sign_in(web, "approver")
    approve = _challenge(web, quote, "approve")
    assert _post(web, f"/payments/{pid}/confirm", **approve)["status"] == "PAID"
    _status(client, pid, "PAID")
    _paid(db, quote, submit, approve)


def test_lost_mobile_confirmation_and_web_replay_reserve_once(
    auto, db, wait_for_blocked
):
    headers, quote, submit = _prepare(auto)
    pid = quote["payment_id"]
    path = f"/payments/{pid}/confirm"
    web = auto.application.test_client()
    _sign_in(web, "operator")
    first, second = _compete(
        db,
        wait_for_blocked,
        partial(auto.post, API + path, headers=headers, json=submit),
        partial(web.post, path, data=CSRF | submit),
    )
    assert first.status_code == second.status_code == 200
    assert second.json["status"] in ("PROCESSING", "PAID")
    # Drop the mobile reply. Recover with the payment ID in a new cookie jar.
    fresh = auto.application.test_client()
    headers = login(fresh)
    _status(fresh, pid, "PAID")
    replay = fresh.post(API + path, headers=headers, json=submit)
    assert replay.json == {
        "payment_id": pid,
        "status": "PAID",
        "schedule_paused": False,
    }
    wrong = "00000" if submit["code"] != "00000" else "00001"
    denied = fresh.post(API + path, headers=headers, json=submit | {"code": wrong})
    assert (denied.status_code, denied.json["error"]) == (409, "STALE_OTP")
    assert Counter(
        db.execute("""
            SELECT accepted, rejection_code FROM boundary_audit_logs
            WHERE action='submit_confirm'
        """)
    ) == {(True, None): 3, (False, "STALE_OTP"): 1}
    _paid(db, quote, submit)


@pytest.mark.parametrize("scope", ["global", "company"])
def test_execution_disabled_authorizes_without_sending(auto, db, scope):
    if scope == "global":
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    else:
        db.execute("UPDATE companies SET ap_payment_execution_enabled=false")
    db.commit()
    headers, quote, submit = _prepare(auto, enabled=False)
    pid = quote["payment_id"]
    result = auto.post(f"{API}/payments/{pid}/confirm", headers=headers, json=submit)
    assert result.json["status"] == "AUTHORIZED"
    assert result.json["schedule_paused"] is False
    _status(auto, pid, "AUTHORIZED")
    assert db.execute("""
        SELECT accepted, rejection_code FROM boundary_audit_logs WHERE action='reserve'
    """).fetchall() == [(False, "EXECUTION_PAUSED_BY_FLAG")]
    _unreserved(db)


def test_only_active_requester_can_confirm_or_read(client, db):
    headers, quote, submit = _prepare(client)
    path = f"{API}/payments/{quote['payment_id']}"
    other = client.application.test_client()
    peer = login(other, "approver")
    assert other.get(f"{path}/approval").status_code == 403
    assert other.post(f"{path}/confirm", headers=peer, json=submit).status_code == 403
    assert client.post(f"{path}/confirm", json=submit).status_code == 403
    db.execute("UPDATE users SET active=false WHERE user_id='demo-001'")
    db.commit()
    revoked = client.post(f"{path}/confirm", headers=headers, json=submit)
    assert revoked.status_code == 401
    assert client.get(f"{path}/approval").status_code == 401
    assert db.execute("""
        SELECT actor_user_id, accepted, rejection_code FROM boundary_audit_logs
        WHERE action='submit_confirm'
    """).fetchall() == [("demo-002", False, "FORBIDDEN")]
    _undecided(db)


def test_alternate_rails_never_consume_the_challenge(auto, db):
    headers, quote, submit = _prepare(auto)
    path = f"{API}/payments/{quote['payment_id']}"
    issue = {"action": "submit", "quote_id": quote["quote_id"]}
    original = db.execute("SELECT * FROM payment_otp").fetchall()
    expected = Counter()
    for op, body in (("code", issue), ("confirm", submit)):
        for rail, error in (
            ("pix", "PIX_RAIL_DISABLED"),
            ("utility_bill", "UNSUPPORTED_UTILITY_BILL"),
        ):
            for query, fields in ((f"?rail={rail}", body), ("", body | {"rail": rail})):
                denied = auto.post(f"{path}/{op}{query}", headers=headers, json=fields)
                assert (denied.status_code, denied.json["error"]) == (400, error)
                expected[f"submit_{op}", rail, error] += 1
    assert (
        Counter(
            db.execute("""
            SELECT action, rail_classification, rejection_code FROM boundary_audit_logs
            WHERE NOT accepted AND actor_user_id='demo-001'
        """)
        )
        == expected
    )
    assert db.execute("SELECT * FROM payment_otp").fetchall() == original
    _undecided(db)


def test_failed_code_and_changed_terms_preserve_denials(auto, db):
    headers, quote, submit = _prepare(auto)
    path = f"{API}/payments/{quote['payment_id']}/confirm"
    wrong = "00000" if submit["code"] != "00000" else "00001"
    denied = auto.post(path, headers=headers, json=submit | {"code": wrong})
    assert (denied.status_code, denied.json["error"]) == (400, "INVALID_OTP")
    assert db.execute("SELECT failures FROM payment_otp").fetchall() == [(1,)]
    db.execute(
        "UPDATE bills SET payee_document='00000000000009' WHERE bill_id='bill-1'"
    )
    db.commit()
    stale = auto.post(path, headers=headers, json=submit)
    assert (stale.status_code, stale.json["error"]) == (409, "TERMS_CHANGED")
    assert db.execute("""
        SELECT rejection_code FROM boundary_audit_logs
        WHERE action='submit_confirm' AND NOT accepted ORDER BY rejection_code
    """).fetchall() == [("INVALID_OTP",), ("TERMS_CHANGED",)]
    _undecided(db)


@pytest.mark.parametrize(
    "age,error", [(120, "OTP_EXPIRED"), (1, "TERMS_CHANGED"), (0, "STALE_OTP")]
)
def test_expiry_cutoff_or_invalidation_blocks_submission(auto, db, age, error):
    now = NOW
    if error == "TERMS_CHANGED":
        (cutoff,) = db.execute(
            "SELECT boleto_cutoff_time FROM provider_calendar WHERE business_date=%s",
            (NOW.date(),),
        ).fetchone()
        now = NOW.replace(hour=cutoff.hour, minute=cutoff.minute, second=cutoff.second)
    auto.application.config["QUOTE_CLOCK"] = lambda: now
    headers, quote, submit = _prepare(auto)
    path = f"{API}/payments/{quote['payment_id']}"
    if age:
        now += timedelta(seconds=age)
    else:
        invalidated = auto.post(
            f"{path}/invalidate",
            headers=headers,
            json={"challenge_id": submit["challenge_id"]},
        )
        assert invalidated.json["status"] == "DRAFT"
        assert invalidated.json["schedule_paused"] is False
    denied = auto.post(f"{path}/confirm", headers=headers, json=submit)
    assert (denied.status_code, denied.json["error"]) == (409, error)
    _undecided(db)


@pytest.mark.parametrize("enabled", [True, False])
def test_schedule_then_cancel_without_reserving(auto, db, enabled):
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=%s", (enabled,))
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    db.commit()
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW.replace(day=23)
    headers, quote, submit = _prepare(
        auto, enabled=enabled, timing="schedule", settlement_date="2026-12-24"
    )
    pid = quote["payment_id"]
    path = f"{API}/payments/{pid}"
    scheduled = auto.post(f"{path}/confirm", headers=headers, json=submit)
    assert scheduled.json["status"] == "SCHEDULED"
    paused = not enabled
    assert scheduled.json["schedule_paused"] is paused
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.commit()
    _status(auto, pid, "SCHEDULED", paused=paused)
    replay = auto.post(f"{path}/confirm", headers=headers, json=submit)
    assert replay.json == scheduled.json
    assert db.execute("""
        SELECT is_scheduled, effective_settlement_date, amount_centavos FROM payments
    """).fetchall() == [(True, NOW.date(), 10210)]
    canceled = auto.post(f"{path}/cancel", headers=headers, json={})
    assert canceled.json["status"] == "CANCELED"
    assert canceled.json["schedule_paused"] is paused
    _status(auto, pid, "CANCELED", paused=paused)
    _unreserved(db)


def test_unknown_holds_until_original_key_status_is_paid(auto, db):
    _outcome(db, "REGISTRY_TIMEOUT")
    headers, quote, submit = _prepare(auto)
    pid = quote["payment_id"]
    path = f"{API}/payments/{pid}"
    reply = auto.post(f"{path}/confirm", headers=headers, json=submit)
    assert reply.json["status"] == "PROCESSING"
    assert reply.json["schedule_paused"] is False
    (key,) = db.execute("""
        SELECT idempotency_key FROM payments WHERE dispatch_state='DISPATCH_SENT_UNKNOWN'
    """).fetchone()
    assert key not in reply.text
    fresh = auto.application.test_client()
    headers = login(fresh)
    assert key not in _status(fresh, pid, "PROCESSING").text
    assert db.execute("""
        SELECT entry_type, amount_centavos, available_balance_after_centavos
        FROM ledger_entries WHERE payment_id IS NOT NULL
    """).fetchall() == [("HOLD", 10210, 9790)]
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    _update(db, pid, "PAID")
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(minutes=10)
    calls = []

    def observe(sender, **kwargs):
        if request.path.startswith("/mock-registry/"):
            calls.append((request.method, request.path))

    with request_started.connected_to(observe):
        result = fresh.post(f"{path}/reconcile", headers=headers, json={})
    assert calls == [("GET", f"/mock-registry/boletos/status/{key}")]
    assert result.json == {
        "payment_id": pid,
        "status": "PAID",
        "schedule_paused": False,
    }
    _status(fresh, pid, "PAID")
    _paid(db, quote, submit, uncertain="REGISTRY_TIMEOUT", unknown_count=1)


def _state(db):
    return [
        db.execute(query).fetchall()
        for query in (
            "SELECT * FROM payments ORDER BY payment_id",
            "SELECT * FROM payment_drafts ORDER BY draft_id",
            "SELECT * FROM payment_batches ORDER BY batch_id",
            "SELECT * FROM registry_quotes ORDER BY quote_id",
            "SELECT * FROM authorization_receipts ORDER BY challenge_id",
            "SELECT row_to_json(e)::text FROM outbox_events e ORDER BY 1",
        )
    ]


@pytest.mark.parametrize("scope", ["global_flags", "companies"])
@pytest.mark.parametrize("timing", ["now", "schedule"])
def test_enabling_execution_invalidates_mobile_consent(auto, db, scope, timing):
    options = {"timing": timing}
    if timing == "schedule":
        db.execute("""
            UPDATE global_flags SET ap_scheduled_payments_enabled=true;
            UPDATE companies SET ap_scheduled_payments_enabled=true;
        """)
        auto.application.config["QUOTE_CLOCK"] = lambda: NOW.replace(day=23)
        options["settlement_date"] = "2026-12-24"
    db.execute(f"UPDATE {scope} SET ap_payment_execution_enabled=false")
    db.commit()
    headers, quote, submit = _prepare(auto, enabled=False, **options)
    pid = quote["payment_id"]
    before = _state(db)
    db.execute(f"UPDATE {scope} SET ap_payment_execution_enabled=true")
    db.commit()

    denied = auto.post(f"{API}/payments/{pid}/confirm", headers=headers, json=submit)
    assert (denied.status_code, denied.json["error"]) == (409, "STALE_OTP")
    assert db.execute("""
        SELECT challenge_id, code_digest, failures FROM payment_otp
    """).fetchall() == [(None, None, 0)]
    assert db.execute(
        """SELECT action, ap_payment_execution_enabled, accepted, rejection_code
           FROM boundary_audit_logs WHERE payment_id=%s AND actor_user_id='demo-001'
             AND action IN ('submit_code', 'submit_confirm', 'reserve') ORDER BY action""",
        (pid,),
    ).fetchall() == [
        ("submit_code", False, True, None),
        ("submit_confirm", True, False, "STALE_OTP"),
    ]
    assert _state(db) == before
    _undecided(db)


def _denied_routes(db, actor, headers, user, pid, quote_id, submit, expected):
    path = f"{API}/payments/{pid}"
    before = _state(db)
    challenge = db.execute("SELECT * FROM payment_otp").fetchall()
    read = actor.get(f"{path}/approval")
    assert (read.status_code, read.json["error"]) == expected
    operations = {
        "code": {"action": "submit", "quote_id": quote_id},
        "confirm": submit,
        "invalidate": {"challenge_id": submit["challenge_id"]},
        "cancel": {},
        "reject": {"reason": "OTHER"},
        "reconcile": {},
    }
    for operation, body in operations.items():
        result = actor.post(f"{path}/{operation}", headers=headers, json=body)
        assert (result.status_code, result.json["error"]) == expected, operation
        assert db.execute("SELECT * FROM payment_otp").fetchall() == challenge
        assert _state(db) == before
        _unreserved(db)
    assert Counter(
        db.execute(
            """SELECT action, rejection_code FROM boundary_audit_logs
               WHERE NOT accepted AND actor_user_id=%s""",
            (user,),
        )
    ) == {
        (action, expected[1]): 1
        for action in (
            "submit_code",
            "submit_confirm",
            "invalidate",
            "payment_cancel",
            "reject",
            "reconcile",
        )
    }


def test_other_active_operator_cannot_act_on_requesters_payment(client, db):
    _, quote, submit = _prepare(client)
    db.execute("""INSERT INTO users (company_id,user_id,email,role,password_hash)
        SELECT company_id,'operator-2','operator2@clara.test',role,password_hash
        FROM users WHERE user_id='demo-001'""")
    db.commit()
    peer = client.application.test_client()
    headers = login(peer, email="operator2@clara.test")
    _denied_routes(
        db,
        peer,
        headers,
        "operator-2",
        quote["payment_id"],
        quote["quote_id"],
        submit,
        (403, "FORBIDDEN"),
    )
    _undecided(db)


def test_requester_cannot_act_on_batch_member_individually(client, db, database_url):
    run = Run(db, database_url)
    bid = run.review()
    submit = run.code(bid)
    assert run.confirm(bid, submit).json["status"] == "PENDING_APPROVAL"
    pid, quote_id = db.execute(
        """SELECT payment_id, review_quote_id::text FROM payments
           WHERE batch_id=%s AND bill_id='bill-1' AND requester_user_id='demo-001'""",
        (bid,),
    ).fetchone()
    _denied_routes(
        db,
        client,
        login(client),
        "demo-001",
        pid,
        quote_id,
        submit,
        (404, "PAYMENT_NOT_FOUND"),
    )
