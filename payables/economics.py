"""Measured 90-day economics, independent of the due-date cohort."""

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

_SP = ZoneInfo("America/Sao_Paulo")
_UNKNOWN = "INSUFFICIENT_DATA"


def _amount(value):
    return type(value) is int and value >= 0


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _rows(companies, rows, timestamp):
    if not isinstance(rows, list):
        raise TypeError
    for row in rows:
        if not isinstance(row, dict) or not _text(row.get("company_id")):
            raise ValueError
        company = row["company_id"]
        if company not in companies:
            continue
        raw = row.get(timestamp)
        if not _text(raw):
            raise ValueError
        at = datetime.fromisoformat(raw)
        if at.utcoffset() is None:
            raise ValueError
        yield company, at.astimezone(_SP), row


def _expenses(companies, rows, start, end):
    charges = {}
    outside = set()
    for company, at, row in _rows(companies, rows, "incurred_at_sp"):
        key = row.get("cost_event_id")
        if not start <= at.date() <= end:
            if _text(key):
                outside.add(key)
            continue
        component, ref = row.get("component"), row.get("source_ref")
        amount = row.get("amount_centavos")
        if not all(map(_text, (key, component, ref))) or not _amount(amount):
            return None, _UNKNOWN
        charge = company, at, component, ref, amount
        if charges.setdefault(key, charge) != charge:
            return None, _UNKNOWN
    if not charges or outside.intersection(charges):
        return None, _UNKNOWN
    return sum(charge[-1] for charge in charges.values()), len(charges)


def _float_days(companies, evidence, start, end, payments, as_of):
    closes = {}
    for company, at, row in _rows(companies, evidence.get("snapshots"), "at_sp"):
        if not start <= at.date() <= end:
            continue
        values = (
            row.get("posted_centavos"),
            row.get("active_holds_centavos"),
            row.get("available_centavos"),
            row.get("prefund_centavos"),
        )
        if (
            at > as_of
            or (at.hour, at.minute) != (23, 59)
            or not all(map(_amount, values))
        ):
            raise ValueError
        key = company, at.date()
        if closes.setdefault(key, (at, values)) != (at, values):
            raise ValueError

    # Include opening funding and pre-window holds. Resolve timestamp ties in ledger order.
    order = ("FUNDING", "HOLD", "DEBIT", "RELEASE", "REVERSAL")
    entries = {}
    for company, at, row in _rows(companies, evidence.get("ledger"), "created_at_sp"):
        key = row.get("entry_id")
        # Later days cover earlier post-close entries, but not the last day's.
        if at.date() == end:
            close = closes.get((company, end))
            if close and at > close[0]:
                raise ValueError
        kind = row.get("entry_type")
        payment, amount = row.get("payment_id"), row.get("amount_centavos")
        if not _text(key) or not _amount(amount) or not amount or kind not in order:
            raise ValueError
        if kind == "FUNDING" and payment is not None:
            raise ValueError
        if kind != "FUNDING" and not _text(payment):
            raise ValueError
        entry = at, order.index(kind), company, payment, amount
        if entries.setdefault(key, entry) != entry:
            raise ValueError

    posted, held = Counter(), Counter()
    states = {}
    unmatched_debits = set()
    pending = iter(sorted(entries.values()))
    entry = next(pending, None)

    def apply_until(cutoff):
        nonlocal entry
        while entry and entry[0] <= cutoff:
            at, index, owner, payment, amount = entry
            kind = order[index]
            if kind == "FUNDING":
                posted[owner] += amount
            else:
                previous = states.get((owner, payment))
                if kind == "HOLD":
                    if previous is not None:
                        raise ValueError
                    held[owner] += amount
                elif kind == "REVERSAL":
                    if previous != ("DEBIT", amount):
                        raise ValueError
                    posted[owner] += amount
                else:
                    if previous != ("HOLD", amount):
                        raise ValueError
                    held[owner] -= amount
                    if kind == "DEBIT":
                        posted[owner] -= amount
                        if payments is not None and start <= at.date() <= end:
                            unmatched_debits.add((owner, payment))
                states[owner, payment] = kind, amount
            entry = next(pending, None)

    total = 0
    for (company, _), (at, values) in sorted(
        closes.items(), key=lambda item: item[1][0]
    ):
        apply_until(at)
        balance, holds, available, prefund = values
        if (
            balance != posted[company]
            or holds != held[company]
            or available != balance - holds
            or prefund > balance
        ):
            raise ValueError
        total += prefund

    # Late resolutions validate today's outcome, never rewrite a historical close.
    apply_until(as_of)
    outcomes = {"PAID": "DEBIT", "REVERSED": "REVERSAL", "FAILED": "RELEASE"}
    for row in payments or ():
        key = row["company_id"], row["payment_id"]
        state = states.get(key)
        if state is None:
            settled = row["settled_at_sp"]
            if (
                row["company_id"] in companies
                and row["paid_from"] == "clara_conta"
                and row["status"] in ("PAID", "REVERSED")
                and (settled is None or start <= settled.astimezone(_SP).date() <= end)
            ):
                raise ValueError("Missing settlement postings")
            continue
        amount = row["amount_centavos"]
        if row["paid_from"] != "clara_conta" or not _amount(amount):
            raise ValueError
        expected = outcomes.get(row["status"], "HOLD")
        if state != (expected, amount):
            raise ValueError
        unmatched_debits.discard(key)
    if unmatched_debits:
        raise ValueError("Missing imported payment")

    return total if companies and len(closes) == len(companies) * 90 else None, len(
        closes
    )


