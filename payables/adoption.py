"""Read-only adoption measures: principal by due date, activity by settlement."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from .boletos import canonical
from .calendar import SP

_UNKNOWN = "INSUFFICIENT_DATA"


def _percent(part: int, total: int) -> str:
    return f"{Decimal(part * 100) / total:.2f}" if total else _UNKNOWN


def _unique(companies: set[str], rows: list[dict], field: str) -> dict:
    result = {}
    for row in rows:
        if row["company_id"] in companies:
            key = row["company_id"], row[field]
            if result.setdefault(key, row) != row:
                raise ValueError("Conflicting historical identity")
    return result


def _eligible(bill: dict, flags: dict) -> bool | None:
    if bill["type"] == "pix":
        days = flags.get(bill["company_id"])
        return days.get(bill["due_date"]) if days is not None else None
    try:
        canonical(bill["payment_code"], bill["type"])
    except ValueError:
        return False
    return True


def _share(due: int | None, paid: int | None) -> dict:
    return {
        "paid_centavos": paid if paid is not None else _UNKNOWN,
        "due_centavos": due if due is not None else _UNKNOWN,
        "share_pct": _percent(paid, due) if paid is not None and due else _UNKNOWN,
    }


def adoption(
    companies: set[str],
    bills: list[dict],
    payments: list[dict],
    start: date,
    end: date,
    as_of: datetime,
    entitlements: list[dict] | None,
) -> dict:
    flags = {}
    for entry in entitlements or ():
        company = entry["company_id"]
        if company not in companies:
            continue
        days = flags.setdefault(company, {})
        if days is None:
            continue
        try:
            day = date.fromisoformat(entry.get("date"))
        except (TypeError, ValueError):
            # An undated flag could conflict with any Pix due day for this company.
            flags[company] = None
            continue
        enabled = entry.get("enabled")
        if (
            not isinstance(enabled, bool)
            or days.setdefault(day, enabled) is not enabled
        ):
            days[day] = None

    principal = _unique(companies, bills, "bill_id")
    active = [set() for _ in range(0, (end - start).days + 1, 7)]
    uncertain = [set() for _ in active]
    paid, unconfirmed = {}, {}
    settled = []
    complete = True
    for payment in _unique(companies, payments, "payment_id").values():
        if payment["status"] != "PAID" or payment["paid_from"] == "other_bank":
            continue
        company = payment["company_id"]
        key = company, payment["bill_id"]
        if key not in principal:
            raise ValueError("Missing historical bill")
        stamp = payment["settled_at_sp"]
        if stamp is not None and stamp > as_of:
            continue
        if stamp is None:
            unconfirmed.setdefault(key, set()).add(None)
            complete = False
            for week in uncertain:
                week.add(company)
            continue
        day = stamp.astimezone(SP).date()
        index = (day - start).days // 7 if start <= day <= end else None
        if payment["paid_from"] == "clara_conta":
            paid.setdefault(key, []).append(
                (index, payment["rail"], payment["amount_centavos"])
            )
        else:
            unconfirmed.setdefault(key, set()).add(index)
            if index is not None:
                uncertain[index].add(company)
                complete = False

    for key, confirmations in paid.items():
        company, _ = key
        index, rail, amount = confirmations[0]
        if len(confirmations) > 1 or key in unconfirmed:
            weeks = {week for week, _, _ in confirmations}
            weeks.update(unconfirmed.get(key, ()))
            if weeks == {None}:
                continue
            complete = False
            if len(weeks) > 1:
                for week in weeks:
                    if week is not None:
                        uncertain[week].add(company)
                continue
        if index is not None:
            active[index].add(company)
            settled.append((rail, principal[key]["amount_centavos"], amount))

    due = collected = eligible_due = eligible_paid = 0
    observed_known = eligible_known = entitlement_known = True
    for key, bill in principal.items():
        if not start <= bill["due_date"] <= end:
            continue
        amount = bill["amount_centavos"]
        received = amount if key in paid else 0
        known = key in paid or key not in unconfirmed
        due += amount
        collected += received
        observed_known &= known
        eligible = _eligible(bill, flags)
        if eligible is None:
            entitlement_known = False
            eligible_known &= known and not received
        elif eligible:
            eligible_due += amount
            eligible_paid += received
            eligible_known &= known

    weekly = []
    for index, payers in enumerate(active):
        known = uncertain[index] <= payers
        count = len(payers)
        weekly.append(
            {
                "start": (start + timedelta(weeks=index)).isoformat(),
                "active": count if known else _UNKNOWN,
                "active_pct": _percent(count, len(companies)) if known else _UNKNOWN,
                "target_met": count >= 32
                if known and len(companies) == 40
                else _UNKNOWN,
            }
        )
    return {
        "observed": _share(due, collected if observed_known else None),
        "eligible": _share(
            eligible_due if entitlement_known else None,
            eligible_paid if eligible_known else None,
        ),
        "weekly": weekly,
        "settled": settled if complete else None,
    }
