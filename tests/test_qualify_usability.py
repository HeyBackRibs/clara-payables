import pytest

from scripts.qualify_usability import score


@pytest.fixture
def rows():
    return [
        {
            "participant": f"p{i:02d}",
            "role": "operator" if i <= 8 else "approver",
            "outcome": "unassisted",
        }
        for i in range(1, 13)
    ]


@pytest.mark.parametrize(
    "first,last,unassisted,wrong_date,passes",
    [
        ("unassisted", "assisted", 11, 0, True),
        ("incomplete", "assisted", 10, 0, False),
        ("wrong_date", "unassisted", 11, 1, False),
    ],
)
def test_threshold(rows, first, last, unassisted, wrong_date, passes):
    rows[0]["outcome"] = first
    rows[-1].update(participant="p99", outcome=last)
    assert score(iter(rows)) == {
        "unassisted": unassisted,
        "wrong_date": wrong_date,
        "meets_threshold": passes,
    }


@pytest.mark.parametrize("count", [0, 11, 13])
def test_requires_full_cohort(rows, count):
    rows.append(dict(rows[-1], participant="p13"))
    with pytest.raises(ValueError):
        score(rows[:count])


@pytest.mark.parametrize(
    "change",
    [
        {"participant": "p01"},
        {"participant": "p1"},
        {"participant": "p123"},
        {"participant": "p\uff11\uff12"},
        {"role": "operator"},
        {"role": "observer"},
        {"outcome": "unknown"},
        {"outcome": "assisted,wrong_date"},
        {"outcome": None},
        {"notes": ""},
    ],
)
def test_rejects_invalid_or_ambiguous_evidence(rows, change):
    rows[-1].update(change)
    with pytest.raises(ValueError):
        score(rows)


def test_rejects_missing_outcome(rows):
    del rows[-1]["outcome"]
    with pytest.raises(ValueError):
        score(rows)
