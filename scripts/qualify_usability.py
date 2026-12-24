"""Score one moderated, flags-off cohort. This command cannot enable execution."""

import argparse
import csv
import re
from collections import Counter
from pathlib import Path

FIELDS = {"participant", "role", "outcome"}
COHORT = {"operator": 8, "approver": 4}
OUTCOMES = {"unassisted", "assisted", "incomplete", "wrong_date"}


def score(rows):
    seen = set()
    roles, outcomes = Counter(), Counter()
    for row in rows:
        if (
            row.keys() != FIELDS
            or not re.fullmatch(r"p[0-9]{2}", row["participant"] or "")
            or row["participant"] in seen
            or row["role"] not in COHORT
            or row["outcome"] not in OUTCOMES
        ):
            raise ValueError("Invalid or duplicate observation")
        seen.add(row["participant"])
        roles[row["role"]] += 1
        outcomes[row["outcome"]] += 1
    if roles != COHORT:
        raise ValueError("Expected 8 operators and 4 approvers")
    completed = outcomes["unassisted"]
    wrong = outcomes["wrong_date"]
    return {
        "unassisted": completed,
        "wrong_date": wrong,
        "meets_threshold": completed * 100 >= 90 * len(seen) and wrong == 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    args = parser.parse_args()
    try:
        with args.observations.open(encoding="utf-8-sig", newline="") as source:
            rows = csv.DictReader(source, strict=True)
            if not rows.fieldnames or len(rows.fieldnames) != len(FIELDS):
                raise ValueError("Invalid header")
            result = score(rows)
    except (OSError, ValueError, csv.Error):
        parser.error("HOLD: supply a complete, valid moderated cohort (see README.md).")
    print(
        f"Unassisted: {result['unassisted']}/12. Wrong dates: {result['wrong_date']}."
    )
    if not result["meets_threshold"]:
        parser.exit(1, "HOLD: repeat usability testing after corrections.\n")
    print("Usability threshold met. This does not authorize promotion.")


if __name__ == "__main__":
    main()
