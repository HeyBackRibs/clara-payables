from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from payables import safety
from payables.calendar import SP
from payables.db import connect
from payables.seed import DEMO_PASSWORD, DEMO_USERS, seed
from tests.stop_cases import inject

BREACH = datetime(2026, 12, 24, 12, tzinfo=SP)


def payment_counts(db):
    return db.execute("""
        SELECT (SELECT count(*) FROM adapter_acceptance),
               (SELECT count(*) FROM ledger_entries)
    """).fetchone()


@pytest.fixture
def rate_breach(db):
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true;
    """)
    inject(db, "rate", BREACH)
    return payment_counts(db)


def test_manual_stop_bypasses_stalled_evaluator(
    db, database_url, rate_breach, wait_for_blocked
):
    with ThreadPoolExecutor(max_workers=2) as pool:
        db.execute("LOCK TABLE safety_faults IN ACCESS EXCLUSIVE MODE")
        try:
            evaluation = pool.submit(
                safety.evaluate, database_url, clock=lambda: BREACH
            )
            wait_for_blocked(evaluation, db.info.backend_pid)
            stop = pool.submit(
                safety.stop,
                database_url,
                email=DEMO_USERS["admin"][1],
                password=DEMO_PASSWORD,
                clock=lambda: BREACH,
            )
            assert stop.result(timeout=2)["path"] == "manual"
            with connect(database_url) as observer:
                assert observer.execute(
                    "SELECT ap_payment_execution_enabled FROM global_flags"
                ).fetchone() == (False,)
            assert not evaluation.done()
        finally:
            db.rollback()
        assert evaluation.result(timeout=2)["enabled"] is False

    assert db.execute("SELECT action FROM safety_actions ORDER BY seq").fetchall() == [
        ("manual",),
        ("verified",),
    ]
    assert payment_counts(db) == rate_breach


def test_watch_pages_with_live_heartbeat_and_stalled_evidence(
    db, database_url, rate_breach
):
    safety.heartbeat(database_url, clock=lambda: BREACH)
    with ThreadPoolExecutor(max_workers=1) as pool:
        db.execute("LOCK TABLE safety_faults IN ACCESS EXCLUSIVE MODE")
        try:
            watch = pool.submit(safety.watch, database_url, clock=lambda: BREACH)
            alarm = watch.result(timeout=2)
            assert alarm["paged"] is True
            assert alarm["reason"] == "EVIDENCE_UNAVAILABLE"
            assert db.execute(
                "SELECT details->>'reason' FROM safety_actions WHERE action='page'"
            ).fetchall() == [("EVIDENCE_UNAVAILABLE",)]
        finally:
            db.rollback()
    assert payment_counts(db) == rate_breach
