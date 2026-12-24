from datetime import date, datetime, timedelta

import pytest

from payables.adoption import adoption
from payables.calendar import SP

START = date(2026, 1, 1)
END = START + timedelta(days=89)
AS_OF = datetime(2026, 4, 2, 12, tzinfo=SP)
UNKNOWN = "INSUFFICIENT_DATA"
CODE = "00190000330000000000000000000000900000000000000"


def _bill(company, amount, **changes):
    return {
        "company_id": company,
        "bill_id": "b",
        "type": "boleto",
        "source": "dda",
        "payment_code": CODE,
        "due_date": START,
        "amount_centavos": amount,
        **changes,
    }


def _paid(company, day=START, **changes):
    return {
        "company_id": company,
        "bill_id": "b",
        "payment_id": "p",
        "rail": "boleto",
        "amount_centavos": 6000,
        "paid_from": "clara_conta",
        "status": "PAID",
        "settled_at_sp": datetime.combine(day, datetime.min.time(), SP),
        **changes,
    }


def test_company_scoped_principal_external_bank_and_reversal():
    companies = {"a", "b", "c"}
    bills = [
        _bill("a", 6000),
        _bill("a", 6000),
        _bill("b", 2000),
        _bill("c", 2000, type="utility_bill"),
        _bill("outside", 5000),
    ]
    payments = [_paid("a"), _paid("b", paid_from="other_bank"), _paid("outside")]
    report = adoption(companies, bills, payments * 2, START, END, AS_OF, [])
    assert report["observed"] == {
        "paid_centavos": 6000,
        "due_centavos": 10000,
        "share_pct": "60.00",
    }
    assert report["eligible"] == {
        "paid_centavos": 6000,
        "due_centavos": 8000,
        "share_pct": "75.00",
    }
    assert report["settled"] == [("boleto", 6000, 6000)]
    assert report["weekly"][0]["active_pct"] == "33.33"
    assert report["weekly"][0]["target_met"] == UNKNOWN

    payments[0]["status"] = "REVERSED"
    revised = adoption(companies, bills, payments, START, END, AS_OF, [])
    for view in ("observed", "eligible"):
        assert revised[view] == {
            **report[view],
            "paid_centavos": 0,
            "share_pct": "0.00",
        }
    assert revised["settled"] == []
    assert revised["weekly"][0]["active"] == 0


def test_due_as_of_and_settlement_windows_are_independent():
    bills = [
        _bill("a", 100),
        _bill("b", 200, due_date=END),
        _bill("c", 300, due_date=START - timedelta(days=1)),
        _bill("d", 400, due_date=END + timedelta(days=1)),
    ]
    payments = [
        _paid("a", settled_at_sp=AS_OF),
        _paid("b", settled_at_sp=AS_OF + timedelta(seconds=1)),
        _paid("c", END, amount_centavos=305),
        _paid("d", START - timedelta(days=1)),
    ]
    report = adoption(set("abcd"), bills, payments, START, END, AS_OF, [])
    assert report["observed"] == {
        "paid_centavos": 100,
        "due_centavos": 300,
        "share_pct": "33.33",
    }
    assert report["settled"] == [("boleto", 300, 305)]
    assert [week["active"] for week in report["weekly"]] == [0] * 12 + [1]
    assert report["weekly"][-1]["start"] == (END - timedelta(days=5)).isoformat()


def test_activation_threshold_uses_distinct_companies_not_bills():
    companies = {str(i) for i in range(40)}
    bills = [_bill(c, 1) for c in companies] + [_bill("0", 1, bill_id="extra")]
    payments = [_paid(str(i)) for i in range(31)] + [
        _paid("0", START + timedelta(days=6), bill_id="extra", payment_id="extra")
    ]
    report = adoption(companies, bills, payments, START, END, AS_OF, [])
    assert report["weekly"][0]["target_met"] is False
    payments.append(_paid("31"))
    report = adoption(companies, bills, payments, START, END, AS_OF, [])
    assert report["weekly"][0] == {
        "start": "2026-01-01",
        "active": 32,
        "active_pct": "80.00",
        "target_met": True,
    }


@pytest.mark.parametrize(
    "flags, due", [([], UNKNOWN), ([True, False], UNKNOWN), ([True], 100), ([False], 0)]
)
def test_historical_entitlement_only_affects_eligible_view(flags, due):
    bills = [_bill("a", 100, type="pix"), _bill("b", 200, payment_code="1" * 44)]
    evidence = [{"company_id": "a", "date": END.isoformat(), "enabled": True}]
    evidence.extend(
        {"company_id": "a", "date": "20260101", "enabled": v} for v in flags
    )
    report = adoption(
        {"a", "b"}, bills, [_paid("a", rail="pix")], START, END, AS_OF, evidence
    )
    assert report["observed"]["share_pct"] == "33.33"
    assert report["eligible"]["due_centavos"] == due
    assert report["eligible"]["share_pct"] == ("100.00" if due == 100 else UNKNOWN)


