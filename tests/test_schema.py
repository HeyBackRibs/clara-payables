import psycopg
import pytest
from psycopg import Connection, errors

from payables.balances import balance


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
        "UPDATE payments SET approved_by_user_id = 'bob', approved_at_sp = now()",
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


def test_approval_evidence_requires_designated_non_requester(db: Connection) -> None:
    db.execute(PAYMENT, ("a", "p", None, "alice", "key", "DRAFT", None, None))
    db.execute("""
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        VALUES ('a', 'amy', 'amy@clara.test', 'approver', 'disabled'),
               ('a', 'ada', 'ada@clara.test', 'admin', 'disabled')
    """)
    for table in ("payments", "payment_batches"):
        update = f"UPDATE {table} SET "
        db.execute(update + "approval_rule_snapshot = 'none'")
        db.execute(
            f"{update}approval_rule_snapshot = 'one_approver', "
            "designated_approver_id = 'amy', status = 'PENDING_APPROVAL'"
        )
        for change in (
            "approved_by_user_id = 'amy'",
            "approved_at_sp = now()",
            "approved_by_user_id = 'ada', approved_at_sp = now()",
            "designated_approver_id = NULL, approved_by_user_id = 'ada', approved_at_sp = now()",
            "designated_approver_id = 'alice', approved_by_user_id = 'alice', approved_at_sp = now()",
        ):
            rejects(db, errors.CheckViolation, update + change)
        db.execute(
            f"{update}approved_by_user_id = 'amy', approved_at_sp = now(), status = 'SCHEDULED'"
        )


def test_batch_preserves_first_invalidation(db: Connection) -> None:
    invalidate = "UPDATE payment_batches SET authorization_invalidated_at_sp = %s"
    db.execute(invalidate, ("2026-06-01 08:00-03",))
    rejects(db, errors.CheckViolation, invalidate, None)
    rejects(db, errors.CheckViolation, invalidate, "2026-06-01 08:01-03")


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


def test_operational_entry_channel_is_valid_and_immutable(db: Connection) -> None:
    payment = ("a", "p", None, "alice", "key", "DRAFT", None, None)
    rejects(db, errors.CheckViolation, PAYMENT.replace("'web'", "'other'"), *payment)
    db.execute(PAYMENT, payment)
    rejects(db, errors.CheckViolation, "UPDATE payments SET entry_channel = 'mobile'")
    draft = """INSERT INTO payment_drafts (company_id, draft_id, requester_user_id, entry_channel)
               VALUES ('a', 'draft', 'alice', %s)"""
    rejects(db, errors.CheckViolation, draft, "other")
    db.execute(draft, ("mobile",))
    rejects(
        db, errors.CheckViolation, "UPDATE payment_drafts SET entry_channel = 'web'"
    )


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


_RECONCILE_INSERT = """
    INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id, batch_id,
        attempt_id, idempotency_key, attempt_number, registry_quote_centavos,
        principal_centavos, fine_centavos, interest_centavos, status, provider_outcome,
        rejection_code, settled_at_sp, created_at_sp)
"""
RECONCILE = (
    _RECONCILE_INSERT
    + """
    SELECT %s, company_id, bill_id, payment_id, batch_id, attempt_id, idempotency_key,
        1, %s, %s, 2, 1, %s, %s, %s, %s, now()
    FROM payments WHERE payment_id = %s
"""
)


