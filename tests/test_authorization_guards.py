from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from flask.testing import FlaskClient
from psycopg import Connection, errors

from payables.app import create_app
from payables.boletos import canonical, encoded_terms
from payables.seed import DEMO_USERS, seed

START = datetime(2026, 12, 21, 16, tzinfo=UTC)
CSRF = {"csrf_token": "guard-token"}
BOLETO = "00090000010000000000000000000018616670000010001"


def _login(client: FlaskClient, role: str, company: str = "clara-demo") -> None:
    user_id, email = DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(
            company_id=company, user_id=user_id, email=email, role=role, **CSRF
        )


def _at(client: FlaskClient, seconds: int) -> None:
    client.application.config["QUOTE_CLOCK"] = lambda: (
        START + timedelta(seconds=seconds)
    )


@pytest.fixture
def client(db: Connection, database_url: str):
    seed(db)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    client = app.test_client()
    _at(client, 0)
    return client


@pytest.fixture
def review(client: FlaskClient):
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
    client, path, form = review
    code = challenge["mock_code"]
    if wrong:
        code = f"{(int(code) + 1) % 100000:05d}"
    return client.post(
        f"{path}/confirm",
        data={
            **CSRF,
            "action": form["action"],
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


def _still_pending(db: Connection, payment_id: str, *, issued: bool = False) -> None:
    assert db.execute(
        """SELECT status, designated_approver_id, rejection_code, approved_by_user_id,
                  approved_at_sp, authorized_at_sp, attempt_id, dispatch_state
           FROM payments WHERE company_id = 'clara-demo' AND payment_id = %s""",
        (payment_id,),
    ).fetchone() == (
        "PENDING_APPROVAL",
        DEMO_USERS["approver"][0],
        None,
        None,
        None,
        None,
        None,
        None,
    )
    assert not db.execute(
        """SELECT 1 FROM payment_otp WHERE action = 'approve'
               AND (NOT %s OR challenge_id IS NOT NULL)
           UNION ALL SELECT 1 FROM authorization_receipts WHERE action = 'approve'
           UNION ALL SELECT 1 FROM outbox_events
               WHERE event_name IN ('ap_payment_approved', 'ap_payment_rejected')""",
        (issued,),
    ).fetchone()


@pytest.mark.preflight
@pytest.mark.parametrize("issued", [False, True])
def test_hold_blocks_cancel_reject_and_approval(
    review, db: Connection, issued: bool
) -> None:
    client, path, form = review
    payment = _confirm(review, _issue(review)).json
    assert payment["status"] == "PENDING_APPROVAL"
    approve = {**form, "action": "approve"}
    challenge = None
    if issued:
        _login(client, "approver")
        challenge = _issue((client, path, approve))
    db.execute(
        """INSERT INTO ledger_entries VALUES
           ('reserved', 'clara-demo', %s, 'HOLD', 10001, 9999, %s)""",
        (payment["payment_id"], START),
    )
    db.commit()
    if challenge is not None:
        _reject(_confirm((client, path, approve), challenge), 409, "PAYMENT_RESERVED")
    else:
        _reject(client.post(f"{path}/cancel", data=CSRF), 409, "NOT_CANCELABLE")
        _login(client, "approver")
        _reject(
            client.post(f"{path}/reject", data={**CSRF, "reason": "OTHER"}),
            409,
            "PAYMENT_RESERVED",
        )
        _reject(client.post(f"{path}/code", data=approve), 409, "PAYMENT_RESERVED")
    _still_pending(db, payment["payment_id"], issued=issued)
    assert db.execute("""
        SELECT payment_id, entry_type, amount_centavos FROM ledger_entries
        WHERE entry_type <> 'FUNDING'
    """).fetchall() == [(payment["payment_id"], "HOLD", 10001)]
    _login(client, "operator")
    draft = client.post("/drafts", data=CSRF).json["draft_id"]
    _reject(
        client.post(f"/drafts/{draft}/lookup", data={**CSRF, "payment_code": BOLETO}),
        409,
        "BILL_UNAVAILABLE",
    )


@pytest.mark.parametrize("endpoint", ["code", "confirm"])
def test_two_approvers_blocks_submission(review, db: Connection, endpoint: str) -> None:
    client, path, form = review
    challenge = _issue(review) if endpoint == "confirm" else None
    # Only this disposable test database may hold an unsupported operational policy.
    db.execute("ALTER TABLE companies DROP CONSTRAINT companies_approval_rule_check")
    db.execute("""
        UPDATE companies SET approval_rule = 'two_approvers', approver_user_id = NULL
        WHERE company_id = 'clara-demo'
    """)
    db.commit()
    response = (
        _confirm(review, challenge)
        if challenge is not None
        else client.post(f"{path}/code", data=form)
    )
    _reject(response, 409, "UNSUPPORTED_APPROVAL_POLICY")
    _still_draft(db)
    assert not db.execute("""
        SELECT 1 FROM payment_otp WHERE challenge_id IS NOT NULL
        UNION ALL SELECT 1 FROM authorization_receipts WHERE action = 'submit'
    """).fetchone()


def test_same_amount_and_due_date_cannot_substitute_a_different_boleto(
    review, db: Connection
) -> None:
    client, path, form = review
    assert _confirm(review, _issue(review)).json["status"] == "PENDING_APPROVAL"
    replacement = canonical("00190000330000000000000000000000116670000010001")
    assert encoded_terms(replacement) == encoded_terms(BOLETO)
    with (
        pytest.raises(errors.CheckViolation, match="Immutable data in bills"),
        db.transaction(),
    ):
        db.execute(
            "UPDATE bills SET payment_code=%s, canonical_payment_code=%s WHERE bill_id='bill-1'",
            (replacement, replacement),
        )
    # The capture copy is separate from the immutable bill. Refuse a mismatched pair.
    db.execute("UPDATE payment_drafts SET canonical_payment_code=%s", (replacement,))
    db.commit()
    _login(client, "approver")
    _reject(
        client.post(f"{path}/code", data={**form, "action": "approve"}),
        409,
        "TERMS_CHANGED",
    )
    assert db.execute(
        "SELECT canonical_payment_code FROM bills WHERE bill_id='bill-1'"
    ).fetchone() == (BOLETO,)
    assert not db.execute(
        "SELECT 1 FROM authorization_receipts WHERE action='approve'"
    ).fetchone()


@pytest.mark.preflight
def test_legacy_pending_payment_requires_review_quote(
    client: FlaskClient, db: Connection
) -> None:
    sample = (Path(__file__).resolve().parents[1] / "fixtures/dashboard.sql").read_text(
        encoding="utf-8"
    )
    db.execute(sample)
    db.execute("UPDATE global_flags SET ap_scheduled_payments_enabled = true")
    db.execute("UPDATE companies SET ap_scheduled_payments_enabled = true")
    db.commit()
    _at(client, 2 * 86400)  # Dec 23, after submission and before Dec 24 settlement.
    _login(client, "approver")
    path = "/payments/dashboard-6"
    assert db.execute("""
        SELECT status, is_scheduled, review_quote_id FROM payments WHERE payment_id = 'dashboard-6'
    """).fetchone() == ("PENDING_APPROVAL", True, None)
    form = {**CSRF, "action": "approve"}
    _reject(client.post(f"{path}/code", data=form), 409, "REVIEW_REQUIRED")
    confirm = {
        **form,
        "challenge_id": "00000000-0000-4000-8000-000000000001",
        "code": "12345",
    }
    _reject(client.post(f"{path}/confirm", data=confirm), 409, "REVIEW_REQUIRED")
    _still_pending(db, "dashboard-6")
    assert not db.execute("""
        SELECT 1 FROM ledger_entries WHERE payment_id = 'dashboard-6'
        UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM registry_quotes
    """).fetchone()


@pytest.mark.preflight
def test_foreign_session_cannot_use_matching_demo_identities(
    review, db: Connection
) -> None:
    client, path, _ = review
    payment = _confirm(review, _issue(review)).json
    db.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        SELECT 'foreign', 'Other company', '12345678000195', segment, size, 3,
            'none', false, daily_limit_centavos, 0 FROM companies WHERE company_id = 'clara-demo'
    """)
    db.execute("""
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        SELECT 'foreign', user_id, email, role, password_hash FROM users WHERE company_id = 'clara-demo'
    """)
    db.commit()
    for role, url, data in (
        ("admin", "/approval-settings", {"approval_rule": "none"}),
        ("approver", f"{path}/reject", {"reason": "OTHER"}),
        ("operator", f"{path}/cancel", {}),
    ):
        _login(client, role, "foreign")
        read_url = "/approval-settings" if role == "admin" else f"{path}/approval"
        assert client.get(read_url).status_code == 403
        _login(client, role, "foreign")
        assert client.post(url, data={**CSRF, **data}).status_code == 403
    assert db.execute("""
        SELECT approval_rule, approver_user_id FROM companies WHERE company_id = 'clara-demo'
    """).fetchone() == ("one_approver", DEMO_USERS["approver"][0])
    assert not db.execute("SELECT 1 FROM approval_policy_audit_logs").fetchone()
    _still_pending(db, payment["payment_id"])


@pytest.mark.preflight
def test_confirm_timeout_consumes_code_and_fresh_retry_submits_once(
    review, db: Connection
) -> None:
    client, path, _ = review
    payment_id = path.rsplit("/", 1)[1]
    old = _issue(review)
    db.execute(
        "INSERT INTO mock_quote_failures VALUES ('clara-demo', 'bill-1', 'REGISTRY_TIMEOUT')"
    )
    db.commit()
    _at(client, 1)
    _reject(_confirm(review, old), 409, "REGISTRY_TIMEOUT")
    _still_draft(db)
    assert not db.execute("SELECT 1 FROM authorization_receipts").fetchone()
    assert db.execute(
        """SELECT action FROM boundary_audit_logs
           WHERE payment_id = %s AND NOT accepted AND rejection_code = 'REGISTRY_TIMEOUT'
           ORDER BY action""",
        (payment_id,),
    ).fetchall() == [("quote",), ("submit_confirm",)]
    assert db.execute(
        """SELECT rejection_code, quote_centavos FROM registry_quotes
           WHERE payment_id = %s AND quoted_at_sp = %s""",
        (payment_id, START + timedelta(seconds=1)),
    ).fetchall() == [("REGISTRY_TIMEOUT", None)]

    db.execute("DELETE FROM mock_quote_failures WHERE bill_id = 'bill-1'")
    db.commit()
    _at(client, 2)
    _reject(_confirm(review, old), 409, "STALE_OTP")
    fresh = _issue(review)
    expected = {"payment_id": payment_id, "status": "PENDING_APPROVAL"}
    assert _confirm(review, fresh).json == expected
    _at(client, 3)
    assert _confirm(review, fresh).json == expected
    _still_pending(db, payment_id)
    assert db.execute("""
        SELECT payment_id, amount_centavos, submitted_at_sp FROM payments
    """).fetchall() == [(payment_id, 10001, START + timedelta(seconds=2))]
    assert db.execute("""
        SELECT payment_id, action, challenge_id::text FROM authorization_receipts
    """).fetchall() == [(payment_id, "submit", fresh["challenge_id"])]
    assert db.execute("""
        SELECT quote_centavos FROM registry_quotes ORDER BY quoted_at_sp
    """).fetchall() == [(10001,), (None,), (10001,)]
    assert db.execute("""
        SELECT event_name, count(*) FROM outbox_events
        WHERE event_name IN ('ap_payment_submitted', 'ap_registry_quote_fetched')
        GROUP BY event_name ORDER BY event_name
    """).fetchall() == [("ap_payment_submitted", 1), ("ap_registry_quote_fetched", 2)]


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
