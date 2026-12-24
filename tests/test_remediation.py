from datetime import datetime, timedelta

import pytest

from payables import safety
from payables.calendar import SP
from payables.decisions import DecisionError
from payables.seed import DEMO_PASSWORD, DEMO_USERS, seed
from tests.stop_cases import inject, send

NOW = datetime(2026, 12, 24, 12, tzinfo=SP)
APPROVED = {
    "email": DEMO_USERS["admin"][1],
    "password": DEMO_PASSWORD,
    "product": "prod-15",
    "engineering": "eng-15",
    "regressions": True,
}


@pytest.fixture(autouse=True)
def clean_sample(db):
    seed(db)
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true; UPDATE companies SET ap_payment_execution_enabled=true"
    )
    send(db, 500, NOW - timedelta(minutes=1))
    db.commit()


def test_new_source_invalidates_remediation_and_repeated_incident_trips_again(db):
    inject(db, "utility", NOW)
    assert safety.evaluate(clock=lambda: NOW)["breaches"] == ["utility"]
    first = safety.status(clock=lambda: NOW)
    with pytest.raises(DecisionError, match="REMEDIATION_REQUIRED"):
        safety.restart(**APPROVED, clock=lambda: NOW)
    inject(db, "utility", NOW)
    review = safety.status(clock=lambda: NOW)
    assert first["clearance_digest"] != review["clearance_digest"]
    with pytest.raises(DecisionError, match="REMEDIATION_REQUIRED"):
        safety.restart(
            **APPROVED,
            clock=lambda: NOW,
            remediation="fix-1",
            clearance=first["clearance_digest"],
        )
    safety.restart(
        **APPROVED,
        clock=lambda: NOW,
        remediation="fix-2",
        clearance=review["clearance_digest"],
    )
    sample = safety.evaluate(clock=lambda: NOW)
    assert (
        sample["enabled"]
        and sample["breaches"] == []
        and sample["utility_bill_leakage_count"] == 2
    )
    # New evidence has the same category and even the same timestamp.
    inject(db, "utility", NOW)
    again = safety.evaluate(clock=lambda: NOW)
    assert not again["enabled"] and again["breaches"] == ["utility"]
    with pytest.raises(DecisionError, match="REMEDIATION_REQUIRED"):
        safety.restart(
            **APPROVED,
            clock=lambda: NOW,
            remediation="fix-2",
            clearance=review["clearance_digest"],
        )
    assert db.execute("""SELECT details->>'remediation',jsonb_array_length(details->'cleared')
        FROM safety_actions WHERE action='restart'""").fetchall() == [("fix-2", 2)]
    assert db.execute(
        "SELECT count(*) FROM safety_actions WHERE action='automatic'"
    ).fetchone() == (2,)


def test_attestation_cannot_override_a_centavo_delta(db):
    inject(db, "ledger", NOW)
    safety.evaluate(clock=lambda: NOW)
    summary = safety.status(clock=lambda: NOW)
    assert summary["ledger_delta_centavos"] == 1
    with pytest.raises(DecisionError, match="RESTART_BLOCKED"):
        safety.restart(
            **APPROVED,
            clock=lambda: NOW,
            remediation="fix-2",
            clearance=summary["clearance_digest"],
        )
    assert not safety.status(clock=lambda: NOW)["enabled"]
