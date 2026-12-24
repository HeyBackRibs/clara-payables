import sys
from datetime import timedelta
from unittest.mock import patch

import pytest
from flask import got_request_exception, request
from psycopg.errors import LockNotAvailable

from payables import dispatch
from payables.__main__ import main


def test_status_lock_timeout_preserves_hold_and_finalizes_other_batch(
    run, db, reserved, sends, caplog, capsys
):
    run.policy("none")
    run.fault("bill-1", "REGISTRY_TIMEOUT")
    pending = run.review(ids=("bill-1",))
    assert run.confirm(pending, run.code(pending)).json["status"] == "PROCESSING"
    (key,) = db.execute(
        """INSERT INTO mock_payment_updates (idempotency_key, outcome)
           SELECT idempotency_key, 'PAID' FROM payments WHERE batch_id=%s
           RETURNING idempotency_key""",
        (pending,),
    ).fetchone()
    db.commit()

    ready = run.review(ids=("bill-2",))
    (claim,) = reserved(ready, run.code(ready))
    run.now += timedelta(seconds=30)
    with run.app.app_context():
        member = dispatch.lock(db, "clara-demo", claim.payment_id, batch_id=ready)
        dispatch.fence(db, member, run.now, "DISPATCH_FENCED_UNSENT")
        db.commit()

    errors = []

    def record(sender, exception, **kwargs):
        errors.append((request.path, type(exception)))

    entries = """SELECT p.status, p.dispatch_state, b.status, l.entry_type
                 FROM payments p JOIN payment_batches b USING (company_id, batch_id)
                 JOIN ledger_entries l USING (company_id, payment_id)
                 WHERE p.batch_id=%s ORDER BY l.entry_type"""
    with (
        patch.object(sys, "argv", ["payables", "recover"]),
        patch("payables.recovery.datetime") as clock,
    ):
        clock.now.return_value = run.now
        with db.transaction():
            # Backstop if the status route ever loses its two-second lock timeout.
            db.execute("SET LOCAL idle_in_transaction_session_timeout='8s'")
            db.execute("LOCK TABLE adapter_acceptance IN ACCESS EXCLUSIVE MODE")
            with (
                got_request_exception.connected_to(record),
                pytest.raises(SystemExit) as error,
            ):
                main()
            assert errors == [
                (f"/mock-registry/boletos/status/{key}", LockNotAvailable)
            ]
            assert error.value.code == 2
            stderr = capsys.readouterr().err
            assert "Recovery had 1 failure" in stderr
            assert "LockNotAvailable" in caplog.text
            diagnostics = caplog.text + stderr
            for secret in (
                key,
                "adapter_acceptance",
                "SELECT",
                "Traceback",
                "lock timeout",
            ):
                assert secret not in diagnostics
            assert db.execute(entries, (pending,)).fetchall() == [
                ("PROCESSING", "DISPATCH_SENT_UNKNOWN", "PROCESSING", "HOLD")
            ]
            assert db.execute(
                """SELECT status FROM payment_batches
                   WHERE batch_id=%s AND completed_at_sp IS NOT NULL""",
                (ready,),
            ).fetchone() == ("FAILED",)
        main()

    assert db.execute(entries, (pending,)).fetchall() == [
        ("PAID", "TERMINAL", "SETTLED", "DEBIT"),
        ("PAID", "TERMINAL", "SETTLED", "HOLD"),
    ]
    assert sends == [10210]
