"""Engineering simulations only. Each stage has its own disposable database."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from payables import balances, safety
from payables.calendar import SP
from payables.safety_rate import sample_gate
from payables.seed import seed
from tests import test_history
from tests.batches.conftest import Run
from tests.batches.rehearsal_evidence import reconcile_weeks
from tests.batches.test_outcomes import _member
from tests.stop_cases import _code

cohort = test_history.cohort


def _workspace(db, database_url, scheduling):
    seed(db)
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true,ap_scheduled_payments_enabled=%s",
        (scheduling,),
    )
    db.execute(
        "UPDATE companies SET ap_payment_execution_enabled=true,ap_scheduled_payments_enabled=%s",
        (scheduling,),
    )
    db.commit()
    return Run(db, database_url)


def _close(db):
    db.execute("""UPDATE global_flags SET ap_payment_execution_enabled=false,ap_scheduled_payments_enabled=false;
                  UPDATE companies SET ap_payment_execution_enabled=false,ap_scheduled_payments_enabled=false""")
    db.commit()
    assert db.execute("""SELECT company_id,g.ap_payment_execution_enabled,g.ap_scheduled_payments_enabled,
                     c.ap_payment_execution_enabled,c.ap_scheduled_payments_enabled,c.ap_pix_rail_enabled
                     FROM global_flags g CROSS JOIN companies c""").fetchall() == [
        ("clara-demo", False, False, False, False, False)
    ]


def _pay_week(run, first, count, rule):
    # One-centavo principal, alternating current and overdue. Independently price yesterday's fine and interest.
    day = run.now.date()
    start = day - timedelta(days=day.weekday())
    expected = {}
    for index in range(first, first + count):
        bill, code = f"bill-{index}", _code(index)
        fine = index % 7 + 1
        late = index % 2
        run.db.execute(
            """INSERT INTO bills (company_id,bill_id,type,source,payment_code,canonical_payment_code,
            due_date,amount_centavos,fine_centavos,daily_interest_centavos,payee_document,payee_name,late_terms_verified)
            VALUES ('clara-demo',%s,'boleto','typed',%s,%s,%s,1,%s,1,'00000000000002','Demo',true)""",
            (bill, code, code, day - timedelta(days=late), fine),
        )
        expected[bill] = (1, fine if late else 0, late)
    run.policy(rule)
    bid = run.review(expected, requested=day.isoformat(), week=start.isoformat())
    form = run.code(bid)
    result = run.confirm(bid, form).json
    receipts = [("submit", "demo-001", form["challenge_id"])]
    if rule == "one_approver":
        assert result["status"] == "PENDING_APPROVAL"
        run.login("approver")
        approval = run.code(bid, "approve")
        assert approval["challenge_id"] != form["challenge_id"]
        result = run.confirm(bid, approval).json
        run.login("operator")
        receipts.append(("approve", "demo-002", approval["challenge_id"]))
    assert (
        run.db.execute(
            """SELECT action,user_id,challenge_id::text FROM authorization_receipts
            WHERE batch_id=%s ORDER BY action DESC""",
            (bid,),
        ).fetchall()
        == receipts
    )
    assert result["status"] == "SETTLED" and result["total_centavos"] == result[
        "paid_centavos"
    ] == str(sum(map(sum, expected.values())))
    assert sorted(
        (r["bill_id"], r["amount_centavos"], r["status"]) for r in result["items"]
    ) == sorted((b, str(sum(parts)), "PAID") for b, parts in expected.items())
    return bid, expected


@pytest.mark.parametrize("volume", [50, 200])
def test_standard_sample(db, database_url, sends, volume):
    run = _workspace(db, database_url, scheduling=volume == 200)
    requested = []
    for first in range(1000, 1000 + volume, 25):
        rule = "none" if first % 2 == 0 else "one_approver"
        bid, bills = _pay_week(run, first, 25, rule)
        for bill, parts in bills.items():
            amount = sum(parts)
            _member(db, bid, bill, amount, "PAID")
            requested.append(amount)
        run.now += timedelta(minutes=1)
    assert sends == requested
    assert balances.balance(db, "clara-demo")[
        "available_balance_centavos"
    ] == 20000 - sum(requested)
    facts = safety.status(clock=lambda: run.now)
    assert facts["first"] == facts["paid"] == facts["resolved"] == volume
    assert facts["sample_50"] == "PASS"
    assert facts["sample_200"] == ("PASS" if volume == 200 else "HOLD")
    _close(db)
    print(
        f"Isolated sample: {volume}/{volume} first sends paid, {sum(requested)} centavos. Both policies. Zero delta."
    )


def test_thirteen_week_close(db, database_url, sends, cohort):
    test_history.reconcile_snapshot(db, cohort)
    # Capture insert order before funding; this single worker posts with a frozen clock.
    db.execute("""ALTER TABLE ledger_entries ADD COLUMN rehearsal_order
                  bigint GENERATED ALWAYS AS IDENTITY""")
    run = _workspace(db, database_url, scheduling=True)
    # Extend the demo with the eleven additional provider decision dates only.
    with db.cursor().copy(
        "COPY provider_calendar FROM STDIN WITH (FORMAT CSV, HEADER)"
    ) as copy:
        copy.write(Path(__file__).with_name("provider_calendar.csv").read_bytes())
    db.commit()
    opening = datetime(2026, 12, 21, 12, tzinfo=SP)
    # Last provider business day up to Thursday each week.
    days = {
        day
        for (day,) in db.execute("""SELECT max(business_date) FROM provider_calendar
        WHERE is_business_day AND extract(isodow FROM business_date)<=4
        GROUP BY date_trunc('week',business_date::timestamp)""")
    }
    expected = {}
    for offset in range(90):
        run.now = opening + timedelta(days=offset)
        if run.now.date() in days:
            bid, amounts = _pay_week(run, 1000 + 2 * len(expected), 2, "one_approver")
            expected[bid] = amounts
        run.now = run.now.replace(hour=23, minute=59)
        assert balances.snapshot(db, "clara-demo", run.now)
        db.commit()
    assert sends == [
        sum(cost) for bills in expected.values() for cost in bills.values()
    ]
    delivered = reconcile_weeks(db, expected)
    facts = safety.status(clock=lambda: run.now)
    assert facts["paid"] == facts["first"] == 26 and sample_gate(facts, 26) == "PASS"
    _close(db)
    print(
        f"13 weeks: {sum(sends)} centavos, {delivered} events, 90 closes, seven CSV fixtures reconciled. All flags off."
    )