def _ratio(value, divisor):
    if value is None or not divisor:
        return _UNKNOWN
    return f"{Decimal(value) / divisor:.2f}"


def economics(
    companies: set[str],
    settled,
    start: date,
    end: date,
    evidence: dict,
    *,
    as_of: datetime,
    payments=None,
) -> dict:
    if not isinstance(as_of, datetime) or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    count = len(settled) if settled is not None else None
    tpv = gross_volume = mix = None
    if settled is not None:
        # Instrumentation spec: TPV and implied float days use original principal.
        if all(_amount(principal) for _, principal, _ in settled):
            tpv = sum(principal for _, principal, _ in settled)
        if all(_amount(amount) for _, _, amount in settled):
            gross_volume = sum(amount for _, _, amount in settled)
        rails = ("boleto", "pix")
        if all(rail in rails for rail, _, _ in settled):
            counts = Counter(rail for rail, _, _ in settled)
            mix = {
                rail: {"count": counts[rail], "pct": _ratio(100 * counts[rail], count)}
                for rail in rails
            }

    try:
        costs, charges = _expenses(companies, evidence.get("costs"), start, end)
    except (TypeError, ValueError, OverflowError):
        costs, charges = None, _UNKNOWN
    try:
        days, coverage = _float_days(companies, evidence, start, end, payments, as_of)
    except (TypeError, ValueError, OverflowError):
        days, coverage = None, _UNKNOWN

    attribution = evidence.get("attribution_bps")
    spread = evidence.get("annual_spread_bps")
    recurring, build = (
        evidence.get("recurring_centavos"),
        evidence.get("build_centavos"),
    )
    revenue = gross = operating = net = None
    # Keep the common denominator through contribution; round only for display.
    scale = 360 * 10_000**2
    if (
        days is not None
        and _amount(attribution)
        and attribution <= 10_000
        and _amount(spread)
    ):
        revenue = days * attribution * spread
        if costs is not None:
            gross = revenue - costs * scale
            if _amount(recurring):
                operating = gross - recurring * scale
                if _amount(build):
                    net = operating - build * scale

    return {
        "settled_count": count if count is not None else _UNKNOWN,
        "settled_tpv_brl": _ratio(tpv, 100),
        "gross_settled_volume_brl": _ratio(gross_volume, 100),
        "average_ticket_brl": _ratio(tpv, 100 * count if count else None),
        "rail_mix": mix or _UNKNOWN,
        "reconciled_company_days": coverage,
        "expected_company_days": len(companies) * 90,
        "avg_float_balance_brl": _ratio(days, 9000),
        "implied_float_days": _ratio(days, tpv),
        "float_yield_revenue_brl": _ratio(revenue, scale * 100),
        "cost_event_count": charges,
        "variable_rail_and_registry_cogs_brl": _ratio(costs, 100),
        "unit_cogs_brl": _ratio(costs, 100 * count if count else None),
        "gross_profit_brl": _ratio(gross, scale * 100),
        "operating_contribution_brl": _ratio(operating, scale * 100),
        "net_contribution_brl": _ratio(net, scale * 100),
    }
