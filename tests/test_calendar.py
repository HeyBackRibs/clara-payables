from datetime import UTC, date, datetime, timedelta

import pytest
from psycopg import Connection

from payables.calendar import SP, resolve
from payables.seed import seed

pytestmark = pytest.mark.preflight


def test_local_decision_date_and_inclusive_cutoff(db: Connection) -> None:
    seed(db)
    today = date(2026, 12, 23)
    tomorrow = date(2026, 12, 24)
    cutoff = datetime(2026, 12, 23, 20, tzinfo=UTC)
    late = cutoff + timedelta(seconds=1)
    assert resolve(db, today, cutoff)[0] == today
    assert resolve(db, today, late)[0] == tomorrow
    assert resolve(db, tomorrow, late)[0] == tomorrow
    assert resolve(db, date(2026, 12, 19), cutoff)[0] == today

    # Midnight UTC is still the previous evening in São Paulo.
    midnight = datetime(2026, 12, 24, tzinfo=UTC)
    assert resolve(db, today, midnight)[0] == tomorrow
    with pytest.raises(ValueError, match="^CALENDAR_UNAVAILABLE$"):
        resolve(db, today, midnight.replace(tzinfo=None))


def test_provider_calendar_boundaries_and_year_end_cutoff(db: Connection) -> None:
    seed(db)
    before = datetime(2026, 7, 31, 10, tzinfo=SP)
    with pytest.raises(ValueError, match="^CALENDAR_UNAVAILABLE$"):
        resolve(db, before.date(), before)

    saturday = datetime(2026, 8, 1, 10, tzinfo=SP)
    assert resolve(db, saturday.date(), saturday)[0] == date(2026, 8, 3)
    holiday = datetime(2026, 9, 7, 10, tzinfo=SP)
    assert resolve(db, holiday.date(), holiday)[0] == date(2026, 9, 8)

    cutoff = datetime(2026, 12, 31, 17, tzinfo=SP)
    assert resolve(db, cutoff.date(), cutoff)[0] == cutoff.date()
    late = cutoff + timedelta(seconds=1)
    assert resolve(db, cutoff.date(), late)[0] == date(2027, 1, 4)

    jan4 = datetime(2027, 1, 4, 17, 0, 1, tzinfo=SP)
    assert resolve(db, jan4.date(), jan4)[0] == date(2027, 1, 5)
    assert resolve(db, date(2027, 2, 6), jan4)[0] == date(2027, 2, 10)

    last_cutoff = datetime(2027, 12, 31, 17, tzinfo=SP)
    assert resolve(db, last_cutoff.date(), last_cutoff)[0] == last_cutoff.date()
    with pytest.raises(ValueError, match="^CALENDAR_UNAVAILABLE$"):
        resolve(db, last_cutoff.date(), last_cutoff + timedelta(seconds=1))
    with pytest.raises(ValueError, match="^CALENDAR_UNAVAILABLE$"):
        resolve(db, date(2028, 1, 3), last_cutoff)


def test_holiday_and_weekend_follow_only_the_consulted_rows(db: Connection) -> None:
    seed(db)
    holiday = date(2026, 12, 25)
    now = datetime(2026, 12, 25, 10, tzinfo=SP)
    monday, version = resolve(db, holiday, now)
    assert monday == date(2026, 12, 28)
    update = (
        "UPDATE provider_calendar SET boleto_cutoff_time = '15:00' "
        "WHERE business_date = %s"
    )
    db.execute(update, (date(2026, 12, 29),))
    assert resolve(db, holiday, now) == (monday, version)
    db.execute(update, (monday,))
    assert resolve(db, holiday, now)[1] != version
    assert resolve(db, monday, datetime(2026, 12, 28, 16, tzinfo=SP))[0] == date(
        2026, 12, 29
    )
    db.execute(
        """
        UPDATE provider_calendar SET is_business_day = true, business_open_time = '08:00',
            business_close_time = '16:00', boleto_cutoff_time = '15:00'
        WHERE business_date = '2026-12-26'
        """
    )
    assert resolve(db, holiday, now)[0] == date(2026, 12, 26)


def test_missing_or_invalid_calendar_blocks_rollover(db: Connection) -> None:
    seed(db)
    now = datetime(2026, 12, 24, 17, 0, 1, tzinfo=SP)
    for missing in (24, 26, 28):
        with db.transaction(force_rollback=True):
            db.execute(
                "DELETE FROM provider_calendar WHERE business_date = %s",
                (date(2026, 12, missing),),
            )
            with pytest.raises(ValueError, match="^CALENDAR_UNAVAILABLE$"):
                resolve(db, now.date(), now)
    db.execute(
        "UPDATE provider_calendar SET boleto_cutoff_time = '24:00' "
        "WHERE business_date = '2026-12-28'"
    )
    with pytest.raises(ValueError, match="^CALENDAR_UNAVAILABLE$"):
        resolve(db, now.date(), now)
