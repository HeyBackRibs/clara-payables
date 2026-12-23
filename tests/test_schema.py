import psycopg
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
        VALUES ('a', 'alice', 'alice@clara.test', 'operator', 'disabled'),
               ('b', 'bob', 'bob@clara.test', 'admin', 'disabled');
        INSERT INTO bills (company_id, bill_id, type, source, payment_code,
            canonical_payment_code, due_date, amount_centavos, fine_centavos,
            daily_interest_centavos, payee_document)
        SELECT company_id, 'bill', 'boleto', 'typed', '00.0 ' || repeat('1', 44),
            '000' || repeat('1', 44), '2026-06-01', 100, 0, 0, '00000000000000'
        FROM companies;
        INSERT INTO payment_batches (company_id, batch_id, batch_idempotency_key, payload_hash,
            week_start, effective_settlement_date, total_centavos, requester_user_id, status, item_count)
        VALUES ('a', 'batch', 'batch-key', 'terms', '2026-06-01', '2026-06-01', 100, 'alice', 'DRAFT', 1);
    """)


def rejects(
    db: Connection, error: type[psycopg.Error], query: str, *params: object
) -> None:
    with pytest.raises(error), db.transaction():
        db.execute(query, params)


PAYMENT = """
    INSERT INTO payments (company_id, payment_id, bill_id, batch_id, requester_user_id,
        idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status,
        attempt_id, supersedes_payment_id)
    VALUES (%s, %s, 'bill', %s, %s, %s, 'terms', 100, 'boleto', 'web', %s, %s, %s)
