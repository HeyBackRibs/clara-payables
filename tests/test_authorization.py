from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
from threading import Barrier
from time import monotonic
from zoneinfo import ZoneInfo

import pytest
from flask.testing import FlaskClient
from psycopg import Connection

from payables.app import create_app
from payables.seed import DEMO_USERS, seed

NOW = datetime(2026, 12, 21, 12, tzinfo=ZoneInfo("America/Sao_Paulo"))
CSRF = {"csrf_token": "private-authorization-token"}
CODE = "00090000010000000000000000000018616670000010001"
SETTINGS = "/approval-settings"
BACKUP = ("backup", "backup@clara.test")


def _sign_in(client: FlaskClient, role: str) -> None:
    user_id, email = BACKUP if role == "backup" else DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(
            company_id="clara-demo",
            user_id=user_id,
            email=email,
            role="approver" if role == "backup" else role,
            **CSRF,
        )


@pytest.fixture
def client(db: Connection, database_url: str):
    seed(db)
    db.execute(
        """INSERT INTO users (company_id, user_id, email, role, password_hash)
           SELECT company_id, %s, %s, role, password_hash FROM users WHERE role = 'approver'""",
        BACKUP,
    )
    db.commit()
    app = create_app(database_url)
    app.testing = True
    app.config["QUOTE_CLOCK"] = lambda: NOW
    client = app.test_client()
    _sign_in(client, "operator")
    yield client
    assert db.execute(
        "SELECT entry_type, amount_centavos FROM ledger_entries"
    ).fetchall() == [("FUNDING", 20000)]
    assert not db.execute("""
        SELECT 1 FROM payments WHERE attempted_at_sp IS NOT NULL OR attempt_id IS NOT NULL
            OR dispatch_state IS NOT NULL OR settled_at_sp IS NOT NULL
        UNION ALL SELECT 1 FROM adapter_acceptance UNION ALL SELECT 1 FROM reconciliation_logs
    """).fetchone()
    for (row,) in db.execute("""
        SELECT row_to_json(a)::text FROM boundary_audit_logs a
        UNION ALL SELECT row_to_json(e)::text FROM outbox_events e
        UNION ALL SELECT row_to_json(p)::text FROM approval_policy_audit_logs p
    """):
        for private in (
            CODE,
            CSRF["csrf_token"],
            "private supplies",
            "Papelaria Demo",
            "00000000000002",
            "private free text",
        ):
            assert private not in row


def _post(client: FlaskClient, path: str, **fields) -> dict:
    response = client.post(path, data={**CSRF, **fields})
    assert response.status_code == 200
    return response.json


def _review(client: FlaskClient, **timing) -> dict:
    draft = _post(client, "/drafts")["draft_id"]
    form = {"payment_code": CODE, "expense_details": "private supplies"}
    _post(client, f"/drafts/{draft}/lookup", **form)
    saved = _post(client, f"/drafts/{draft}/save", **form)
    quote = _post(
        client,
        "/mock-registry/boletos/quote",
        draft_id=draft,
        canonical_payment_code=CODE,
        **(timing or {"timing": "now"}),
    )
    assert quote["payment_id"] == saved["payment_id"]
    return {**saved, "quote_id": quote["quote_id"]}


def _challenge(client: FlaskClient, review: dict, action: str) -> dict:
    result = _post(
        client,
        f"/payments/{review['payment_id']}/code",
        action=action,
        quote_id=review["quote_id"],
    )
    code = result["mock_code"]
    assert len(code) == 5 and code.isascii() and code.isdigit()
    assert result["quote_id"] == review["quote_id"]
    return {"action": action, "challenge_id": result["challenge_id"], "code": code}


def _events(db: Connection, name: str) -> list[dict]:
    return [
        row[0]
        for row in db.execute(
            """SELECT payload FROM outbox_events WHERE event_name = %s
           ORDER BY occurred_at_sp""",
            (name,),
        )
    ]


