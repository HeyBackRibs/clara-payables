import re
from datetime import date
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest
from flask import template_rendered
from flask.testing import FlaskClient
from psycopg import Connection
from werkzeug.test import TestResponse

from payables.app import create_app
from payables.balances import balance
from payables.boletos import canonical, encoded_terms
from payables.seed import DEMO_USERS, seed


def test_dashboard_sample_loads_once_without_dispatch(db: Connection) -> None:
    seed(db)
    db.commit()
    sample = (Path(__file__).resolve().parents[1] / "fixtures/dashboard.sql").read_text(
        encoding="utf-8"
    )
    db.execute(sample)
    db.commit()
    db.execute(sample)
    assert db.execute("""
        SELECT count(*), count(*) FILTER (WHERE status = 'DRAFT'),
               count(*) FILTER (WHERE status = 'PENDING_APPROVAL'),
               sum(amount_centavos) FILTER (WHERE status IN ('PROCESSING', 'SCHEDULED')),
               sum(amount_centavos) FILTER (WHERE status = 'PENDING_APPROVAL')
        FROM payments
    """).fetchone() == (7, 2, 2, 19450, 14475)
    assert balance(db, "clara-demo")["available_balance_centavos"] == 9790
    for code, amount, due in db.execute(
        "SELECT payment_code, amount_centavos, due_date FROM bills"
    ):
        encoded_amount, dates = encoded_terms(canonical(code))
        assert (encoded_amount, dates[1]) == (amount, due)
    assert db.execute("""
        SELECT p.dispatch_state, log.status, le.amount_centavos
        FROM payments p JOIN reconciliation_logs log USING (company_id, payment_id, attempt_id, idempotency_key)
        JOIN ledger_entries le USING (company_id, payment_id) WHERE le.entry_type = 'HOLD'
    """).fetchall() == [("RESERVED_UNSENT", "CLAIM_ACQUIRED", 10210)]
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()
    assert db.execute("""
        SELECT ap_payment_execution_enabled, ap_scheduled_payments_enabled FROM global_flags
    """).fetchone() == (False, False)


@pytest.fixture
def client(db: Connection, database_url: str) -> FlaskClient:
    seed(db)
    db.execute("""
        INSERT INTO bills (company_id, bill_id, type, source, payment_code,
            canonical_payment_code, due_date, amount_centavos, fine_centavos,
            daily_interest_centavos, payee_document)
        VALUES ('clara-demo', 'standalone', 'boleto', 'typed', repeat('8', 47),
            repeat('8', 47), '2026-12-22', 543, 0, 0, '12345678000195');
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        SELECT 'clara-demo', id, bill, 'demo-001', id, 'terms', amount, 'boleto', 'web', status
        FROM (VALUES
            ('in-flight', 'bill-1', 10210, 'PROCESSING'),
            ('scheduled', 'standalone', 543, 'SCHEDULED'),
            ('early', 'bill-1', 10001, 'PENDING_APPROVAL'),
            ('late', 'bill-2', 9790, 'PENDING_APPROVAL'),
            ('draft', 'bill-2', 9790, 'DRAFT'),
            ('failed', 'bill-1', 10001, 'FAILED')
        ) AS p(id, bill, amount, status);
        INSERT INTO ledger_entries VALUES ('hold-42', 'clara-demo', 'in-flight',
            'HOLD', 10210, 9790, TIMESTAMPTZ '2026-12-21 23:50 America/Sao_Paulo');
    """)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    client = app.test_client()
    user_id, email = DEMO_USERS["approver"]
    with client.session_transaction() as session:
        session.update(
            company_id="clara-demo",
            user_id=user_id,
            email=email,
            role="approver",
            csrf_token="dashboard-test-token",
        )
    return client


def _post(client: FlaskClient, path: str, **fields: str) -> TestResponse:
    with client.session_transaction() as session:
        fields["csrf_token"] = session["csrf_token"]
    return client.post(path, data=fields)


