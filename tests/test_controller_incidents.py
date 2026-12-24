from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from psycopg.errors import CheckViolation

from payables import safety
from payables.calendar import SP
from payables.seed import DEMO_PASSWORD, DEMO_USERS, seed
from tests.stop_cases import inject

BREACH = datetime(2026, 12, 24, 12, tzinfo=SP)
ADMIN = {"email": DEMO_USERS["admin"][1], "password": DEMO_PASSWORD}


@pytest.fixture(autouse=True)
def rate_breach(db):
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true;
    """)
    inject(db, "rate", BREACH)


def test_breach_with_master_already_off_opens_one_verified_incident(db, database_url):
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    db.commit()
    sample = safety.status(database_url, clock=lambda: BREACH)
    assert sample["enabled"] is False
    assert (sample["rolling_paid"], sample["rolling_resolved"]) == (17, 20)

    first = safety.evaluate(database_url, clock=lambda: BREACH)
    assert first["path"] == "automatic"
    assert first["breach_at_sp"] == BREACH
    assert first["breaches"] == ["rate"]
    with pytest.raises(CheckViolation), db.transaction():
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")

    later = BREACH + timedelta(seconds=30)
    assert safety.evaluate(database_url, clock=lambda: later)["enabled"] is False
    assert db.execute("""
        SELECT action, at_sp, breach_at_sp, reasons FROM safety_actions
        WHERE action IN ('automatic', 'verified') ORDER BY seq
    """).fetchall() == [
        ("automatic", BREACH, BREACH, ["rate"]),
        ("verified", BREACH, BREACH, ["rate"]),
    ]


@pytest.mark.parametrize("delay, within", [(300, True), (301, False)])
def test_manual_stop_retains_first_breach_page_during_outage(
    db, database_url, delay, within
):
    first = BREACH + timedelta(seconds=10)
    page = safety.watch(database_url, clock=lambda: first)
    assert page["paged"] and page["reason"] == "UNHANDLED_BREACH"
    outage = BREACH + timedelta(seconds=20)
    with ThreadPoolExecutor(max_workers=1) as pool:
        db.execute("LOCK TABLE safety_faults IN ACCESS EXCLUSIVE MODE")
        try:
            watch = pool.submit(safety.watch, database_url, clock=lambda: outage)
            alarm = watch.result(timeout=2)
            assert alarm["paged"] and alarm["reason"] == "EVIDENCE_UNAVAILABLE"
        finally:
            db.rollback()

    stopped = BREACH + timedelta(seconds=delay)
    result = safety.stop(database_url, clock=lambda: stopped, **ADMIN)
    assert result["path"] == "manual"
    assert result["breach_at_sp"] == BREACH
    assert result["breaches"] == ["rate"]
    assert result["master_within_deadline"] is within
    assert db.execute("""
        SELECT breach_at_sp, reasons, (details->>'page_at')::timestamptz
        FROM safety_actions WHERE action='manual'
    """).fetchall() == [(BREACH, ["rate"], first)]


def test_interrupted_second_verification_never_shows_previous_readback(
    db, database_url
):
    safety.evaluate(database_url, clock=lambda: BREACH)
    first = safety.status(database_url, clock=lambda: BREACH)
    assert first["last_verification"]["confirmed"] is True
    assert first["verification_pending"] is False

    expired = BREACH + timedelta(minutes=61)
    safety.restart(
        database_url,
        clock=lambda: expired,
        **ADMIN,
        product="PM-15",
        engineering="ENG-15",
        regressions=True,
    )
    later = expired + timedelta(minutes=1)
    inject(db, "utility", later)
    db.execute("""
        CREATE TRIGGER verification_failure BEFORE INSERT ON safety_actions
        FOR EACH ROW WHEN (NEW.action='verified') EXECUTE FUNCTION reject_mutation()
    """)
    db.commit()
    with pytest.raises(CheckViolation):
        safety.evaluate(database_url, clock=lambda: later)

    current = safety.status(database_url, clock=lambda: later)
    assert current["enabled"] is False
    assert current["breaches"] == ["utility"]
    assert current["last_verification"] is None
    assert current["verification_pending"] is True
