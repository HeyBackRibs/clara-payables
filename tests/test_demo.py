from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from flask.testing import FlaskClient
from psycopg import Connection
from psycopg.errors import RaiseException

from payables import boletos, demo
from payables.app import create_app
from payables.balances import balance
from payables.eligibility import week_bills
from payables.seed import DEMO_USERS, seed

COMPANY = "clara-demo"
NOW = datetime(2026, 12, 24, 15, tzinfo=UTC)
CSRF = {"csrf_token": "demo-action-test"}
FORM = CSRF | {"request_id": "e12a507b-3c57-47e3-95aa-9acedb2ca3ca"}


def _sign_in(client: FlaskClient, role: str = "operator") -> None:
    user, email = DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(company_id=COMPANY, user_id=user, email=email, role=role, **CSRF)


@pytest.fixture
def client(db: Connection, database_url: str) -> FlaskClient:
    seed(db)
    db.commit()
    app = create_app(database_url)
    app.config.update(TESTING=True, QUOTE_CLOCK=lambda: NOW)
    client = app.test_client()
    _sign_in(client)
    return client


def _counts(db: Connection) -> tuple:
    return db.execute("""
        SELECT (SELECT count(*) FROM bills), (SELECT count(*) FROM payment_drafts),
               (SELECT count(*) FROM payments), (SELECT count(*) FROM ledger_entries)
    """).fetchone()