def _pending(client: FlaskClient) -> dict:
    review = _review(client)
    submit = _challenge(client, review, "submit")
    path = f"/payments/{review['payment_id']}/confirm"
    assert _post(client, path, **submit)["status"] == "PENDING_APPROVAL"
    return review


def _wait_for_blocked(db: Connection, request: Future, blocker: int) -> int:
    deadline = monotonic() + 5
    while True:
        row = db.execute(
            """SELECT pid FROM pg_locks
               WHERE NOT granted AND %s = ANY(pg_blocking_pids(pid))""",
            (blocker,),
        ).fetchone()
        if row:
            return row[0]
        assert not request.done() and monotonic() < deadline


@pytest.mark.preflight
def test_distinct_approver_otp_and_concurrent_replay(
    client: FlaskClient, db: Connection
) -> None:
    review = _review(client)
    payment = review["payment_id"]
    path = f"/payments/{payment}"
    submit = _challenge(client, review, "submit")
    for _ in range(2):
        result = _post(client, f"{path}/confirm", **submit)
        assert (result["payment_id"], result["status"]) == (payment, "PENDING_APPROVAL")
    terms = sha256(b"bill-1|00000000000002|boleto|10001|2026-12-21").hexdigest()
    assert db.execute("""
        SELECT status, requester_user_id, approval_rule_snapshot, designated_approver_id,
               review_quote_id::text, authorized_terms_hash, amount_centavos, rail,
               requested_date::text, effective_settlement_date::text, is_scheduled,
               submitted_at_sp, approved_by_user_id, approved_at_sp, authorized_at_sp
        FROM payments
    """).fetchall() == [
        (
            "PENDING_APPROVAL",
            "demo-001",
            "one_approver",
            "demo-002",
            review["quote_id"],
            terms,
            10001,
            "boleto",
            "2026-12-21",
            "2026-12-21",
            False,
            NOW,
            None,
            None,
            None,
        )
    ]
    assert _events(db, "ap_payment_submitted") == [
        {
            "draft_id": review["draft_id"],
            "payment_id": payment,
            "bill_id": "bill-1",
            "rail": "boleto",
            "principal_centavos": 10001,
            "amount_centavos": 10001,
            "requested_date": "2026-12-21",
            "effective_settlement_date": "2026-12-21",
            "is_scheduled": False,
            "approval_rule": "one_approver",
        }
    ]
    _sign_in(client, "approver")
    drawer = client.get(f"{path}/approval").json
    assert drawer == {
        "payment_id": payment,
        "status": "PENDING_APPROVAL",
        "quote_id": review["quote_id"],
        "requester_email": "operator@clara.test",
        "approver_email": "approver@clara.test",
        "payee_name": "Papelaria Demo",
        "payee_document": "00000000000002",
        "rail": "boleto",
        "principal_centavos": "10001",
        "fine_centavos": "0",
        "interest_centavos": "0",
        "amount_centavos": "10001",
        "settlement_date": "2026-12-21",
        "due_date": "2026-12-21",
        "expense_details": "private supplies",
        "source": "typed",
        "approval_rule": "one_approver",
        "rejection_code": None,
        "is_scheduled": False,
        "execution_enabled": False,
        "locked": False,
    }
    approve = _challenge(client, drawer, "approve")
    assert approve["challenge_id"] != submit["challenge_id"]
    stale = {**submit, "action": "approve"}
    assert client.post(f"{path}/confirm", data={**CSRF, **stale}).status_code == 409
    assert _events(db, "ap_payment_approved") == []
    later = NOW + timedelta(seconds=30)
    client.application.config["QUOTE_CLOCK"] = lambda: later
    barrier = Barrier(2, timeout=5)

    def confirm() -> str:
        peer = client.application.test_client()
        _sign_in(peer, "approver")
        barrier.wait()
        return _post(peer, f"{path}/confirm", **approve)["status"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = [pool.submit(confirm) for _ in range(2)]
        assert [response.result() for response in responses] == [
            "AUTHORIZED",
            "AUTHORIZED",
        ]
    assert db.execute("""
        SELECT status, approved_by_user_id, approved_at_sp, authorized_at_sp, authorized_terms_hash
        FROM payments
    """).fetchall() == [("PENDING_APPROVAL", "demo-002", later, later, terms)]
    assert _events(db, "ap_payment_approved") == [
        {
            "payment_id": payment,
            "approver_user_id": "demo-002",
            "approval_latency_ms": 30000,
        }
    ]
    for (row,) in db.execute("""
        SELECT row_to_json(a)::text FROM boundary_audit_logs a
        UNION ALL SELECT row_to_json(e)::text FROM outbox_events e
        UNION ALL SELECT row_to_json(p)::text FROM approval_policy_audit_logs p
        UNION ALL SELECT row_to_json(o)::text FROM payment_otp o
    """):
        for challenge in (submit, approve):
            assert f'"{challenge["code"]}"' not in row


@pytest.mark.preflight
def test_final_approval_excludes_concurrent_rejection(
    client: FlaskClient, db: Connection
) -> None:
    pending = _pending(client)
    payment = pending["payment_id"]
    path = f"/payments/{payment}"
    peer = client.application.test_client()
    _sign_in(client, "approver")
    _sign_in(peer, "approver")
    approve = _challenge(client, pending, "approve")
    reject = {**CSRF, "reason": "WRONG_PAYEE"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        with db.transaction():
            db.execute("SELECT FROM companies WHERE company_id='clara-demo' FOR UPDATE")
            first = pool.submit(
                client.post, f"{path}/confirm", data={**CSRF, **approve}
            )
            pid = _wait_for_blocked(db, first, db.info.backend_pid)
            second = pool.submit(peer.post, f"{path}/reject", data=reject)
            _wait_for_blocked(db, second, pid)
        winner = first.result(timeout=5)
        loser = second.result(timeout=5)
    assert winner.status_code == 200
    assert winner.json == {"payment_id": payment, "status": "AUTHORIZED"}
    assert (loser.status_code, loser.json["error"]) == (409, "NOT_PENDING_APPROVAL")

    client.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(minutes=5)
    assert _post(client, f"{path}/confirm", **approve) == winner.json
    stale = client.post(f"{path}/confirm", data={**CSRF, **approve, "code": "invalid"})
    assert (stale.status_code, stale.json["error"]) == (409, "STALE_OTP")
    assert db.execute("""
        SELECT payment_id, status, approved_by_user_id, approved_at_sp,
               authorized_at_sp, rejection_code FROM payments
    """).fetchall() == [(payment, "PENDING_APPROVAL", "demo-002", NOW, NOW, None)]
    assert db.execute("""
        SELECT payment_id, user_id, challenge_id::text, decided_at_sp
        FROM authorization_receipts WHERE action='approve'
    """).fetchall() == [(payment, "demo-002", approve["challenge_id"], NOW)]
    assert _events(db, "ap_payment_approved") == [
        {
            "payment_id": payment,
            "approver_user_id": "demo-002",
            "approval_latency_ms": 0,
        }
    ]
    assert _events(db, "ap_payment_rejected") == []


def test_only_admin_sets_policy_and_none_authorizes_once(
    client: FlaskClient, db: Connection
) -> None:
    assert (
        client.post(SETTINGS, data={**CSRF, "approval_rule": "none"}).status_code == 403
    )
    _sign_in(client, "admin")
    assert client.post(SETTINGS, data={"approval_rule": "none"}).status_code == 403
    for rule, user, error in (
        ("two_approvers", "demo-002", "UNSUPPORTED_APPROVAL_POLICY"),
        ("one_approver", "demo-001", "INVALID_APPROVER"),
        ("one_approver", "demo-003", "INVALID_APPROVER"),
    ):
        response = client.post(
            SETTINGS, data={**CSRF, "approval_rule": rule, "approver_user_id": user}
        )
        assert (response.status_code, response.json["error"]) == (400, error)
    assert _events(db, "ap_approval_policy_updated") == []
    assert client.get(SETTINGS).json["history"] == []
    _post(client, SETTINGS, approval_rule="none")
    _sign_in(client, "operator")
    review = _review(client)
    path = f"/payments/{review['payment_id']}/confirm"
    submit = _challenge(client, review, "submit")
    assert client.post(path, data=submit).status_code == 403
    _sign_in(client, "approver")
    assert client.post(path, data={**CSRF, **submit}).status_code == 403
    assert _events(db, "ap_payment_submitted") == []
    _sign_in(client, "operator")
    assert _post(client, path, **submit)["status"] == "AUTHORIZED"
    assert db.execute("""
        SELECT status, approval_rule_snapshot, designated_approver_id, submitted_at_sp,
               authorized_at_sp, approved_at_sp, approved_by_user_id FROM payments
    """).fetchall() == [("DRAFT", "none", None, NOW, NOW, None, None)]
    assert [e["approval_rule"] for e in _events(db, "ap_payment_submitted")] == ["none"]
    assert _events(db, "ap_payment_approved") == []


@pytest.mark.preflight
def test_pending_snapshot_only_changes_on_audited_reassignment(
    client: FlaskClient, db: Connection
) -> None:
    review = _pending(client)
    payment = review["payment_id"]
    path = f"/payments/{payment}"
    _sign_in(client, "approver")
    old = _challenge(client, review, "approve")
    for role in ("operator", "admin", "backup"):
        _sign_in(client, role)
        if role == "backup":
            assert client.get(f"{path}/approval").status_code == 403
        issue = {**CSRF, "action": "approve", "quote_id": review["quote_id"]}
        assert client.post(f"{path}/code", data=issue).status_code == 403
        assert client.post(f"{path}/confirm", data={**CSRF, **old}).status_code == 403
        assert (
            client.post(f"{path}/reject", data={**CSRF, "reason": "OTHER"}).status_code
            == 403
        )
    assert _events(db, "ap_payment_rejected") == []
    _sign_in(client, "admin")
    _post(client, SETTINGS, approval_rule="none")
    assert db.execute("""
        SELECT approval_rule_snapshot, designated_approver_id, submitted_at_sp FROM payments
    """).fetchall() == [("one_approver", "demo-002", NOW)]
    response = client.post(
        f"{path}/reassign", data={**CSRF, "approver_user_id": "demo-001"}
    )
    assert (response.status_code, response.json["error"]) == (400, "INVALID_APPROVER")
    later = NOW + timedelta(seconds=10)
    client.application.config["QUOTE_CLOCK"] = lambda: later
    _post(client, f"{path}/reassign", approver_user_id=BACKUP[0])
    assert db.execute("""
        SELECT approval_rule_snapshot, designated_approver_id, submitted_at_sp FROM payments
    """).fetchall() == [("one_approver", BACKUP[0], NOW)]
    assert db.execute("""
        SELECT changed_by_user_id, old_rule, new_rule, old_approver_id, new_approver_id,
               reassigned_payment_id, changed_at_sp FROM approval_policy_audit_logs ORDER BY changed_at_sp
    """).fetchall() == [
        ("demo-003", "one_approver", "none", "demo-002", None, None, NOW),
        (
            "demo-003",
            "one_approver",
            "one_approver",
            "demo-002",
            BACKUP[0],
            payment,
            later,
        ),
    ]
    assert _events(db, "ap_approval_policy_updated") == [
        {
            "changed_by_user_id": "demo-003",
            "old_rule": "one_approver",
            "new_rule": "none",
            "approver_user_id": None,
            "reassigned_payment_id": None,
        },
        {
            "changed_by_user_id": "demo-003",
            "old_rule": "one_approver",
            "new_rule": "one_approver",
            "approver_user_id": BACKUP[0],
            "reassigned_payment_id": payment,
        },
    ]
    settings = client.get(SETTINGS).json
    assert (settings["approval_rule"], settings["approver_user_id"]) == ("none", None)
    assert {
        h["reassigned_payment_id"]: h["new_approver"] for h in settings["history"]
    } == {
        None: None,
        payment: BACKUP[1],
    }
    _sign_in(client, "approver")
    assert client.post(f"{path}/confirm", data={**CSRF, **old}).status_code == 403
    _sign_in(client, "backup")
    assert client.post(f"{path}/confirm", data={**CSRF, **old}).status_code == 409
    assert _events(db, "ap_payment_approved") == []
    fresh = _challenge(client, review, "approve")
    assert _post(client, f"{path}/confirm", **fresh)["status"] == "AUTHORIZED"
    assert [e["approver_user_id"] for e in _events(db, "ap_payment_approved")] == [
        BACKUP[0]
    ]


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE users SET active = NOT active WHERE user_id = 'demo-001'",
        "UPDATE bills SET payee_document = '00000000000009' WHERE bill_id = 'bill-1'",
    ],
)
def test_even_reverted_edits_invalidate_codes(
    client: FlaskClient, db: Connection, change: str
) -> None:
    review = _review(client)
    submit = _challenge(client, review, "submit")
    db.execute(change)
    db.execute(change.replace("00000000000009", "00000000000002"))
    db.commit()
    response = client.post(
        f"/payments/{review['payment_id']}/confirm", data={**CSRF, **submit}
    )
    assert (response.status_code, response.json["error"]) == (409, "STALE_OTP")
    assert _events(db, "ap_payment_submitted") == []


