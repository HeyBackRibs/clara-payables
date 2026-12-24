from datetime import date

import pytest

from payables.registry import mock_terms, price


@pytest.mark.preflight
@pytest.mark.parametrize(
    "principal,expected",
    [
        (24, (0, 0)),
        (25, (1, 0)),
        (1999, (40, 1)),
        (10001, (200, 3)),
        (10025, (201, 3)),
    ],
)
def test_mock_rounds_each_rate_half_up_before_accrual(principal, expected):
    assert mock_terms(principal) == expected


@pytest.mark.preflight
def test_price_accrues_rounded_daily_interest_over_two_calendar_days():
    principal = 50000
    fine, daily = mock_terms(principal)
    assert (fine, daily) == (1000, 17)
    due = date(2026, 12, 18)
    bill = {
        "due_date": due,
        "amount_centavos": principal,
        "fine_centavos": fine,
        "daily_interest_centavos": daily,
    }
    assert price(bill, date(2026, 12, 20), due) == (51034, 1000, 34, None, 2)


@pytest.mark.parametrize(
    "day,late,total", [(24, 0, 10001), (28, 0, 10001), (29, 1, 10204), (30, 2, 10207)]
)
def test_fine_only_once_after_provider_due_day(day, late, total):
    bill = {
        "due_date": date(2026, 12, 26),
        "amount_centavos": 10001,
        "fine_centavos": 200,
        "daily_interest_centavos": 3,
    }
    assert price(bill, date(2026, 12, day), date(2026, 12, 28)) == (
        total,
        200 if late else 0,
        3 * late,
        None,
        late,
    )
