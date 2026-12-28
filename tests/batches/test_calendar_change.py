from datetime import datetime

import pytest

from payables.calendar import SP
from payables.scheduler import run_due
from payables.seed import seed
from tests.batches.test_charge_payment import QUOTE, SATURDAY, TYPED, _paid_once, _save
from tests.batches.test_charge_upgrade import _open_code


def test_early_weekly_batch_settles_once_without_future_calendar(run, db, sends):
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.policy("none")
    run.now = run.now.replace(day=23)
    bills = []
    for code, amount, due in (
        (TYPED, "19,99", "2026-12-24"),
        (SATURDAY, "100,01", "2026-12-26"),
    ):
        draft = run.post("/drafts").json["draft_id"]
        assert run.post(f"/drafts/{draft}/lookup", payment_code=code).status_code == 200
        bills.append(_save(run, draft, code, amount, due)["bill_id"])
    bid = run.review(bills, requested="2026-12-24")
    assert run.confirm(bid, run.code(bid)).json["status"] == "SCHEDULED"
    assert not sends

    db.execute("DELETE FROM provider_calendar WHERE business_date > '2026-12-24'")
    db.commit()
    run.now = run.now.replace(day=24, hour=8)
    for _ in range(2):
        run_due(clock=lambda: run.now)
        assert run.client.get(f"/batches/{bid}").json["status"] == "SETTLED"
        assert sorted(sends) == [1999, 10001]
        assert db.execute(
            """SELECT p.status, p.schedule_paused, q.charge_from::text, l.amount_centavos
               FROM payments p JOIN registry_quotes q ON q.quote_id=p.review_quote_id
               JOIN ledger_entries l ON l.payment_id=p.payment_id
               WHERE p.batch_id=%s AND l.entry_type='DEBIT' ORDER BY l.amount_centavos""",
            (bid,),
        ).fetchall() == [
            ("PAID", False, "2026-12-24", 1999),
            ("PAID", False, "2026-12-26", 10001),
        ]


@pytest.fixture
def scheduled(run, db, sends):
    db.execute("""
        DELETE FROM provider_calendar WHERE business_date NOT BETWEEN '2026-12-21' AND '2027-01-04';
        UPDATE provider_calendar SET is_business_day=false, business_open_time=NULL,
            business_close_time=NULL, boleto_cutoff_time=NULL WHERE business_date='2026-12-31';
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.policy("none")
    run.now = run.now.replace(day=30)
    code = _open_code(1)
    draft = run.post("/drafts").json["draft_id"]
    assert run.post(f"/drafts/{draft}/lookup", payment_code=code).json["bill"] is None
    pid = _save(run, draft, code, "19,99", "2026-12-31")["payment_id"]
    quote = run.post(
        QUOTE,
        draft_id=draft,
        canonical_payment_code=code,
        timing="schedule",
        settlement_date="2027-01-04",
    ).json
    assert (quote["days_late"], quote["quote_centavos"]) == (0, "1999")
    otp = run.post(
        f"/payments/{pid}/code", action="submit", quote_id=quote["quote_id"]
    ).json
    result = run.post(
        f"/payments/{pid}/confirm",
        action="submit",
        challenge_id=otp["challenge_id"],
        code=otp["mock_code"],
    )
    assert result.json["status"] == "SCHEDULED" and not sends
    run.now = datetime(2027, 1, 4, 8, tzinfo=SP)
    return pid, quote["quote_id"]


def _upgrade(db):
    seed(db)
    assert db.execute("""
        SELECT is_business_day FROM provider_calendar WHERE business_date='2026-12-31'
    """).fetchone() == (True,)
    db.commit()


def test_reopened_due_day_pauses_original_schedule(run, db, sends, scheduled):
    pid, quote_id = scheduled
    _upgrade(db)
    for _ in range(2):
        run_due(clock=lambda: run.now)
        assert db.execute(
            """SELECT p.status, p.schedule_paused, p.rejection_code, p.attempt_id,
                      p.review_quote_id::text, q.charge_from::text, q.settlement_date::text,
                      q.quote_centavos
               FROM payments p JOIN registry_quotes q ON q.quote_id=p.review_quote_id
               WHERE p.payment_id=%s""",
            (pid,),
        ).fetchall() == [
            (
                "SCHEDULED",
                True,
                "AMOUNT_CHANGED",
                None,
                quote_id,
                "2027-01-04",
                "2027-01-04",
                1999,
            )
        ]
        assert not sends
        assert not db.execute("""
            SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL
            UNION ALL SELECT 1 FROM adapter_acceptance
        """).fetchone()


def test_reopened_due_day_keeps_settled_price_and_key(run, db, sends, scheduled):
    pid, _ = scheduled
    run_due(clock=lambda: run.now)
    _paid_once(db, sends, pid, 1999, 0, 0, 1999)
    (key,) = db.execute(
        "SELECT idempotency_key FROM adapter_acceptance WHERE decision='ACCEPTED'"
    ).fetchone()
    quotes = """SELECT quote_id, charge_from::text, settlement_date::text, fine_centavos,
                       interest_centavos, quote_centavos FROM registry_quotes ORDER BY quote_id"""
    original = db.execute(quotes).fetchall()
    assert original and all(
        row[1:] == ("2027-01-04", "2027-01-04", 0, 0, 1999) for row in original
    )
    _upgrade(db)
    for _ in range(2):
        assert run.post(f"/payments/{pid}/reconcile").json["status"] == "PAID"
        _paid_once(db, sends, pid, 1999, 0, 0, 1999)
        assert db.execute(quotes).fetchall() == original
        assert db.execute("""
            SELECT idempotency_key, decision FROM adapter_acceptance
        """).fetchall() == [(key, "ACCEPTED")]
        assert db.execute("""
            SELECT DISTINCT idempotency_key FROM reconciliation_logs
        """).fetchall() == [(key,)]
