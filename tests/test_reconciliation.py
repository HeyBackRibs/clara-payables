import csv
from hashlib import sha256
from io import StringIO

import pytest

from payables.app import create_app
from payables.reconciliation import _cell
from payables.seed import DEMO_USERS, seed
from tests import test_execution as execution

URL = "/account/reconciliation.csv"


@pytest.fixture
def client(db, database_url):
    seed(db)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    return app.test_client()


def _login(client, role="admin"):
    user_id, email = DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(company_id="clara-demo", user_id=user_id, email=email, role=role)


def test_only_admin_can_download(client):
    response = client.get(URL)
    assert (response.status_code, response.location) == (302, "/login")
    for role in ("operator", "approver"):
        _login(client, role)
        assert URL not in client.get("/account").text
        assert client.get(URL).status_code == 403
    _login(client)
    page = client.get("/account")
    assert URL in page.text and "Download reconciliation CSV" in page.text
    assert client.get(URL, query_string={"company_id": "other"}).status_code == 403
    assert client.get(URL, headers={"X-Company-Id": "other"}).status_code == 403


@pytest.mark.parametrize(
    "active,email", [(False, "admin@clara.test"), (True, "new@clara.test")]
)
def test_export_revalidates_admin_session(client, db, active, email):
    _login(client)
    db.execute(
        "UPDATE users SET active=%s, email=%s WHERE role='admin'", (active, email)
    )
    db.commit()
    response = client.get(URL)
    assert (response.status_code, response.location) == (302, "/login")


def test_header_only_when_all_observations_belong_to_another_company(client, db):
    db.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        VALUES ('other', 'Other', '12345678000195', 'retail', 'small', 1, 'none', false, 20000, 0);
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        VALUES ('other', 'demo-001', 'other@clara.test', 'operator', 'disabled');
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document)
        SELECT 'other', bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, 0, 0, payee_document FROM bills WHERE bill_id='bill-1';
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id, idempotency_key,
            payload_hash, amount_centavos, rail, entry_channel, status, attempt_id)
        VALUES ('other', 'foreign-payment', 'bill-1', 'demo-001', 'other-key', 'terms',
            10001, 'boleto', 'web', 'PROCESSING', 'foreign-attempt');
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id, attempt_id,
            idempotency_key, attempt_number, principal_centavos, fine_centavos, interest_centavos,
            status, created_at_sp)
        VALUES ('foreign-log', 'other', 'bill-1', 'foreign-payment', 'foreign-attempt',
            'other-key', 1, 10001, 0, 0, 'UNKNOWN_TIMEOUT', now());
    """)
    db.commit()
    _login(client)
    response = client.get(URL)
    assert response.status_code == 200 and response.cache_control.no_store
    assert response.mimetype == "text/csv"
    assert response.mimetype_params["charset"].lower() == "utf-8"
    assert (
        response.headers["Content-Disposition"]
        == "attachment; filename=reconciliation.csv"
    )
    (header,) = csv.reader(StringIO(response.text))
    assert "log_id" in header and "status" in header


@pytest.mark.parametrize(
    "failure,status,outcome",
    [
        (None, "CONFIRMED_PAID", "PAID"),
        ("INVALID_PAYEE_DATA", "DEFINITIVE_FAILED", "FAILED"),
    ],
)
def test_export_payment_history(client, db, failure, status, outcome):
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true,
            approval_rule='none', approver_user_id=NULL;
    """)
    db.commit()
    if failure:
        execution._outcome(db, failure)
    client.application.config["QUOTE_CLOCK"] = lambda: execution.NOW
    execution._sign_in(client, "operator")
    review = execution._review(client)
    pid = review["payment_id"]
    execution._post(
        client, f"/payments/{pid}/confirm", **execution._challenge(client, review)
    )

    _login(client)
    rows = list(csv.DictReader(StringIO(client.get(URL).text)))
    assert {row["payment_id"] for row in rows} == {pid}
    for row in rows:
        assert row["pricing_version"] == "2"
        assert row["due_date"] == row["effective_due_date"] == "2026-12-21"
        assert row["settlement_date"] == "2026-12-24"
        assert row["days_late"] == row["interest_days"] == "3"
        assert row["fine_ppm"] == row["daily_interest_ppm"] == ""
        assert row["nominal_fine_centavos"] == "200"
        assert row["daily_interest_centavos"] == "3"
    assert {(r["log_id"], r["bill_id"], r["attempt_id"]) for r in rows} == set(
        db.execute(
            "SELECT log_id, bill_id, attempt_id FROM reconciliation_logs WHERE payment_id=%s",
            (pid,),
        )
    )
    assert [
        (row["status"], row["provider_outcome"], row["rejection_code"]) for row in rows
    ] == [
        ("CLAIM_ACQUIRED", "", ""),
        ("DISPATCH_STARTED", "", ""),
        (status, outcome, failure or ""),
    ]


