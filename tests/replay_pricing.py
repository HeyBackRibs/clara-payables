import csv
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from psycopg import Connection

from payables import pilot_csv, registry

_DATA = Path(__file__).resolve().parents[1] / "data"


def _rows(source: str) -> Iterator[dict[str, str]]:
    with (_DATA / f"{source}.csv").open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        if sorted(reader.fieldnames or []) != sorted(pilot_csv.FIELDS[source].values()):
            pytest.fail(f"Unexpected headers in {source}.csv")
        has_rows = False
        for row in reader:
            has_rows = True
            if None in row or None in row.values():
                pytest.fail(f"Incomplete record in {source}.csv")
            yield row
        if not has_rows:
            pytest.fail(f"Empty {source}.csv")


def _scaled(value: str, scale: int) -> int:
    numerator, denominator = Decimal(value).as_integer_ratio()
    units, remainder = divmod(numerator * scale, denominator)
    if remainder:
        pytest.fail("Source value cannot be represented exactly in centavos or ppm")
    return units


def _load_calendar(db: Connection) -> None:
    statement = """
        COPY public.provider_calendar (business_date, is_business_day, business_open_time,
            business_close_time, boleto_cutoff_time, timezone) FROM STDIN
    """
    with db.cursor() as cur, cur.copy(statement) as copy:
        for row in _rows("provider_calendar"):
            business = {"yes": True, "no": False}[row["business_day"]]
            # The pilot omits hours; demo hours only satisfy the calendar schema.
            copy.write_row(
                (
                    row["date"],
                    business,
                    "08:00" if business else None,
                    "18:00" if business else None,
                    row["boleto_cutoff"] or None,
                    row["time_zone"],
                )
            )


def test_clara_boleto_settlements_match_registry(db: Connection) -> None:
    _load_calendar(db)
    bills = {}
    for row in _rows("bills"):
        key = row["company_id"], row["bill_id"]
        if key in bills:
            pytest.fail("Ambiguous company/bill reference")
        bills[key] = row

    samples = mismatches = absolute_centavos = 0
    for payment in _rows("payments"):
        if (
            payment["status"] != "paid"
            or payment["paid_from"] != "clara"
            or payment["rail"] != "boleto"
        ):
            continue
        source = bills.get((payment["company_id"], payment["bill_id"]))
        if source is None:
            pytest.fail("Missing bill for a successful Clara boleto settlement")
        if source["type"] != "boleto":
            continue
        bill = {
            "due_date": date.fromisoformat(source["due_date"]),
            "amount_centavos": _scaled(source["face_amount_brl"], 100),
            "fine_ppm": _scaled(source["fine_percent"], 10_000),
            "daily_interest_ppm": _scaled(source["daily_interest_percent"], 10_000),
        }
        settled_at = pilot_csv.parse("settled_at_sp", payment["settled_at"])
        assert isinstance(settled_at, datetime)
        settlement = settled_at.date()
        (charge_from,) = db.execute(
            "SELECT public.boleto_charge_date(%s, %s)", (bill["due_date"], settlement)
        ).fetchone()
        total, _, _, error, _, _ = registry.price(bill, settlement, charge_from)
        if error:
            pytest.fail(f"Unable to replay settlement: {error}")
        difference = abs(total - _scaled(payment["amount_brl"], 100))
        samples += 1
        mismatches += difference != 0
        absolute_centavos += difference

    print(f"{samples=} {mismatches=} {absolute_centavos=}")
    assert samples > 0
    assert mismatches == 0