"""


def test_default_deny_and_active_company_approver(db: Connection) -> None:
    assert db.execute("""
        SELECT ap_payment_execution_enabled, ap_scheduled_payments_enabled FROM global_flags
    """).fetchall() == [(False, False)]
    assert db.execute("""
        SELECT ap_payment_execution_enabled, ap_scheduled_payments_enabled, ap_pix_rail_enabled
        FROM companies WHERE company_id = 'a'
    """).fetchone() == (False, False, False)
    policy = "UPDATE companies SET approval_rule = %s, approver_user_id = %s WHERE company_id = 'a'"
    rejects(db, errors.CheckViolation, policy, "two_approvers", None)
    rejects(db, errors.CheckViolation, policy, "one_approver", None)
    db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    rejects(db, errors.ForeignKeyViolation, policy, "one_approver", "bob")
    db.execute(policy, ("one_approver", "alice"))
    rejects(
        db,
        errors.ForeignKeyViolation,
        "UPDATE users SET active = false WHERE user_id = 'alice'",
    )


def test_same_bill_id_does_not_authorize_foreign_links(db: Connection) -> None:
    db.execute(PAYMENT, ("a", "p", "batch", "alice", "k", "FAILED", "attempt", None))
    for batch, actor, predecessor in [
        ("batch", "bob", None),
        (None, "alice", None),
        (None, "bob", "p"),
    ]:
        rejects(
            db,
            errors.ForeignKeyViolation,
            PAYMENT,
            "b",
            "q",
            batch,
            actor,
            "other",
            "DRAFT",
            None,
            predecessor,
        )
    rejects(
        db,
        errors.ForeignKeyViolation,
        """
        INSERT INTO ledger_entries VALUES ('foreign', 'b', 'p', 'HOLD', 100, 0, now())
    """,
    )
    rejects(
        db,
        errors.ForeignKeyViolation,
        "UPDATE payments SET approved_by_user_id = 'bob'",
    )
    db.execute("""
        INSERT INTO invoices VALUES ('a', 'invoice', '00000000000000', 'Supplier', '1', '2026-05-01', 100);
        INSERT INTO installments VALUES ('a', 'part', 'invoice', 1, '2026-06-01', 100);
    """)
    rejects(
        db,
        errors.ForeignKeyViolation,
        """
        INSERT INTO installments VALUES ('b', 'part', 'invoice', 1, '2026-06-01', 100)
    """,
    )
    rejects(
        db,
        errors.ForeignKeyViolation,
        """
        UPDATE bills SET installment_id = 'part' WHERE company_id = 'b'
    """,
    )


def test_boleto_identity_and_excluded_rails(db: Connection) -> None:
    insert = """
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document)
        VALUES ('a', 'upload', %s, 'upload', %s, %s, '2026-06-01', 100, 0, 0, '00000000000000')
    """
    code = "000" + "1" * 44
    rejects(db, errors.UniqueViolation, insert, "boleto", code, code)
    other = "2" * 47
    for rail in ("utility_bill", "pix"):
        rejects(db, errors.CheckViolation, insert, rail, other, other)
    for raw in (other + "0", other[:-1], "X" + other[1:]):
        rejects(db, errors.CheckViolation, insert, "boleto", raw, raw)
    rejects(db, errors.CheckViolation, insert, "boleto", other + "0", other)
    rejects(
        db,
        errors.CheckViolation,
        """
        UPDATE bills SET payment_code = %s, canonical_payment_code = %s WHERE company_id = 'a'
    """,
        other,
        other,
    )
    db.execute(PAYMENT, ("a", "p", "batch", "alice", "key", "DRAFT", None, None))
    rejects(db, errors.CheckViolation, "UPDATE payments SET rail = 'pix'")
    rejects(db, errors.CheckViolation, "UPDATE payments SET entry_channel = 'mobile'")


def test_claim_survives_retry_wait_and_settlement_but_not_failure(
    db: Connection,
) -> None:
    db.execute(PAYMENT, ("a", "p", None, "alice", "key", "PROCESSING", "first", None))
    member = ("a", "q", "batch", "alice", "other", "PROCESSING", "second", "p")
    rejects(db, errors.UniqueViolation, PAYMENT, *member)
    db.execute("UPDATE payments SET status = 'RETRY_SCHEDULED' WHERE payment_id = 'p'")
    rejects(db, errors.UniqueViolation, PAYMENT, *member)
    db.execute("UPDATE payments SET status = 'FAILED' WHERE payment_id = 'p'")
    db.execute(PAYMENT, member)
    db.execute(
        "UPDATE payments SET status = 'PAID', settled_at_sp = now() WHERE payment_id = 'q'"
    )
    rejects(
        db,
        errors.UniqueViolation,
        PAYMENT,
        "a",
        "r",
        None,
        "alice",
        "third",
        "PROCESSING",
        "third",
        None,
    )
    rejects(
        db,
        errors.UniqueViolation,
        PAYMENT,
        "b",
        "s",
        None,
        "bob",
        "key",
        "DRAFT",
        None,
        None,
    )
    rejects(
        db,
        errors.UniqueViolation,
        """
        INSERT INTO payment_batches (company_id, batch_id, batch_idempotency_key, payload_hash,
            week_start, effective_settlement_date, total_centavos, requester_user_id, status, item_count)
        VALUES ('b', 'other', 'batch-key', 'different', '2026-06-01', '2026-06-01', 200, 'bob', 'DRAFT', 1)
    """,
    )


def test_ledger_exact_money_and_single_hold_resolution(db: Connection) -> None:
    db.execute(PAYMENT, ("a", "p", None, "alice", "key", "PROCESSING", "attempt", None))
    movement = "INSERT INTO ledger_entries VALUES (%s, 'a', %s, %s, %s, 0, now())"
    amount = 9_007_199_254_740_993
    db.execute(movement, ("fund", None, "FUNDING", amount))
    assert db.execute("SELECT amount_centavos FROM ledger_entries").fetchone() == (
        amount,
    )
    rejects(db, errors.CheckViolation, movement, "bad", None, "HOLD", 100)
    rejects(db, errors.CheckViolation, movement, "bad", "p", "FUNDING", 100)
    rejects(db, errors.CheckViolation, movement, "bad", "p", "HOLD", -1)
    db.execute(movement, ("hold", "p", "HOLD", 100))
    rejects(db, errors.UniqueViolation, movement, "dup", "p", "HOLD", 100)
    db.execute(movement, ("debit", "p", "DEBIT", 100))
    rejects(db, errors.UniqueViolation, movement, "release", "p", "RELEASE", 100)
    rejects(db, errors.CheckViolation, "UPDATE ledger_entries SET amount_centavos = 1")
    rejects(db, errors.CheckViolation, "DELETE FROM ledger_entries")


def test_append_only_evidence_and_adapter_fence(db: Connection) -> None:
    db.execute(
        PAYMENT, ("a", "p", "batch", "alice", "key", "PROCESSING", "attempt", None)
    )
    log = """
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id, batch_id,
            attempt_id, idempotency_key, attempt_number, principal_centavos, fine_centavos,
            interest_centavos, status, created_at_sp)
        VALUES ('log', 'a', 'bill', 'p', %s, 'attempt', 'key', 1, 100, 0, 0, 'CLAIM_ACQUIRED', now())
    """
    rejects(db, errors.ForeignKeyViolation, log, None)
    db.execute(log, ("batch",))
    db.execute("""
        INSERT INTO approval_policy_audit_logs VALUES ('audit', 'b', 'bob', 'none',
            'one_approver', NULL, 'bob', now());
        INSERT INTO boundary_audit_logs (audit_id, company_id, boundary, decided_at_sp,
            rail_classification, accepted, rejection_code, action)
        VALUES ('boundary', 'a', 'capture', now(), 'utility_bill', false, 'UNSUPPORTED_UTILITY_BILL', 'upload');
        INSERT INTO adapter_acceptance (idempotency_key, company_id, decision, decided_at_sp)
        VALUES ('key', 'a', 'FENCED_UNSENT', now());
    """)
    rejects(
        db,
        errors.UniqueViolation,
        """
        INSERT INTO adapter_acceptance VALUES ('key', 'a', 'ACCEPTED', now(), now(), '{}')
    """,
    )
    rejects(db, errors.CheckViolation, "DELETE FROM adapter_acceptance")
    rejects(
        db,
        errors.CheckViolation,
        "UPDATE reconciliation_logs SET status = 'CONFIRMED_PAID'",
    )
    rejects(db, errors.CheckViolation, "DELETE FROM approval_policy_audit_logs")
    rejects(db, errors.CheckViolation, "TRUNCATE boundary_audit_logs")
