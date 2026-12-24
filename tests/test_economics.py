from datetime import date, datetime, timedelta

import pytest

from payables.economics import economics

_START = date(2026, 1, 1)
_END = date(2026, 3, 31)
_AS_OF = datetime.fromisoformat("2026-04-02T12:00:00-03:00")
_UNKNOWN = "INSUFFICIENT_DATA"
_COGS = "variable_rail_and_registry_cogs_brl"
_PAYMENT = {
    "company_id": "a",
    "payment_id": "p",
    "amount_centavos": 1000,
    "status": "PAID",
    "paid_from": "clara_conta",
    "settled_at_sp": datetime.fromisoformat("2026-01-01T15:00:00-03:00"),
}
_SETTLED = [
    ("boleto", 100_000, 100_500),
    ("pix", 200_000, 200_000),
    ("boleto", 300_000, 300_000),
]


def _report(evidence, settled=_SETTLED, payments=None, *, as_of=_AS_OF):
    return economics(
        {"a", "b"}, settled, _START, _END, evidence, as_of=as_of, payments=payments
    )


@pytest.fixture
def evidence():
    def entry(key, kind, amount, day, company="a"):
        return {
            "company_id": company,
            "entry_id": key,
            "payment_id": None if kind == "FUNDING" else "p",
            "entry_type": kind,
            "amount_centavos": amount,
            "created_at_sp": f"{_START + timedelta(days=day)}T12:00:00-03:00",
        }

    snapshots = []
    for i in range(90):
        for company in ("a", "b"):
            held = 1000 if company == "a" and i == 0 else 0
            posted = 99_000 if company == "a" and i == 1 else 100_000
            snapshots.append(
                {
                    "company_id": company,
                    "at_sp": f"{_START + timedelta(days=i)}T23:59:00-03:00",
                    "posted_centavos": posted,
                    "active_holds_centavos": held,
                    "available_centavos": posted - held,
                    "prefund_centavos": 50_000
                    if company == "b"
                    else (30_000 if i < 45 else 70_000),
                }
            )
    charge = {
        "company_id": "a",
        "cost_event_id": "one",
        "incurred_at_sp": "2026-01-01T03:00:00Z",
        "component": "timeout",
        "source_ref": "attempt",
        "amount_centavos": 125,
    }
    return {
        "snapshots": snapshots + [snapshots[0].copy()],
        "ledger": [
            entry("r", "REVERSAL", 1000, 2),
            entry("d", "DEBIT", 1000, 1),
            entry("h", "HOLD", 1000, 0),
            entry("fa", "FUNDING", 100_000, -1),
            entry("fb", "FUNDING", 100_000, -1, "b"),
        ],
        "costs": [
            charge,
            charge.copy(),
            dict(
                charge,
                cost_event_id="two",
                incurred_at_sp="2026-04-01T02:59:59Z",
                amount_centavos=175,
            ),
            dict(charge, cost_event_id="before", incurred_at_sp="2026-01-01T02:59:59Z"),
            dict(charge, cost_event_id="after", incurred_at_sp="2026-04-01T03:00:00Z"),
            dict(charge, cost_event_id="other", company_id="other"),
        ],
        "attribution_bps": 6000,
        "annual_spread_bps": 1200,
        "recurring_centavos": 450,
        "build_centavos": 1200,
    }


def test_reconcile_all_daily_closes_and_count_incurred_charges_once(evidence):
    result = _report(evidence)
    assert result["settled_tpv_brl"] == "6000.00"
    assert result["gross_settled_volume_brl"] == "6005.00"
    assert result["average_ticket_brl"] == "2000.00"
    assert result["rail_mix"] == {
        "boleto": {"count": 2, "pct": "66.67"},
        "pix": {"count": 1, "pct": "33.33"},
    }
    assert result["reconciled_company_days"] == 180
    assert result["avg_float_balance_brl"] == "1000.00"
    assert result["implied_float_days"] == "15.00"
    assert result["float_yield_revenue_brl"] == "18.00"
    assert result[_COGS] == "3.00"
    assert result["unit_cogs_brl"] == "1.00"
    assert result["gross_profit_brl"] == "15.00"
    assert result["operating_contribution_brl"] == "10.50"
    assert result["net_contribution_brl"] == "-1.50"


@pytest.mark.parametrize(
    "change",
    [
        {"amount_centavos": 126},
        {"amount_centavos": None},
        {"amount_centavos": False},
        {"component": "retry"},
        {"source_ref": ""},
        {"incurred_at_sp": "2025-12-31T18:00:00Z"},
    ],
)
def test_ambiguous_charge_blocks_cost_dependent_results_only(evidence, change):
    evidence["costs"][1].update(change)
    result = _report(evidence)
    assert (
        result[_COGS]
        == result["unit_cogs_brl"]
        == result["gross_profit_brl"]
        == _UNKNOWN
    )
    assert result["float_yield_revenue_brl"] == "18.00"


