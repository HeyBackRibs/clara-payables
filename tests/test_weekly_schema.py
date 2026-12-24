import pytest
from psycopg import Connection, errors


@pytest.fixture(autouse=True)
def workspace(db: Connection) -> None:
    db.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        SELECT id, id, '00000000000000', 'retail', 'small', 1, 'none', false, 10000, 0
        FROM (VALUES ('a'), ('b')) AS tenants(id);
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        SELECT company_id, 'operator', 'operator@clara.test', 'operator', 'disabled' FROM companies;
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document)
        SELECT company_id, company_id, 'boleto', 'typed', repeat('1', 47), repeat('1', 47),
            '2026-06-01', 100, 0, 0, '00000000000000' FROM companies;
        INSERT INTO payment_batches (company_id, batch_id, batch_idempotency_key, payload_hash,
            week_start, requested_date, effective_settlement_date, requester_user_id, status,
            item_count, request_id)
        SELECT company_id, company_id, company_id, 'selection', '2026-06-01', '2026-06-01',
            '2026-06-01', 'operator', 'DRAFT', 1, 'bc81ff42-bd54-4a29-aef8-035484939854'::uuid
        FROM companies;
    """)


def test_incomplete_review_cannot_advance_or_lose_request_identity(
    db: Connection,
) -> None:
    for change in (
        "status = 'PENDING_APPROVAL'",
        "total_centavos = 100",
        "reviewed_terms_hash = 'terms'",
        "request_id = NULL, requested_date = NULL",
        "total_centavos = 0, reviewed_terms_hash = 'terms'",
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(f"UPDATE payment_batches SET {change} WHERE company_id = 'a'")
    replacement = """
        INSERT INTO payment_batches (company_id, batch_id, batch_idempotency_key, payload_hash,
            week_start, requested_date, effective_settlement_date, requester_user_id, status,
            item_count, request_id)
        VALUES ('a', 'new', 'new', 'selection', '2026-06-01', '2026-06-01', '2026-06-01',
            'operator', 'DRAFT', 1, %s)
    """
    request = ("99405549-2e2b-4c71-bbe5-84dba0e3d7ef",)
    with pytest.raises(errors.UniqueViolation), db.transaction():
        db.execute(replacement, request)
    db.execute("UPDATE payment_batches SET status = 'CANCELED' WHERE company_id = 'a'")
    with pytest.raises(errors.UniqueViolation), db.transaction():
        db.execute(replacement, ("bc81ff42-bd54-4a29-aef8-035484939854",))
    db.execute(replacement, request)


MEMBER = """
    INSERT INTO registry_quotes (quote_id, company_id, bill_id, batch_id, draft_id, payment_id,
        quoted_at_sp, requested_date, settlement_date, is_scheduled, rail, payee_document,
        due_date, principal_centavos, fine_centavos, daily_interest_centavos, interest_centavos,
        quote_centavos)
    VALUES (gen_random_uuid(), 'a', %s, %s, %s, %s, now(), '2026-06-01', '2026-06-01', false,
        'boleto', '00000000000000', '2026-06-01', 100, 0, 0, 0, 100) RETURNING quote_id
"""


def test_quote_requires_one_tenant_scoped_owner(db: Connection) -> None:
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id, idempotency_key,
            payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('a', 'payment', 'a', 'operator', 'key', 'terms', 100, 'boleto', 'web', 'DRAFT');
        INSERT INTO payment_batches (company_id, batch_id, batch_idempotency_key, payload_hash,
            week_start, effective_settlement_date, total_centavos, requester_user_id, status, item_count)
        VALUES ('a', 'legacy', 'legacy', 'terms', '2026-06-01', '2026-06-01', 100, 'operator', 'DRAFT', 1);
    """)
    for owner in (
        ("b", "a", "draft", None),
        ("a", "b", "draft", None),
        ("a", "legacy", "draft", None),
        ("a", None, None, "missing"),
    ):
        with pytest.raises(errors.ForeignKeyViolation), db.transaction():
            db.execute(MEMBER, owner)
    for owner in (
        ("a", None, None, None),
        ("a", "a", None, None),
        ("a", "a", "draft", "payment"),
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(MEMBER, owner)
    quote = db.execute(MEMBER, ("a", "a", "draft", None)).fetchone()
    with pytest.raises(errors.UniqueViolation), db.transaction():
        db.execute(MEMBER, ("a", "a", "another", None))
    with pytest.raises(errors.ForeignKeyViolation), db.transaction():
        db.execute("UPDATE payments SET review_quote_id = %s", quote)
    with pytest.raises(errors.ForeignKeyViolation), db.transaction():
        db.execute(
            """INSERT INTO payment_otp (company_id, payment_id, user_id, action, quote_id,
                   terms_hash, expires_at_sp)
               VALUES ('a', 'payment', 'operator', 'submit', %s, 'terms', now())""",
            quote,
        )
