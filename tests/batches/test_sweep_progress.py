import subprocess
import sys
from datetime import timedelta
from unittest.mock import patch

import pytest
from flask import request, request_started
from psycopg import sql

from payables import dispatch
from payables.__main__ import main
from payables.recovery import RecoveryError, sweep


def _pending(run, bill):
    run.fault(bill, "REGISTRY_TIMEOUT")
    bid = run.review(ids=(bill,))
    assert run.confirm(bid, run.code(bid)).json["status"] == "PROCESSING"
    return bid


def _ready(run, reserved, bill):
    bid = run.review(ids=(bill,))
    (claim,) = reserved(bid, run.code(bid))
    run.now += timedelta(seconds=30)
    with run.app.app_context():
        member = dispatch.lock(run.db, "clara-demo", claim.payment_id, batch_id=bid)
        dispatch.fence(run.db, member, run.now, "DISPATCH_FENCED_UNSENT")
        run.db.commit()
    return bid


def _fail_event(db, bid, event):
    db.execute("""
        CREATE FUNCTION interrupt_sweep() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'injected lock failure' USING ERRCODE = '55P03';
        END $$
    """)
    db.execute(
        sql.SQL("""CREATE TRIGGER interrupt_sweep BEFORE INSERT ON outbox_events
                   FOR EACH ROW WHEN (NEW.batch_id = {} AND NEW.event_name = {})
                   EXECUTE FUNCTION interrupt_sweep()""").format(bid, event)
    )
    db.commit()


def _statuses(db):
    return db.execute("""
        SELECT p.status, b.status FROM payments p JOIN payment_batches b
        USING (company_id, batch_id) ORDER BY payment_id
    """).fetchall()


def test_restart_moves_past_permanent_timeout(run, db, database_url):
    run.policy("none")
    _pending(run, "bill-1")
    _pending(run, "bill-2")
    db.execute("""
        INSERT INTO mock_payment_updates (idempotency_key, outcome)
        SELECT idempotency_key, 'PAID' FROM payments ORDER BY payment_id DESC LIMIT 1
    """)
    db.commit()
    # A separate interpreter rules out an in-memory cursor surviving the restart.
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from datetime import datetime; from payables.recovery import sweep; "
                f"sweep(clock=lambda: datetime.fromisoformat('{run.now.isoformat()}'), limit=1)"
            ),
        ],
        check=True,
        timeout=10,
    )
    assert _statuses(db) == [("PROCESSING", "PROCESSING")] * 2
    sweep(database_url, clock=lambda: run.now, limit=1)
    assert _statuses(db) == [("PROCESSING", "PROCESSING"), ("PAID", "SETTLED")]


def test_crash_during_first_lookup_resumes_at_next_payment(
    run, db, database_url, sends
):
    class ProcessExit(BaseException):
        pass

    run.policy("none")
    _pending(run, "bill-1")
    _pending(run, "bill-2")
    (held,), (paid,) = db.execute(
        "SELECT idempotency_key FROM payments ORDER BY payment_id"
    ).fetchall()
    db.execute(
        "INSERT INTO mock_payment_updates (idempotency_key, outcome) VALUES (%s, 'PAID')",
        (paid,),
    )
    db.commit()
    lookups = []

    def interrupt(sender, **kwargs):
        if request.method == "GET":
            lookups.append(request.path)
            if len(lookups) == 1:
                raise ProcessExit

    with request_started.connected_to(interrupt):
        with pytest.raises(ProcessExit):
            sweep(database_url, clock=lambda: run.now)
        sweep(database_url, clock=lambda: run.now)

    assert lookups[:2] == [
        f"/mock-registry/boletos/status/{held}",
        f"/mock-registry/boletos/status/{paid}",
    ]
    assert _statuses(db) == [("PROCESSING", "PROCESSING"), ("PAID", "SETTLED")]
    assert db.execute("""
        SELECT entry_type FROM ledger_entries WHERE payment_id IS NOT NULL ORDER BY payment_id, entry_type
    """).fetchall() == [("HOLD",), ("DEBIT",), ("HOLD",)]
    assert len(sends) == 2


@pytest.mark.parametrize("ready", [False, True])
def test_resolution_failure_preserves_hold_and_other_work(
    run, db, database_url, reserved, ready, capsys
):
    run.policy("none")
    broken = _pending(run, "bill-1")
    if ready:
        other = _ready(run, reserved, "bill-2")
    else:
        _pending(run, "bill-2")
        (broken,), (other,) = db.execute(
            "SELECT batch_id FROM payments ORDER BY payment_id"
        ).fetchall()
    db.execute(
        """INSERT INTO mock_payment_updates (idempotency_key, outcome)
           SELECT idempotency_key, CASE WHEN batch_id=%s THEN 'INVALID_PAYEE_DATA' ELSE 'PAID' END
           FROM payments WHERE status='PROCESSING'""",
        (broken,),
    )
    _fail_event(db, broken, "ap_payment_failed")
    with pytest.raises(RecoveryError):
        sweep(database_url, clock=lambda: run.now, limit=1 if ready else 2)
    assert db.execute(
        "SELECT status FROM payment_batches WHERE batch_id=%s", (other,)
    ).fetchone() == ("FAILED" if ready else "SETTLED",)

    with (
        patch("payables.recovery.datetime") as clock,
        patch.object(sys, "argv", ["payables", "recover"]),
    ):
        clock.now.return_value = run.now
        with pytest.raises(SystemExit) as error:
            main()
    assert error.value.code == 2 and "Recovery had 1 failure" in capsys.readouterr().err
    entries = """SELECT p.status, b.status, l.entry_type FROM payments p
                 JOIN payment_batches b USING (company_id, batch_id)
                 JOIN ledger_entries l USING (company_id, payment_id)
                 WHERE p.batch_id=%s ORDER BY l.entry_type"""
    assert db.execute(entries, (broken,)).fetchall() == [
        ("PROCESSING", "PROCESSING", "HOLD")
    ]
    db.execute("DROP TRIGGER interrupt_sweep ON outbox_events")
    db.commit()
    sweep(database_url, clock=lambda: run.now)
    assert db.execute(entries, (broken,)).fetchall() == [
        ("FAILED", "FAILED", "HOLD"),
        ("FAILED", "FAILED", "RELEASE"),
    ]


def test_finalization_failure_does_not_skip_later_batch(
    run, db, database_url, reserved
):
    run.policy("none")
    _ready(run, reserved, "bill-1")
    _ready(run, reserved, "bill-2")
    first, second = db.execute(
        "SELECT batch_id FROM payment_batches ORDER BY batch_id"
    ).fetchall()
    _fail_event(db, first[0], "ap_batch_completed")
    with pytest.raises(RecoveryError):
        sweep(database_url, clock=lambda: run.now)
    assert db.execute(
        "SELECT status FROM payment_batches ORDER BY batch_id"
    ).fetchall() == [("PROCESSING",), ("FAILED",)]
    assert db.execute(
        "SELECT batch_id FROM outbox_events WHERE event_name='ap_batch_completed'"
    ).fetchall() == [second]
