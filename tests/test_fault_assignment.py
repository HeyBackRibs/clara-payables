import pytest
from psycopg import errors

from payables.db import connect
from payables.seed import seed

ASSIGN = (
    "INSERT INTO safety_faults (company_id, bill_id) VALUES ('clara-demo', 'bill-1')"
)
DRAFT = """
    INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
        idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
    VALUES ('clara-demo', 'p', 'bill-1', 'demo-001', 'k', 'terms', 10001,
            'boleto', 'web', 'DRAFT')
"""


@pytest.mark.parametrize(
    "payment",
    [
        DRAFT + "; UPDATE payments SET submitted_at_sp = now() WHERE payment_id = 'p'",
        """INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
               idempotency_key, payload_hash, amount_centavos, rail, entry_channel,
               status, attempt_id, dispatch_state)
           VALUES ('clara-demo', 'p', 'bill-1', 'demo-001', 'k', 'terms', 10001,
                   'boleto', 'web', 'PROCESSING', 'first', 'DISPATCHING')""",
    ],
    ids=["submission", "first-attempt"],
)
def test_stale_snapshot_cannot_exclude_committed_payment(db, database_url, payment):
    seed(db)
    db.commit()
    with connect(database_url) as stale:
        stale.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        assert stale.execute("SELECT count(*) FROM payments").fetchone() == (0,)
        db.execute(payment)
        db.commit()
        assert stale.execute("SELECT count(*) FROM payments").fetchone() == (0,)
        with pytest.raises(errors.SerializationFailure), stale.transaction():
            stale.execute(ASSIGN)

    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute(ASSIGN)
    assert db.execute("SELECT * FROM safety_faults").fetchall() == []


def test_removing_legacy_submission_does_not_reopen_assignment(db):
    seed(db)
    db.execute(DRAFT)
    db.execute("UPDATE payments SET submitted_at_sp = now() WHERE payment_id = 'p'")
    db.execute("DELETE FROM payments WHERE payment_id = 'p'")
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute(ASSIGN)


def test_draft_can_be_preassigned_without_blocking_submission(db):
    seed(db)
    db.execute(DRAFT)
    db.execute(ASSIGN)
    db.execute("UPDATE payments SET submitted_at_sp = now() WHERE payment_id = 'p'")
    assert db.execute("""
        SELECT bill_id FROM payments JOIN safety_faults USING (company_id, bill_id)
        WHERE submitted_at_sp IS NOT NULL
    """).fetchall() == [("bill-1",)]
