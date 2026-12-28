from datetime import UTC, datetime
from functools import partial
from random import Random

import pytest
from flask.testing import FlaskClient
from psycopg import Connection

from payables import boletos, demo
from payables.app import _build_app
from payables.balances import balance
from payables.seed import seed
from tests.batches.test_atomicity import _compete
from tests.mobile_helpers import API, login
from tests.test_demo import COMPANY, CSRF, _sign_in

REQUEST = {"request_id": "e12a507b-3c57-47e3-95aa-9acedb2ca3ca"}
STATUS = f"{API}/requests/{REQUEST['request_id']}"
FUND = f"{API}/demo/fund"
INGEST = f"{API}/demo/ingest"


@pytest.fixture
def client(
    db: Connection, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> FlaskClient:
    seed(db)
    db.commit()
    monkeypatch.setattr(demo, "randbelow", lambda _: 0)
    app = _build_app(database_url, mobile=True)
    app.config.update(
        TESTING=True, QUOTE_CLOCK=lambda: datetime(2026, 12, 24, 15, tzinfo=UTC)
    )
    return app.test_client()


def test_ingest_creates_only_mobile_drafts_once(
    client: FlaskClient, db: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(boletos, "randbelow", Random(0).randrange)
    headers = login(client)
    forged = REQUEST | {"entry_channel": "web"}
    assert client.post(INGEST, json=forged, headers=headers).status_code == 400
    assert client.get(STATUS).status_code == 404
    applied = REQUEST | {"action": "ingest", "applied": True}
    first = client.post(INGEST, json=REQUEST, headers=headers)
    assert first.status_code == 200
    assert first.json == applied | {"draft_count": 5}
    assert client.get(STATUS).json == applied
    replay = client.post(INGEST, json=REQUEST, headers=headers)
    assert replay.status_code == 200
    assert replay.json == applied | {"already_applied": True}
    assert db.execute("""
        SELECT d.entry_channel, p.entry_channel, p.status, count(*)
        FROM payments p JOIN payment_drafts d USING (company_id, draft_id, payment_id)
        GROUP BY 1, 2, 3
    """).fetchall() == [("mobile", "mobile", "DRAFT", 5)]
    assert db.execute("""
        SELECT payload->>'entry_channel', count(*) FROM outbox_events
        WHERE event_name = 'ap_payment_draft_started' GROUP BY 1
    """).fetchall() == [("mobile", 5)]
    assert db.execute("SELECT count(*) FROM ledger_entries").fetchone() == (1,)
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()
    assert not db.execute("SELECT 1 FROM reconciliation_logs").fetchone()


@pytest.mark.preflight
def test_funding_recovers_by_owner_without_another_credit(
    client: FlaskClient, db: Connection
) -> None:
    headers = login(client)
    applied = REQUEST | {"action": "fund", "applied": True}
    first = client.post(FUND, json=REQUEST, headers=headers)
    assert first.status_code == 200
    assert first.json == applied | {"amount_centavos": "20000"}

    restarted = client.application.test_client()
    headers = login(restarted)
    recovered = restarted.get(STATUS)
    assert recovered.status_code == 200
    assert recovered.json == applied
    replay = restarted.post(FUND, json=REQUEST, headers=headers)
    assert replay.status_code == 200
    assert replay.json == applied | {"already_applied": True}
    altered = REQUEST | {"amount_centavos": "90000"}
    assert restarted.post(FUND, json=altered, headers=headers).status_code == 400
    assert restarted.post(INGEST, json=REQUEST, headers=headers).status_code == 409

    db.execute("""
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        SELECT company_id, 'other', 'other@clara.test', role, password_hash
        FROM users WHERE role = 'operator'
    """)
    db.commit()
    peer = client.application.test_client()
    headers = login(peer, email="other@clara.test")
    assert peer.get(STATUS).status_code == 404
    assert peer.post(FUND, json=REQUEST, headers=headers).status_code == 409
    assert restarted.get(STATUS).json == applied
    assert db.execute("""
        SELECT entry_id, entry_type, amount_centavos, available_balance_after_centavos
        FROM ledger_entries ORDER BY available_balance_after_centavos
    """).fetchall() == [
        ("demo-funding", "FUNDING", 20_000, 20_000),
        (f"demo:{REQUEST['request_id']}", "FUNDING", 20_000, 40_000),
    ]
    assert db.execute("""
        SELECT actor_user_id, action, accepted FROM boundary_audit_logs
        WHERE boundary = 'demo'
    """).fetchall() == [("demo-001", "fund", True)]
    assert not db.execute("SELECT 1 FROM payments").fetchone()
    assert not db.execute("SELECT 1 FROM outbox_events").fetchone()


@pytest.mark.parametrize("mobile_first", [True, False])
def test_web_and_mobile_share_one_funding_receipt_under_contention(
    client: FlaskClient,
    db: Connection,
    wait_for_blocked,
    mobile_first: bool,
) -> None:
    web = client.application.test_client()
    _sign_in(web)
    form = partial(web.post, "/demo/fund", data=CSRF | REQUEST)
    mobile = partial(client.post, FUND, json=REQUEST, headers=login(client))
    before = balance(db, COMPANY)["available_balance_centavos"]

    if mobile_first:
        api, page = _compete(db, wait_for_blocked, mobile, form)
        result = {"amount_centavos": "20000"}
    else:
        page, api = _compete(db, wait_for_blocked, form, mobile)
        result = {"already_applied": True}

    assert api.status_code == 200
    assert api.json == REQUEST | {"action": "fund", "applied": True} | result
    assert (page.status_code, page.location) == (303, "/account")
    account = web.get("/account")
    assert account.status_code == 200
    assert ("Already applied" in account.text) == mobile_first
    assert balance(db, COMPANY)["available_balance_centavos"] == before + 20_000
    key = f"demo:{REQUEST['request_id']}"
    assert db.execute("""
        SELECT entry_id, entry_type, amount_centavos FROM ledger_entries
        WHERE entry_id <> 'demo-funding'
    """).fetchall() == [(key, "FUNDING", 20_000)]
    assert db.execute("""
        SELECT audit_id, actor_user_id, action, accepted FROM boundary_audit_logs
        WHERE boundary = 'demo'
    """).fetchall() == [(key, "demo-001", "fund", True)]


@pytest.mark.parametrize("role", ["admin", "approver"])
def test_only_operators_may_change_demo_data_or_recover_receipts(
    client: FlaskClient, db: Connection, role: str
) -> None:
    headers = login(client, role)
    assert client.get(STATUS).status_code == 403
    for url in (INGEST, FUND):
        assert client.post(url, json=REQUEST, headers=headers).status_code == 403
    assert db.execute("SELECT count(*) FROM ledger_entries").fetchone() == (1,)
    assert not db.execute("SELECT 1 FROM payment_drafts").fetchone()
    assert not db.execute(
        "SELECT 1 FROM boundary_audit_logs WHERE boundary='demo'"
    ).fetchone()
