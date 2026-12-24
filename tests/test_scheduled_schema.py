import pytest
from psycopg import Connection, errors

from payables.seed import seed


@pytest.fixture(autouse=True)
def workspace(db: Connection) -> None:
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true, ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true, ap_scheduled_payments_enabled=true;
        INSERT INTO payment_batches (company_id, batch_id, batch_idempotency_key, payload_hash,
            week_start, requested_date, effective_settlement_date, requester_user_id, status,
            item_count, request_id, is_scheduled)
        VALUES ('clara-demo', 'run', 'batch-key', 'selection', '2026-12-21', '2026-12-24',
            '2026-12-24', 'demo-001', 'DRAFT', 1, gen_random_uuid(), true);
    """)


QUOTE = """
    INSERT INTO registry_quotes (quote_id, company_id, bill_id, batch_id, draft_id,
        quoted_at_sp, requested_date, settlement_date, is_scheduled, rail, payee_document,
        due_date, principal_centavos, fine_centavos, daily_interest_centavos, interest_centavos,
        quote_centavos, is_recheck)
    VALUES (gen_random_uuid(), 'clara-demo', 'bill-2', 'run', 'draft', '2026-12-23 12:00-03',
        '2026-12-24', '2026-12-24', %s, 'boleto', '00000000000003', '2026-12-24',
        9790, 0, 0, 0, 9790, %s)
"""


def test_scheduled_review_and_recheck_require_same_consent(db: Connection) -> None:
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute("UPDATE payment_batches SET is_scheduled=false")
    for recheck in (False, True):
        with pytest.raises(errors.ForeignKeyViolation), db.transaction():
            db.execute(QUOTE, (False, recheck))
        db.execute(QUOTE, (True, recheck))


@pytest.mark.parametrize("table", ["companies", "global_flags"])
@pytest.mark.parametrize(
    "flag", ["ap_payment_execution_enabled", "ap_scheduled_payments_enabled"]
)
def test_stop_sticks_to_schedules_including_unresolved_accepted_sends(
    db: Connection, table: str, flag: str
) -> None:
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id, idempotency_key,
            payload_hash, amount_centavos, rail, entry_channel, status, is_scheduled)
        SELECT 'clara-demo', id, bill, 'demo-001', id, 'hash', 9790, 'boleto', 'web', state, scheduled
        FROM (VALUES ('pending', 'bill-1', 'PENDING_APPROVAL', true),
                     ('future', 'bill-1', 'SCHEDULED', true),
                     ('immediate', 'bill-1', 'PENDING_APPROVAL', false),
                     ('closed', 'bill-1', 'FAILED', true),
                     ('claimed', 'bill-1', 'PROCESSING', true),
                     ('accepted', 'bill-2', 'PROCESSING', true)) AS items(id, bill, state, scheduled);
        INSERT INTO adapter_acceptance VALUES ('accepted', 'clara-demo', 'ACCEPTED', now(), now(), '{}');
    """)
    db.execute(f"UPDATE {table} SET {flag}=false")
    db.execute(f"UPDATE {table} SET {flag}=true")
    assert db.execute("""
        SELECT payment_id FROM payment_overview WHERE schedule_paused ORDER BY payment_id
    """).fetchall() == [("accepted",), ("claimed",), ("future",), ("pending",)]
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute(
            "UPDATE payments SET schedule_paused=false WHERE payment_id='future'"
        )


@pytest.mark.parametrize(
    "remove", ["DELETE FROM global_flags", "TRUNCATE global_flags"]
)
def test_only_actual_flag_removal_pauses_work(db, remove):
    db.execute("""INSERT INTO payments (company_id,payment_id,bill_id,requester_user_id,
         idempotency_key,payload_hash,amount_centavos,rail,entry_channel,status,is_scheduled)
         VALUES ('clara-demo','p','bill-2','demo-001','key','hash',9790,'boleto','web','SCHEDULED',true)""")
    db.execute("DELETE FROM global_flags WHERE false")
    assert db.execute("SELECT schedule_paused FROM payments").fetchone() == (False,)
    db.execute(remove)
    assert db.execute("SELECT schedule_paused FROM payments").fetchone() == (True,)