def test_fresh_quote_supersedes_code_and_old_policy_cannot_be_confirmed(
    client: FlaskClient, db: Connection
) -> None:
    review = _review(client)
    submit = _challenge(client, review, "submit")
    path = f"/payments/{review['payment_id']}"
    latest = _post(
        client,
        "/mock-registry/boletos/quote",
        draft_id=review["draft_id"],
        canonical_payment_code=CODE,
        timing="now",
    )
    stale = client.post(
        f"{path}/code",
        data={**CSRF, "action": "submit", "quote_id": review["quote_id"]},
    )
    assert (stale.status_code, stale.json["error"]) == (409, "REVIEW_REQUIRED")
    assert (
        client.post(f"{path}/confirm", data={**CSRF, **submit}).json["error"]
        == "STALE_OTP"
    )
    submit = _challenge(client, latest, "submit")
    _sign_in(client, "admin")
    _post(client, SETTINGS, approval_rule="none")
    _sign_in(client, "operator")
    assert (
        client.post(f"{path}/confirm", data={**CSRF, **submit}).json["error"]
        == "STALE_OTP"
    )
    assert _events(db, "ap_payment_submitted") == []


@pytest.mark.preflight
@pytest.mark.parametrize(
    "now, age, error",
    [(NOW, 119, "OTP_EXPIRED"), (NOW.replace(hour=17), 0, "TERMS_CHANGED")],
)
def test_approval_rechecks_time_after_waiting_for_requester(
    client: FlaskClient, db: Connection, now: datetime, age: int, error: str
) -> None:
    client.application.config["QUOTE_CLOCK"] = lambda: now
    pending = _pending(client)
    _sign_in(client, "approver")
    approve = _challenge(client, pending, "approve")
    path = f"/payments/{pending['payment_id']}/confirm"
    now += timedelta(seconds=age)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with db.transaction():
            db.execute("SELECT 1 FROM users WHERE user_id = 'demo-001' FOR UPDATE")
            confirmation = pool.submit(client.post, path, data={**CSRF, **approve})
            _wait_for_blocked(db, confirmation, db.info.backend_pid)
            now += timedelta(seconds=1)
        response = confirmation.result(timeout=5)
    assert (response.status_code, response.json["error"]) == (409, error)
    assert db.execute("""
        SELECT status, approved_by_user_id, approved_at_sp, authorized_at_sp FROM payments
    """).fetchall() == [("PENDING_APPROVAL", None, None, None)]
    assert _events(db, "ap_payment_approved") == []