def _page(
    client: FlaskClient, path: str = "/", *, tab: str = "", **filters: str
) -> dict[str, Any]:
    rendered: dict[str, Any] = {}

    def capture(sender: object, context: dict[str, Any], **extra: object) -> None:
        rendered.update(context)

    with template_rendered.connected_to(capture, client.application):
        if filters:
            page = _post(client, f"{path}?tab={tab or 'overview'}", **filters)
        else:
            page = client.get(f"{path}?tab={tab}" if tab else path)
    assert page.status_code == 200 and page.cache_control.no_store
    assert rendered["available_balance_centavos"] == 9790
    assert "Show amounts" in page.text
    assert "R$ 97,90" in page.text
    rendered["html"] = page.text
    return rendered


def test_workspace_isolation_and_ledger(client: FlaskClient, db: Connection) -> None:
    db.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        VALUES ('other', 'Other company', '999', 'retail', 'small', 1, 'none', false, 1000, 1000);
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        VALUES ('other', 'demo-001', 'other@clara.test', 'operator', 'disabled');
        INSERT INTO invoices VALUES ('other', 'invoice-1', '999', 'Foreign payee',
            '1', '2026-12-01', 100);
        INSERT INTO installments VALUES ('other', 'installment-1', 'invoice-1',
            1, '2026-12-21', 100);
        INSERT INTO bills (company_id, bill_id, installment_id, type, source, payment_code,
            canonical_payment_code, due_date, amount_centavos, fine_centavos,
            daily_interest_centavos, payee_document)
        VALUES ('other', 'bill-1', 'installment-1', 'boleto', 'typed', repeat('7', 47),
            repeat('7', 47), '2026-12-21', 100, 0, 0, '999');
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('other', 'foreign-payment', 'bill-1', 'demo-001', 'foreign-key',
            'terms', 100, 'boleto', 'web', 'PROCESSING');
        INSERT INTO ledger_entries VALUES
            ('foreign-funding', 'other', NULL, 'FUNDING', 1000, 1000, '2026-12-21 08:00-03'),
            ('foreign-hold', 'other', 'foreign-payment', 'HOLD', 100, 900, '2026-12-21 09:00-03');
        SET LOCAL history.importing = 'on';
        INSERT INTO history.companies VALUES ('clara-demo', '888', 'retail', 'small', 1, 'none', false);
        INSERT INTO history.bills VALUES ('clara-demo', 'bill-1', NULL, 'boleto', 'typed',
            NULL, '2026-12-21', 500, 0, 0, '888', true);
        INSERT INTO history.payments VALUES ('clara-demo', 'historic-payment', 'bill-1',
            NULL, 500, 'boleto', NULL, 'web', false, 'PENDING_APPROVAL', NULL, NULL);
    """)
    db.commit()
    before = db.execute("SELECT * FROM payments ORDER BY payment_id").fetchall()
    overview = _page(client)
    account = _page(client, "/account")
    for page in (overview, account):
        for private in (
            "Foreign payee",
            "foreign-payment",
            "foreign-hold",
            "historic-payment",
        ):
            assert private not in page["html"]
    for value in ("hold-42", "in-flight", "HOLD", "R$ 102,10", "23:50"):
        assert value in account["html"]
    assert overview["counts"] == {"overview": 6, "pending": 2, "drafts": 1}
    assert overview["sent"] == 10753 and overview["pending"] == 19791
    rows = {p["payment_id"]: p for p in overview["payments"]}
    assert len(overview["payments"]) == 6
    assert set(rows) == {"in-flight", "scheduled", "early", "late", "draft", "failed"}
    assert rows["in-flight"]["payee_name"] == "Papelaria Demo"
    assert rows["in-flight"]["amount_centavos"] == 10210
    assert rows["scheduled"]["payee_document"] == "12345678000195"
    assert rows["scheduled"]["due_date"] == date(2026, 12, 22)
    assert rows["scheduled"]["rail"] == "boleto"
    assert rows["draft"]["source"] == "upload"
    assert db.execute("SELECT * FROM payments ORDER BY payment_id").fetchall() == before
    assert db.execute("SELECT count(*) FROM ledger_entries").fetchone() == (4,)
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()


def test_tabs_search_and_inclusive_filters(client: FlaskClient, db: Connection) -> None:
    db.execute("""
        UPDATE invoices SET payee_name = 'Embalagens São 100%_Demo'
        WHERE company_id = 'clara-demo' AND invoice_id = 'invoice-2'
    """)
    db.commit()

    def results(expected: set[str], **query: str) -> dict[str, int]:
        page = _page(client, **query)
        assert {row["payment_id"] for row in page["payments"]} == expected, query
        assert (page["sent"], page["pending"], page["pending_count"]) == (
            10753,
            19791,
            2,
        )
        return page["counts"]

    assert results({"early", "late"}, tab="pending") == {
        "overview": 6,
        "pending": 2,
        "drafts": 1,
    }
    assert results({"draft"}, tab="drafts", q="  BaLaGe  ") == {
        "overview": 2,
        "pending": 1,
        "drafts": 1,
    }
    results({"early", "failed", "in-flight"}, q="pElAr")
    for document in ("12.345.678/0001-95", "567800"):
        results({"scheduled"}, q=document)
    for literal in ("SÃO", "sao", "%", "_"):
        results({"draft", "late"}, q=literal)
    assert results(set(), q="no such payee") == {
        "overview": 0,
        "pending": 0,
        "drafts": 0,
    }
    assert results(
        {"late"},
        tab="overview",
        status="PENDING_APPROVAL",
        rail="boleto",
        due_from="2026-12-24",
        due_to="2026-12-24",
    ) == {"overview": 1, "pending": 1, "drafts": 0}
    results({"scheduled", "early", "failed", "in-flight"}, due_to="2026-12-22")
    results({"scheduled", "late", "draft"}, due_from="2026-12-22")


def test_alphanumeric_cnpj_search_and_display(
    client: FlaskClient, db: Connection
) -> None:
    db.execute("""
        INSERT INTO bills (company_id, bill_id, type, source, payment_code,
            canonical_payment_code, due_date, amount_centavos, fine_centavos,
            daily_interest_centavos, payee_document)
        VALUES ('clara-demo', 'alpha', 'boleto', 'typed', repeat('6', 47),
            repeat('6', 47), '2026-12-22', 543, 0, 0, '12ABC34501DE35');
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('clara-demo', 'alpha', 'alpha', 'demo-001', 'alpha', 'terms',
            543, 'boleto', 'web', 'DRAFT');
    """)
    db.commit()
    for query in ("12.aBc.345/01de-35", "12abc34501de35", "c.345/01d", "abc"):
        page = _page(client, q=query)
        assert [row["payment_id"] for row in page["payments"]] == ["alpha"]
        assert "12.ABC.345/01DE-35" in page["html"]
    assert not _page(client, q="ab%")["payments"]


def test_document_filter_preserves_noncanonical_values(client: FlaskClient) -> None:
    document = client.application.jinja_env.filters["document"]
    assert document("12345678901") == "123.456.789-01"
    assert document("12345678000195") == "12.345.678/0001-95"
    for value in (
        "12.ABC.345/01DE-35",
        "12ABC34501DE3X",
        "12ÁBC34501DE35",
        "1234567890A",
    ):
        assert document(value) == value


def test_only_valid_payments_views_emit_events(
    client: FlaskClient, db: Connection
) -> None:
    anonymous = client.application.test_client()
    for path in ("/", "/account"):
        response = anonymous.get(path)
        assert response.status_code == 302 and response.location == "/login"
    assert client.get("/?tab=paid").status_code == 400
    assert client.post("/?tab=overview", data={"q": "Demo"}).status_code == 403
    assert _post(client, "/?tab=overview", company_id="other").status_code == 403
    assert _post(client, "/account").status_code == 405
    for query in (
        {"status": "draft"},
        {"status": "UNKNOWN"},
        {"rail": "pix"},
        {"due_from": "2026-02-29"},
        {"due_to": "20261221"},
        {"due_from": "2026-12-22", "due_to": "2026-12-21"},
        {"q": "a\x00b"},
    ):
        assert _post(client, "/?tab=overview", **query).status_code == 400, query
    _page(client, "/account")
    assert not db.execute("SELECT 1 FROM outbox_events").fetchone()
    document = "12.345.678/0001-95"
    for _ in range(2):
        html = _page(client, tab="drafts", q=document)["html"]
        assert document in html
        for url in re.findall(r"""(?:href|action)=["']([^"']*)["']""", html):
            assert document not in unquote(unescape(url))
    events = db.execute("""
        SELECT company_id, event_name, payload FROM outbox_events
    """).fetchall()
    payload = {"user_role": "approver", "active_tab": "drafts", "pending_count": 2}
    assert events == [("clara-demo", "ap_dashboard_viewed", payload)] * 2
