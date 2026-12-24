"""Stage 2 simulations, separate from standard attempts and the deadline matrix."""

import json
from datetime import timedelta

import pytest

from payables import safety
from payables.balances import balance
from payables.decisions import DecisionError
from tests.batches import test_rollback_matrix as matrix
from tests.batches.slot_probes import prepare_retry
from tests.batches.test_mixed_stop import prepare_mixed, verify_mixed
from tests.stop_cases import COMPANY, inject
from tests.test_safety_controller import ADMIN, enabled

stalled_evaluator = matrix.stalled_evaluator


def _page(run, database_url, worker, breach, seconds):
    def clock():
        return run.now

    safety.heartbeat(database_url, clock=clock)
    run.now += timedelta(seconds=15)
    notice = safety.watch(database_url, clock=clock)
    assert notice["paged"] and notice["reason"] == "UNHANDLED_BREACH"
    assert notice["breach_at_sp"] == breach
    assert notice["at_sp"] == run.now
    # Keep reporting liveness through the simulated on-call response.
    for offset in range(15, seconds - 2, 15):
        run.now = breach + timedelta(seconds=offset)
        assert not worker.done()
        safety.heartbeat(database_url, clock=clock)
    return notice["at_sp"]


@pytest.fixture
def drill(run, db, database_url, reserved, sends):
    def clock():
        return run.now

    def rehearse(trigger, seconds, stall=None):
        prepare_retry(run, db, database_url)
        bid = prepare_mixed(run, db, database_url, reserved)
        assert safety.evaluate(database_url, clock=clock)["enabled"]
        assert not safety.watch(database_url, clock=clock)["paged"]
        run.now += timedelta(seconds=30)
        breach = run.now
        inject(db, trigger, breach)
        assert enabled(db)
        assert sends == [1, 10210, 9790]
        paid, resolved = (17, 20) if trigger == "rate" else (0, 0)
        page = manual = None
        if stall:
            worker, resume = stall()
            page = _page(run, database_url, worker, breach, seconds)
            assert enabled(db)

        run.now = breach + timedelta(seconds=seconds - 3)
        result, confirmed = matrix.stop_and_probe(
            run, db, database_url, reserved, breach, seconds, page=page
        )
        assert result["breaches"] == [trigger] and result["breach_at_sp"] == breach
        assert set(confirmed) == {"member", "batch", "individual", "schedule", "retry"}
        effective = max(confirmed.values())
        assert result["master_off_at_sp"] < effective <= breach + timedelta(seconds=300)
        if stall:
            assert not worker.done()
            resume.set()
            assert worker.result(timeout=5)["superseded"]
            ((manual,),) = db.execute(
                "SELECT at_sp FROM safety_actions WHERE action='manual' AND actor IS NOT NULL"
            ).fetchall()
            assert breach <= page <= manual <= result["master_off_at_sp"]
        else:
            assert not db.execute(
                "SELECT 1 FROM safety_actions WHERE actor IS NOT NULL OR action='page'"
            ).fetchone()

        verify_mixed(run, db, database_url, bid)
        facts = safety.status(database_url, clock=clock)
        assert (facts["rolling_paid"], facts["rolling_resolved"]) == (paid, resolved)
        assert facts["utility_bill_leakage_count"] == int(trigger == "utility")
        assert not (facts["processing"] or facts["unresolved"])
        assert facts["ledger_delta_centavos"] == facts["duplicate_payout_count"] == 0
        if stall:
            assert facts["rate_active"] and not facts["incomplete"]
            with pytest.raises(DecisionError, match="^RESTART_BLOCKED$"):
                safety.restart(
                    database_url,
                    clock=clock,
                    **ADMIN,
                    product="PM-17",
                    engineering="ENG-17",
                    regressions=True,
                )
        assert not enabled(db)
        assert sends == [1, 10210, 9790]
        (accepted,) = db.execute(
            "SELECT count(*) FROM adapter_acceptance WHERE decision='ACCEPTED'"
        ).fetchone()
        assert accepted == 3 + resolved
        final = balance(db, COMPANY)
        assert final == {
            "posted_balance_centavos": 39790 - paid,
            "active_holds_centavos": 0,
            "available_balance_centavos": 39790 - paid,
        }
        report = {
            "simulation": "stage_2_rollback",
            "trigger": trigger,
            "path": result["path"],
            "breach_at_sp": breach,
            "watchdog_page_at_sp": page,
            "manual_action_at_sp": manual,
            "master_off_at_sp": result["master_off_at_sp"],
            "denials_at_sp": confirmed,
            "effective_denial_at_sp": effective,
            "elapsed_seconds": (effective - breach) // timedelta(seconds=1),
            "new_sends": len(sends) - 3,
            "rolling_paid": facts["rolling_paid"],
            "rolling_resolved": facts["rolling_resolved"],
            **final,
        }

        def as_sp(stamp):
            return stamp.astimezone(breach.tzinfo).isoformat()

        print(json.dumps(report, default=as_sp))

    return rehearse


def test_automatic_utility_breach(drill):
    drill("utility", 90)


def test_automatic_rolling_breach(drill):
    drill("rate", 120)


def test_simulated_on_call_stop_during_stalled_evaluation(drill, stalled_evaluator):
    drill("rate", 180, stalled_evaluator)
