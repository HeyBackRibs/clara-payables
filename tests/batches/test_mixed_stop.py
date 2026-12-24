from datetime import timedelta

import pytest
from flask import request, request_started

from payables import dispatch, safety
from payables.adapter import local_registry
from payables.balances import balance
from payables.recovery import sweep
from payables.seed import DEMO_PASSWORD, DEMO_USERS
from tests.stop_cases import inject

COMPANY = "clara-demo"


def prepare_mixed(run, db, database_url, reserved):
    run.now -= timedelta(days=1)
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET daily_limit_centavos=50000, ap_scheduled_payments_enabled=true;
    """)
    db.execute(
        "INSERT INTO ledger_entries VALUES ('top-up','clara-demo',NULL,'FUNDING',30000,50000,%s)",
        (run.now,),
    )
    for bill, amount, code in (
        ("bill-3", 1999, "00190000330000000000000000000000116700000001999"),
        ("schedule", 100, "00190000330000000000000000000000900000000000000"),
    ):
        db.execute(
            """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
                   canonical_payment_code, due_date, amount_centavos, fine_centavos,
                   daily_interest_centavos, payee_document, payee_name)
               VALUES ('clara-demo', %s, 'boleto', 'typed', %s, %s, '2026-12-24',
                       %s, 0, 0, '00000000000004', 'Paper')""",
            (bill, code, code, amount),
        )
    # Neither drill send belongs to the standard first-attempt rate sample.
    db.execute("""INSERT INTO safety_faults (company_id, bill_id)
                  VALUES ('clara-demo','bill-1'), ('clara-demo','bill-2')""")
    run.policy("none")
    scheduled = run.review(ids=("schedule",))
    assert run.confirm(scheduled, run.code(scheduled)).json["status"] == "SCHEDULED"
    run.now += timedelta(days=1)
    run.fault("bill-2", "REGISTRY_TIMEOUT")
    bid = run.review(ids=("bill-1", "bill-2", "bill-3"))
    first, second, _ = reserved(bid, run.code(bid))
    registry = local_registry(database_url, COMPANY, lambda: run.now)
    with run.app.app_context():
        for claim, status in ((first, "PAID"), (second, "PROCESSING")):
            result = dispatch.send(database_url, registry, COMPANY, claim, batch_id=bid)
            assert result["status"] == status
    assert db.execute(
        """SELECT bill_id, status, dispatch_state FROM payments
           WHERE batch_id=%s AND bill_id <> 'bill-1' ORDER BY bill_id""",
        (bid,),
    ).fetchall() == [
        ("bill-2", "PROCESSING", "DISPATCH_SENT_UNKNOWN"),
        ("bill-3", "PROCESSING", "RESERVED_UNSENT"),
    ]
    assert balance(db, COMPANY) == {
        "posted_balance_centavos": 39790,
        "active_holds_centavos": 11789,
        "available_balance_centavos": 28001,
    }
    db.commit()
    return bid


def _check_members(db, bid, *, resolved):
    assert db.execute(
        """SELECT bill_id, status, rejection_code, decision FROM payments
           JOIN adapter_acceptance USING (company_id, idempotency_key)
           WHERE batch_id=%s ORDER BY bill_id""",
        (bid,),
    ).fetchall() == [
        ("bill-1", "PAID", None, "ACCEPTED"),
        ("bill-2", "FAILED", "INVALID_PAYEE_DATA", "ACCEPTED")
        if resolved
        else ("bill-2", "PROCESSING", None, "ACCEPTED"),
        ("bill-3", "FAILED", "EXECUTION_PAUSED_BY_FLAG", "FENCED_UNSENT"),
    ]
    entries = [
        ("bill-1", "DEBIT", 10210),
        ("bill-1", "HOLD", 10210),
        ("bill-2", "HOLD", 9790),
        ("bill-3", "HOLD", 1999),
        ("bill-3", "RELEASE", 1999),
    ]
    if resolved:
        entries.append(("bill-2", "RELEASE", 9790))
    assert db.execute(
        """SELECT bill_id, entry_type, l.amount_centavos FROM ledger_entries l
           JOIN payments USING (company_id, payment_id) WHERE batch_id=%s
           ORDER BY bill_id, entry_type""",
        (bid,),
    ).fetchall() == sorted(entries)
    assert db.execute("""
        SELECT status, schedule_paused, attempt_id, l.entry_type FROM payments
        LEFT JOIN ledger_entries l USING (company_id, payment_id) WHERE bill_id='schedule'
    """).fetchall() == [("SCHEDULED", True, None, None)]


def verify_mixed(run, db, database_url, bid):
    _check_members(db, bid, resolved=False)
    before = balance(db, COMPANY)
    assert before["active_holds_centavos"] == 9790
    (key,) = db.execute(
        """SELECT idempotency_key FROM reconciliation_logs
           WHERE batch_id=%s AND bill_id='bill-2' AND status='CLAIM_ACQUIRED'""",
        (bid,),
    ).fetchone()
    db.execute(
        "INSERT INTO mock_payment_updates (idempotency_key, outcome) VALUES (%s,'INVALID_PAYEE_DATA')",
        (key,),
    )
    db.commit()
    run.now += timedelta(seconds=1)
    lookups = []

    def record(sender, **kwargs):
        assert request.path != "/mock-registry/boletos/pay"
        if request.method == "GET":
            lookups.append(request.path == f"/mock-registry/boletos/status/{key}")

    with request_started.connected_to(record):
        for _ in range(2):
            sweep(database_url, clock=lambda: run.now)
            assert lookups == [True]
            assert db.execute(
                """SELECT status, paid_count, failed_count, paid_centavos FROM payment_batches
                   WHERE batch_id=%s AND completed_at_sp IS NOT NULL""",
                (bid,),
            ).fetchone() == ("PARTIALLY_SETTLED", 1, 2, 10210)
    _check_members(db, bid, resolved=True)
    assert balance(db, COMPANY) == {
        "posted_balance_centavos": before["posted_balance_centavos"],
        "active_holds_centavos": 0,
        "available_balance_centavos": before["posted_balance_centavos"],
    }


@pytest.mark.parametrize("path", ["manual", "automatic"])
def test_mixed_stop(run, db, database_url, reserved, sends, path):
    bid = prepare_mixed(run, db, database_url, reserved)
    assert sends == [10210, 9790]
    if path == "manual":
        result = safety.stop(
            database_url,
            email=DEMO_USERS["admin"][1],
            password=DEMO_PASSWORD,
            clock=lambda: run.now,
        )
    else:
        inject(db, "utility", run.now)
        result = safety.evaluate(database_url, clock=lambda: run.now)
        assert "utility" in result["breaches"]
    assert result["path"] == path and not result["enabled"]
    verify_mixed(run, db, database_url, bid)
    assert sends == [10210, 9790]
    assert balance(db, COMPANY)["available_balance_centavos"] == 39790
