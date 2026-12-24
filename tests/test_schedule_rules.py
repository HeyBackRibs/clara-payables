from datetime import UTC, datetime, timedelta

import pytest

from payables.schedule_rules import eligible_retry, in_slot

MORNING = datetime(2026, 12, 24, 11, tzinfo=UTC)
DAY = MORNING.date()


@pytest.mark.parametrize("noon", [True, False])
def test_only_the_authorized_sao_paulo_minute(noon):
    start = MORNING + timedelta(hours=4 if noon else 0)
    assert not in_slot(start - timedelta(microseconds=1), DAY, noon)
    assert in_slot(start, DAY, noon)
    assert in_slot(start + timedelta(seconds=59, microseconds=999999), DAY, noon)
    assert not in_slot(start + timedelta(minutes=1), DAY, noon)
    assert not in_slot(start + timedelta(days=1), DAY, noon)
    assert not in_slot(start.replace(tzinfo=None), DAY, noon)


def test_only_a_definitive_first_morning_error_received_before_noon_can_retry():
    p = {
        "scheduled": True,
        "is_noon_retry": False,
        "attempted_at_sp": MORNING,
        "settlement": DAY,
    }
    noon = MORNING + timedelta(hours=4)
    internal = "PROVIDER_INTERNAL_ERROR"
    assert eligible_retry(p, noon - timedelta(microseconds=1), internal)
    assert not eligible_retry(p, noon, internal)
    assert not eligible_retry(p, MORNING, "AMBIGUOUS_PROVIDER_ERROR")
    assert not eligible_retry(p, MORNING, "REGISTRY_TIMEOUT")
    for change in (
        {"scheduled": False},
        {"is_noon_retry": True},
        {"attempted_at_sp": None},
        {"attempted_at_sp": MORNING - timedelta(minutes=1)},
        {"batch": {"authorization_invalidated_at_sp": MORNING}},
    ):
        assert not eligible_retry(p | change, MORNING, internal)
