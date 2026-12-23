from datetime import UTC, datetime, timedelta

import pytest
from flask.testing import FlaskClient
from psycopg import Connection

from payables.app import create_app
from payables.seed import DEMO_USERS, seed

START = datetime(2026, 12, 21, 16, tzinfo=UTC)
CSRF = {"csrf_token": "guard-token"}
BOLETO = "00090000010000000000000000000018616670000010001"


def _login(client: FlaskClient, role: str) -> None:
    user_id, email = DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(
            company_id="clara-demo", user_id=user_id, email=email, role=role, **CSRF
        )


def _at(client: FlaskClient, seconds: int) -> None:
    client.application.config["QUOTE_CLOCK"] = lambda: (
        START + timedelta(seconds=seconds)
    )


@pytest.fixture
def review(db: Connection, database_url: str):
    seed(db)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    client = app.test_client()
    _at(client, 0)
    _login(client, "operator")
    draft = client.post("/drafts", data=CSRF).json["draft_id"]
    form = {**CSRF, "payment_code": BOLETO, "expense_details": "supplies"}
    assert client.post(f"/drafts/{draft}/lookup", data=form).status_code == 200
    assert client.post(f"/drafts/{draft}/save", data=form).status_code == 200
    quote = client.post(
        "/mock-registry/boletos/quote",
        data={
            **CSRF,
            "draft_id": draft,
            "canonical_payment_code": BOLETO,
            "timing": "now",
            "rail": "boleto",
        },
    ).json
    submit = {**CSRF, "action": "submit", "quote_id": quote["quote_id"]}
    return client, f"/payments/{quote['payment_id']}", submit


def _issue(review) -> dict:
    client, path, form = review
    response = client.post(f"{path}/code", data=form)
    assert response.status_code == 200
    return response.json


def _confirm(review, challenge: dict, *, wrong: bool = False):
    client, path, _ = review
    code = challenge["mock_code"]
    if wrong:
        code = f"{(int(code) + 1) % 100000:05d}"
    return client.post(
        f"{path}/confirm",
        data={
            **CSRF,
            "action": "submit",
            "challenge_id": challenge["challenge_id"],
            "code": code,
        },
    )


def _reject(response, status: int, error: str) -> None:
    assert response.status_code == status
    assert response.json["error"] == error


def _still_draft(db: Connection) -> None:
    assert db.execute("""
        SELECT status, submitted_at_sp, authorized_at_sp, attempt_id, dispatch_state FROM payments
    """).fetchall() == [("DRAFT", None, None, None, None)]
    assert not db.execute("""
        SELECT 1 FROM ledger_entries WHERE entry_type <> 'FUNDING'
        UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM outbox_events WHERE event_name = 'ap_payment_submitted'
    """).fetchone()


def test_requester_cannot_cancel_a_payment_with_a_hold(review, db: Connection) -> None:
    client, path, _ = review
    payment = _confirm(review, _issue(review)).json
    assert payment["status"] == "PENDING_APPROVAL"
    db.execute(
        """INSERT INTO ledger_entries VALUES
           ('reserved', 'clara-demo', %s, 'HOLD', 10001, 9999, %s)""",
        (payment["payment_id"], START),
    )
    db.commit()
    _reject(client.post(f"{path}/cancel", data=CSRF), 409, "NOT_CANCELABLE")
    assert db.execute("""
        SELECT status, entry_type, amount_centavos FROM payments
        JOIN ledger_entries USING (company_id, payment_id, amount_centavos)
    """).fetchall() == [("PENDING_APPROVAL", "HOLD", 10001)]


def test_code_expires_at_120_seconds(review, db: Connection) -> None:
    client, _, _ = review
    expired = _issue(review)
    _at(client, 120)
    _reject(_confirm(review, expired), 409, "OTP_EXPIRED")
    _still_draft(db)
    fresh = _issue(review)
    _at(client, 120 + 119)
    assert _confirm(review, fresh).json["status"] == "PENDING_APPROVAL"


@pytest.fixture
def locked(review, db: Connection):
    client, path, form = review
    first = _issue(review)
    _reject(_confirm(review, first, wrong=True), 400, "INVALID_OTP")
    second = _issue(review)
    _reject(_confirm(review, first), 409, "STALE_OTP")
    _reject(_confirm(review, second, wrong=True), 400, "INVALID_OTP")
    assert (
        client.post(
            f"{path}/invalidate", data={**CSRF, "challenge_id": second["challenge_id"]}
        ).status_code
        == 200
    )
    _reject(_confirm(review, second), 409, "STALE_OTP")
    third = _issue(review)
    _reject(_confirm(review, third, wrong=True), 423, "OTP_LOCKED")
    assert db.execute("""
        SELECT accepted FROM boundary_audit_logs WHERE rejection_code = 'OTP_LOCKED'
    """).fetchall() == [(False,)]
    _reject(_confirm(review, third), 423, "OTP_LOCKED")
    _reject(client.post(f"{path}/code", data=form), 423, "OTP_LOCKED")
    _still_draft(db)
    return third


def test_lock_survives_dismissal_until_exactly_15_minutes(
    review, locked, db: Connection
) -> None:
    client, path, form = review
    assert (
        client.post(
            f"{path}/invalidate", data={**CSRF, "challenge_id": locked["challenge_id"]}
        ).status_code
        == 200
    )
    _at(client, 899)
    _reject(client.post(f"{path}/code", data=form), 423, "OTP_LOCKED")
    _still_draft(db)
    _at(client, 900)
    fresh = _issue(review)
    _reject(_confirm(review, fresh, wrong=True), 400, "INVALID_OTP")
    assert _confirm(review, fresh).json["status"] == "PENDING_APPROVAL"


def test_only_admin_can_reset_and_old_code_stays_invalid(
    review, locked, db: Connection
) -> None:
    client, path, form = review
    _reject(client.post(f"{path}/reset", data=CSRF), 403, "FORBIDDEN")
    _reject(client.post(f"{path}/code", data=form), 423, "OTP_LOCKED")
    _login(client, "admin")
    locks = client.get("/approval-settings").json["locked"]
    assert [f"/payments/{row['payment_id']}" for row in locks] == [path]
    assert client.post(f"{path}/reset", data=CSRF).status_code == 200
    assert client.get("/approval-settings").json["locked"] == []
    _login(client, "operator")
    _reject(_confirm(review, locked), 409, "STALE_OTP")
    _still_draft(db)
    assert _confirm(review, _issue(review)).json["status"] == "PENDING_APPROVAL"
