from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier, Event

import pytest
from psycopg.errors import CheckViolation

from payables import safety
from payables.calendar import SP
from payables.decisions import DecisionError
from payables.safety_rate import rates
from payables.seed import DEMO_PASSWORD, DEMO_USERS, seed
from tests.stop_cases import inject, send

BREACH = datetime(2026, 12, 24, 12, tzinfo=SP)
EXPIRED = BREACH + timedelta(minutes=61)
ADMIN = {"email": DEMO_USERS["admin"][1], "password": DEMO_PASSWORD}
APPROVALS = {"product": "PM-15", "engineering": "ENG-15", "regressions": True}


def enabled(db):
    (master,) = db.execute(
        "SELECT ap_payment_execution_enabled FROM global_flags"
    ).fetchone()
    return master


@pytest.fixture(autouse=True)
def rate_breach(db):
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true;
    """)
    inject(db, "rate", BREACH)
    assert enabled(db) is True


@pytest.mark.parametrize(
    "invalid",
    [
        {"email": DEMO_USERS["operator"][1]},
        {"email": DEMO_USERS["approver"][1]},
        {"password": "wrong"},
    ],
    ids=["operator", "approver", "bad-password"],
)
def test_only_authenticated_admin_can_stop_or_restart(db, database_url, invalid):
    with pytest.raises(DecisionError):
        safety.stop(database_url, clock=lambda: BREACH, **(ADMIN | invalid))
    assert enabled(db) is True

    result = safety.stop(database_url, clock=lambda: BREACH, **ADMIN)
    assert result["path"] == "manual"
    assert result["enabled"] is enabled(db) is False
    assert db.execute(
        "SELECT actor FROM safety_actions WHERE action='manual'"
    ).fetchall() == [(DEMO_USERS["admin"][0],)]

    with pytest.raises(DecisionError):
        safety.restart(
            database_url, clock=lambda: EXPIRED, **(ADMIN | invalid), **APPROVALS
        )
    assert enabled(db) is False
    safety.restart(database_url, clock=lambda: EXPIRED, **ADMIN, **APPROVALS)
    assert enabled(db) is True


def test_restart_requires_clearance_and_preserves_each_stop(db, database_url):
    stopped = BREACH + timedelta(seconds=30)
    first = safety.evaluate(database_url, clock=lambda: stopped)
    assert first["breach_at_sp"] == BREACH
    assert first["enabled"] is enabled(db) is False
    with pytest.raises(DecisionError):
        safety.restart(database_url, clock=lambda: stopped, **ADMIN, **APPROVALS)
    assert enabled(db) is False

    assert not rates(db, EXPIRED)["rate_active"]
    for missing in (
        {"product": " "},
        {"engineering": ""},
        {"engineering": APPROVALS["product"]},
        {"regressions": False},
    ):
        with pytest.raises(DecisionError):
            safety.restart(
                database_url, clock=lambda: EXPIRED, **ADMIN, **(APPROVALS | missing)
            )
        assert enabled(db) is False

    safety.restart(database_url, clock=lambda: EXPIRED, **ADMIN, **APPROVALS)
    assert enabled(db) is True
    assert safety.evaluate(database_url, clock=lambda: EXPIRED)["enabled"] is True
    sample = rates(db, EXPIRED)
    assert (sample["paid"], sample["resolved"]) == (17, 20)

    later = EXPIRED + timedelta(minutes=1)
    inject(db, "utility", later)
    second = safety.evaluate(database_url, clock=lambda: later)
    assert second["breaches"] == ["utility"]
    assert second["breach_at_sp"] == later
    assert second["enabled"] is enabled(db) is False
    assert db.execute("""
        SELECT action, at_sp FROM safety_actions
        WHERE action IN ('automatic', 'restart') ORDER BY at_sp
    """).fetchall() == [
        ("automatic", stopped),
        ("restart", EXPIRED),
        ("automatic", later),
    ]


@pytest.mark.parametrize("manual", [False, True])
def test_restart_does_not_erase_a_breached_sample(db, database_url, manual):
    if manual:
        safety.stop(database_url, clock=lambda: BREACH, **ADMIN)
    else:
        safety.evaluate(database_url, clock=lambda: BREACH)
    safety.restart(database_url, clock=lambda: EXPIRED, **ADMIN, **APPROVALS)
    later = EXPIRED + timedelta(minutes=1)
    for index in range(20, 60):
        send(db, index, later)
    db.commit()
    report = safety.status(database_url, clock=lambda: later)
    assert report["enabled"] and not report["breaches"] and report["incident"] is None
    assert (report["paid"], report["resolved"], report["first"]) == (57, 60, 60)
    assert not report["incomplete"] and report["rate_incident_recorded"]
    assert report["sample_50"] == "HOLD"


def test_open_incident_prevents_direct_master_reenable(db, database_url):
    safety.evaluate(database_url, clock=lambda: BREACH)
    with pytest.raises(CheckViolation) as error, db.transaction():
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    assert error.value.sqlstate == "23514"
    assert enabled(db) is False


def test_stale_rate_evaluation_cannot_undo_restart(db, database_url):
    snapshot_ready = Event()
    resume = Event()
    first_call = True

    def clock():
        nonlocal first_call
        if first_call:
            first_call = False
            return BREACH
        snapshot_ready.set()
        assert resume.wait(timeout=10)
        return EXPIRED

    with ThreadPoolExecutor(max_workers=1) as pool:
        evaluation = pool.submit(safety.evaluate, database_url, clock=clock)
        try:
            assert snapshot_ready.wait(timeout=5)
            safety.stop(database_url, clock=lambda: BREACH, **ADMIN)
            safety.restart(database_url, clock=lambda: EXPIRED, **ADMIN, **APPROVALS)
        finally:
            resume.set()
        assert evaluation.result(timeout=5)["enabled"] is enabled(db) is True

    assert db.execute("""
        SELECT action FROM safety_actions
        WHERE action IN ('manual', 'restart', 'automatic', 'evaluated') ORDER BY seq
    """).fetchall() == [("manual",), ("restart",)]


def test_competing_evaluators_stop_once(db, database_url):
    ready = Barrier(2, timeout=5)

    def evaluate():
        ready.wait()
        return safety.evaluate(database_url, clock=lambda: BREACH)

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(evaluate) for _ in range(2)]
        for worker in workers:
            assert worker.result(timeout=10)["enabled"] is False
    assert enabled(db) is False
    assert db.execute(
        "SELECT actor FROM safety_actions WHERE action='automatic'"
    ).fetchall() == [(None,)]
