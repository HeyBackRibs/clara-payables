from datetime import date, datetime

import pytest

from payables.calendar import SP
from payables.history_safety import summarize

DAY = date(2026, 12, 24)
AS_OF = datetime(2026, 12, 24, 18, tzinfo=SP)
UNKNOWN = "INSUFFICIENT_DATA"
# Synthetic cobrança: general DV 1, factor 1670, face R$19.99.
BARCODE = "00191167000000019990000300000000000000000000"
LINE = "00190000330000000000000000000000116700000001999"


def _bill(bill_id: str, **changes) -> dict:
    return {
        "company_id": "a",
        "bill_id": bill_id,
        "type": "boleto",
        "payment_code": BARCODE,
        "source": "dda",
        "installment_id": None,
        "payee_document": "0001",
        "amount_centavos": 1999,
        "due_date": DAY,
        **changes,
    }


def _payment(payment_id: str, bill_id: str, **changes) -> dict:
    return {
        "company_id": "a",
        "payment_id": payment_id,
        "bill_id": bill_id,
        "paid_from": "clara_conta",
        "status": "PAID",
        "settled_at_sp": datetime(2026, 12, 23, 12, tzinfo=SP),
        "amount_centavos": 1999,
        "rail": "boleto",
        **changes,
    }


def test_counts_extra_paid_ids_but_credits_principal_once_without_rewriting_history():
    bills = [_bill("d"), _bill("t", source="typed", payment_code=LINE)]
    payments = [
        _payment("1", "d"),
        _payment("2", "t"),
        _payment("3", "t", status="REVERSED"),
        _payment("4", "d", paid_from="other_bank"),
        _payment("5", "t", settled_at_sp=AS_OF.replace(hour=19)),
    ]
    original = [row.copy() for row in bills + payments]
    result = summarize(bills, payments, DAY, DAY, AS_OF)
    assert bills + payments == original
    assert result["duplicate_bill_rows"] == result["duplicate_paid_records"] == 1
    assert result["affected_companies"] == 1
    assert result["conflict_count"] == 0
    assert result["unique_due_centavos"] == result["unique_paid_centavos"] == 1999
    assert result["unique_share_pct"] == "100.00"


def test_no_cross_tenant_or_invalid_field_dv_match():
    bills = [
        _bill("d"),
        _bill("d", company_id="b", source="upload", payment_code=LINE),
        _bill("bad", source="typed", payment_code=LINE[:9] + "4" + LINE[10:]),
    ]
    result = summarize(bills, [_payment("1", "d")], DAY, DAY, AS_OF)
    assert result["duplicate_bill_rows"] == 0
    assert result["unique_due_centavos"] == 5997
    assert result["unique_paid_centavos"] == 1999
    assert result["unique_share_pct"] == "33.33"


def test_counts_duplicates_outside_due_window_without_crediting_reversed_payment():
    earlier = date(2026, 12, 23)
    bills = [
        _bill("d"),
        _bill("u", company_id="b", due_date=earlier),
        _bill("t", company_id="b", source="typed", payment_code=LINE, due_date=earlier),
    ]
    payments = [
        _payment("1", "d", status="REVERSED"),
        _payment("1", "t", company_id="b"),
        _payment("2", "u", company_id="b"),
    ]
    result = summarize(bills, payments, DAY, DAY, AS_OF)
    assert result["duplicate_bill_rows"] == 1
    assert result["duplicate_paid_records"] == result["affected_companies"] == 1
    assert result["unique_due_centavos"] == 1999
    assert result["unique_paid_centavos"] == 0


def test_utilities_excluded_and_unknown_pix_only_affects_eligibility():
    bills = [
        _bill("t", source="typed", payment_code=LINE),
        _bill("u", type="utility_bill", payment_code="8" * 48),
    ]
    payments = [_payment("1", "t")]
    result = summarize(bills, payments, DAY, DAY, AS_OF)
    assert result["unique_share_pct"] == "50.00"
    assert result["eligible_due_centavos"] == result["eligible_paid_centavos"] == 1999
    assert result["eligible_share_pct"] == "100.00"

    bills.append(_bill("p", type="pix", source="typed", payment_code=None))
    result = summarize(bills, payments, DAY, DAY, AS_OF)
    assert result["unique_share_pct"] == "33.33"
    assert result["eligible_due_centavos"] == result["eligible_share_pct"] == UNKNOWN


@pytest.mark.parametrize(
    "change", [{"amount_centavos": 2000}, {"payee_document": "0002"}]
)
def test_conflicting_representations_withhold_unique_totals(change):
    bills = [_bill("d"), _bill("u", source="upload", payment_code=LINE, **change)]
    result = summarize(bills, [_payment("1", "d")], DAY, DAY, AS_OF)
    assert result["conflict_count"] == 1
    assert result["unique_due_centavos"] == result["unique_paid_centavos"] == UNKNOWN
    assert result["unique_share_pct"] == UNKNOWN