@pytest.mark.preflight
def test_partial_batch_resolves_only_the_matching_hold_and_claim(
    db: Connection, premature_resolutions: str
) -> None:
    db.execute("""
        UPDATE payment_batches SET item_count = 2, total_centavos = 375, status = 'PROCESSING'
        WHERE batch_id = 'batch';
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document)
        VALUES ('a', 'second', 'boleto', 'typed', repeat('2', 47), repeat('2', 47),
            '2026-06-01', 275, 0, 0, '00000000000000');
        INSERT INTO payments (company_id, payment_id, bill_id, batch_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status,
            attempt_id, dispatch_state)
        SELECT company_id, 'p-' || bill_id, bill_id, 'batch', 'alice', 'key-' || bill_id,
            'terms', amount_centavos, 'boleto', 'web', 'PROCESSING', 'try-' || bill_id, 'DISPATCHING'
        FROM bills WHERE company_id = 'a';
        INSERT INTO ledger_entries VALUES
            ('fund', 'a', NULL, 'FUNDING', 1000, 1000, '2026-06-01 07:00-03'),
            ('h1', 'a', 'p-bill', 'HOLD', 100, 900, '2026-06-01 07:01-03'),
            ('h2', 'a', 'p-second', 'HOLD', 275, 625, '2026-06-01 07:02-03');
        INSERT INTO adapter_acceptance
        SELECT idempotency_key, company_id, 'ACCEPTED', '2026-06-01 07:03-03',
            '2026-06-01 07:03-03', '{}' FROM payments;
        UPDATE payments SET dispatch_state = 'DISPATCH_SENT_UNKNOWN' WHERE payment_id = 'p-bill'
    """)
    observe = (
        _RECONCILE_INSERT
        + """
        SELECT %s, company_id, bill_id, payment_id, batch_id, attempt_id, %s, 1,
            amount_centavos, amount_centavos, 0, 0, %s, %s, %s, %s, %s
        FROM payments WHERE payment_id = %s
    """
    )
    settled = "2026-06-01 07:04-03"
    paid = ("CONFIRMED_PAID", "PAID", None, settled, settled)
    db.execute(observe, ("paid", "key-second", *paid, "p-second"))
    db.execute("""
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'PAID',
            settled_at_sp = '2026-06-01 07:04-03' WHERE payment_id = 'p-second';
        INSERT INTO ledger_entries VALUES
            ('debit', 'a', 'p-second', 'DEBIT', 275, 625, '2026-06-01 07:04-03')
    """)
    timeout = ("UNKNOWN_TIMEOUT", "PROCESSING", None, None, "2026-06-01 07:05-03")
    db.execute(observe, ("timeout", "key-bill", *timeout, "p-bill"))
    reclaim = """
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        SELECT company_id, 'new', bill_id, requester_user_id,
            'fresh', payload_hash, amount_centavos, rail, entry_channel, 'PROCESSING'
        FROM payments WHERE payment_id = %s
    """
    rejects(db, errors.UniqueViolation, reclaim, "p-bill")
    fail = """
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'FAILED',
            rejection_code = 'INVALID_PAYEE_DATA' WHERE payment_id = 'p-bill'
    """
    late = "2026-06-01 08:00-03"
    failure = ("DEFINITIVE_FAILED", "FAILED", "INVALID_PAYEE_DATA", None, late)
    rejects(
        db,
        errors.ForeignKeyViolation,
        observe,
        "late",
        "key-second",
        *failure,
        "p-bill",
    )
    rejects(db, errors.CheckViolation, fail)
    # Check hypothetical postings without requiring the database to accept a bad write.
    early = (
        """
        WITH ledger_entries AS (
            SELECT company_id, payment_id, entry_type, amount_centavos, created_at_sp
            FROM public.ledger_entries
            UNION ALL SELECT 'a', 'p-bill', %s, 100, TIMESTAMPTZ '2026-06-01 07:06-03'
        )
    """
        + premature_resolutions
    )
    for movement in ("DEBIT", "RELEASE"):
        assert db.execute(early, (movement,)).fetchall() == [
            ("a", "p-bill", "DISPATCH_SENT_UNKNOWN", movement, 100)
        ]
    assert db.execute(premature_resolutions).fetchall() == []
    assert balance(db, "a") == {
        "posted_balance_centavos": 725,
        "active_holds_centavos": 100,
        "available_balance_centavos": 625,
    }

    db.execute(observe, ("late", "key-bill", *failure, "p-bill"))
    db.execute(fail)
    db.execute("""
        INSERT INTO ledger_entries VALUES
            ('release', 'a', 'p-bill', 'RELEASE', 100, 725, '2026-06-01 08:00-03')
    """)
    # The 08:00 refusal cannot retroactively justify a 07:06 release.
    assert db.execute(early, ("RELEASE",)).fetchall() == [
        ("a", "p-bill", "TERMINAL", "RELEASE", 100)
    ]
    assert db.execute(premature_resolutions).fetchall() == []
    rejects(db, errors.UniqueViolation, reclaim, "p-second")
    assert db.execute(reclaim, ("p-bill",)).rowcount == 1
    duplicate = """
        INSERT INTO ledger_entries
        SELECT 'duplicate', company_id, payment_id, %s, amount_centavos, 725,
            '2026-06-01 08:01-03' FROM payments WHERE payment_id = %s
    """
    for member in ("p-bill", "p-second"):
        for movement in ("DEBIT", "RELEASE"):
            rejects(db, errors.UniqueViolation, duplicate, movement, member)
    assert balance(db, "a") == {
        "posted_balance_centavos": 725,
        "active_holds_centavos": 0,
        "available_balance_centavos": 725,
    }


