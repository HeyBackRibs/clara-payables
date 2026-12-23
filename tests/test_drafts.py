from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from psycopg import Connection

from payables.db import connect
from payables.drafts import DraftError, cancel, load, lookup, save, start
from payables.seed import seed

COMPANY = "clara-demo"
USER = "demo-001"
SEEDED = "00090000010000000000000000000018616670000010001"
NEW = "0" + "7" * 46
FIELDS = {
    "payee_name": "Gráfica Ipê",
    "payee_document": "00000000000004",
    "amount": "19,99",
    "due_date": "2026-12-24",
}


@pytest.fixture
def draft(db: Connection) -> str:
    seed(db)
    return start(db, COMPANY, USER)


def test_cancel_before_capture_creates_no_obligation(
    db: Connection, draft: str
) -> None:
    assert cancel(db, COMPANY, USER, draft) == {"draft_id": draft, "status": "CANCELED"}
    db.commit()
    with pytest.raises(DraftError, match="DRAFT_CLOSED"):
        lookup(db, COMPANY, USER, draft, NEW, "typed")
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
    assert db.execute("SELECT * FROM payments").fetchall() == []


def test_switch_source_and_reopen_seeded_principal(db: Connection, draft: str) -> None:
    assert lookup(db, COMPANY, USER, draft, NEW, "typed")["bill"] is None
    found = lookup(db, COMPANY, USER, draft, SEEDED, "upload")
    assert found == {
        "payment_code": SEEDED,
        "source": "upload",
        "bill": {
            "payee_name": "Papelaria Demo",
            "payee_document": "00000000000002",
            "amount_centavos": 10001,
            "due_date": "2026-12-21",
        },
    }
    with pytest.raises(DraftError, match="LOOKUP_REQUIRED"):
        save(db, COMPANY, USER, draft, NEW, FIELDS)
    with pytest.raises(DraftError, match="BILL_CONFLICT"):
        save(db, COMPANY, USER, draft, SEEDED, {"amount": "0,01"})
    details = {"expense_details": "Material de escritório"}
    saved = save(db, COMPANY, USER, draft, SEEDED, details)
    db.commit()
    assert saved["bill_id"] == "bill-1"
    opened = load(db, COMPANY, USER, draft)
    assert opened["source"] == "upload"
    assert opened["payment_code"] == SEEDED
    assert opened["expense_details"] == details["expense_details"]
    assert db.execute("""
        SELECT p.payment_id, p.draft_id, p.amount_centavos, b.source, d.source
        FROM payments p JOIN bills b USING (company_id, bill_id)
        JOIN payment_drafts d USING (company_id, payment_id, draft_id)
    """).fetchall() == [(saved["payment_id"], draft, 10001, "typed", "upload")]
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)


def test_new_bill_validation_and_replay_after_cancel(
    db: Connection, draft: str
) -> None:
    with pytest.raises(DraftError, match="LOOKUP_REQUIRED"):
        save(db, COMPANY, USER, draft, NEW, FIELDS)
    lookup(db, COMPANY, USER, draft, NEW, "typed")
    for amount in ("0", "-1", "1.001", "1e2", "92233720368547758.08"):
        with pytest.raises(DraftError, match="INVALID_AMOUNT"):
            save(db, COMPANY, USER, draft, NEW, {**FIELDS, "amount": amount})
    for document in ("123", "0" * 10 + "１", "0000000000000A"):
        with pytest.raises(DraftError, match="INVALID_PAYEE_DOCUMENT"):
            save(db, COMPANY, USER, draft, NEW, {**FIELDS, "payee_document": document})
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
    saved = save(db, COMPANY, USER, draft, NEW, FIELDS)
    db.commit()
    assert save(db, COMPANY, USER, draft, NEW, FIELDS) == saved
    with pytest.raises(DraftError, match="DRAFT_CONFLICT"):
        save(db, COMPANY, USER, draft, NEW, {**FIELDS, "expense_details": "changed"})
    assert db.execute("""
        SELECT p.payment_id, p.status, p.amount_centavos, b.amount_centavos
        FROM payments p JOIN bills b USING (company_id, bill_id)
    """).fetchall() == [(saved["payment_id"], "DRAFT", 1999, 1999)]
    cancel(db, COMPANY, USER, draft)
    db.commit()
    with pytest.raises(DraftError, match="DRAFT_CLOSED"):
        save(db, COMPANY, USER, draft, NEW, FIELDS)
    assert db.execute("SELECT payment_id, status FROM payments").fetchall() == [
        (saved["payment_id"], "CANCELED")
    ]


