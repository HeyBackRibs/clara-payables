import pytest
from psycopg.errors import CheckViolation

from payables import dispatch, settlement


def test_retry_requires_failed_members_own_matching_release(run, db, reserved, sends):
    run.policy("none")
    source = run.review()
    sibling, failed = reserved(source, run.code(source))
    path = f"/batches/{source}"

    # Stop between recording the definitive failure and releasing its hold.
    with run.app.app_context(), db.transaction():
        member = dispatch.lock(db, "clara-demo", failed.payment_id, batch_id=source)
        db.execute(
            """INSERT INTO adapter_acceptance
               (company_id, idempotency_key, decision, decided_at_sp)
               VALUES ('clara-demo', %s, 'FENCED_UNSENT', %s)""",
            (member["idempotency_key"], run.now),
        )
        settlement._append(
            db,
            member,
            run.now,
            "DEFINITIVE_FAILED",
            provider=None,
            error="INVALID_PAYEE_DATA",
            settled=None,
            quote=None,
        )
        db.execute(
            """UPDATE payments SET status='FAILED', dispatch_state='TERMINAL',
               rejection_code='INVALID_PAYEE_DATA' WHERE payment_id=%s""",
            (failed.payment_id,),
        )

    def assert_blocked():
        view = run.client.get(path).json
        assert view["items"][1]["status"] == "FAILED"
        assert not view["can_retry"]
        denied = run.post(f"{path}/retry")
        assert (denied.status_code, denied.json["error"]) == (409, "NO_RETRYABLE_ITEMS")
        batches = db.execute("SELECT batch_id FROM payment_batches").fetchall()
        assert batches == [(source,)]
        assert_no_new_reservations()
        db.commit()

    def assert_no_new_reservations():
        assert db.execute("SELECT count(*) FROM payments").fetchone() == (2,)
        assert db.execute(
            "SELECT count(*) FROM ledger_entries WHERE entry_type='HOLD'"
        ).fetchone() == (2,)
        assert sends == []

    assert_blocked()
    with run.app.app_context(), db.transaction():
        other = dispatch.lock(db, "clara-demo", sibling.payment_id, batch_id=source)
        dispatch.fence(db, other, run.now, "EXPIRED_OR_CANCELED_BOLETO")

    release = """INSERT INTO ledger_entries VALUES
                 ('release', 'clara-demo', %s, 'RELEASE', %s, %s, %s)"""
    with (
        pytest.raises(CheckViolation, match="matching terminal evidence"),
        db.transaction(),
    ):
        db.execute(release, (failed.payment_id, 9789, 19999, run.now))
    assert db.execute(
        "SELECT payment_id FROM ledger_entries WHERE entry_type='RELEASE'"
    ).fetchall() == [(sibling.payment_id,)]
    assert_blocked()

    db.execute(release, (failed.payment_id, 9790, 20000, run.now))
    db.commit()
    assert run.client.get(path).json["can_retry"]
    retry = run.post(f"{path}/retry")
    assert retry.status_code == 200 and retry.json["status"] == "DRAFT"
    assert db.execute(
        "SELECT bill_id FROM registry_quotes WHERE batch_id=%s",
        (retry.json["batch_id"],),
    ).fetchall() == [("bill-2",)]
    assert_no_new_reservations()