@pytest.mark.parametrize(
    "change",
    [
        {"posted_centavos": 99_001, "available_centavos": 99_001},
        {"active_holds_centavos": 1, "available_centavos": 98_999},
        {"available_centavos": 98_999},
        {"prefund_centavos": 99_001},
        {"prefund_centavos": -1},
        {"active_holds_centavos": False},
        {"at_sp": "2026-01-02T23:59:00"},
    ],
)
def test_unreconciled_day_invalidates_float_not_expenses(evidence, change):
    evidence["snapshots"][2].update(change)
    result = _report(evidence)
    assert result["avg_float_balance_brl"] == result["net_contribution_brl"] == _UNKNOWN
    assert result[_COGS] == "3.00"


def test_paid_payment_cannot_reconcile_to_a_release_even_if_closes_agree(evidence):
    evidence["ledger"].pop(0)  # No reversal.
    settled = [("pix", 1000, 1000)]

    def reconcile(kind, balance):
        evidence["ledger"][0]["entry_type"] = kind
        for row in evidence["snapshots"]:
            if row["company_id"] == "a" and row["at_sp"] >= "2026-01-02":
                row.update(posted_centavos=balance, available_centavos=balance)
        assert _report(evidence, settled)["reconciled_company_days"] == 180
        return _report(evidence, settled, [_PAYMENT])

    assert reconcile("DEBIT", 99_000)["reconciled_company_days"] == 180
    result = reconcile("RELEASE", 100_000)
    assert result["reconciled_company_days"] == _UNKNOWN
    assert result["avg_float_balance_brl"] == _UNKNOWN
    assert result["implied_float_days"] == result["net_contribution_brl"] == _UNKNOWN
    assert result["gross_settled_volume_brl"] == result["settled_tpv_brl"] == "10.00"
    assert result[_COGS] == "3.00"


@pytest.mark.parametrize(
    "change",
    [{"status": "PAID"}, {"paid_from": "other_bank"}, {"amount_centavos": 999}],
)
def test_reversal_must_match_the_same_company_payment(evidence, change):
    payment = dict(_PAYMENT, status="REVERSED")
    before = payment["settled_at_sp"].replace(year=2025)
    other = dict(payment, company_id="b", settled_at_sp=before, **change)
    result = _report(evidence, payments=[payment, other])
    assert result["reconciled_company_days"] == 180
    result = _report(evidence, payments=[dict(payment, **change)])
    assert result["reconciled_company_days"] == _UNKNOWN


def test_as_of_requires_a_timezone(evidence):
    with pytest.raises(ValueError, match="as_of"):
        _report(evidence, as_of=_AS_OF.replace(tzinfo=None))


@pytest.mark.parametrize("company, payment", [("b", "p"), ("a", "other")])
def test_in_window_debit_requires_matching_import(evidence, company, payment):
    other = dict(_PAYMENT, company_id=company, payment_id=payment, status="FAILED")
    result = _report(evidence, payments=[other])
    assert result["avg_float_balance_brl"] == _UNKNOWN
    assert result["settled_tpv_brl"] == "6000.00"
    assert result["gross_settled_volume_brl"] == "6005.00"


def test_opening_debit_does_not_require_an_import(evidence):
    ledger = evidence["ledger"]
    for entry in ledger[:3]:
        ledger.append(
            dict(
                entry,
                entry_id="opening-" + entry["entry_id"],
                payment_id="opening",
                created_at_sp="2025-12-31T15:00:00-03:00",
            )
        )
    payment = dict(_PAYMENT, status="REVERSED")
    assert _report(evidence, payments=[payment])["reconciled_company_days"] == 180


def test_post_window_reversal_preserves_debited_closes(evidence):
    payment = dict(_PAYMENT, status="REVERSED")
    reversal = evidence["ledger"][0]
    reversal["created_at_sp"] = "2026-04-01T00:00:00-03:00"
    for row in evidence["snapshots"]:
        if row["company_id"] == "a" and row["at_sp"] >= "2026-01-02":
            row.update(posted_centavos=99_000, available_centavos=99_000)
    result = _report(evidence, [], [payment])
    assert result["reconciled_company_days"] == 180
    assert result["avg_float_balance_brl"] == "1000.00"

    reversal["amount_centavos"] = 999
    assert _report(evidence, [], [payment])["avg_float_balance_brl"] == _UNKNOWN

    reversal.update(amount_centavos=1000, created_at_sp="2099-04-01T00:00:00-03:00")
    assert _report(evidence, [], [payment])["avg_float_balance_brl"] == _UNKNOWN
    assert _report(evidence, payments=[_PAYMENT])["reconciled_company_days"] == 180


