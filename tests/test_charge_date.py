from datetime import date

import pytest
from psycopg import Connection, errors

from payables.seed import seed


@pytest.fixture(autouse=True)
def workspace(db: Connection) -> None:
    seed(db)
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id, idempotency_key,
            payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('clara-demo', 'payment', 'bill-1', 'demo-001', 'key', 'terms', 10001,
                'boleto', 'web', 'DRAFT')
    """)


QUOTE = """
    INSERT INTO registry_quotes (quote_id, company_id, payment_id, bill_id, quoted_at_sp,
        requested_date, settlement_date, is_scheduled, rail, payee_document, due_date,
        principal_centavos, fine_centavos, daily_interest_centavos, interest_centavos,
        quote_centavos, rejection_code, charge_from)
    VALUES (gen_random_uuid(), 'clara-demo', 'payment', 'bill-1', now(), '2026-12-25',
        %s, false, 'boleto', '00000000000002', %s, 10001, %s, %s, %s, %s, %s, '2026-12-25')
    RETURNING charge_from
"""


def test_closed_due_dates_freeze_first_open_day_only(db: Connection) -> None:
    db.execute("DELETE FROM provider_calendar WHERE business_date = '2026-12-29'")
    for due in ("2026-12-25", "2026-12-26"):
        for settlement, fine, interest, total in (
            ("2026-12-28", 0, 0, 10001),
            ("2026-12-29", 200, 3, 10204),
        ):
            row = db.execute(
                QUOTE, (settlement, due, fine, 3, interest, total, None)
            ).fetchone()
            assert row == (date(2026, 12, 28),)
    db.execute("DELETE FROM provider_calendar")
    assert db.execute(
        "SELECT DISTINCT charge_from FROM registry_quotes"
    ).fetchall() == [(date(2026, 12, 28),)]
    assert db.execute("""
        SELECT boleto_charge_date('2026-12-26', '2026-12-25'),
               boleto_charge_date('2026-12-26', '2026-12-26')
    """).fetchone() == (date(2026, 12, 26), date(2026, 12, 26))


def test_unusable_calendar_cannot_be_skipped_or_overridden(db: Connection) -> None:
    assert db.execute("""
        SELECT boleto_charge_date('2026-12-25', '2026-12-27')
    """).fetchone() == (None,)
    for change in (
        "DELETE FROM provider_calendar WHERE business_date = '2026-12-26'",
        "UPDATE provider_calendar SET boleto_cutoff_time = '24:00' WHERE business_date = '2026-12-28'",
    ):
        with db.transaction(force_rollback=True):
            db.execute(change)
            dates = ("2026-12-29", "2026-12-25")
            with pytest.raises(errors.CheckViolation), db.transaction():
                db.execute(QUOTE, (*dates, 200, 3, 12, 10213, None))
            assert db.execute(
                QUOTE, (*dates, None, 3, None, None, "DUE_CALENDAR_UNAVAILABLE")
            ).fetchone() == (None,)


def test_quote_amounts_must_match_adjusted_lateness(db: Connection) -> None:
    maximum = 2**63 - 1
    for settlement, *terms in (
        ("2026-12-28", 200, 3, 0, 10201, None),
        ("2026-12-29", 200, 3, 12, 10213, None),
        ("2026-12-29", 200, 3, 3, 10205, None),
        ("2026-12-29", 200, 3, 3, 10204, "REGISTRY_TIMEOUT"),
        ("2026-12-30", 0, maximum, 0, 10001, None),
        ("2026-12-29", maximum, 0, 0, 10001, None),
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(QUOTE, (settlement, "2026-12-25", *terms))