@pytest.mark.preflight
def test_ingest_creates_only_reviewable_boleto_drafts(
    client: FlaskClient, db: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(demo, "randbelow", lambda n: 0)
    first = client.post("/demo/ingest", data=FORM)
    assert (first.status_code, first.location) == (303, "/")
    assert _counts(db) == (7, 5, 5, 1)
    monkeypatch.setattr(demo, "randbelow", lambda n: n - 1)
    replay = client.post("/demo/ingest", data=FORM)
    assert (replay.status_code, replay.location) == (303, "/")
    assert _counts(db) == (7, 5, 5, 1)
    fresh = client.post("/demo/ingest", data=CSRF | {"request_id": str(uuid4())})
    assert fresh.status_code == 303
    assert _counts(db) == (17, 15, 15, 1)

    drafts = db.execute("""
        SELECT p.draft_id, b.canonical_payment_code, b.amount_centavos, b.due_date
        FROM payments p JOIN bills b USING (company_id, bill_id, amount_centavos)
        JOIN payment_drafts d USING (company_id, payment_id, draft_id, requester_user_id)
        WHERE p.status = 'DRAFT' AND p.submitted_at_sp IS NULL AND p.rail = 'boleto'
          AND d.source = 'typed' AND d.canonical_payment_code = b.canonical_payment_code
    """).fetchall()
    assert len(drafts) == 15
    eligible = {
        b["draft_id"]
        for b in week_bills(db, COMPANY, DEMO_USERS["operator"][0], date(2026, 12, 21))
        if not b["error"] and b["draft_id"]
    }
    assert eligible == {row[0] for row in drafts}
    for draft, code, amount, due in drafts:
        assert boletos.canonical(code) == code
        principal, dates = boletos.encoded_terms(code)
        assert principal == amount and due in dates
        assert client.get(f"/drafts/{draft}").json["payment_code"] == code
    assert db.execute("SELECT 1 FROM adapter_acceptance").fetchone() is None


def test_missing_calendar_leaves_no_partial_ingest(
    client: FlaskClient, db: Connection
) -> None:
    db.execute("DELETE FROM provider_calendar")
    db.commit()
    assert client.post("/demo/ingest", data=FORM).status_code == 409
    assert _counts(db) == (2, 0, 0, 1)


@pytest.mark.preflight
@pytest.mark.parametrize("missing", [date(2026, 12, 23), date(2026, 12, 25)])
def test_ingest_requires_only_dates_needed_for_todays_quote(
    client: FlaskClient, db: Connection, monkeypatch: pytest.MonkeyPatch, missing: date
) -> None:
    # Thursday noon: generate one boleto per weekday, Monday through Friday.
    db.execute("DELETE FROM provider_calendar WHERE business_date=%s", (missing,))
    db.commit()
    monkeypatch.setattr(demo, "randbelow", lambda _: 0)
    weekdays = iter(range(5))
    monkeypatch.setattr(boletos, "randbelow", lambda n: next(weekdays) if n == 7 else 0)

    response = client.post("/demo/ingest", data=FORM)
    if missing == date(2026, 12, 23):
        assert response.status_code == 409
        assert "does not cover the due date" in response.text
        assert _counts(db) == (2, 0, 0, 1)
        assert not db.execute("SELECT 1 FROM outbox_events").fetchone()
        assert not db.execute("SELECT 1 FROM boundary_audit_logs").fetchone()
    else:
        assert response.status_code == 303
        assert _counts(db) == (7, 5, 5, 1)
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()


def test_duplicate_generated_boleto_rolls_back_the_whole_ingest(
    client, db, monkeypatch
):
    monkeypatch.setattr(boletos, "randbelow", lambda _: 0)
    assert client.post("/demo/ingest", data=FORM).status_code == 409
    assert _counts(db) == (2, 0, 0, 1)
    assert not db.execute("SELECT 1 FROM outbox_events").fetchone()
    assert not db.execute("SELECT 1 FROM boundary_audit_logs").fetchone()


def test_funding_preserves_hold_and_limit(
    db: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(db)
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('clara-demo', 'p', 'bill-2', 'demo-001', 'k', 'terms', 9790,
                'boleto', 'web', 'PROCESSING');
        INSERT INTO ledger_entries VALUES
            ('hold', 'clara-demo', 'p', 'HOLD', 9790, 10210, '2026-12-22 01:00+00');
        SELECT FROM companies WHERE company_id = 'clara-demo' FOR UPDATE
    """)
    monkeypatch.setattr(demo, "randbelow", lambda n: n - 1)
    assert demo.fund(db, COMPANY, NOW, "credit") == 50_000
    assert db.execute("""
        SELECT payment_id, entry_type, amount_centavos, available_balance_after_centavos
        FROM ledger_entries WHERE entry_id = 'credit'
    """).fetchall() == [(None, "FUNDING", 50_000, 60_210)]
    assert balance(db, COMPANY) == {
        "posted_balance_centavos": 70_000,
        "active_holds_centavos": 9_790,
        "available_balance_centavos": 60_210,
    }
    assert db.execute("SELECT daily_limit_centavos FROM companies").fetchone() == (
        20_000,
    )


def test_funding_rolls_back_when_receipt_fails_then_retries_once(
    client: FlaskClient, db: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(demo, "randbelow", lambda n: 0)
    db.execute("""
        CREATE FUNCTION fail_funding_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT FROM ledger_entries
                WHERE company_id = NEW.company_id AND entry_id = NEW.audit_id
                  AND entry_type = 'FUNDING' AND amount_centavos = 20000
            ) THEN
                RAISE EXCEPTION 'receipt failed after funding';
            END IF;
            RETURN NEW;
        END;
        $$;
        CREATE TRIGGER fail_receipt BEFORE INSERT ON boundary_audit_logs
        FOR EACH ROW WHEN (NEW.boundary = 'demo' AND NEW.action = 'fund')
        EXECUTE FUNCTION fail_funding_receipt()
    """)
    db.commit()
    with pytest.raises(RaiseException, match="receipt failed after funding"):
        client.post("/demo/fund", data=FORM)

    assert balance(db, COMPANY)["available_balance_centavos"] == 20_000
    assert _counts(db) == (2, 0, 0, 1)
    assert not db.execute("SELECT 1 FROM boundary_audit_logs").fetchone()
    db.execute("DROP FUNCTION fail_funding_receipt() CASCADE")
    db.commit()

    for _ in range(2):
        response = client.post("/demo/fund", data=FORM)
        assert (response.status_code, response.location) == (303, "/account")
        assert balance(db, COMPANY)["available_balance_centavos"] == 40_000
        assert _counts(db) == (2, 0, 0, 2)
        assert db.execute("""
            SELECT a.audit_id, a.actor_user_id, a.action, a.accepted,
                   l.entry_type, l.amount_centavos
            FROM boundary_audit_logs a LEFT JOIN ledger_entries l
              ON a.company_id = l.company_id AND a.audit_id = l.entry_id
            WHERE a.boundary = 'demo'
        """).fetchall() == [
            (f"demo:{FORM['request_id']}", "demo-001", "fund", True, "FUNDING", 20_000)
        ]


def test_concurrent_funding_binds_key_to_operator_and_action(
    client: FlaskClient,
    db: Connection,
    monkeypatch: pytest.MonkeyPatch,
    wait_for_blocked,
) -> None:
    monkeypatch.setattr(demo, "randbelow", lambda n: 0)
    peer = client.application.test_client()
    _sign_in(peer)
    with ThreadPoolExecutor(max_workers=2) as pool:
        with db.transaction():
            db.execute("SELECT FROM companies WHERE company_id='clara-demo' FOR UPDATE")
            first = pool.submit(client.post, "/demo/fund", data=FORM)
            pid = wait_for_blocked(first, db.info.backend_pid)
            second = pool.submit(peer.post, "/demo/fund", data=FORM)
            wait_for_blocked(second, pid)
        for future in (first, second):
            response = future.result(timeout=5)
            assert (response.status_code, response.location) == (303, "/account")
    assert client.post("/demo/ingest", data=FORM).status_code == 409
    db.execute("""
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        SELECT company_id, 'other', 'other@clara.test', role, password_hash
        FROM users WHERE role = 'operator'
    """)
    db.commit()
    with peer.session_transaction() as session:
        session.update(user_id="other", email="other@clara.test")
    assert peer.post("/demo/fund", data=FORM).status_code == 409
    assert _counts(db) == (2, 0, 0, 2)
    assert balance(db, COMPANY)["available_balance_centavos"] == 40_000
    assert db.execute("""
        SELECT a.actor_user_id, a.action, l.amount_centavos, l.available_balance_after_centavos
        FROM boundary_audit_logs a JOIN ledger_entries l
          ON a.company_id=l.company_id AND a.audit_id=l.entry_id
        WHERE a.accepted AND a.boundary='demo'
    """).fetchall() == [("demo-001", "fund", 20_000, 40_000)]


@pytest.mark.parametrize("path", ["/demo/ingest", "/demo/fund"])
def test_only_live_operator_can_request_server_chosen_values(
    client: FlaskClient, db: Connection, path: str
) -> None:
    assert client.get(path).status_code == 405
    assert client.post(path, data={"request_id": FORM["request_id"]}).status_code == 403
    assert client.post(path, data=FORM | {"company_id": "other"}).status_code == 403
    assert client.post(path + "?count=1", data=FORM).status_code == 400
    assert client.post(path, data=CSRF).status_code == 400
    for override in (
        {"amount_centavos": "1"},
        {"rail": "pix"},
        {"payment_code": "injected"},
        {"request_id": FORM["request_id"].upper()},
        {"request_id": "00000000-0000-0000-0000-000000000000"},
        {"request_id": [FORM["request_id"], str(uuid4())]},
    ):
        assert client.post(path, data=FORM | override).status_code == 400
    for role in ("admin", "approver"):
        _sign_in(client, role)
        assert client.post(path, data=FORM).status_code == 403
    _sign_in(client)
    db.execute("UPDATE users SET active = false WHERE role = 'operator'")
    db.commit()
    assert client.post(path, data=FORM).status_code == 403
    assert _counts(db) == (2, 0, 0, 1)
