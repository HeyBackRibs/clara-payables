import json
import sys
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from psycopg.errors import CheckViolation

from payables import safety
from payables.__main__ import main
from payables.calendar import SP
from payables.decisions import PAUSED
from payables.seed import seed
from tests.stop_cases import inject, send

AT = datetime(2026, 12, 24, 12, tzinfo=SP)


@pytest.mark.preflight
def test_every_path_must_be_denied_after_the_incident():
    last = AT + timedelta(seconds=300)
    good = {
        key: (PAUSED, last)
        for key in ("batch", "member", "individual", "schedule", "retry")
    }
    assert safety.prove(AT, AT, good)
    assert safety.prove(AT, AT, good, page=AT, manual=AT)
    assert not safety.prove(AT, AT, good, page=AT - timedelta(seconds=1), manual=AT)
    assert not safety.prove(AT, AT, good, page=AT + timedelta(seconds=1), manual=AT)
    assert not safety.prove(AT, AT, good, page=AT)
    assert not safety.prove(AT, AT - timedelta(seconds=1), good)
    for key in good:
        partial = good.copy()
        del partial[key]
        assert not safety.prove(AT, AT, partial)
        for error, when in [
            ("SCHEDULING_DISABLED", last),
            (PAUSED, last + timedelta(microseconds=1)),
            (PAUSED, AT - timedelta(seconds=1)),
        ]:
            assert not safety.prove(AT, AT, {**partial, key: (error, when)})


@pytest.mark.parametrize(
    "condition", ["expired", "heartbeat", "boundary", "no_heartbeat"]
)
def test_watchdog_tracks_progress_even_with_live_heartbeat(db, condition):
    seed(db)
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true; UPDATE companies SET ap_payment_execution_enabled=true"
    )
    if condition == "expired":
        send(db, 1, AT - timedelta(minutes=59))
    db.commit()
    safety.evaluate(clock=lambda: AT)
    later = AT + timedelta(seconds=60)
    if condition == "boundary":
        db.execute(
            """INSERT INTO boundary_audit_logs(audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,rejection_code,action)
                      VALUES ('deny','clara-demo','validation',%s,'pix',false,'PIX_RAIL_DISABLED','lookup')""",
            (later,),
        )
        db.commit()
    if condition != "no_heartbeat":
        safety.heartbeat(clock=lambda: later)
    watched = safety.watch(clock=lambda: later)
    expected = {"heartbeat": None, "no_heartbeat": "MISSING_HEARTBEAT"}.get(
        condition, "STALLED_WATERMARK"
    )
    assert watched["reason"] == expected
    assert watched["paged"] == bool(expected)
    assert watched["breaches"] == []


def test_watchdog_pages_after_interrupted_readback(db):
    seed(db)
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true; UPDATE companies SET ap_payment_execution_enabled=true"
    )
    inject(db, "utility", AT)
    db.execute("""CREATE TRIGGER verification_failure BEFORE INSERT ON safety_actions
                  FOR EACH ROW WHEN (NEW.action='verified') EXECUTE FUNCTION reject_mutation()""")
    db.commit()
    with pytest.raises(CheckViolation):
        safety.evaluate(clock=lambda: AT)
    assert db.execute(
        "SELECT ap_payment_execution_enabled FROM global_flags"
    ).fetchone() == (False,)
    assert safety.watch(clock=lambda: AT)["reason"] == "DENIAL_NOT_VERIFIED"


def test_cli_emits_visible_alarm_without_exposing_payee_data(db, capsys):
    seed(db)
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true; UPDATE companies SET ap_payment_execution_enabled=true"
    )
    inject(db, "batch_pix", AT)
    with patch("payables.safety.datetime", wraps=datetime) as clock:
        clock.now.return_value = AT
        with (
            patch.object(sys, "argv", ["payables", "safety", "watch"]),
            pytest.raises(SystemExit) as exit_info,
        ):
            main()
        assert exit_info.value.code == 1
        alarm = capsys.readouterr().out
        assert json.loads(alarm)["breaches"] == ["batch_pix"]
        assert "Papelaria" not in alarm
        with patch.object(sys, "argv", ["payables", "safety", "evaluate"]):
            main()
        result = json.loads(capsys.readouterr().out)
        assert result["enabled"] is False and result["master_within_deadline"] is True
        assert "effective_denial_at_sp" not in result