def test_late_approval_rollover_requires_cancel_and_fresh_terms(
    client: FlaskClient, db: Connection
) -> None:
    cutoff = NOW.replace(hour=17)
    client.application.config["QUOTE_CLOCK"] = lambda: cutoff
    pending = _pending(client)
    _sign_in(client, "approver")
    approve = _challenge(client, pending, "approve")
    client.application.config["QUOTE_CLOCK"] = lambda: cutoff + timedelta(seconds=1)
    path = f"/payments/{pending['payment_id']}"
    response = client.post(f"{path}/confirm", data={**CSRF, **approve})
    assert (response.status_code, response.json["error"]) == (409, "TERMS_CHANGED")
    assert db.execute("""
        SELECT requested_date::text, effective_settlement_date::text, actor_user_id,
               calendar_version IS NOT NULL FROM boundary_audit_logs
        WHERE action='approve_confirm' AND NOT accepted AND rejection_code='TERMS_CHANGED'
    """).fetchall() == [("2026-12-21", "2026-12-22", "demo-002", True)]
    assert _events(db, "ap_payment_approved") == []
    _sign_in(client, "operator")
    _post(client, f"{path}/cancel")
    fresh = _pending(client)
    details = client.get(f"/payments/{fresh['payment_id']}/approval").json
    assert (details["settlement_date"], details["amount_centavos"]) == (
        "2026-12-22",
        "10204",
    )