@pytest.mark.parametrize("day", ["20260101", "2026-02-30", None, []])
@pytest.mark.parametrize("reverse", [False, True])
def test_unclear_pix_entitlements_preserve_observed_share(day, reverse):
    evidence = [
        {"company_id": "a", "date": START.isoformat(), "enabled": True},
        {"company_id": "a", "date": day, "enabled": False},
    ]
    if reverse:
        evidence.reverse()
    bills = [_bill("a", 100, type="pix")]
    payments = [_paid("a", rail="pix")]
    report = adoption({"a"}, bills, payments, START, END, AS_OF, evidence)
    assert report["observed"]["share_pct"] == "100.00"
    assert report["eligible"] == {
        "due_centavos": UNKNOWN,
        "paid_centavos": UNKNOWN,
        "share_pct": UNKNOWN,
    }


@pytest.mark.parametrize("missing", ["settled_at_sp", "paid_from"])
def test_missing_confirmation_is_not_zero(missing):
    payments = [_paid("a", **{missing: None})]
    report = adoption({"a"}, [_bill("a", 10)], payments, START, END, AS_OF, [])
    assert report["observed"] == {
        "paid_centavos": UNKNOWN,
        "due_centavos": 10,
        "share_pct": UNKNOWN,
    }
    assert report["settled"] is None
    assert report["weekly"][0]["active"] == UNKNOWN
    assert report["weekly"][1]["active"] == (
        UNKNOWN if missing == "settled_at_sp" else 0
    )


def test_replayed_payment_separates_principal_from_settled_charges():
    payment = _paid("a", START + timedelta(days=1), amount_centavos=10500)
    report = adoption(
        {"a"}, [_bill("a", 10000)], [payment, payment.copy()], START, END, AS_OF, []
    )
    for view in ("observed", "eligible"):
        assert report[view]["paid_centavos"] == 10000
        assert report[view]["share_pct"] == "100.00"
    assert report["settled"] == [("boleto", 10000, 10500)]


@pytest.mark.parametrize(
    "offset, active",
    [(0, [1, 0]), (7, [UNKNOWN, UNKNOWN]), (-1, [UNKNOWN, 0])],
)
def test_distinct_same_rail_payments_conflict_even_across_weeks(offset, active):
    payments = [_paid("a"), _paid("a", START + timedelta(days=offset), payment_id="p2")]
    report = adoption({"a"}, [_bill("a", 10)], payments, START, END, AS_OF, [])
    assert report["observed"]["paid_centavos"] == 10
    assert report["settled"] is None
    assert [week["active"] for week in report["weekly"][:2]] == active


@pytest.mark.parametrize(
    "offset, active",
    [
        (-1, [UNKNOWN, 0]),
        (90, [UNKNOWN, 0]),
        (7, [UNKNOWN, UNKNOWN]),
        (1, [1, 0]),
        (None, [UNKNOWN, UNKNOWN]),
    ],
)
def test_unknown_source_can_compete_with_confirmed_payment(offset, active):
    rival = _paid("a", payment_id="p2", paid_from=None)
    if offset is None:
        rival["settled_at_sp"] = None
    else:
        rival["settled_at_sp"] += timedelta(days=offset)
    bills = [_bill("a", 10)]
    payments = [rival, _paid("a")]
    report = adoption({"a"}, bills, payments, START, END, AS_OF, [])
    assert report["observed"]["paid_centavos"] == 10
    assert report["eligible"]["paid_centavos"] == 10
    assert report["settled"] is None
    assert [week["active"] for week in report["weekly"][:2]] == active

    bills.append(_bill("a", 20, bill_id="other"))
    payments.append(_paid("a", bill_id="other", payment_id="p3"))
    report = adoption({"a"}, bills, payments, START, END, AS_OF, [])
    assert report["weekly"][0]["active"] == 1
    assert report["weekly"][1]["active"] == active[1]
    assert report["settled"] is None


def test_independent_payment_resolves_only_its_own_week():
    bills = [_bill("a", 10), _bill("a", 20, bill_id="other")]
    payments = [
        _paid("a"),
        _paid("a", START + timedelta(days=7), payment_id="p2"),
        _paid("a", bill_id="other", payment_id="p3"),
    ]
    report = adoption({"a"}, bills, payments, START, END, AS_OF, [])
    assert report["weekly"][0]["active"] == 1
    assert report["weekly"][1]["active"] == UNKNOWN
    assert report["settled"] is None


def test_conflicting_rails_cannot_supply_a_settlement_mix():
    payments = [_paid("a"), _paid("a", payment_id="second", rail="pix")]
    report = adoption({"a"}, [_bill("a", 10)], payments, START, END, AS_OF, [])
    assert report["observed"]["paid_centavos"] == 10
    assert report["settled"] is None
    payments[1]["payment_id"] = "p"
    with pytest.raises(ValueError, match="Conflicting"):
        adoption({"a"}, [_bill("a", 10)], payments, START, END, AS_OF, [])
