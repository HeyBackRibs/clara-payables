from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from psycopg import Connection

from payables.db import connect
from payables.drafts import DraftError, cancel, load, lookup, save, start
from payables.seed import seed

COMPANY = "clara-demo"
USER = "demo-001"
SEEDED = "00090000010000000000000000000018616670000010001"
NEW = "00190000330000000000000000000000116700000001999"
VARIABLE = "00190000330000000000000000000000900000000000000"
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
    with pytest.raises(DraftError, match="DRAFT_NOT_SAVED"):
        cancel(db, COMPANY, USER, draft, saved=True)
    discarded = cancel(db, COMPANY, USER, draft, saved=False)
    assert discarded == {
        "draft_id": draft,
        "status": "CANCELED",
        "payment_id": None,
    }
    db.commit()
    assert cancel(db, COMPANY, USER, draft, saved=False) == discarded
    with pytest.raises(DraftError, match="DRAFT_NOT_SAVED"):
        cancel(db, COMPANY, USER, draft, saved=True)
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
    for name in ("Gráfica\rIpê", "Gráfica\nIpê"):
        with pytest.raises(DraftError, match="INVALID_PAYEE_NAME"):
            save(db, COMPANY, USER, draft, NEW, {**FIELDS, "payee_name": name})
    for document in (
        "123",
        "0" * 10 + "１",
        "0000000000000A",
        "123456789A0",
        "123.456.78A-00",
        "12ABC34501DEA5",
        "12.ABC.345/01DE-3X",
        "12.ABC.345-01DE/35",
        "12ABC34501Dı35",
        "12ABC34501DE３5",
    ):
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
    canceled = cancel(db, COMPANY, USER, draft, saved=True)
    assert canceled == {
        "draft_id": draft,
        "status": "CANCELED",
        "payment_id": saved["payment_id"],
    }
    db.commit()
    version = db.execute("SELECT xmin FROM payments").fetchone()
    assert cancel(db, COMPANY, USER, draft, saved=True) == canceled
    assert db.execute("SELECT xmin FROM payments").fetchone() == version
    with pytest.raises(DraftError, match="DRAFT_SAVED"):
        cancel(db, COMPANY, USER, draft, saved=False)
    with pytest.raises(DraftError, match="DRAFT_CLOSED"):
        load(db, COMPANY, USER, draft)
    with pytest.raises(DraftError, match="DRAFT_CLOSED"):
        save(db, COMPANY, USER, draft, NEW, FIELDS)
    assert db.execute("SELECT payment_id, status FROM payments").fetchall() == [
        (saved["payment_id"], "CANCELED")
    ]
    replacement = start(db, COMPANY, USER)
    lookup(db, COMPANY, USER, replacement, NEW, "upload")
    assert save(db, COMPANY, USER, replacement, NEW, {})["bill_id"] == saved["bill_id"]


def test_cancel_replay_requires_canceled_payment(db: Connection, draft: str) -> None:
    lookup(db, COMPANY, USER, draft, SEEDED, "typed")
    save(db, COMPANY, USER, draft, SEEDED, {})
    db.execute(
        "UPDATE payment_drafts SET status = 'CANCELED' WHERE draft_id = %s", (draft,)
    )
    with pytest.raises(DraftError, match="DRAFT_CLOSED"):
        cancel(db, COMPANY, USER, draft, saved=True)
    assert db.execute("SELECT status FROM payments").fetchone() == ("DRAFT",)


@pytest.mark.parametrize(
    ("document", "canonical"),
    [
        ("12.abc.345/01de-35", "12ABC34501DE35"),
        ("12ABC34501DE35", "12ABC34501DE35"),
        ("12.345.678/0001-90", "12345678000190"),
        ("123.456.789-00", "12345678900"),
    ],
)
def test_payee_document_normalization(
    db: Connection, draft: str, document: str, canonical: str
) -> None:
    lookup(db, COMPANY, USER, draft, NEW, "typed")
    saved = save(db, COMPANY, USER, draft, NEW, {**FIELDS, "payee_document": document})
    assert load(db, COMPANY, USER, draft)["bill"]["payee_document"] == canonical
    assert save(db, COMPANY, USER, draft, NEW, {"payee_document": canonical}) == saved