def _ref(value):
    return "ref:" + sha256(value.encode()).hexdigest()


@pytest.mark.parametrize(
    "column,value",
    [
        ("bill_id", "bill-1"),
        ("bill_id", "bill-2"),
        ("bill_id", "dashboard-9"),
        ("payment_id", "dashboard-3"),
        ("attempt_id", "attempt-dashboard-3"),
        ("log_id", "dashboard-claim"),
    ],
)
def test_seeded_ids_are_only_public_in_their_own_fields(column, value):
    assert _cell(column, value) == value
    assert _cell("batch_id", value) == _ref(value)


def test_export_preserves_each_observation_and_protects_text(client, db):
    db.execute("""
        INSERT INTO payment_batches (company_id, batch_id, batch_idempotency_key, payload_hash,
            week_start, effective_settlement_date, total_centavos, requester_user_id, status, item_count)
        VALUES ('clara-demo', 'batch', 'private-batch-key', 'terms', '2026-12-21', '2026-12-24',
            10210, 'demo-001', 'PROCESSING', 1);
        INSERT INTO payments (company_id, payment_id, bill_id, batch_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status,
            attempt_id, dispatch_state)
        VALUES ('clara-demo', 'p', 'bill-1', 'batch', 'demo-001', 'private-key', 'terms',
            10210, 'boleto', 'web', 'PROCESSING', 'attempt', 'DISPATCHING'),
            ('clara-demo', '+2', 'bill-2', NULL, 'demo-001', 'second-key', 'terms',
            9790, 'boleto', 'web', 'PROCESSING', '-1', 'RESERVED_UNSENT');
        INSERT INTO adapter_acceptance VALUES ('private-key', 'clara-demo', 'ACCEPTED', now(), now(), '{}');
        INSERT INTO reconciliation_logs (log_id, company_id, batch_id, bill_id, payment_id,
            attempt_id, idempotency_key, attempt_number, registry_quote_centavos, principal_centavos,
            fine_centavos, interest_centavos, status, provider_outcome, created_at_sp, settled_at_sp)
        SELECT id, 'clara-demo', 'batch', 'bill-1', 'p', 'attempt', 'private-key', 2,
            10210, 10001, 200, 9, status, outcome, '2026-12-24 15:00+00',
            CASE WHEN outcome='PAID' OR outcome='REVERSED' THEN TIMESTAMPTZ '2026-12-24 15:00+00' END
        FROM (VALUES ('z', 'UNKNOWN_TIMEOUT', 'REGISTRY_TIMEOUT'),
                     ('y', 'UNKNOWN_TIMEOUT', 'PROCESSING'),
                     ('b', 'CONFIRMED_PAID', 'PAID'),
                     ('a', 'REVERSED', 'REVERSED')) AS observations(id, status, outcome);
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id, attempt_id,
            idempotency_key, attempt_number, principal_centavos, fine_centavos, interest_centavos,
            status, rejection_code, created_at_sp, clearing_cogs_centavos)
        VALUES ('=1+1', 'clara-demo', 'bill-2', '+2', '-1', 'second-key', 1, 9790, 0, 0,
            'DEFINITIVE_FAILED', '00000000000002', '2026-12-24 15:01+00', 9007199254740993);
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id, attempt_id,
            idempotency_key, attempt_number, principal_centavos, fine_centavos, interest_centavos,
            status, rejection_code, provider_outcome, created_at_sp)
        SELECT id, 'clara-demo', 'bill-2', '+2', '-1', 'second-key', 1, 9790, 0, 0,
            'private status', '00090000010000000000000000000018616670000010001',
            '  @São,"x"', '2026-12-24 15:00:30+00'
        FROM (VALUES ('admin@clara.test'), ('00.000.000/0000-02'), ('CPF-123-456-789-09'),
                     ('00090000010000000000000000000018616670000010001'),
                     ('+55 (11) 99999-9999')) AS restricted(id);
    """)
    db.commit()
    _login(client)
    response = client.get(URL)
    assert response.status_code == 200
    assert client.get(URL).data == response.data
    rows = list(csv.DictReader(StringIO(response.text, newline="")))
    assert [(r["status"], r["provider_outcome"]) for r in rows] == [
        ("UNKNOWN_TIMEOUT", "PROCESSING"),
        ("UNKNOWN_TIMEOUT", "REGISTRY_TIMEOUT"),
        ("CONFIRMED_PAID", "PAID"),
        ("REVERSED", "REVERSED"),
        *([("OTHER", "OTHER")] * 5),
        ("DEFINITIVE_FAILED", ""),
    ]
    assert [r["log_id"] for r in rows[:4]] == [_ref(i) for i in ("y", "z", "b", "a")]
    assert len({r["log_id"] for r in rows[4:]}) == 6
    assert all(r["log_id"].startswith("ref:") for r in rows[4:])
    assert _ref("CPF-123-456-789-09") in {r["log_id"] for r in rows[4:]}
    assert rows[2] == {
        "log_id": _ref("b"),
        "batch_id": _ref("batch"),
        "bill_id": "bill-1",
        "payment_id": _ref("p"),
        "attempt_id": _ref("attempt"),
        "attempt_number": "2",
        "idempotency_fingerprint": sha256(b"private-key").hexdigest(),
        "registry_quote_centavos": "10210",
        "principal_centavos": "10001",
        "fine_centavos": "200",
        "interest_centavos": "9",
        "status": "CONFIRMED_PAID",
        "rejection_code": "",
        "provider_outcome": "PAID",
        "clearing_cogs_centavos": "",
        "created_at_sp": "2026-12-24T12:00:00-03:00",
        "settled_at_sp": "2026-12-24T12:00:00-03:00",
        "pricing_version": "",
        "due_date": "",
        "effective_due_date": "",
        "settlement_date": "",
        "days_late": "",
        "interest_days": "",
        "fine_ppm": "",
        "daily_interest_ppm": "",
        "nominal_fine_centavos": "",
        "daily_interest_centavos": "",
    }
    assert rows[0]["settled_at_sp"] == ""
    failed = rows[-1]
    assert failed["batch_id"] == failed["registry_quote_centavos"] == ""
    assert failed["clearing_cogs_centavos"] == "9007199254740993"
    assert {r["payment_id"] for r in rows[4:]} == {_ref("+2")}
    assert failed["attempt_id"] == _ref("-1")
    assert all(row["rejection_code"] == "OTHER" for row in rows[4:])
    for private in (
        "private-key",
        "second-key",
        "private-batch-key",
        "private status",
        "São",
        "00.000.000/0000-02",
        "CPF-123-456-789-09",
        "99999-9999",
        "@clara.test",
        "demo-001",
        "00000000000002",
        "Papelaria Demo",
        "00090000010000000000000000000018616670000010001",
    ):
        assert private not in response.text