def test_post_window_failure_releases_the_final_day_hold(evidence):
    payment = dict(_PAYMENT, status="FAILED", settled_at_sp=None)
    evidence["ledger"].pop(0)
    release, hold = evidence["ledger"][:2]
    hold["created_at_sp"] = "2026-03-31T12:00:00-03:00"
    release.update(entry_type="RELEASE", created_at_sp="2026-04-01T00:00:00-03:00")
    for row in evidence["snapshots"]:
        if row["company_id"] == "a":
            held = 1000 if row["at_sp"] >= "2026-03-31" else 0
            row.update(
                posted_centavos=100_000,
                active_holds_centavos=held,
                available_centavos=100_000 - held,
            )
    result = _report(evidence, [], [payment])
    assert result["reconciled_company_days"] == 180
    assert result["avg_float_balance_brl"] == "1000.00"

    release["entry_type"] = "DEBIT"
    assert _report(evidence, [], [payment])["avg_float_balance_brl"] == _UNKNOWN


def test_zero_closes_before_first_funding_count_in_the_average(evidence):
    evidence["ledger"][-1]["created_at_sp"] = "2026-02-15T12:00:00-03:00"
    for row in evidence["snapshots"]:
        if row["company_id"] == "b" and row["at_sp"] < "2026-02-15":
            row.update(posted_centavos=0, available_centavos=0, prefund_centavos=0)
    result = _report(evidence)
    assert result["reconciled_company_days"] == 180
    assert result["avg_float_balance_brl"] == "750.00"


def test_zero_closes_require_a_supplied_ledger(evidence):
    for row in evidence["snapshots"]:
        row.update(
            posted_centavos=0,
            active_holds_centavos=0,
            available_centavos=0,
            prefund_centavos=0,
        )
    evidence["ledger"] = []
    assert _report(evidence)["avg_float_balance_brl"] == "0.00"
    result = _report(evidence, [("pix", 1000, 1000)], [_PAYMENT])
    assert result["avg_float_balance_brl"] == _UNKNOWN
    assert result["float_yield_revenue_brl"] == _UNKNOWN
    assert result["settled_tpv_brl"] == "10.00"
    del evidence["ledger"]
    assert _report(evidence)["avg_float_balance_brl"] == _UNKNOWN


def test_another_company_close_cannot_cover_a_late_final_entry(evidence):
    evidence["snapshots"][-2]["at_sp"] = "2026-03-31T23:59:59-03:00"
    evidence["ledger"].append(
        dict(
            evidence["ledger"][-2],
            entry_id="late",
            created_at_sp="2026-03-31T23:59:30-03:00",
        )
    )
    assert _report(evidence)["avg_float_balance_brl"] == _UNKNOWN


def test_repeated_day_cannot_stand_in_for_a_missing_close(evidence):
    evidence["snapshots"].pop(1)
    result = _report(evidence)
    assert result["reconciled_company_days"] == 179
    assert result["avg_float_balance_brl"] == _UNKNOWN


def test_conflicting_close_or_ledger_copy_is_not_additional_evidence(evidence):
    evidence["snapshots"][-1]["prefund_centavos"] = 0
    assert _report(evidence)["avg_float_balance_brl"] == _UNKNOWN
    evidence["snapshots"].pop()
    evidence["ledger"].append(evidence["ledger"][0].copy())
    assert _report(evidence)["avg_float_balance_brl"] == "1000.00"
    evidence["ledger"][-1]["amount_centavos"] = True
    assert _report(evidence)["avg_float_balance_brl"] == _UNKNOWN


@pytest.mark.parametrize("position", [0, -1])
@pytest.mark.parametrize("year", [2026, 2099])
def test_post_window_entry_cannot_reuse_opening_funding_id(evidence, position, year):
    ledger = evidence["ledger"]
    funding = ledger[-2]
    ledger.insert(position, dict(funding, created_at_sp=f"{year}-04-01T03:00:00Z"))
    result = _report(evidence)
    assert result["avg_float_balance_brl"] == _UNKNOWN
    assert result["float_yield_revenue_brl"] == _UNKNOWN
    assert result["settled_tpv_brl"] == "6000.00"
    assert result[_COGS] == "3.00"


def test_verified_zero_is_not_missing(evidence):
    evidence["attribution_bps"] = 0
    evidence["costs"] = [dict(evidence["costs"][0], amount_centavos=0)]
    result = _report(evidence)
    assert result["gross_profit_brl"] == "0.00"
    assert result["operating_contribution_brl"] == "-4.50"


def test_missing_or_invalid_inputs_are_not_zero(evidence):
    assert _report({}, None)["settled_tpv_brl"] == _UNKNOWN
    assert _report({})[_COGS] == _UNKNOWN
    result = _report(evidence, [])
    assert result["unit_cogs_brl"] == result["implied_float_days"] == _UNKNOWN
    assert result[_COGS] == "3.00"
    result = _report(dict(evidence, build_centavos=True), [("boleto", -1, -1)])
    assert result["settled_tpv_brl"] == result["net_contribution_brl"] == _UNKNOWN
    assert result["operating_contribution_brl"] == "10.50"
    for key, value in (("attribution_bps", 10_001), ("annual_spread_bps", None)):
        assert (
            _report(dict(evidence, **{key: value}))["float_yield_revenue_brl"]
            == _UNKNOWN
        )
