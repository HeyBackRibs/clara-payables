import subprocess
import sys

import pytest

from scripts import qualify_usability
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


def run_cli(tmp_path, rows, defect=None):
    path = tmp_path / "observations.csv"
    lines = ["participant,role,outcome"]
    lines.extend(",".join(row.values()) for row in rows)
    if defect == "duplicate":
        lines[0] += ",outcome"
        lines[1:] = [line + ",unassisted" for line in lines[1:]]
        lines[-1] = "p12,approver,wrong_date,unassisted"
    elif defect == "malformed":
        lines[-1] = 'p12,approver,"unassisted'
    elif defect == "short":
        lines[-1] = "p12,approver"
    if defect != "missing":
        path.write_text("\n".join(lines), encoding="utf-8")
    return subprocess.run(
        [sys.executable, qualify_usability.__file__, path],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("defect", ["duplicate", "malformed", "short", "missing"])
def test_cli_rejects_invalid_evidence(tmp_path, rows, defect):
    result = run_cli(tmp_path, rows, defect)
    assert result.returncode == 2
    assert "HOLD" in result.stderr
    assert not result.stdout


@pytest.mark.parametrize(
    "first,last,unassisted,wrong_date,passes",
    [
        ("unassisted", "assisted", 11, 0, True),
        ("incomplete", "assisted", 10, 0, False),
        ("wrong_date", "unassisted", 11, 1, False),
    ],
)
def test_threshold(tmp_path, rows, first, last, unassisted, wrong_date, passes):
    rows[0]["outcome"] = first
    rows[-1].update(participant="p99", outcome=last)
    assert score(iter(rows)) == {
        "unassisted": unassisted,
        "wrong_date": wrong_date,
        "meets_threshold": passes,
    }
    result = run_cli(tmp_path, rows)
    assert result.returncode == (0 if passes else 1)
    assert f"Unassisted: {unassisted}/12. Wrong dates: {wrong_date}." in result.stdout
    assert ("Usability threshold met" in result.stdout) == passes
    assert ("HOLD" in result.stderr) != passes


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
