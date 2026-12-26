import pytest
from psycopg import Connection, errors


@pytest.fixture(autouse=True)
def workspace(db: Connection) -> None:
    db.execute("""
        INSERT INTO provider_calendar (business_date, is_business_day, business_open_time,
            business_close_time, boleto_cutoff_time, timezone)
        VALUES ('2026-06-01', true, '08:00', '18:00', '17:00', 'America/Sao_Paulo');
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        SELECT id, id, '00000000000000', 'retail', 'small', 1, 'none', false, 10000, 0
        FROM (VALUES ('a'), ('b')) AS tenants(id);
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        SELECT company_id, 'operator', 'operator@clara.test', 'operator', 'disabled' FROM companies;
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document, late_terms_verified)
        SELECT company_id, company_id, 'boleto', 'typed', repeat('1', 47), repeat('1', 47),
            '2026-06-01', 100, 0, 0, '00000000000000', true FROM companies;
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
        quote_centavos, is_recheck)
    VALUES (gen_random_uuid(), 'a', %s, %s, %s, %s, now(), '2026-06-01', '2026-06-01', false,
        'boleto', '00000000000000', '2026-06-01', 100, 0, 0, 0, 100, %s) RETURNING quote_id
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
            db.execute(MEMBER, (*owner, False))
    for owner in (
        ("a", None, None, None),
        ("a", "a", None, None),
        ("a", "a", "draft", "payment"),
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(MEMBER, (*owner, False))
    quote = db.execute(MEMBER, ("a", "a", "draft", None, False)).fetchone()
    with pytest.raises(errors.UniqueViolation), db.transaction():
        db.execute(MEMBER, ("a", "a", "another", None, False))
    with pytest.raises(errors.ForeignKeyViolation), db.transaction():
        db.execute("UPDATE payments SET review_quote_id = %s", quote)
    with pytest.raises(errors.ForeignKeyViolation), db.transaction():
        db.execute(
            """INSERT INTO payment_otp (company_id, payment_id, user_id, action, quote_id,
                   terms_hash, expires_at_sp)
               VALUES ('a', 'payment', 'operator', 'submit', %s, 'terms', now())""",
            quote,
        )


def test_rechecks_cannot_become_members_or_replace_reviewed_terms(
    db: Connection,
) -> None:
    owner = ("a", "a", "draft", None)
    original = db.execute(MEMBER, (*owner, False)).fetchone()
    db.execute(MEMBER, (*owner, True))
    latest = db.execute(MEMBER, (*owner, True)).fetchone()
    with pytest.raises(errors.ForeignKeyViolation), db.transaction():
        db.execute(MEMBER, ("a", "a", "another", None, True))

    # A payment and a batch can share the same textual id without sharing quotes.
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id, idempotency_key,
            payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('a', 'a', 'a', 'operator', 'key', 'terms', 100, 'boleto', 'web', 'DRAFT')
    """)
    solo = db.execute(MEMBER, ("a", None, None, "a", False)).fetchone()
    db.execute("UPDATE payments SET review_quote_id = %s", solo)
    with pytest.raises(errors.ForeignKeyViolation), db.transaction():
        db.execute("UPDATE payments SET review_quote_id = %s", original)
    for quote in (solo, latest):
        with pytest.raises(errors.ForeignKeyViolation), db.transaction():
            db.execute(
                "UPDATE payments SET batch_id = 'a', review_quote_id = %s", quote
            )
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute("UPDATE payments SET batch_id = 'a', review_quote_id = NULL")
    db.execute(
        """UPDATE payments SET batch_id = 'a', review_quote_id = %s, submitted_at_sp = now(),
               approval_rule_snapshot = 'none', authorized_terms_hash = 'member'""",
        original,
    )
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute("UPDATE payments SET idempotency_key = 'replacement'")
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute("UPDATE payments SET payload_hash = 'replacement'")
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute("DELETE FROM payments")


def test_weekly_submission_freezes_identity_and_completion(db: Connection) -> None:
    db.execute(MEMBER, ("a", "a", "draft", None, False))
    db.execute("""
        UPDATE payment_batches SET reviewed_terms_hash = 'review', total_centavos = 100
        WHERE company_id = 'a';
        UPDATE payment_batches SET authorized_terms_hash = 'review', submitted_at_sp = now(),
            payload_hash = 'submission', approval_rule_snapshot = 'none', status = 'PROCESSING',
            dispatched_at_sp = now() WHERE company_id = 'a'
    """)
    for change in (
        "payload_hash = 'replacement'",
        "batch_idempotency_key = 'replacement'",
        "item_count = 2",
        "reviewed_terms_hash = 'changed', authorized_terms_hash = 'changed'",
        "submitted_at_sp = NULL",
        "dispatched_at_sp = NULL",
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(f"UPDATE payment_batches SET {change} WHERE company_id = 'a'")
    db.execute("""
        UPDATE payment_batches SET completed_at_sp = now(), status = 'SETTLED',
            paid_count = 1, failed_count = 0, paid_centavos = 100 WHERE company_id = 'a'
    """)
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute("""
            UPDATE payment_batches SET status = 'FAILED', paid_count = 0, failed_count = 1,
                paid_centavos = 0 WHERE company_id = 'a'
        """)
