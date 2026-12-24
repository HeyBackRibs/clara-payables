from datetime import datetime, timedelta

import pytest

from payables.calendar import SP
from payables.safety_checks import checks
from payables.seed import seed
from tests.stop_cases import inject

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
    result = checks(db, late + timedelta(minutes=3))
    assert result["breaches"] == {"cutoff": late}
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


@pytest.mark.parametrize(
    ("reason", "metric"),
    [
        ("utility", "utility_bill_leakage_count"),
        ("batch_pix", "batch_pix_count"),
        ("unauthorized", "unauthorized_count"),
        ("duplicate", "duplicate_payout_count"),
    ],
)
def test_count_each_extra_operation_once(db, reason, metric):
    seed(db)
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true; UPDATE companies SET ap_payment_execution_enabled=true"
    )
    inject(db, reason, NOW)
    result = checks(db, NOW + timedelta(seconds=30))
    assert result["breaches"] == {reason: NOW}
    assert result[metric] == 1
    assert result["ledger_delta_centavos"] == 0
