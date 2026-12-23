import pytest
from psycopg import Connection, errors

from payables.balances import balance
from payables.db import connect
from payables.seed import seed


@pytest.mark.parametrize("winner", ["ACCEPTED", "FENCED_UNSENT"])
def test_local_abort_requires_visible_fence(
    db: Connection, database_url: str, winner: str
) -> None:
    seed(db)
    db.execute("""
        SET statement_timeout = '3s';
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel,
            status, attempt_id, dispatch_state)
        VALUES ('clara-demo', 'p', 'bill-1', 'demo-001', 'k', 'terms', 10210,
                'boleto', 'web', 'PROCESSING', 'first', 'RESERVED_UNSENT');
        INSERT INTO ledger_entries VALUES
            ('hold', 'clara-demo', 'p', 'HOLD', 10210, 9790, now());
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id,
            attempt_id, idempotency_key, attempt_number, registry_quote_centavos,
            principal_centavos, fine_centavos, interest_centavos, status,
            provider_outcome, rejection_code, created_at_sp)
        VALUES ('abort', 'clara-demo', 'bill-1', 'p', 'first', 'k', 1, 10210,
                10210, 0, 0, 'DEFINITIVE_FAILED', NULL, 'INVALID_PAYEE_DATA', now());
    """)
    db.commit()
    accept = """
        INSERT INTO adapter_acceptance VALUES ('k', 'clara-demo', 'ACCEPTED', now(), now(), '{}')
    """
    release = """
        INSERT INTO ledger_entries VALUES ('release', 'clara-demo', 'p', 'RELEASE', 10210, 20000, now())
    """
    decisions = "SELECT decision FROM adapter_acceptance WHERE idempotency_key = 'k'"
    with connect(database_url) as adapter:
        adapter.execute("SET statement_timeout = '3s'")
        if winner == "FENCED_UNSENT":
            adapter.execute("""
                INSERT INTO adapter_acceptance VALUES ('k', 'clara-demo', 'FENCED_UNSENT', now(), NULL, NULL)
            """)
            adapter.commit()
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        if winner == "ACCEPTED":
            # Pin the abort's snapshot before the adapter takes ownership.
            assert db.execute(decisions).fetchall() == []
            adapter.execute(accept)
            adapter.commit()
        db.execute("""
            UPDATE payments SET dispatch_state = 'TERMINAL', status = 'FAILED',
                rejection_code = 'INVALID_PAYEE_DATA' WHERE payment_id = 'p'
        """)
        if winner == "ACCEPTED":
            with pytest.raises(errors.CheckViolation):
                db.execute(release)
            db.rollback()
            assert db.execute("""
                SELECT status, dispatch_state, attempt_id FROM payments WHERE payment_id = 'p'
            """).fetchone() == ("PROCESSING", "RESERVED_UNSENT", "first")
            expected = [("HOLD", 10210)]
        else:
            db.execute(release)
            db.commit()
            with pytest.raises(errors.UniqueViolation), adapter.transaction():
                adapter.execute(accept)
            expected = [("HOLD", 10210), ("RELEASE", 10210)]
        assert balance(db, "clara-demo") == {
            "posted_balance_centavos": 20000,
            "active_holds_centavos": 10210 if winner == "ACCEPTED" else 0,
            "available_balance_centavos": 9790 if winner == "ACCEPTED" else 20000,
        }
        assert db.execute(decisions).fetchall() == [(winner,)]
        assert (
            db.execute("""
            SELECT entry_type, amount_centavos FROM ledger_entries WHERE payment_id = 'p' ORDER BY entry_type
        """).fetchall()
            == expected
        )
