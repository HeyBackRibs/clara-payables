from datetime import date

import pytest

from payables.registry import mock_terms, price


@pytest.mark.preflight
@pytest.mark.parametrize(
    "principal,expected",
    [
        (24, (0, 0)),
        (25, (0, 0)),
        (75, (2, 0)),
        (1999, (40, 1)),
        (10001, (200, 3)),
        (10025, (200, 3)),
        (50000, (1000, 16)),
    ],
)
def test_mock_rounds_nominal_terms_half_even(principal, expected):
    assert mock_terms(principal) == expected


@pytest.mark.preflight
@pytest.mark.parametrize("principal,interest", [(25000, 16), (50000, 33), (75000, 50)])
def test_percentage_interest_rounds_half_even_only_after_accrual(principal, interest):
    fine, daily = mock_terms(principal)
    due = date(2026, 12, 18)
    bill = {
        "due_date": due,
        "amount_centavos": principal,
        "fine_centavos": fine,
        "daily_interest_centavos": daily,
        "fine_ppm": 20000,
        "daily_interest_ppm": 330,
    }
    assert price(bill, date(2026, 12, 20), due) == (
        principal + fine + interest,
        fine,
        interest,
        None,
        2,
        2,
    )


@pytest.mark.parametrize("days,expected", [(1, 51016), (2, 51033), (3, 51050)])
def test_interest_ties_use_even_neighbor_across_whole_period(days, expected):
    due = date(2026, 12, 21)
    bill = {
        "due_date": due,
        "amount_centavos": 50000,
        "fine_ppm": 20000,
        "daily_interest_ppm": 330,
    }
    assert price(bill, date(2026, 12, 21 + days), due) == (
        expected,
        1000,
        expected - 51000,
        None,
        days,
        days,
    )


@pytest.mark.parametrize(
    "day,late,interest_days,total",
    [(24, 0, 0, 10001), (28, 0, 0, 10001), (29, 1, 3, 10210), (30, 2, 4, 10213)],
)
def test_fixed_interest_runs_from_printed_date_after_grace(
    day, late, interest_days, total
):
    bill = {
        "due_date": date(2026, 12, 26),
        "amount_centavos": 10001,
        "fine_centavos": 200,
        "daily_interest_centavos": 3,
    }
    assert price(bill, date(2026, 12, day), date(2026, 12, 28)) == (
        total,
        200 if late else 0,
        3 * interest_days,
        None,
        late,
        interest_days,
    )