@pytest.mark.parametrize(
    ("stored", "equivalent"),
    [
        ("00000000000002", "00000000000002"),
        ("123.456.789-00", "12345678900"),
        ("12345678900", "123.456.789-00"),
        ("12.345.678/0001-90", "12345678000190"),
        ("12.aBc.345/01De-35", "12ABC34501DE35"),
    ],
)
def test_stored_payee_document_round_trip(
    db: Connection, draft: str, stored: str, equivalent: str
) -> None:
    db.execute(
        "UPDATE bills SET payee_document = %s WHERE bill_id = 'bill-1'", (stored,)
    )
    bill = lookup(db, COMPANY, USER, draft, SEEDED, "typed")["bill"]
    fields = {
        "payee_name": bill["payee_name"],
        "payee_document": bill["payee_document"],
        "due_date": bill["due_date"],
        "amount": "100,01",
    }
    different = {"payee_document": "12345678901"}
    with pytest.raises(DraftError, match="BILL_CONFLICT"):
        save(db, COMPANY, USER, draft, SEEDED, different)
    saved = save(db, COMPANY, USER, draft, SEEDED, fields)
    db.commit()
    replay = save(db, COMPANY, USER, draft, SEEDED, {"payee_document": equivalent})
    assert replay == saved
    with pytest.raises(DraftError, match="DRAFT_CONFLICT"):
        save(db, COMPANY, USER, draft, SEEDED, different)
    assert db.execute(
        "SELECT payee_document FROM bills WHERE bill_id = 'bill-1'"
    ).fetchone() == (stored,)


def test_recapture_legacy_multiline_name(db: Connection, draft: str) -> None:
    lookup(db, COMPANY, USER, draft, NEW, "typed")
    saved = save(db, COMPANY, USER, draft, NEW, FIELDS)
    cancel(db, COMPANY, USER, draft, saved=True)
    db.execute(
        "UPDATE bills SET payee_name = %s WHERE bill_id = %s",
        ("Gráfica\nIpê", saved["bill_id"]),
    )
    replacement = start(db, COMPANY, USER)
    lookup(db, COMPANY, USER, replacement, NEW, "upload")
    assert save(db, COMPANY, USER, replacement, NEW, {})["bill_id"] == saved["bill_id"]
    assert load(db, COMPANY, USER, replacement)["bill"]["payee_name"] == "Gráfica\nIpê"


@pytest.mark.preflight
@pytest.mark.parametrize("source", ["typed", "upload"])
def test_manual_terms_must_match_encoded_values(
    db: Connection, draft: str, source: str
) -> None:
    lookup(db, COMPANY, USER, draft, NEW, source)
    with pytest.raises(DraftError, match="AMOUNT_MISMATCH"):
        save(db, COMPANY, USER, draft, NEW, {**FIELDS, "amount": "20,00"})
    with pytest.raises(DraftError, match="DUE_DATE_MISMATCH"):
        save(db, COMPANY, USER, draft, NEW, {**FIELDS, "due_date": "2026-12-25"})
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
    lookup(db, COMPANY, USER, draft, VARIABLE, source)
    save(db, COMPANY, USER, draft, VARIABLE, FIELDS)
    bill = load(db, COMPANY, USER, draft)["bill"]
    assert (bill["amount_centavos"], bill["due_date"]) == (1999, "2026-12-24")


@pytest.mark.parametrize(
    ("principal", "due_date"), [(2000, "2026-12-24"), (1999, "2026-12-25")]
)
def test_stored_terms_must_match_encoded_values(
    db: Connection, draft: str, principal: int, due_date: str
) -> None:
    assert lookup(db, COMPANY, USER, draft, NEW, "typed")["bill"] is None
    db.execute(
        """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
                   canonical_payment_code, payee_name, payee_document, amount_centavos,
                   due_date, fine_centavos, daily_interest_centavos)
           VALUES (%s, 'conflict', 'boleto', 'upload', %s, %s, 'Gráfica Ipê',
                   '00000000000004', %s, %s, 0, 0)""",
        (COMPANY, NEW, NEW, principal, due_date),
    )
    db.commit()
    versions = """
        SELECT bill_id, xmin FROM bills
        UNION ALL SELECT draft_id, xmin FROM payment_drafts
        ORDER BY 1
    """
    before = db.execute(versions).fetchall()
    with pytest.raises(DraftError, match="BILL_RECONCILIATION_REQUIRED"):
        lookup(db, COMPANY, USER, draft, NEW, "upload")
    with pytest.raises(DraftError, match="BILL_RECONCILIATION_REQUIRED"):
        save(db, COMPANY, USER, draft, NEW, {})
    assert db.execute(versions).fetchall() == before
    assert db.execute("SELECT * FROM payments").fetchall() == []


