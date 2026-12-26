from datetime import date

import pytest
from psycopg import Connection, errors

from payables.seed import seed


@pytest.fixture(autouse=True)
def workspace(db: Connection) -> None:
    seed(db)
    db.execute("""
        UPDATE bills SET due_date = '2026-12-25' WHERE bill_id = 'bill-1';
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
    for due, accrued in (("2026-12-25", 12), ("2026-12-26", 9)):
        db.execute("UPDATE bills SET due_date = %s WHERE bill_id = 'bill-1'", (due,))
        for settlement, fine, interest, total in (
            ("2026-12-28", 0, 0, 10001),
            ("2026-12-29", 200, accrued, 10201 + accrued),
        ):
            row = db.execute(
                QUOTE, (settlement, due, fine, 3, interest, total, None)
            ).fetchone()
            assert row == (date(2026, 12, 28),)
    db.execute("DELETE FROM provider_calendar")
    assert db.execute(
        "SELECT DISTINCT charge_from, pricing_version, nominal_fine_centavos FROM registry_quotes"
    ).fetchall() == [(date(2026, 12, 28), 2, 200)]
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
    for settlement, *terms in (
        ("2026-12-28", 200, 3, 0, 10201, None),
        ("2026-12-29", 200, 3, 3, 10204, None),
        ("2026-12-29", 200, 3, 12, 10214, None),
        ("2026-12-29", 199, 3, 12, 10212, None),
        ("2026-12-29", 200, 3, 12, 10213, "REGISTRY_TIMEOUT"),
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(QUOTE, (settlement, "2026-12-25", *terms))


@pytest.mark.parametrize(
    "verified",
    [
        pytest.param(False, id="linked-explicit-false", marks=pytest.mark.preflight),
        pytest.param(None, id="typed-unlinked-null"),
    ],
)
def test_zero_quote_in_grace_requires_verified_terms(
    db: Connection, verified: bool | None
) -> None:
    if verified is None:
        db.execute(
            "UPDATE bills SET source='typed', installment_id=NULL WHERE bill_id='bill-1'"
        )
    db.execute(
        """UPDATE bills SET late_terms_verified=%s, fine_centavos=0, daily_interest_centavos=0
           WHERE bill_id='bill-1'""",
        (verified,),
    )
    dates = ("2026-12-28", "2026-12-25")
    success = (*dates, 0, 0, 0, 10001, None)
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute(QUOTE, success)

    db.execute(QUOTE, (*dates, None, 0, None, None, "REGISTRY_TIMEOUT"))
    db.execute("UPDATE bills SET late_terms_verified=true WHERE bill_id='bill-1'")
    db.execute(QUOTE, success)
    assert db.execute("""
        SELECT pricing_version, charge_from, rejection_code, nominal_fine_centavos,
               daily_interest_centavos, fine_centavos, interest_centavos, quote_centavos
        FROM registry_quotes WHERE payment_id='payment' ORDER BY rejection_code NULLS LAST
    """).fetchall() == [
        (2, date(2026, 12, 28), "REGISTRY_TIMEOUT", None, 0, None, None, None),
        (2, date(2026, 12, 28), None, 0, 0, 0, 0, 10001),
    ]


def test_fixed_charge_overflow_is_a_quote_violation(db: Connection) -> None:
    maximum = 2**63 - 1
    for fine, daily in ((0, maximum), (maximum, 0)):
        db.execute(
            """UPDATE bills SET fine_centavos=%s, daily_interest_centavos=%s
               WHERE bill_id='bill-1'""",
            (fine, daily),
        )
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(QUOTE, ("2026-12-29", "2026-12-25", fine, daily, 0, 10001, None))


def test_bill_percentages_require_verified_matching_nominal_terms(
    db: Connection,
) -> None:
    db.execute("UPDATE bills SET late_terms_verified=true WHERE bill_id='bill-1'")
    for terms in (
        "fine_ppm=20000",
        "daily_interest_ppm=330",
        "fine_ppm=-1, daily_interest_ppm=330",
        "fine_ppm=20000, daily_interest_ppm=-1",
        "fine_ppm=20000, daily_interest_ppm=330, late_terms_verified=false",
        "fine_ppm=20000, daily_interest_ppm=330, late_terms_verified=NULL",
        "fine_ppm=20000, daily_interest_ppm=330, fine_centavos=199",
        "fine_ppm=20000, daily_interest_ppm=330, daily_interest_centavos=4",
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(f"UPDATE bills SET {terms} WHERE bill_id='bill-1'")


RATE_QUOTE = """
    INSERT INTO registry_quotes (quote_id, company_id, payment_id, bill_id, quoted_at_sp,
        requested_date, settlement_date, is_scheduled, rail, payee_document, due_date,
        principal_centavos, fine_centavos, daily_interest_centavos, interest_centavos,
        quote_centavos, nominal_fine_centavos, fine_ppm, daily_interest_ppm, pricing_version)
    VALUES (gen_random_uuid(), 'clara-demo', 'payment', 'bill-1', now(), '2026-12-25',
        %(settlement)s, false, 'boleto', '00000000000002', %(due)s, %(principal)s,
        %(fine)s, %(daily)s, %(interest)s, %(total)s, %(nominal)s, %(fine_ppm)s,
        %(daily_ppm)s, %(version)s)
    RETURNING charge_from
"""


def test_rate_quote_rejects_legacy_math_and_substituted_evidence(
    db: Connection,
) -> None:
    db.execute("""
        UPDATE bills SET late_terms_verified=true, fine_ppm=20000, daily_interest_ppm=330
        WHERE bill_id='bill-1'
    """)
    terms = {
        "settlement": "2026-12-29",
        "due": "2026-12-25",
        "principal": 10001,
        "fine": 200,
        "daily": 3,
        "interest": 13,
        "total": 10214,
        "nominal": 200,
        "fine_ppm": 20000,
        "daily_ppm": 330,
        "version": 2,
    }
    assert db.execute(RATE_QUOTE, terms).fetchone() == (date(2026, 12, 28),)
    on_time = {
        **terms,
        "settlement": "2026-12-28",
        "fine": 0,
        "interest": 0,
        "total": 10001,
    }
    assert db.execute(RATE_QUOTE, on_time).fetchone() == (date(2026, 12, 28),)
    for change in (
        {"interest": 3, "total": 10204},
        {"interest": 12, "total": 10213},
        {"due": "2026-12-26", "interest": 10, "total": 10211},
        {"principal": 10000, "total": 10213},
        {"fine": None},
        {"interest": None},
        {"total": None},
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(RATE_QUOTE, terms | change)
    for change in (
        {"version": None},
        {"version": 1},
        {"fine_ppm": None, "daily_ppm": None},
        {"fine_ppm": None},
        {"daily_ppm": None},
        {"fine_ppm": 20001},
        {"daily_ppm": 331},
        {"daily": 4},
        {"nominal": 0},
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(RATE_QUOTE, on_time | change)


def test_half_even_on_fine_and_full_interest_not_rounded_days(db: Connection) -> None:
    # 10001 * 50% = 5000.5; three days accrue 15001.5.
    db.execute("""
        UPDATE bills SET due_date='2026-12-26', late_terms_verified=true,
            fine_ppm=500000, daily_interest_ppm=500000, fine_centavos=5000,
            daily_interest_centavos=5000 WHERE bill_id='bill-1'
    """)
    terms = {
        "settlement": "2026-12-29",
        "due": "2026-12-26",
        "principal": 10001,
        "fine": 5000,
        "daily": 5000,
        "interest": 15002,
        "total": 30003,
        "nominal": 5000,
        "fine_ppm": 500000,
        "daily_ppm": 500000,
        "version": 2,
    }
    assert db.execute(RATE_QUOTE, terms).fetchone() == (date(2026, 12, 28),)
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute(RATE_QUOTE, terms | {"interest": 15000, "total": 30001})