@pytest.mark.preflight
def test_unresolved_dispatch_keeps_bill_claim_until_decision(db: Connection) -> None:
    db.execute("""
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document)
        VALUES ('a', 'second', 'boleto', 'typed', repeat('2', 47), repeat('2', 47),
            '2026-06-01', 100, 0, 0, '00000000000000')
    """)
    db.execute(PAYMENT, ("a", "p", None, "alice", "key", "PROCESSING", "first", None))
    replacement = ("a", "q", "batch", "alice", "other", "PROCESSING", "second", "p")
    for state in ("RESERVED_UNSENT", "DISPATCHING", "DISPATCH_SENT_UNKNOWN"):
        db.execute("UPDATE payments SET dispatch_state = %s", (state,))
        rejects(db, errors.CheckViolation, "UPDATE payments SET bill_id = 'second'")
        for status in ("FAILED", "CANCELED", "REJECTED", "PAID", "RETRY_SCHEDULED"):
            rejects(
                db, errors.CheckViolation, "UPDATE payments SET status = %s", status
            )
        rejects(db, errors.UniqueViolation, PAYMENT, *replacement)
    for change in (
        "dispatch_state = NULL",
        "dispatch_state = NULL, status = 'FAILED'",
        "dispatch_state = 'RESERVED_UNSENT'",
        "company_id = 'b', requester_user_id = 'bob'",
        "payment_id = 'renamed'",
        "attempt_id = 'new'",
        "batch_id = 'batch'",
        "idempotency_key = 'new'",
        "amount_centavos = 101",
        "dispatch_state = 'TERMINAL', status = 'FAILED'",
        "dispatch_state = 'TERMINAL'",
        "dispatch_state = 'TERMINAL', status = 'CANCELED'",
    ):
        rejects(db, errors.CheckViolation, "UPDATE payments SET " + change)
    rejects(db, errors.CheckViolation, "DELETE FROM payments")
    fail = """
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'FAILED',
            rejection_code = 'INVALID_PAYEE_DATA' WHERE payment_id = 'p'
    """
    db.execute("""
        INSERT INTO adapter_acceptance VALUES ('key', 'a', 'ACCEPTED', now(), now(), '{}')
    """)
    rejects(db, errors.CheckViolation, fail)
    rejects(db, errors.UniqueViolation, PAYMENT, *replacement)
    db.execute(PAYMENT, ("b", "b", None, "bob", "b-key", "PROCESSING", "b-first", None))
    db.execute("""
        UPDATE payments SET dispatch_state = 'DISPATCHING' WHERE payment_id = 'b';
        INSERT INTO adapter_acceptance VALUES ('b-key', 'b', 'ACCEPTED', now(), now(), '{}');
    """)
    failure = ("DEFINITIVE_FAILED", "FAILED", "INVALID_PAYEE_DATA", None)
    db.execute(RECONCILE, ("unrelated", 100, 97, *failure, "b"))
    rejects(db, errors.CheckViolation, fail)
    rejects(db, errors.UniqueViolation, PAYMENT, *replacement)
    for outcome, code in (
        ("PROCESSING", "INVALID_PAYEE_DATA"),
        ("FAILED", None),
        ("FENCED_UNSENT", "DISPATCH_FENCED_UNSENT"),
    ):
        invalid = ("DEFINITIVE_FAILED", outcome, code, None, "p")
        rejects(db, errors.CheckViolation, RECONCILE, "invalid", 100, 97, *invalid)
    for quote, principal in ((101, 97), (100, 98), (101, 98)):
        wrong = ("wrong-amount", quote, principal, *failure, "p")
        rejects(db, errors.CheckViolation, RECONCILE, *wrong)
    rejects(db, errors.CheckViolation, fail)
    db.execute(RECONCILE, ("original", 100, 97, *failure, "p"))
    rejects(
        db,
        errors.CheckViolation,
        """
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'RETRY_SCHEDULED',
            rejection_code = 'INVALID_PAYEE_DATA' WHERE payment_id = 'p'
        """,
    )
    rejects(
        db,
        errors.UniqueViolation,
        RECONCILE,
        "contradiction",
        100,
        97,
        "CONFIRMED_PAID",
        "PAID",
        None,
        "2026-06-01 08:00-03",
        "p",
    )
    db.execute(fail)
    db.execute(PAYMENT, replacement)
    db.execute("""
        INSERT INTO ledger_entries VALUES ('hold', 'a', 'q', 'HOLD', 100, 0, now());
        UPDATE payments SET dispatch_state = 'DISPATCHING' WHERE payment_id = 'q';
        INSERT INTO adapter_acceptance VALUES ('other', 'a', 'ACCEPTED', now(), now(), '{}');
    """)
    db.execute(
        RECONCILE,
        ("paid", 100, 97, "CONFIRMED_PAID", "PAID", None, "2026-06-01 08:00-03", "q"),
    )
    db.execute("""
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'PAID', settled_at_sp = '2026-06-01 08:00-03'
        WHERE payment_id = 'q';
        INSERT INTO ledger_entries VALUES ('debit', 'a', 'q', 'DEBIT', 100, 0, now());
    """)
    for change in (
        "status = 'FAILED', settled_at_sp = NULL, rejection_code = 'INVALID_PAYEE_DATA'",
        "amount_centavos = 101",
        "settled_at_sp = '2026-06-01 08:01-03'",
        "status = 'REVERSED'",
    ):
        rejects(
            db,
            errors.CheckViolation,
            f"UPDATE payments SET {change} WHERE payment_id = 'q'",
        )
    third = ("a", "r", None, "alice", "third", "PROCESSING", "third", None)
    rejects(db, errors.UniqueViolation, PAYMENT, *third)
    db.execute("""
        INSERT INTO ledger_entries VALUES ('reverse', 'a', 'q', 'REVERSAL', 100, 100, now())
    """)
    assert db.execute("""
        UPDATE payments SET status = 'REVERSED' WHERE payment_id = 'q'
        RETURNING status, settled_at_sp = '2026-06-01 08:00-03'
    """).fetchone() == ("REVERSED", True)
    rejects(db, errors.CheckViolation, "DELETE FROM payments WHERE payment_id = 'q'")
    rejects(db, errors.UniqueViolation, PAYMENT, *third)


