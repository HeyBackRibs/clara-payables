from datetime import datetime, timedelta

import pytest

from payables import safety, settlement
from payables.calendar import SP
from payables.safety_rate import _rolling, rates, sample_gate
from payables.seed import seed
from tests.stop_cases import send

NOW = datetime(2026, 12, 24, 12, tzinfo=SP)
SECOND = timedelta(seconds=1)
HOUR = timedelta(hours=1)


def _sample(paid, resolved, at=NOW):
    return [(at, at, i < paid, None) for i in range(resolved)]


@pytest.mark.preflight
@pytest.mark.parametrize(
    "paid,resolved,stop",
    [
        (17, 19, False),
        (17, 20, True),
        (18, 20, False),
        (19, 20, False),
        (27, 30, False),
    ],
)
def test_rate_floor_and_strict_threshold(paid, resolved, stop):
    # All changes at one instant are observed together, independent of row order.
    for rows in (_sample(paid, resolved), reversed(_sample(paid, resolved))):
        assert _rolling(rows, NOW, None) == {
            "rolling_paid": paid,
            "rolling_resolved": resolved,
            "rate_active": stop,
            "rate_breach": NOW if stop else None,
        }


def test_expiry_crosses_threshold_without_new_outcomes_then_clears():
    rows = _sample(1, 1) + _sample(26, 29, NOW + SECOND)
    expiry = NOW + HOUR
    assert _rolling(rows, expiry - SECOND, None)["rate_breach"] is None
    assert _rolling(rows, expiry, None) == {
        "rolling_paid": 26,
        "rolling_resolved": 29,
        "rate_active": True,
        "rate_breach": expiry,
    }
    cleared = _rolling(rows, expiry + SECOND, None)
    assert cleared["rolling_resolved"] == 0
    assert not cleared["rate_active"]
    assert cleared["rate_breach"] == expiry
    # A simultaneous new success replaces the expiring one without an incident.
    assert _rolling(rows + _sample(1, 1, expiry), expiry, None)["rate_breach"] is None


def test_restart_fences_only_prior_breaches_not_old_dispatches():
    restart = NOW + HOUR
    late = restart + SECOND
    rows = _sample(17, 20) + _sample(17, 19, restart - SECOND)
    rows.append((restart - SECOND, late, False, None))
    assert _rolling(rows, restart, NOW)["rate_breach"] is None
    assert _rolling(rows, late, None)["rate_breach"] == NOW
    assert _rolling(rows, late, restart)["rate_breach"] == late
    assert _rolling(rows, late + SECOND, late)["rate_breach"] is None


def test_late_confirmation_can_clear_but_not_erase_original_breach():
    late = NOW + 20 * SECOND
    rows = _sample(17, 20) + [(NOW, late, True, None)] * 10
    assert _rolling(rows, late - SECOND, None)["rate_active"]
    assert _rolling(rows, late, None) == {
        "rolling_paid": 27,
        "rolling_resolved": 30,
        "rate_active": False,
        "rate_breach": NOW,
    }


@pytest.mark.parametrize("reversal", [False, True])
def test_post_window_result_corrects_original_cohort_only(reversal):
    late = NOW + 2 * HOUR
    rows = _sample(17, 19) + _sample(17, 19, late)
    rows.append((NOW, NOW, True, late) if reversal else (NOW, late, False, None))
    assert _rolling(rows, late - SECOND, None)["rate_breach"] is None
    assert _rolling(rows, late + SECOND, None) == {
        "rolling_paid": 17,
        "rolling_resolved": 19,
        "rate_active": False,
        "rate_breach": late,
    }
    assert _rolling(rows, late + SECOND, late)["rate_breach"] is None