def test_scheduled_authorization_rechecks_flags_and_final_amount(
    client: FlaskClient, db: Connection
) -> None:
    db.execute("UPDATE companies SET ap_scheduled_payments_enabled=true")
    db.execute("UPDATE global_flags SET ap_scheduled_payments_enabled=true")
    db.commit()
    review = _review(client, timing="schedule", settlement_date="2026-12-25")
    path = f"/payments/{review['payment_id']}"
    _post(client, f"{path}/confirm", **_challenge(client, review, "submit"))
    _sign_in(client, "approver")
    details = client.get(f"{path}/approval").json
    assert (details["settlement_date"], details["amount_centavos"]) == (
        "2026-12-28",
        "10222",
    )
    approve = _challenge(client, review, "approve")
    db.execute("UPDATE global_flags SET ap_scheduled_payments_enabled=false")
    db.commit()
    response = client.post(f"{path}/confirm", data={**CSRF, **approve})
    assert (response.status_code, response.json["error"]) == (
        409,
        "SCHEDULING_DISABLED",
    )
    db.execute("UPDATE global_flags SET ap_scheduled_payments_enabled=true")
    db.commit()
    assert (
        client.post(f"{path}/confirm", data={**CSRF, **approve}).json["error"]
        == "STALE_OTP"
    )
    assert (
        _post(client, f"{path}/confirm", **_challenge(client, review, "approve"))[
            "status"
        ]
        == "SCHEDULED"
    )
    assert db.execute("""
        SELECT status, amount_centavos, is_scheduled, authorized_at_sp, effective_settlement_date::text
        FROM payments
    """).fetchall() == [("SCHEDULED", 10222, True, NOW, "2026-12-28")]
    assert db.execute(
        """
        SELECT actor_user_id, quote_centavos FROM registry_quotes q JOIN boundary_audit_logs a
        ON a.audit_id=q.quote_id::text WHERE a.draft_id=%s AND a.accepted ORDER BY actor_user_id
    """,
        (review["draft_id"],),
    ).fetchall() == [("demo-001", 10222), ("demo-001", 10222), ("demo-002", 10222)]