def test_previous_cycle_date_is_saved_as_printed(db: Connection, draft: str) -> None:
    lookup(db, COMPANY, USER, draft, NEW, "typed")
    save(db, COMPANY, USER, draft, NEW, {**FIELDS, "due_date": "2002-05-04"})
    assert load(db, COMPANY, USER, draft)["bill"]["due_date"] == "2002-05-04"


@pytest.mark.parametrize("status", ["DRAFT", "PROCESSING"])
@pytest.mark.parametrize("coexisting", [False, True])
def test_corrected_code_requires_reconciliation(
    db: Connection, draft: str, status: str, coexisting: bool
) -> None:
    legacy = "00090000010000000000000000000083116760000015990"
    corrected = "00090000010000000000000000000083416760000015990"
    lookup(db, COMPANY, USER, draft, corrected, "typed")
    db.commit()
    codes = {"dashboard-8": legacy}
    if coexisting:
        codes["corrected"] = corrected
    for bill_id, code in codes.items():
        db.execute(
            """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
                       canonical_payment_code, payee_name, payee_document, amount_centavos,
                       due_date, fine_centavos, daily_interest_centavos)
               VALUES ('clara-demo', %s, 'boleto', 'upload', %s, %s, 'Oficina Vila Mariana',
                       '00000000000009', 15990, '2026-12-30', 0, 0)""",
            (bill_id, code, code),
        )
    db.execute(
        """INSERT INTO payments (company_id, payment_id, bill_id, draft_id, idempotency_key,
                   payload_hash, requester_user_id, amount_centavos, rail, entry_channel, status)
           VALUES ('clara-demo', 'dashboard-8', 'dashboard-8', 'draft-dashboard-8', 'key',
                   'hash', 'demo-001', 15990, 'boleto', 'web', %s)""",
        (status,),
    )
    db.commit()
    with pytest.raises(DraftError, match="BILL_RECONCILIATION_REQUIRED"):
        lookup(db, COMPANY, USER, draft, corrected, "upload")
    with pytest.raises(DraftError, match="BILL_RECONCILIATION_REQUIRED"):
        save(db, COMPANY, USER, draft, corrected, {})
    assert db.execute(
        "SELECT source, payment_id FROM payment_drafts WHERE draft_id = %s", (draft,)
    ).fetchone() == ("typed", None)
    assert db.execute(
        "SELECT payment_id, bill_id, status FROM payments"
    ).fetchall() == [("dashboard-8", "dashboard-8", status)]
    assert (
        dict(
            db.execute(
                "SELECT bill_id, canonical_payment_code FROM bills WHERE amount_centavos = 15990"
            ).fetchall()
        )
        == codes
    )