def test_master_off_pauses_at_submission_and_preserves_the_pause(
    db: Connection,
) -> None:
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=false;
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id, idempotency_key,
            payload_hash, amount_centavos, rail, entry_channel, status, is_scheduled)
        VALUES ('clara-demo', 'pending', 'bill-2', 'demo-001', 'key', 'hash', 9790,
            'boleto', 'web', 'PENDING_APPROVAL', true);
    """)
    assert db.execute("SELECT schedule_paused FROM payments").fetchone() == (True,)
    db.execute("UPDATE payments SET status='SCHEDULED'")
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    assert db.execute("SELECT schedule_paused FROM payments").fetchone() == (True,)


SUCCESSOR = """
    INSERT INTO payments (company_id, payment_id, bill_id, batch_id, draft_id, requester_user_id,
        idempotency_key, payload_hash, review_quote_id, amount_centavos, rail, entry_channel,
        requested_date, effective_settlement_date, approval_rule_snapshot, submitted_at_sp,
        authorized_at_sp, authorized_terms_hash, is_scheduled, status, supersedes_payment_id, is_noon_retry)
    SELECT company_id, 'replacement', bill_id, %(batch)s, draft_id, requester_user_id,
        'new-key', 'new-hash', review_quote_id, %(amount)s, rail, entry_channel,
        requested_date, effective_settlement_date, approval_rule_snapshot, submitted_at_sp,
        authorized_at_sp, %(terms)s, true, %(status)s, payment_id, %(noon)s
    FROM payments WHERE payment_id='original'
"""


def test_noon_requires_release_and_identical_authorization(db: Connection) -> None:
    db.execute(QUOTE, (True, False))
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, batch_id, draft_id, requester_user_id,
            idempotency_key, payload_hash, review_quote_id, amount_centavos, rail, entry_channel,
            requested_date, effective_settlement_date, approval_rule_snapshot, submitted_at_sp,
            authorized_at_sp, authorized_terms_hash, is_scheduled, status, attempt_id, dispatch_state,
            attempted_at_sp)
        SELECT company_id, 'original', bill_id, batch_id, draft_id, 'demo-001', 'key', 'hash',
            quote_id, quote_centavos, rail, 'web', requested_date, settlement_date, 'none',
            quoted_at_sp, quoted_at_sp, 'terms', true, 'PROCESSING', 'first', 'DISPATCHING',
            '2026-12-24 08:00-03' FROM registry_quotes;
        INSERT INTO ledger_entries VALUES ('hold', 'clara-demo', 'original', 'HOLD', 9790,
            10210, '2026-12-24 08:00-03');
        INSERT INTO adapter_acceptance VALUES ('key', 'clara-demo', 'ACCEPTED',
            '2026-12-24 08:00-03', '2026-12-24 08:00-03', '{"outcome":"PROVIDER_INTERNAL_ERROR"}');
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id, batch_id,
            attempt_id, idempotency_key, attempt_number, registry_quote_centavos, principal_centavos,
            fine_centavos, interest_centavos, status, rejection_code, provider_outcome, created_at_sp)
        VALUES ('log', 'clara-demo', 'bill-2', 'original', 'run', 'first', 'key', 1, 9790, 9790,
            0, 0, 'DEFINITIVE_FAILED', 'PROVIDER_INTERNAL_ERROR', 'FAILED', '2026-12-24 08:00-03');
        UPDATE payments SET status='RETRY_SCHEDULED', dispatch_state='TERMINAL',
            rejection_code='PROVIDER_INTERNAL_ERROR';
    """)
    valid = {
        "batch": "run",
        "amount": 9790,
        "terms": "terms",
        "status": "PROCESSING",
        "noon": True,
    }
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute("UPDATE payments SET status='FAILED'")
        db.execute(SUCCESSOR, valid)
    db.execute("""
        INSERT INTO ledger_entries VALUES ('release', 'clara-demo', 'original', 'RELEASE',
            9790, 20000, '2026-12-24 08:00-03');
        UPDATE payments SET status='FAILED';
    """)
    for changed in (
        {"amount": 9791},
        {"terms": "other"},
        {"batch": None},
        {"status": "RETRY_SCHEDULED"},
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(SUCCESSOR, valid | changed)
    with pytest.raises(errors.UniqueViolation), db.transaction():
        db.execute(SUCCESSOR, valid | {"noon": False})
    db.execute(SUCCESSOR, valid)
    for change in (
        "is_noon_retry=false",
        "status='RETRY_SCHEDULED'",
        "supersedes_payment_id=NULL",
        "authorized_at_sp=now()",
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(f"UPDATE payments SET {change} WHERE payment_id='replacement'")
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute(
            "UPDATE payments SET status='RETRY_SCHEDULED' WHERE payment_id='original'"
        )