@pytest.mark.preflight
def test_requote_denies_changed_charges_even_if_previous_total_matches(
    client: FlaskClient, db: Connection
) -> None:
    client.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(days=3)
    review = _review(client)
    db.execute(
        "UPDATE bills SET fine_centavos=197, daily_interest_centavos=4 WHERE bill_id='bill-1'"
    )
    db.commit()
    path = f"/payments/{review['payment_id']}/confirm"
    submit = _challenge(client, review, "submit")
    response = client.post(path, data={**CSRF, **submit})
    assert (response.status_code, response.json["error"]) == (409, "TERMS_CHANGED")
    assert db.execute("""
        SELECT fine_centavos, interest_centavos, quote_centavos FROM registry_quotes ORDER BY fine_centavos
    """).fetchall() == [(197, 12, 10210), (200, 9, 10210)]
    assert _events(db, "ap_payment_submitted") == []


def test_refusal_at_approval_preserves_evidence_without_a_second_decision(
    client: FlaskClient, db: Connection
) -> None:
    pending = _pending(client)
    _sign_in(client, "approver")
    approve = _challenge(client, pending, "approve")
    path = f"/payments/{pending['payment_id']}"
    db.execute(
        "INSERT INTO mock_quote_failures VALUES ('clara-demo', 'bill-1', 'ALREADY_PAID_ELSEWHERE')"
    )
    db.commit()
    response = client.post(f"{path}/confirm", data={**CSRF, **approve})
    assert (response.status_code, response.json["error"]) == (
        409,
        "ALREADY_PAID_ELSEWHERE",
    )
    assert (
        client.post(f"{path}/confirm", data={**CSRF, **approve}).json["error"]
        == "BILL_UNAVAILABLE"
    )
    assert db.execute(
        "SELECT bill_id, paid_from FROM bill_external_settlements"
    ).fetchall() == [("bill-1", "other_bank")]
    assert db.execute(
        "SELECT rejection_code FROM registry_quotes WHERE rejection_code IS NOT NULL"
    ).fetchall() == [("ALREADY_PAID_ELSEWHERE",)]
    assert _events(db, "ap_payment_approved") == []


