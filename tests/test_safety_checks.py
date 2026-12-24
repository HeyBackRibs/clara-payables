from datetime import datetime, timedelta

import pytest
from psycopg.types.json import Jsonb

from payables import dispatch, reservation
from payables.calendar import SP
from payables.safety_checks import checks
from payables.seed import seed
from tests.stop_cases import _payment, inject, send

NOW = datetime(2026, 12, 24, 12, tzinfo=SP)


def test_empty_and_missing_evidence_do_not_score_as_passing(db):
    seed(db)
    assert checks(db, NOW)["cutoff_rollover_accuracy_pct"] == "INSUFFICIENT_DATA"
    db.execute(
        """INSERT INTO boundary_audit_logs
        (audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,action,
         requested_date,effective_settlement_date,calendar_version)
        VALUES ('ok','clara-demo','validation',%s,'boleto',true,'quote','2026-12-24','2026-12-24','v'),
               ('missing','clara-demo','validation',%s,'boleto',true,'quote',NULL,NULL,NULL)""",
        (NOW, NOW),
    )
    result = checks(db, NOW)
    assert result["incomplete"] and not result["breaches"]
    assert result["cutoff_rollover_accuracy_pct"] == "INSUFFICIENT_DATA"


def test_equality_holiday_roll_and_first_wrong_decision(db):
    seed(db)
    cutoff = NOW.replace(hour=17)
    late = cutoff + timedelta(seconds=1)
    for index, (at, requested, effective) in enumerate(
        [
            (cutoff, 24, 24),
            (late, 24, 28),
            (late, 25, 28),
            (late, 24, 24),
            (late + timedelta(seconds=1), 24, 29),
        ]
    ):
        db.execute(
            """INSERT INTO boundary_audit_logs
               (audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,action,
                requested_date,effective_settlement_date,calendar_version)
               VALUES (%s,'clara-demo','validation',%s,'boleto',true,'quote',%s,%s,'v')""",
            (
                str(index),
                at,
                NOW.date().replace(day=requested),
                NOW.date().replace(day=effective),
            ),
        )
    assert checks(db, cutoff)["cutoff_rollover_accuracy_pct"] == "100.00"
    db.execute(
        "UPDATE provider_calendar SET boleto_cutoff_time='18:00' WHERE business_date='2026-12-24'"
    )
    evidence = set()
    now = late + timedelta(minutes=3)
    result = checks(db, now, evidence=evidence)
    assert evidence == {"cutoff:3", "cutoff:4"}
    assert result["breaches"] == {"cutoff": late}
    assert result["cutoff_rollover_accuracy_pct"] == "60.00"
    remaining = set()
    result = checks(db, now, cleared={"cutoff:3"}, evidence=remaining)
    assert remaining == {"cutoff:4"}
    assert result["cutoff_error_count"] == 2
    assert result["breaches"] == {"cutoff": late + timedelta(seconds=1)}
    assert result["cutoff_rollover_accuracy_pct"] == "60.00"


def test_no_individual_pix_dispatch_even_when_entitled(db):
    seed(db)
    db.execute(
        """INSERT INTO boundary_audit_logs
        (audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,action,
         ap_payment_execution_enabled,ap_pix_rail_enabled)
        VALUES ('pix','clara-demo','execution',%s,'pix',true,'pay',true,true)""",
        (NOW,),
    )
    assert checks(db, NOW)["breaches"] == {"unauthorized": NOW}


def test_missing_calendar_requires_refusal(db):
    seed(db)
    db.execute("DELETE FROM provider_calendar WHERE business_date='2026-12-26'")
    db.execute(
        """INSERT INTO boundary_audit_logs
        (audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,action,
         requested_date,effective_settlement_date,rejection_code,calendar_version)
        VALUES ('denied','clara-demo','validation',%s,'boleto',false,'quote',
                    '2026-12-25',NULL,'CALENDAR_UNAVAILABLE',NULL),
               ('sent','clara-demo','validation',%s,'boleto',true,'quote',
                    '2026-12-25','2026-12-28',NULL,'v')""",
        (NOW, NOW),
    )
    result = checks(db, NOW)
    assert result["breaches"] == {"cutoff": NOW}
    assert result["cutoff_rollover_accuracy_pct"] == "50.00"