@pytest.fixture
def live(db):
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled = true;
        UPDATE companies SET ap_payment_execution_enabled = true;
    """)
    return db


def test_sample_gate_uses_exact_counts_and_eligible_volume(live):
    assert sample_gate(safety.dashboard(live, NOW), 0) == "HOLD"
    for i in range(19):
        send(live, i, NOW)
    send(live, 19, NOW, "INVALID_PAYEE_DATA")
    facts = safety.dashboard(live, NOW)
    assert sample_gate(facts, 20) == "PASS"
    assert sample_gate(facts, 21) == "HOLD"
    # 968/1019 also displays 95.00%, but is just short of the floor.
    assert facts["success_pct"] == "95.00"
    assert sample_gate(dict(facts, first=1019, resolved=1019, paid=968), 20) == "HOLD"
    assert sample_gate(dict(facts, paid=18), 20) == "HOLD"
    assert sample_gate(dict(facts, first=19, resolved=19, paid=17), 19) == "HOLD"


def test_sample_gate_requires_clean_evidence_even_after_clearance(live):
    send(live, 1, NOW)
    facts = safety.dashboard(live, NOW)
    assert sample_gate(facts, 1) == "PASS"
    for field, value in {
        "incident": 1,
        "incomplete": True,
        "duplicate_payout_count": 1,
        "utility_bill_leakage_count": 1,
        "batch_pix_count": 1,
        "unauthorized_count": 1,
        "ledger_delta_centavos": -1,
        "cutoff_error_count": 1,
        "cutoff_rollover_accuracy_pct": "INSUFFICIENT_DATA",
        "unresolved": 1,
        "processing": 1,
        "resolved": 0,
    }.items():
        assert sample_gate({**facts, field: value}, 1) == "HOLD", field
    breached = dict(facts, breaches=["utility"], incomplete=True)
    assert sample_gate(breached, 50) == "ROLLBACK"
    assert sample_gate(dict(facts, rate_active=True), 50) == "ROLLBACK"


def test_actual_sends_exclude_unsent_and_faults_but_track_every_unknown(live):
    live.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel,
            status, attempt_id, dispatch_state)
        VALUES ('clara-demo', 'p', 'bill-1', 'demo-001', 'k', 'terms', 10210,
                'boleto', 'web', 'PROCESSING', 'first', 'RESERVED_UNSENT')
    """)
    live.execute(
        "INSERT INTO ledger_entries VALUES ('h','clara-demo','p','HOLD',10210,9790,%s)",
        (NOW - HOUR,),
    )
    send(live, 1, NOW - HOUR, "PROCESSING", fault=True)
    empty = rates(live, NOW)
    assert empty["first"] == 0 and empty["success_pct"] == "INSUFFICIENT_DATA"
    assert empty["over_sla"] is None
    send(live, 2, NOW - 60 * SECOND, "PROCESSING")
    report = rates(live, NOW, sla_seconds=60)
    assert report["first"] == 1 and report["success_pct"] == "0.00"
    assert report["resolved"] == 0
    assert report["processing"] == 3 and report["unresolved"] == 2
    assert report["held_centavos"] == 2
    assert report["oldest_seconds"] == 3600 and report["over_sla"] == 1


def test_original_refusal_survives_paid_replacement_and_window_expiry(live):
    send(live, 1, NOW, "INVALID_PAYEE_DATA")
    send(live, 1, NOW + HOUR, attempt=2)
    send(live, 2, NOW + HOUR, "ALREADY_PAID_ELSEWHERE")
    send(live, 2, NOW + HOUR, attempt=2)
    report = rates(live, NOW + HOUR)
    assert report["first"] == report["resolved"] == 1
    assert report["paid"] == report["rolling_resolved"] == 0
    assert report["success_pct"] == "0.00"


def test_timeouts_count_for_stage_only_until_original_key_resolution(live):
    for index in range(17):
        send(live, index, NOW)
    pending = [send(live, i, NOW, "REGISTRY_TIMEOUT") for i in range(17, 20)]
    report = rates(live, NOW)
    assert report["success_pct"] == "85.00" and report["first"] == 20
    assert report["paid"] == report["rolling_resolved"] == 17
    assert report["unresolved"] == 3 and report["rate_breach"] is None
    for index, payment in enumerate(pending, 1):
        settlement.resolve(live, payment, NOW + index * SECOND, "INVALID_PAYEE_DATA")
    report = rates(live, NOW + 4 * SECOND)
    assert report["unresolved"] == report["held_centavos"] == 0
    assert report["oldest_seconds"] is None
    assert report["rolling_resolved"] == 20 and report["rolling_paid"] == 17
    assert report["rate_breach"] == NOW + 3 * SECOND
    assert sample_gate(safety.dashboard(live, NOW + 4 * SECOND), 20) == "ROLLBACK"


def test_late_paid_then_reversed_stays_resolved(live):
    payment = send(live, 1, NOW, "PROCESSING")
    settlement.resolve(live, payment, NOW + SECOND, "PAID", settled=NOW)
    assert rates(live, NOW + SECOND)["success_pct"] == "100.00"
    payment["settled_at_sp"] = NOW
    settlement.resolve(live, payment, NOW + 2 * SECOND, "REVERSED")
    report = rates(live, NOW + 2 * SECOND)
    assert report["first"] == report["resolved"] == report["rolling_resolved"] == 1
    assert report["paid"] == report["rolling_paid"] == 0
    assert report["success_pct"] == "0.00"