def test_authorized_payment_is_not_pending_or_a_new_draft(
    client: FlaskClient, db: Connection
) -> None:
    pending = _pending(client)
    path = f"/payments/{pending['payment_id']}"
    _sign_in(client, "approver")
    approve = _challenge(client, pending, "approve")
    _post(client, f"{path}/confirm", **approve)
    altered = {**CSRF, **approve, "code": "abcde"}
    assert client.post(f"{path}/confirm", data=altered).json["error"] == "STALE_OTP"
    assert (
        client.post(f"{path}/reject", data={**CSRF, "reason": "OTHER"}).status_code
        == 409
    )
    _sign_in(client, "operator")
    assert (
        "Authorized · paused"
        in client.post("/", data={**CSRF, "status": "AUTHORIZED"}).text
    )
    for tab in ("drafts", "pending"):
        assert "Papelaria Demo" not in client.get(f"/?tab={tab}").text
    assert [e["pending_count"] for e in _events(db, "ap_dashboard_viewed")] == [0, 0, 0]
    assert (
        client.post(f"/drafts/{pending['draft_id']}/cancel", data=CSRF).status_code
        == 409
    )
    draft = _post(client, "/drafts")["draft_id"]
    conflict = client.post(
        f"/drafts/{draft}/lookup", data={**CSRF, "payment_code": CODE}
    )
    assert (conflict.status_code, conflict.json["error"]) == (409, "BILL_UNAVAILABLE")
    assert _post(client, f"{path}/cancel")["status"] == "CANCELED"


