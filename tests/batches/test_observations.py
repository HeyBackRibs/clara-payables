from datetime import timedelta

import pytest

from payables.safety_checks import checks
from payables.scheduler import run_due


def _clean(db, now):
    assert checks(db, now) == {
        "breaches": {},
        "incomplete": False,
        "duplicate_payout_count": 0,
        "utility_bill_leakage_count": 0,
        "batch_pix_count": 0,
        "unauthorized_count": 0,
        "cutoff_error_count": 0,
        "cutoff_rollover_accuracy_pct": "100.00",
        "ledger_delta_centavos": 0,
    }


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        ("REGISTRY_TIMEOUT", "PROCESSING"),
        ("AMOUNT_CHANGED", "FAILED"),
        ("INVALID_PAYEE_DATA", "PARTIALLY_SETTLED"),
    ],
)
def test_refusal_timeout_and_fenced_sibling_are_not_breaches(run, db, outcome, status):
    run.policy("none")
    bid = run.review()
    run.fault("bill-1", outcome)
    form = run.code(bid)
    assert run.confirm(bid, form).json["status"] == status
    assert run.confirm(bid, form).json["status"] == status
    _clean(db, run.now)


def test_authorized_scheduled_batch_with_noon_replacement(run, db, sends):
    run.now = run.now.replace(day=23)
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    db.commit()
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    run.login("approver")
    assert run.confirm(bid, run.code(bid, "approve")).json["status"] == "SCHEDULED"
    run.fault("bill-1", "PROVIDER_INTERNAL_ERROR")
    run.now = run.now.replace(day=24, hour=8)
    run_due(clock=lambda: run.now)
    _clean(db, run.now)
    db.execute("DELETE FROM mock_payment_outcomes")
    db.commit()
    run.now = run.now.replace(hour=12)
    run_due(clock=lambda: run.now)
    assert sends == [10210, 9790, 10210]
    _clean(db, run.now)
    db.execute(
        """INSERT INTO boundary_audit_logs
           (audit_id,company_id,payment_id,batch_id,boundary,decided_at_sp,rail_classification,
            accepted,action,requested_date,effective_settlement_date,calendar_version,
            ap_payment_execution_enabled,ap_scheduled_payments_enabled)
           SELECT 'paused',company_id,payment_id,batch_id,'execution',%s,'boleto',
                  true,'dispatch',requested_date,effective_settlement_date,'v',true,false
           FROM payments WHERE is_noon_retry""",
        (run.now,),
    )
    assert checks(db, run.now)["breaches"] == {"unauthorized": run.now}


def test_authorized_rolled_pay_now_and_unmatched_posting(run, db):
    run.policy("none")
    run.now = run.now.replace(hour=17, second=1)
    bid = run.review(ids=("bill-2",))
    assert run.confirm(bid, run.code(bid)).json["status"] == "PROCESSING"
    _clean(db, run.now)
    later = run.now + timedelta(seconds=10)
    db.execute(
        """INSERT INTO ledger_entries
           SELECT 'stray',company_id,payment_id,'REVERSAL',7,10217,%s
           FROM payments WHERE batch_id=%s""",
        (later, bid),
    )
    result = checks(db, later + timedelta(minutes=1))
    assert result["breaches"] == {"ledger": later}
    assert result["ledger_delta_centavos"] == 7


def test_equal_missing_and_extra_reversals_do_not_net_across_siblings(run, db):
    run.policy("none")
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "SETTLED"
    later = run.now + timedelta(seconds=1)
    db.execute(
        """INSERT INTO reconciliation_logs
           (log_id,company_id,bill_id,payment_id,batch_id,attempt_id,idempotency_key,
            attempt_number,registry_quote_centavos,principal_centavos,fine_centavos,
            interest_centavos,status,provider_outcome,created_at_sp,settled_at_sp)
           SELECT 'unposted',company_id,bill_id,payment_id,batch_id,attempt_id,idempotency_key,
                  attempt_number,registry_quote_centavos,principal_centavos,fine_centavos,
                  interest_centavos,'REVERSED','REVERSED',%s,settled_at_sp
           FROM reconciliation_logs WHERE bill_id='bill-1' AND status='CONFIRMED_PAID'""",
        (later,),
    )
    db.execute(
        """INSERT INTO ledger_entries
           SELECT 'misposted',company_id,payment_id,'REVERSAL',10210,10210,%s
           FROM payments WHERE bill_id='bill-2'""",
        (later,),
    )
    result = checks(db, later)
    assert result["breaches"] == {"ledger": later}
    assert result["ledger_delta_centavos"] == 20420