def test_draft_is_private_to_company_and_operator(db: Connection, draft: str) -> None:
    db.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        VALUES ('other', 'Other', '00000000000009', 'retail', 'small', 1, 'none', false, 0, 0);
        INSERT INTO users (company_id, user_id, email, role, password_hash) VALUES
            ('other', 'demo-001', 'other@example.test', 'operator', '!'),
            ('clara-demo', 'second', 'second@example.test', 'operator', '!');
    """)
    other = start(db, "other", USER)
    assert lookup(db, "other", USER, other, SEEDED, "typed")["bill"] is None
    lookup(db, COMPANY, USER, draft, SEEDED, "typed")
    actors = [(COMPANY, "second"), ("other", USER)]
    for company, user in actors:
        with pytest.raises(DraftError, match="DRAFT_NOT_FOUND"):
            lookup(db, company, user, draft, NEW, "upload")
        with pytest.raises(DraftError, match="DRAFT_NOT_FOUND"):
            save(db, company, user, draft, SEEDED, {})
    save(db, COMPANY, USER, draft, SEEDED, {})
    for company, user in actors:
        with pytest.raises(DraftError, match="DRAFT_NOT_FOUND"):
            load(db, company, user, draft)
        with pytest.raises(DraftError, match="DRAFT_NOT_FOUND"):
            cancel(db, company, user, draft)
    assert db.execute("SELECT status FROM payments").fetchall() == [("DRAFT",)]


def test_save_rolls_back_with_caller(db: Connection, draft: str) -> None:
    lookup(db, COMPANY, USER, draft, NEW, "upload")
    db.commit()
    save(db, COMPANY, USER, draft, NEW, FIELDS)
    db.rollback()
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
    assert db.execute("SELECT * FROM payments").fetchall() == []
    assert save(db, COMPANY, USER, draft, NEW, FIELDS)["status"] == "DRAFT"


def test_concurrent_sources_share_one_unsent_draft(
    db: Connection, draft: str, database_url: str
) -> None:
    uploaded = start(db, COMPANY, USER)
    assert uploaded != draft
    sources = {draft: "typed", uploaded: "upload"}
    for draft_id, source in sources.items():
        assert lookup(db, COMPANY, USER, draft_id, NEW, source)["bill"] is None
    db.commit()
    ready = Barrier(2, timeout=5)

    def compete(draft_id: str) -> str:
        with connect(database_url) as conn:
            conn.execute("SET LOCAL lock_timeout = '5s'")
            ready.wait()
            try:
                return save(conn, COMPANY, USER, draft_id, NEW, FIELDS)["draft_id"]
            except DraftError as exc:
                return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compete, sources))
    assert results in ([draft, "DUPLICATE_DRAFT"], ["DUPLICATE_DRAFT", uploaded])
    winner = draft if results[0] == draft else uploaded
    assert db.execute(
        "SELECT source FROM bills WHERE canonical_payment_code = %s", (NEW,)
    ).fetchall() == [(sources[winner],)]
    assert db.execute("""
        SELECT draft_id, status, submitted_at_sp, attempt_id, dispatch_state, canonical_payment_code
        FROM payments JOIN bills USING (company_id, bill_id)
    """).fetchall() == [(winner, "DRAFT", None, None, None, NEW)]
    assert db.execute("SELECT entry_type FROM ledger_entries").fetchall() == [
        ("FUNDING",)
    ]
    assert db.execute("SELECT * FROM adapter_acceptance").fetchall() == []