@pytest.mark.parametrize("state", ["DISPATCHING", "DISPATCH_SENT_UNKNOWN"])
def test_amount_changed_records_new_quote_without_reauthorizing(
    db: Connection, state: str
) -> None:
    db.execute(PAYMENT, ("a", "p", None, "alice", "key", "PROCESSING", "first", None))
    drift = ("DEFINITIVE_FAILED", "FAILED", "AMOUNT_CHANGED", None, "p")
    db.execute("UPDATE payments SET dispatch_state = %s", (state,))
    rejects(db, errors.CheckViolation, RECONCILE, "no-decision", 101, 98, *drift)
    db.execute("""
        INSERT INTO adapter_acceptance VALUES ('key', 'a', 'ACCEPTED', now(), now(), '{}')
    """)
    rejects(db, errors.CheckViolation, RECONCILE, "wrong-sum", 101, 97, *drift)
    paid = ("CONFIRMED_PAID", "PAID", None, "2026-06-01 08:00-03", "p")
    rejects(db, errors.CheckViolation, RECONCILE, "wrong-paid", 101, 98, *paid)
    db.execute(RECONCILE, ("changed", 101, 98, *drift))
    assert db.execute("""
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'FAILED',
            rejection_code = 'AMOUNT_CHANGED' WHERE payment_id = 'p'
        RETURNING status, rejection_code, amount_centavos
    """).fetchone() == ("FAILED", "AMOUNT_CHANGED", 100)


POST = """
    INSERT INTO ledger_entries VALUES
        (%s, 'a', 'p', %s, %s, %s, now() + %s * interval '1 second')
"""