@pytest.mark.parametrize(
    "state",
    [
        "PENDING_APPROVAL",
        "SCHEDULED",
        "PROCESSING",
        "RETRY_SCHEDULED",
        "PAID",
        "REVERSED",
        "DEBIT",
        "EXTERNAL",
    ],
)
def test_bill_availability_is_rechecked_at_save(
    db: Connection, draft: str, state: str
) -> None:
    lookup(db, COMPANY, USER, draft, SEEDED, "typed")
    db.commit()
    if state == "EXTERNAL":
        db.execute("""
            INSERT INTO bill_external_settlements
            VALUES ('s', 'clara-demo', 'bill-1', 'other_bank', 'registry_quote', now(), now())
        """)
    else:
        status = {"DEBIT": "FAILED", "REVERSED": "PAID"}.get(state, state)
        db.execute(
            """INSERT INTO payments (company_id, payment_id, bill_id, idempotency_key,
                       payload_hash, requester_user_id, amount_centavos, rail, entry_channel,
                       status, settled_at_sp)
               VALUES ('clara-demo', 'p', 'bill-1', 'key', 'hash', 'demo-001', 10001,
                       'boleto', 'web', %s, CASE WHEN %s THEN now() END)""",
            (status, status == "PAID"),
        )
        if state in ("DEBIT", "REVERSED"):
            # Debits posted before migration 016 can lack a hold and still block reuse.
            db.execute("""
                ALTER TABLE ledger_entries DISABLE TRIGGER require_hold_evidence;
                INSERT INTO ledger_entries
                VALUES ('d', 'clara-demo', 'p', 'DEBIT', 10001, 9999, now());
                ALTER TABLE ledger_entries ENABLE TRIGGER require_hold_evidence;
            """)
        if state == "REVERSED":
            db.execute("""
                INSERT INTO ledger_entries
                VALUES ('r', 'clara-demo', 'p', 'REVERSAL', 10001, 20000, now());
                UPDATE payments SET status = 'REVERSED' WHERE payment_id = 'p'
            """)
    db.commit()
    with pytest.raises(DraftError, match="BILL_UNAVAILABLE"):
        save(db, COMPANY, USER, draft, SEEDED, {})
    with pytest.raises(DraftError, match="BILL_UNAVAILABLE"):
        lookup(db, COMPANY, USER, draft, SEEDED, "upload")
    assert not db.execute("SELECT FROM payments WHERE status = 'DRAFT'").fetchall()


def test_cancel_legacy_dashboard_drafts_preserves_identity(db: Connection) -> None:
    seed(db)
    db.commit()
    sample = (Path(__file__).resolve().parents[1] / "fixtures/dashboard.sql").read_text(
        encoding="utf-8"
    )
    db.execute(sample)
    db.commit()
    for payment, source in (("dashboard-8", "upload"), ("dashboard-9", "typed")):
        draft = f"draft-{payment}"
        opened = load(db, COMPANY, USER, draft)
        assert (opened["payment_id"], opened["source"]) == (payment, source)
        assert cancel(db, COMPANY, USER, draft, saved=True)["payment_id"] == payment
        assert db.execute(
            """SELECT p.status, d.status, d.source, d.canonical_payment_code
               FROM payment_drafts d JOIN payments p
                 USING (company_id, requester_user_id, draft_id, payment_id)
               WHERE d.company_id = %s AND d.requester_user_id = %s
                 AND d.draft_id = %s AND d.payment_id = %s""",
            (COMPANY, USER, draft, payment),
        ).fetchone() == ("CANCELED", "CANCELED", source, opened["payment_code"])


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
            cancel(db, company, user, draft, saved=True)
    assert db.execute("SELECT status FROM payments").fetchall() == [("DRAFT",)]
    cancel(db, COMPANY, USER, draft, saved=True)
    for company, user in actors:
        with pytest.raises(DraftError, match="DRAFT_NOT_FOUND"):
            cancel(db, company, user, draft, saved=True)


def test_save_rolls_back_with_caller(db: Connection, draft: str) -> None:
    lookup(db, COMPANY, USER, draft, NEW, "upload")
    db.commit()
    save(db, COMPANY, USER, draft, NEW, FIELDS)
    db.rollback()
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
    assert db.execute("SELECT * FROM payments").fetchall() == []
    assert save(db, COMPANY, USER, draft, NEW, FIELDS)["status"] == "DRAFT"


def test_discard_cannot_cancel_a_concurrent_save(
    db: Connection, draft: str, database_url: str
) -> None:
    lookup(db, COMPANY, USER, draft, NEW, "typed")
    db.commit()
    saved = save(db, COMPANY, USER, draft, NEW, FIELDS)
    ready = Barrier(2, timeout=5)

    def discard() -> None:
        with connect(database_url) as conn:
            conn.execute("SET LOCAL lock_timeout = '5s'")
            ready.wait()
            cancel(conn, COMPANY, USER, draft, saved=False)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(discard)
        ready.wait()
        db.commit()
        with pytest.raises(DraftError, match="DRAFT_SAVED"):
            pending.result()
    assert load(db, COMPANY, USER, draft)["payment_id"] == saved["payment_id"]


@pytest.mark.preflight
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