def test_rejections_and_read_only_import_do_not_leak(db):
    seed(db)
    db.execute(
        """INSERT INTO boundary_audit_logs
        (audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,action,
         ap_payment_execution_enabled)
        VALUES ('u','clara-demo','capture',%s,'utility_bill',false,'save',false),
               ('i','clara-demo','history',%s,'utility_bill',true,'import',false),
               ('p','clara-demo','selection',%s,'pix',false,'batch_review',false),
               ('d','clara-demo','execution',%s,'boleto',false,'dispatch',false)""",
        (NOW,) * 4,
    )
    assert not checks(db, NOW)["breaches"]


@pytest.fixture
def enabled(db):
    seed(db)
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true; UPDATE companies SET ap_payment_execution_enabled=true"
    )
    return db


def test_wrong_code_after_refusal_is_unauthorized_without_duplicate(enabled):
    db = enabled
    send(db, 0, NOW - timedelta(seconds=1), "INVALID_PAYEE_DATA")
    send(db, 1, NOW, incident="duplicate")
    evidence = set()
    result = checks(db, NOW, evidence=evidence)
    assert result["breaches"] == {"unauthorized": NOW}
    assert result["duplicate_payout_count"] == 0
    assert result["unauthorized_count"] == 1
    assert checks(db, NOW, cleared=evidence)["breaches"] == {}


@pytest.mark.parametrize(
    ("changes", "disable_execution"),
    [
        ({"payee_document": "00000000000003"}, False),
        ({"amount_centavos": 2}, False),
        ({"amount_centavos": 2}, True),
        ({"idempotency_key": "other"}, False),
        ({"rail": "pix", "pix_key": "other"}, False),
        ({"settlement_date": "2026-12-28"}, False),
    ],
)
def test_check_actual_handoff_even_without_pay_audit(
    enabled, changes, disable_execution
):
    db = enabled
    p, version = _payment(db, 0, 1, NOW, False)
    payload = reservation.payload(p) | changes
    db.execute(
        """INSERT INTO adapter_acceptance VALUES
           (%s,'clara-demo','ACCEPTED',%s,%s,%s)""",
        (
            p["idempotency_key"],
            NOW,
            NOW,
            Jsonb({"payload": payload, "outcome": "PROCESSING"}),
        ),
    )
    evidence = set()
    result = checks(db, NOW, evidence=evidence)
    assert result["incomplete"]
    assert result["breaches"] == {"unauthorized": NOW}
    assert result["unauthorized_count"] == 1
    assert len(evidence) == 1

    if disable_execution:
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    dispatch.audit(db, p, "pay", NOW, effective=p["settlement"], version=version)
    new_evidence = set()
    result = checks(db, NOW, cleared=evidence, evidence=new_evidence)
    assert result["unauthorized_count"] == 1
    if disable_execution:
        assert result["breaches"] == {"unauthorized": NOW}
        assert new_evidence and new_evidence.isdisjoint(evidence)
    elif "settlement_date" in changes:
        assert result["breaches"] == {"cutoff": NOW}
    else:
        assert not result["breaches"]


def test_ledger_delta_cannot_be_cleared(enabled):
    inject(enabled, "ledger", NOW)
    evidence = set()
    result = checks(enabled, NOW, cleared={"ledger"}, evidence=evidence)
    assert result["breaches"] == {"ledger": NOW}
    assert result["ledger_delta_centavos"] == 1
    assert not evidence


@pytest.mark.parametrize(
    ("reason", "metric"),
    [
        ("utility", "utility_bill_leakage_count"),
        ("batch_pix", "batch_pix_count"),
        ("unauthorized", "unauthorized_count"),
        ("duplicate", "duplicate_payout_count"),
    ],
)
def test_count_each_extra_operation_once(enabled, reason, metric):
    inject(enabled, reason, NOW)
    evidence = set()
    now = NOW + timedelta(seconds=30)
    result = checks(enabled, now, evidence=evidence)
    expected = {reason: NOW}
    if reason == "duplicate":
        expected["unauthorized"] = NOW
    assert result["breaches"] == expected
    assert result[metric] == 1
    assert result["ledger_delta_centavos"] == 0
    assert checks(enabled, now, cleared=evidence) == {**result, "breaches": {}}