def fund_and_hold(db: Connection, seconds: int = -2) -> None:
    db.execute("""
        INSERT INTO ledger_entries VALUES
            ('fund', 'a', NULL, 'FUNDING', 100, 100, now() - interval '3 seconds')
    """)
    db.execute(POST, ("hold", "HOLD", 100, 0, seconds))


def blocked(db: Connection, *kinds: str, amount: int = 100, seconds: int = 0) -> None:
    message = "Ledger resolution requires matching terminal evidence"
    for kind in kinds or ("DEBIT", "RELEASE"):
        available = 100 if kind == "RELEASE" else 0
        with pytest.raises(errors.CheckViolation, match=message), db.transaction():
            db.execute(POST, ("bad", kind, amount, available, seconds))


def still_held(db: Connection) -> None:
    assert db.execute(
        "SELECT entry_type FROM ledger_entries WHERE payment_id = 'p'"
    ).fetchall() == [("HOLD",)]
    assert balance(db, "a") == {
        "posted_balance_centavos": 100,
        "active_holds_centavos": 100,
        "available_balance_centavos": 0,
    }


def resolve_once(db: Connection, kind: str) -> None:
    available = 100 if kind == "RELEASE" else 0
    db.execute(POST, ("resolution", kind, 100, available, 0))
    for duplicate in ("DEBIT", "RELEASE"):
        rejects(db, errors.UniqueViolation, POST, "again", duplicate, 100, available, 0)
    assert balance(db, "a") == {
        "posted_balance_centavos": available,
        "active_holds_centavos": 0,
        "available_balance_centavos": available,
    }


@pytest.mark.parametrize("state", ["DISPATCHING", "DISPATCH_SENT_UNKNOWN"])
def test_fenced_unsent_requires_matching_failed_log(db: Connection, state: str) -> None:
    db.execute(PAYMENT, ("a", "p", None, "alice", "key", "PROCESSING", "first", None))
    fund_and_hold(db)
    db.execute("UPDATE payments SET dispatch_state = %s", (state,))
    replacement = ("a", "q", "batch", "alice", "other", "PROCESSING", "second", "p")
    fail = """
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'FAILED',
            rejection_code = 'DISPATCH_FENCED_UNSENT' WHERE payment_id = 'p'
    """
    rejects(
        db,
        errors.CheckViolation,
        "UPDATE payments SET dispatch_state = 'RESERVED_UNSENT'",
    )
    rejects(db, errors.CheckViolation, fail)
    rejects(db, errors.UniqueViolation, PAYMENT, *replacement)
    db.execute(
        "INSERT INTO adapter_acceptance VALUES ('key', 'a', 'FENCED_UNSENT', now(), NULL, NULL)"
    )
    rejects(db, errors.CheckViolation, fail)
    blocked(db)
    db.execute(
        RECONCILE,
        (
            "fence",
            100,
            97,
            "DEFINITIVE_FAILED",
            "FENCED_UNSENT",
            "DISPATCH_FENCED_UNSENT",
            None,
            "p",
        ),
    )
    blocked(db)
    still_held(db)
    db.execute(fail)
    blocked(db, "DEBIT")
    resolve_once(db, "RELEASE")
    db.execute(PAYMENT, replacement)
    assert db.execute(
        "SELECT payment_id, status FROM payments ORDER BY payment_id"
    ).fetchall() == [("p", "FAILED"), ("q", "PROCESSING")]


