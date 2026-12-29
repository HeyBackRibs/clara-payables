from datetime import UTC, datetime
from pathlib import Path
from random import Random
from uuid import UUID

import pytest
from flask.testing import FlaskClient
from psycopg import Connection

from payables import balances, boletos, demo
from payables.app import _build_app
from payables.seed import seed
from tests.mobile_helpers import API, login

SEARCH = f"{API}/payments/search"
DASHBOARD = f"{API}/dashboard"


@pytest.fixture
def client(db: Connection, database_url: str) -> FlaskClient:
    seed(db)
    db.commit()
    sample = Path(__file__).resolve().parents[1] / "fixtures/dashboard.sql"
    db.execute(sample.read_text(encoding="utf-8"))
    db.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        VALUES ('other', 'Other', '999', 'retail', 'small', 1, 'none', false, 1000, 1000);
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        SELECT 'other', user_id, email, role, password_hash FROM users WHERE role = 'operator';
        INSERT INTO bills (company_id, bill_id, type, source, payment_code,
            canonical_payment_code, due_date, amount_centavos, fine_centavos,
            daily_interest_centavos, payee_document)
        VALUES ('other', 'dashboard-3', 'boleto', 'typed', repeat('7', 47),
            repeat('7', 47), '2026-12-21', 100, 0, 0, '999');
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('other', 'foreign-payment', 'dashboard-3', 'demo-001', 'foreign-key',
            'terms', 100, 'boleto', 'web', 'PROCESSING');
        INSERT INTO ledger_entries VALUES
            ('foreign-funding', 'other', NULL, 'FUNDING', 1000, 1000, '2026-12-21 08:00-03'),
            ('foreign-hold', 'other', 'foreign-payment', 'HOLD', 100, 900, '2026-12-21 09:00-03'),
            ('extra', 'clara-demo', NULL, 'FUNDING', 9007199254740993, 9007199254750783,
             '2026-12-24 01:00+00');
    """)
    db.commit()
    app = _build_app(database_url, mobile=True)
    app.testing = True
    return app.test_client()


@pytest.mark.parametrize("role", ["operator", "approver", "admin"])
def test_workspace_views_and_decision_access(client: FlaskClient, role: str) -> None:
    headers = login(client, role)
    account = client.get(f"{API}/account")
    assert account.status_code == 200 and account.cache_control.no_store
    payload = account.get_json()
    workspace_id = payload.pop("workspace_id")
    parsed = UUID(workspace_id)
    assert parsed.hex == workspace_id and parsed.version == 5
    assert payload == {
        "posted_balance_centavos": "9007199254760993",
        "active_holds_centavos": "10210",
        "available_balance_centavos": "9007199254750783",
        "entries": [
            {
                "entry_id": "extra",
                "payment_id": None,
                "entry_type": "FUNDING",
                "amount_centavos": "9007199254740993",
                "created_at_sp": "2026-12-23T22:00:00-03:00",
            },
            {
                "entry_id": "dashboard-hold",
                "payment_id": "dashboard-3",
                "entry_type": "HOLD",
                "amount_centavos": "10210",
                "created_at_sp": "2026-12-23T10:15:00-03:00",
            },
            {
                "entry_id": "demo-funding",
                "payment_id": None,
                "entry_type": "FUNDING",
                "amount_centavos": "20000",
                "created_at_sp": "2026-12-21T08:00:00-03:00",
            },
        ],
    }
    overview = client.post(SEARCH, json={}, headers=headers)
    assert overview.status_code == 200 and overview.cache_control.no_store
    result = overview.get_json()
    rows = result.pop("payments")
    assert result == {
        "workspace_id": workspace_id,
        "schedule_enabled": False,
        "counts": {"overview": 7, "pending": 2, "drafts": 2},
        "sent_centavos": "19450",
        "pending_centavos": "14475",
        "pending_count": 2,
    }
    assert [row["payment_id"] for row in rows] == [
        f"dashboard-{n}" for n in (3, 4, 6, 5, 7, 8, 9)
    ]
    assert rows[0] == {
        "payment_id": "dashboard-3",
        "draft_id": "draft-dashboard-3",
        "requester_user_id": "demo-001",
        "designated_approver_id": "demo-002",
        "batch_id": None,
        "payee_name": "São Bento Logística",
        "payee_document": "00000000000004",
        "source": "upload",
        "rail": "boleto",
        "entry_channel": "web",
        "due_date": "2026-12-23",
        "amount_centavos": "10210",
        "status": "PROCESSING",
        "effective_settlement_date": "2026-12-23",
        "is_scheduled": False,
        "rejection_code": None,
        "schedule_paused": False,
        "has_quote": False,
    }
    assert all(row.keys() == rows[0].keys() for row in rows)
    assert rows[1]["status"] == "SCHEDULED" and rows[1]["is_scheduled"] is True
    assert rows[1]["effective_settlement_date"] == "2026-12-24"
    assert "key-dashboard-" not in overview.text
    home = client.post(DASHBOARD, json={}, headers=headers)
    assert home.status_code == 200 and home.cache_control.no_store
    fields = (
        "payment_id",
        "payee_name",
        "amount_centavos",
        "due_date",
        "status",
        "schedule_paused",
    )
    assert home.json == {
        "account": {
            "posted_balance_centavos": "9007199254760993",
            "active_holds_centavos": "10210",
            "available_balance_centavos": "9007199254750783",
        },
        "payments": {
            "counts": {"overview": 7, "pending": 2, "drafts": 2},
            "sent_centavos": "19450",
            "pending_centavos": "14475",
            "payments": [{key: row[key] for key in fields} for row in rows[:3]],
        },
    }
    approvals = client.get(f"{API}/approvals")
    assert approvals.status_code == (200 if role == "approver" else 403)
    assert approvals.is_json and approvals.cache_control.no_store
    if role == "approver":
        assert approvals.json["workspace_id"] == workspace_id
        assert [row["payment_id"] for row in approvals.json["approvals"]] == [
            "dashboard-6",
            "dashboard-7",
        ]
        review = client.get(f"{API}/payments/dashboard-6/approval").json
        assert (
            review["quote_id"],
            review["fine_centavos"],
            review["interest_centavos"],
        ) == (None, None, None)


def test_workspace_and_ingest_receipt_survive_relogin_and_app_rebuild(
    client: FlaskClient, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 12, 24, 15, tzinfo=UTC)
    client.application.config["QUOTE_CLOCK"] = lambda: now
    monkeypatch.setattr(demo, "randbelow", lambda _: 0)
    monkeypatch.setattr(boletos, "randbelow", Random(0).randrange)
    headers = login(client)
    workspace_id = client.get(f"{API}/account").json["workspace_id"]
    request_id = "e12a507b-3c57-47e3-95aa-9acedb2ca3ca"
    ingest = client.post(
        f"{API}/demo/ingest", json={"request_id": request_id}, headers=headers
    )
    assert ingest.status_code == 200
    assert ingest.json["draft_count"] == 5
    assert client.post(f"{API}/logout", headers=headers, json={}).status_code == 200
    login(client)
    assert client.get(f"{API}/account").json["workspace_id"] == workspace_id

    relaunched = _build_app(database_url, mobile=True).test_client()
    login(relaunched)
    assert relaunched.get(f"{API}/account").json["workspace_id"] == workspace_id
    assert relaunched.get(f"{API}/requests/{request_id}").json == {
        "request_id": request_id,
        "action": "ingest",
        "applied": True,
    }


def test_search_preserves_rejection_and_missing_settlement_date(
    client: FlaskClient, db: Connection
) -> None:
    db.execute("""
        UPDATE payments SET status='REJECTED', rejection_code='WRONG_PAYEE'
        WHERE payment_id='dashboard-6';
        UPDATE payments SET effective_settlement_date=NULL, is_scheduled=false
        WHERE payment_id='dashboard-8';
    """)
    db.commit()
    result = client.post(SEARCH, json={}, headers=login(client)).get_json()
    rows = {row["payment_id"]: row for row in result["payments"]}
    assert rows["dashboard-6"]["status"] == "REJECTED"
    assert rows["dashboard-6"]["rejection_code"] == "WRONG_PAYEE"
    assert rows["dashboard-8"]["effective_settlement_date"] is None


def test_dashboard_requires_login_csrf_and_empty_json(client: FlaskClient) -> None:
    token = client.get(f"{API}/session").json["csrf_token"]
    anonymous = client.post(DASHBOARD, json={}, headers={"X-CSRF-Token": token})
    assert anonymous.status_code == 401 and anonymous.cache_control.no_store
    headers = login(client)
    assert client.get(DASHBOARD).status_code == 405
    assert client.post(DASHBOARD, json={}).status_code == 403
    for response in (
        client.post(DASHBOARD, json={"q": "private-key"}, headers=headers),
        client.post(DASHBOARD, json=[], headers=headers),
        client.post(DASHBOARD, data="{}", headers=headers),
        client.post(f"{DASHBOARD}?tab=drafts", json={}, headers=headers),
    ):
        assert response.status_code == 400 and response.cache_control.no_store
        assert set(response.json) == {"error", "message"}
        assert "private-key" not in response.text


@pytest.mark.preflight
def test_dashboard_reads_balance_and_payments_from_one_snapshot(
    client: FlaskClient, db: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = login(client)
    balance = balances.balance

    def reserve_after_balance(conn: Connection, company_id: str) -> dict[str, int]:
        funds = balance(conn, company_id)
        # The fixture connection commits independently of the HTTP request.
        db.execute("""
            SET LOCAL lock_timeout = '2s';
            INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
                idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
            VALUES ('clara-demo', 'new-payment', 'bill-1', 'demo-001', 'new-key',
                'terms', 10001, 'boleto', 'web', 'PROCESSING');
            INSERT INTO ledger_entries VALUES ('new-hold', 'clara-demo', 'new-payment',
                'HOLD', 10001, 9007199254740782, '2026-12-24 09:00-03');
        """)
        db.commit()
        return funds

    with monkeypatch.context() as patch:
        patch.setattr(balances, "balance", reserve_after_balance)
        before = client.post(DASHBOARD, json={}, headers=headers).get_json()
    assert before["account"]["available_balance_centavos"] == "9007199254750783"
    assert before["payments"]["sent_centavos"] == "19450"
    assert before["payments"]["counts"]["overview"] == 7
    assert before["payments"]["payments"][0]["payment_id"] == "dashboard-3"

    after = client.post(DASHBOARD, json={}, headers=headers).get_json()
    assert after["account"]["available_balance_centavos"] == "9007199254740782"
    assert after["payments"]["sent_centavos"] == "29451"
    assert after["payments"]["counts"]["overview"] == 8
    assert after["payments"]["payments"][0]["payment_id"] == "new-payment"


def test_search_filters_rows_and_counts_but_not_totals(client: FlaskClient) -> None:
    headers = login(client)
    workspace_id = client.get(f"{API}/account").json["workspace_id"]
    for filters, ids, counts in (
        ({"tab": "pending"}, [6, 7], (7, 2, 2)),
        ({"q": "  sao bento  "}, [3], (1, 0, 0)),
        ({"status": "SCHEDULED"}, [4, 5], (2, 0, 0)),
        ({"due_from": "2026-12-30", "rail": "boleto"}, [8, 9], (2, 0, 2)),
        ({"due_to": "2026-12-24"}, [3, 4, 6], (3, 1, 0)),
        ({"tab": "drafts", "q": "Açu"}, [], (1, 1, 0)),
    ):
        response = client.post(SEARCH, json=filters, headers=headers)
        assert response.status_code == 200, filters
        result = response.get_json()
        assert [row["payment_id"] for row in result.pop("payments")] == [
            f"dashboard-{n}" for n in ids
        ], filters
        assert result == {
            "workspace_id": workspace_id,
            "schedule_enabled": False,
            "counts": dict(zip(("overview", "pending", "drafts"), counts, strict=True)),
            "sent_centavos": "19450",
            "pending_centavos": "14475",
            "pending_count": 2,
        }


def test_search_rejects_invalid_filters_and_non_json_inputs(
    client: FlaskClient,
) -> None:
    headers = login(client)
    for body in (
        {"tab": "all"},
        {"status": "SETTLED"},
        {"rail": "pix"},
        {"rail": "utility"},
        {"due_from": "20261224"},
        {"due_to": "2026-02-30"},
        {"due_from": "2026-12-24", "due_to": "2026-12-23"},
        {"q": "x" * 151},
        {"q": "a\x00b"},
        {"q": 123},
        {"idempotency_key": "private-key"},
        {"entry_channel": "mobile"},
        [],
    ):
        response = client.post(SEARCH, json=body, headers=headers)
        assert response.status_code == 400 and response.cache_control.no_store, body
        assert set(response.get_json()) == {"error", "message"}
        assert "private-key" not in response.text
    assert client.post(SEARCH, data={"q": "Açu"}, headers=headers).status_code == 400
    assert client.post(f"{SEARCH}?q=payee", json={}, headers=headers).status_code == 400


def test_foreign_membership_cannot_keep_session_active(
    client: FlaskClient, db: Connection
) -> None:
    headers = login(client)
    db.execute("""
        UPDATE users SET active = false WHERE company_id = 'clara-demo' AND role = 'operator'
    """)
    db.commit()
    assert client.post(SEARCH, json={}, headers=headers).status_code == 401
    assert client.get(f"{API}/account").status_code == 401