@pytest.mark.preflight
def test_pending_rejection_requires_a_reason_without_otp(
    client: FlaskClient, db: Connection
) -> None:
    review = _pending(client)
    payment = review["payment_id"]
    path = f"/payments/{payment}/reject"
    _sign_in(client, "approver")
    for data in (CSRF, {**CSRF, "reason": "private free text"}):
        response = client.post(path, data=data)
        assert (response.status_code, response.json["error"]) == (
            400,
            "INVALID_REJECTION_REASON",
        )
    assert _events(db, "ap_payment_rejected") == []
    peer = client.application.test_client()
    _sign_in(peer, "approver")
    challenge = _challenge(peer, review, "approve")
    assert _post(client, path, reason="WRONG_PAYEE")["status"] == "REJECTED"
    # A rejected request cannot be decided again or canceled by the requester.
    confirm = peer.post(f"/payments/{payment}/confirm", data={**CSRF, **challenge})
    assert (confirm.status_code, confirm.json["error"]) == (409, "NOT_PENDING_APPROVAL")
    assert not db.execute(
        "SELECT 1 FROM authorization_receipts WHERE action='approve'"
    ).fetchone()
    assert not db.execute(
        """SELECT 1 FROM payment_otp WHERE company_id='clara-demo'
           AND payment_id=%s AND challenge_id IS NOT NULL""",
        (payment,),
    ).fetchone()
    rejected = client.post(path, data={**CSRF, "reason": "OTHER"})
    assert (rejected.status_code, rejected.json["error"]) == (
        409,
        "NOT_PENDING_APPROVAL",
    )
    approve = client.post(
        f"/payments/{payment}/code",
        data={**CSRF, "action": "approve", "quote_id": review["quote_id"]},
    )
    assert (approve.status_code, approve.json["error"]) == (409, "NOT_PENDING_APPROVAL")
    _sign_in(client, "operator")
    canceled = client.post(f"/payments/{payment}/cancel", data=CSRF)
    assert (canceled.status_code, canceled.json["error"]) == (409, "NOT_CANCELABLE")
    client.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(days=1)
    fresh = _pending(client)
    assert fresh["draft_id"] != review["draft_id"]
    assert fresh["payment_id"] != payment
    assert fresh["quote_id"] != review["quote_id"]
    assert db.execute("""
        SELECT payment_id, status, rejection_code, review_quote_id::text,
               amount_centavos, effective_settlement_date::text, approved_at_sp, authorized_at_sp
        FROM payments ORDER BY status
    """).fetchall() == [
        (
            fresh["payment_id"],
            "PENDING_APPROVAL",
            None,
            fresh["quote_id"],
            10204,
            "2026-12-22",
            None,
            None,
        ),
        (
            payment,
            "REJECTED",
            "WRONG_PAYEE",
            review["quote_id"],
            10001,
            "2026-12-21",
            None,
            None,
        ),
    ]
    assert _events(db, "ap_payment_rejected") == [
        {
            "payment_id": payment,
            "approver_user_id": "demo-002",
            "rejection_reason": "WRONG_PAYEE",
        }
    ]
    assert _events(db, "ap_payment_approved") == []


def test_operator_cancel_and_recapture_starts_new_request(
    client: FlaskClient, db: Connection
) -> None:
    old = _pending(client)
    path = f"/payments/{old['payment_id']}"
    _sign_in(client, "approver")
    approve = _challenge(client, old, "approve")
    assert client.post(f"{path}/cancel", data=CSRF).status_code == 403
    _sign_in(client, "operator")
    assert _post(client, f"{path}/cancel")["status"] == "CANCELED"
    fresh = _pending(client)
    assert fresh["draft_id"] != old["draft_id"]
    assert fresh["payment_id"] != old["payment_id"]
    assert fresh["quote_id"] != old["quote_id"]
    _sign_in(client, "approver")
    assert client.post(f"{path}/confirm", data={**CSRF, **approve}).status_code == 409
    assert db.execute("""
        SELECT payment_id, status, review_quote_id::text FROM payments ORDER BY status
    """).fetchall() == [
        (old["payment_id"], "CANCELED", old["quote_id"]),
        (fresh["payment_id"], "PENDING_APPROVAL", fresh["quote_id"]),
    ]
    assert sorted(
        e["payment_id"] for e in _events(db, "ap_payment_submitted")
    ) == sorted([old["payment_id"], fresh["payment_id"]])
    assert _events(db, "ap_payment_approved") == []