@pytest.mark.parametrize("state", ["DISPATCHING", "DISPATCH_SENT_UNKNOWN"])
@pytest.mark.parametrize(
    ("status", "decision", "outcome", "code", "settled"),
    [
        ("PAID", "CONFIRMED_PAID", "PAID", None, "2026-06-01 08:00-03"),
        ("FAILED", "DEFINITIVE_FAILED", "FAILED", "INVALID_PAYEE_DATA", None),
        (
            "RETRY_SCHEDULED",
            "DEFINITIVE_FAILED",
            "FAILED",
            "PROVIDER_INTERNAL_ERROR",
            None,
        ),
    ],
)
def test_unknown_dispatch_requires_matching_resolution(
    db: Connection,
    state: str,
    status: str,
    decision: str,
    outcome: str,
    code: str | None,
    settled: str | None,
) -> None:
    db.execute(
        PAYMENT, ("a", "p", "batch", "alice", "key", "PROCESSING", "first", None)
    )
    dispatch = "UPDATE payments SET dispatch_state = %s"
    accept = """
        INSERT INTO adapter_acceptance VALUES ('key', 'a', 'ACCEPTED', now(), now(), '{}')
    """
    proof = ("proof", 100, 97, decision, outcome, code, settled, "p")
    resolve = """
        UPDATE payments SET dispatch_state = 'TERMINAL', status = %s,
            rejection_code = %s, settled_at_sp = %s WHERE payment_id = 'p'
    """
    for hold, seconds in ((None, 0), (99, 0), (100, 1)):
        with db.transaction(force_rollback=True):
            if hold is not None:
                db.execute(POST, ("hold", "HOLD", hold, 0, seconds))
            db.execute(dispatch, (state,))
            db.execute(accept)
            db.execute(RECONCILE, proof)
            db.execute(resolve, (status, code, settled))
            blocked(db)
            if hold == 99:
                blocked(db, amount=99)

    # Neither an equal timestamp nor a backdated hold can repair an unmatched observation.
    for seconds in (0, -2):
        with db.transaction(force_rollback=True):
            db.execute(dispatch, (state,))
            db.execute(accept)
            db.execute(RECONCILE, proof)
            fund_and_hold(db, seconds)
            assert db.execute(
                "SELECT hold_entry_id FROM reconciliation_logs WHERE log_id = 'proof'"
            ).fetchone() == (None,)
            db.execute(resolve, (status, code, settled))
            blocked(db)
            still_held(db)

    fund_and_hold(db)
    blocked(db)
    rejects(db, errors.CheckViolation, dispatch + ", attempt_id = NULL", state)
    db.execute(dispatch, (state,))
    blocked(db)
    still_held(db)
    db.execute(accept)
    blocked(db)
    still_held(db)
    db.execute(
        RECONCILE,
        ("timeout", 100, 97, "UNKNOWN_TIMEOUT", "PROCESSING", None, None, "p"),
    )
    blocked(db)
    still_held(db)
    rejects(db, errors.CheckViolation, resolve, status, code, settled)
    replacement = ("a", "q", None, "alice", "other", "PROCESSING", "second", "p")
    rejects(db, errors.UniqueViolation, PAYMENT, *replacement)
    db.execute(RECONCILE, proof)
    blocked(db)
    still_held(db)
    if status == "PAID":
        rejects(db, errors.CheckViolation, resolve, status, code, "2026-06-01 08:01-03")
    else:
        rejects(db, errors.CheckViolation, resolve, status, "AMOUNT_CHANGED", None)
    assert db.execute(resolve, (status, code, settled)).rowcount == 1
    if status != "FAILED":
        rejects(db, errors.UniqueViolation, PAYMENT, *replacement)
    blocked(db, "RELEASE" if status == "PAID" else "DEBIT")
    blocked(db, amount=99)
    blocked(db, seconds=-1)
    still_held(db)
    resolve_once(db, "DEBIT" if status == "PAID" else "RELEASE")
    rejects(db, errors.CheckViolation, dispatch + ", status = 'PROCESSING'", state)


