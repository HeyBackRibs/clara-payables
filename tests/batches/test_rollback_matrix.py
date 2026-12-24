from datetime import timedelta

import pytest
from psycopg.errors import CheckViolation

from payables import safety
from payables.seed import DEMO_PASSWORD, DEMO_USERS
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


@pytest.mark.parametrize("trigger", TRIGGERS)
@pytest.mark.parametrize("path", ["automatic", "stalled", "failed_write"])
@pytest.mark.parametrize("seconds", [300, 301])
def test_rollback_matrix(
    run, db, database_url, reserved, sends, trigger, path, seconds
):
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
    if path == "automatic":
        run.now = breach + timedelta(seconds=seconds)
        result = safety.evaluate(database_url, clock=clock)
        assert result["path"] == "automatic"
        assert not db.execute(
            "SELECT 1 FROM safety_actions WHERE actor IS NOT NULL"
        ).fetchone()
    else:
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
        assert notice["paged"] and notice["breach_at_sp"] == breach
        assert db.execute(
            "SELECT ap_payment_execution_enabled FROM global_flags"
        ).fetchone() == (True,)
        run.now = breach + timedelta(seconds=seconds)
        result = safety.stop(
            database_url,
            email=DEMO_USERS["admin"][1],
            password=DEMO_PASSWORD,
            clock=clock,
        )
        assert result["path"] == "manual"
        assert db.execute(
            "SELECT action,at_sp FROM safety_actions WHERE action IN ('page','manual') ORDER BY seq"
        ).fetchall() == [("page", breach + timedelta(seconds=10)), ("manual", run.now)]
    assert result["breaches"] == [trigger]
    assert (result["breach_at_sp"], result["effective_denial_at_sp"]) == (
        breach,
        run.now,
    )
    assert result["within_deadline"] is (seconds == 300)
    assert db.execute(
        "SELECT ap_payment_execution_enabled FROM global_flags"
    ).fetchone() == (False,)
    proof = db.execute(
        "SELECT details FROM safety_actions WHERE action='verified'"
    ).fetchone()[0]
    assert proof["denials"] == {
        k: ["EXECUTION_PAUSED_BY_FLAG", run.now.isoformat()]
        for k in ("batch", "member", "individual", "schedule", "retry")
    }
    verify_mixed(run, db, database_url, bid)
    assert sends == [10210, 9790]
    assert (
        db.execute(
            "SELECT count(*) FROM adapter_acceptance WHERE decision='ACCEPTED'"
        ).fetchone()
        == baseline
    )
