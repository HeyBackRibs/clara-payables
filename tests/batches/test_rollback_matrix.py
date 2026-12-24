from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import pytest
from flask import request, request_started
from psycopg.errors import CheckViolation

from payables import safety
from payables.seed import DEMO_PASSWORD, DEMO_USERS
from tests.batches.release_probes import prepare_release
from tests.batches.slot_probes import prepare_retry, probe_slots
from tests.batches.test_mixed_stop import prepare_mixed, verify_mixed
from tests.stop_cases import inject

TRIGGERS = (
    "rate",
    "duplicate",
    "utility",
    "batch_pix",
    "unauthorized",
    "cutoff",
    "ledger",
)


@pytest.fixture
def stalled_evaluator(run, database_url):
    started, scanned, resume = Event(), Event(), Event()

    def clock():
        if started.is_set():
            scanned.set()
            assert resume.wait(timeout=15)
        started.set()
        return run.now

    def stall():
        job = pool.submit(safety.evaluate, database_url, clock=clock)
        assert scanned.wait(timeout=5)
        return job, resume

    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            yield stall
        finally:
            resume.set()


def _interrupt(run, db, database_url, path, clock):
    if path == "failed_write":
        db.execute("""CREATE TRIGGER failed_stop BEFORE UPDATE ON global_flags
                      FOR EACH ROW EXECUTE FUNCTION reject_mutation()""")
        db.commit()
        with pytest.raises(CheckViolation):
            safety.evaluate(database_url, clock=clock)
        db.execute("DROP TRIGGER failed_stop ON global_flags")
        db.commit()
    else:
        safety.heartbeat(database_url, clock=clock)
    run.now += timedelta(seconds=10)
    notice = safety.watch(database_url, clock=clock)
    assert notice["paged"]
    assert db.execute(
        "SELECT ap_payment_execution_enabled FROM global_flags"
    ).fetchone() == (True,)
    return notice


@pytest.mark.parametrize("trigger", TRIGGERS)
@pytest.mark.parametrize("path", ["automatic", "stalled", "failed_write"])
@pytest.mark.parametrize("seconds", [300, 301])
def test_rollback_matrix(
    run, db, database_url, reserved, sends, trigger, path, seconds, stalled_evaluator
):
    prepare_retry(run, db, database_url)
    bid = prepare_mixed(run, db, database_url, reserved)

    def clock():
        return run.now

    assert safety.evaluate(database_url, clock=clock)["enabled"]
    assert not safety.watch(database_url, clock=clock)["paged"]
    run.now += timedelta(seconds=30)
    breach = run.now
    inject(db, trigger, breach)
    assert db.execute(
        "SELECT ap_payment_execution_enabled FROM global_flags"
    ).fetchone() == (True,)
    baseline = db.execute(
        "SELECT count(*) FROM adapter_acceptance WHERE decision='ACCEPTED'"
    ).fetchone()
    page = None
    stalled = stalled_evaluator() if path == "stalled" else None
    if path != "automatic":
        notice = _interrupt(run, db, database_url, path, clock)
        assert notice["breach_at_sp"] == breach
        page = notice["at_sp"]
        assert page == run.now

    run.now = breach + timedelta(seconds=297)
    result, _ = stop_and_probe(
        run, db, database_url, reserved, breach, seconds, page=page, stalled=stalled
    )
    expected = [trigger]
    if trigger in ("duplicate", "cutoff"):
        expected.append("unauthorized")
    assert result["breaches"] == expected and result["breach_at_sp"] == breach
    verify_mixed(run, db, database_url, bid)
    assert sends == [1, 10210, 9790]
    assert (
        db.execute(
            "SELECT count(*) FROM adapter_acceptance WHERE decision='ACCEPTED'"
        ).fetchone()
        == baseline
    )


def stop_and_probe(
    run, db, database_url, reserved, breach, seconds, *, page=None, stalled=None
):
    def clock():
        return run.now

    manual = None
    # Issue valid consent and a live dispatch lease immediately before shutdown.
    member, batch, individual = prepare_release(run, db, database_url, reserved)
    run.now += timedelta(seconds=1)
    confirmed = {}

    def race_owner(sender, **kwargs):
        # Recovery's first lookup starts after the master commit but before it can fence this owner.
        if request.method == "GET" and "member" not in confirmed:
            confirmed["member"] = member()

    with request_started.connected_to(race_owner):
        if page is None:
            result = safety.evaluate(database_url, clock=clock)
            assert result["path"] == "automatic"
            assert not db.execute(
                "SELECT 1 FROM safety_actions WHERE actor IS NOT NULL"
            ).fetchone()
        else:
            result = safety.stop(
                database_url,
                email=DEMO_USERS["admin"][1],
                password=DEMO_PASSWORD,
                clock=clock,
            )
            if stalled:
                worker, resume = stalled
                assert not worker.done()
                resume.set()
                assert worker.result(timeout=5)["superseded"]
            assert result["path"] == "manual"
            manual = run.now
            assert db.execute(
                "SELECT action,at_sp FROM safety_actions WHERE action IN ('page','manual') ORDER BY seq"
            ).fetchall() == [("page", page), ("manual", manual)]
    assert result["master_within_deadline"]
    assert db.execute(
        "SELECT ap_payment_execution_enabled FROM global_flags"
    ).fetchone() == (False,)
    assert confirmed["member"] == result["master_off_at_sp"]
    run.now += timedelta(seconds=1)
    confirmed["batch"] = batch()
    # Slot clocks select otherwise-eligible work; the incident clock measures confirmation.
    slots = probe_slots(run, db, database_url)
    assert {key: (stamp.hour, stamp.minute) for key, stamp in slots.items()} == {
        "schedule": (8, 0),
        "retry": (12, 0),
    }
    confirmed.update(dict.fromkeys(slots, clock()))
    run.now = breach + timedelta(seconds=seconds)
    confirmed["individual"] = individual()
    denials = {path: ("EXECUTION_PAUSED_BY_FLAG", at) for path, at in confirmed.items()}
    effective_denial_at_sp = max(confirmed.values())
    assert effective_denial_at_sp - breach == timedelta(seconds=seconds)
    assert safety.prove(
        breach, result["master_off_at_sp"], denials, page=page, manual=manual
    ) is (seconds <= 300)
    return result, confirmed