def test_reserved_abort_requires_local_failure_proof(db: Connection) -> None:
    db.execute(PAYMENT, ("a", "p", None, "alice", "key", "PROCESSING", "first", None))
    db.execute("UPDATE payments SET dispatch_state = 'RESERVED_UNSENT'")
    fail = """
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'FAILED',
            rejection_code = %s
    """
    code = "INVALID_PAYEE_DATA"
    abort = ("abort", 100, 97, "DEFINITIVE_FAILED", None, code, None, "p")
    fence = """
        INSERT INTO adapter_acceptance VALUES ('key', 'a', 'FENCED_UNSENT', now(), NULL, NULL)
    """
    with db.transaction(force_rollback=True):
        db.execute(RECONCILE, abort)
        db.execute(fence)
        db.execute(fail, (code,))
        blocked(db)
    fund_and_hold(db)
    with db.transaction(force_rollback=True):
        db.execute("UPDATE payments SET attempt_id = NULL")
        db.execute(fence)
        db.execute(fail, (code,))
        blocked(db)
    with db.transaction(force_rollback=True):
        db.execute(fence)
        db.execute(fail, (code,))
        blocked(db)
    for quote, principal, rejection in (
        (100, 98, code),
        (99, 96, code),
        (100, 97, None),
    ):
        with db.transaction(force_rollback=True):
            failure = ("DEFINITIVE_FAILED", None, rejection, None, "p")
            db.execute(RECONCILE, ("bad", quote, principal, *failure))
            db.execute(fence)
            db.execute(fail, (rejection,))
            blocked(db)
    with db.transaction(force_rollback=True):
        db.execute(
            RECONCILE,
            (
                "changed",
                101,
                98,
                "DEFINITIVE_FAILED",
                None,
                "AMOUNT_CHANGED",
                None,
                "p",
            ),
        )
        db.execute(fence)
        blocked(db)
        still_held(db)
        db.execute(fail, ("AMOUNT_CHANGED",))
        blocked(db, "DEBIT")
        blocked(db, amount=101)
        still_held(db)
        resolve_once(db, "RELEASE")
    db.execute(RECONCILE, abort)
    blocked(db)
    with db.transaction(force_rollback=True):
        db.execute(fence)
        db.execute(fail, ("AMOUNT_CHANGED",))
        blocked(db)
    with db.transaction(force_rollback=True):
        db.execute(
            "INSERT INTO adapter_acceptance VALUES ('key', 'a', 'ACCEPTED', now(), now(), '{}')"
        )
        db.execute(fail, (code,))
        blocked(db)
    db.execute(fail, (code,))
    blocked(db)
    still_held(db)
    db.execute(fence)
    blocked(db, "DEBIT")
    still_held(db)
    resolve_once(db, "RELEASE")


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
    db.execute("""
        UPDATE payments SET dispatch_state = 'DISPATCHING';
        INSERT INTO adapter_acceptance VALUES ('key', 'a', 'ACCEPTED', now(), now(), '{}');
    """)
    db.execute(
        RECONCILE,
        ("paid", 100, 97, "CONFIRMED_PAID", "PAID", None, "2026-06-01 08:00-03", "p"),
    )
    db.execute("""
        UPDATE payments SET dispatch_state = 'TERMINAL', status = 'PAID',
            settled_at_sp = '2026-06-01 08:00-03'
    """)
    db.execute(movement, ("debit", "p", "DEBIT", 100))
    rejects(db, errors.UniqueViolation, movement, "release", "p", "RELEASE", 100)
    rejects(db, errors.CheckViolation, "UPDATE ledger_entries SET amount_centavos = 1")
    rejects(db, errors.CheckViolation, "DELETE FROM ledger_entries")


def test_external_settlement_is_append_only(db: Connection) -> None:
    db.execute("""
        INSERT INTO bill_external_settlements
        VALUES ('s', 'a', 'bill', 'other_bank', 'registry_quote', now(), now())
    """)
    rejects(
        db,
        errors.CheckViolation,
        "UPDATE bill_external_settlements SET detected_source = 'csv_import'",
    )
    rejects(db, errors.CheckViolation, "DELETE FROM bill_external_settlements")
    rejects(db, errors.CheckViolation, "TRUNCATE bill_external_settlements")


def test_adapter_acceptance_requires_dispatch_time_and_request(db: Connection) -> None:
    db.execute(PAYMENT, ("a", "p", None, "alice", "key", "PROCESSING", "attempt", None))
    decision = "INSERT INTO adapter_acceptance VALUES ('key', 'a', %s, now(), %s, %s)"
    dispatched = "2026-06-01 08:00-03"
    for outcome in ("ACCEPTED", "FENCED_UNSENT"):
        rejects(db, errors.CheckViolation, decision, outcome, None, "{}")
        rejects(db, errors.CheckViolation, decision, outcome, dispatched, None)
    db.execute(decision, ("ACCEPTED", dispatched, "{}"))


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
    # Include the referencing table to reach the trigger, not PostgreSQL's FK precheck.
    rejects(db, errors.CheckViolation, "TRUNCATE boundary_audit_logs, safety_calendar")
    rejects(db, errors.CheckViolation, "TRUNCATE safety_calendar")
