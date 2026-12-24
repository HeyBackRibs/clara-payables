"""Weekly draft conversion and request-level approval turnaround."""

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

from .calendar import SP

UNKNOWN = "INSUFFICIENT_DATA"


def _timestamp(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        return None
    return value.astimezone(SP)


def _unique(index, key, value):
    if index.setdefault(key, value) != value:
        raise ValueError("Conflicting workflow evidence")


def _business_micros(start, end, calendar):
    elapsed = timedelta()
    day = start.date()
    while day <= end.date():
        if not calendar or day not in calendar:
            return None
        business, opening, closing = calendar[day]
        if business is None:
            return None
        if business:
            if not opening or not closing or opening >= closing:
                return None
            left = max(start, datetime.combine(day, opening, SP))
            right = min(end, datetime.combine(day, closing, SP))
            if left < right:
                elapsed += right - left
        day += timedelta(days=1)
    return Decimal(elapsed // timedelta(microseconds=1))


def _conversion(drafts, uploads, submitted, sources):
    breakdown = {
        name: {"starts": 0, "submitted": 0}
        for name in ("unselected", "upload", "typed", "dda")
    }
    converted = uploaded = 0
    complete = True
    for draft, started in drafts:
        linked = draft in uploads
        uploaded += linked
        source = "upload" if linked else "unselected"
        if draft in submitted:
            at, bills = submitted[draft]
            if at < started:
                raise ValueError("Submission precedes draft")
            converted += 1
            choices = {sources.get((draft[0], bill)) for bill in bills}
            if len(choices) != 1 or not choices <= {"upload", "typed", "dda"}:
                complete = False
                continue
            source = choices.pop()
            breakdown[source]["submitted"] += 1
        breakdown[source]["starts"] += 1
    total = len(drafts)
    percent = f"{Decimal(100 * converted) / total:.2f}" if total else UNKNOWN
    return {
        "starts": total,
        "submitted": converted,
        "uploaded": uploaded,
        "conversion_pct": percent,
        "conversion_target_met": 5 * converted >= 4 * total if total else UNKNOWN,
        "by_source": breakdown if complete else UNKNOWN,
    }


def _approvals(requests, outcomes, calendar, cancellation_coverage):
    counts = {"pending": 0, "rejected": 0, "canceled": 0}
    durations = []
    for key, submitted in requests:
        status, at, _ = outcomes.get(key, ("pending", None, None))
        if at and at < submitted:
            raise ValueError("Inconsistent approval evidence")
        if status == "approved":
            durations.append(_business_micros(submitted, at, calendar) if at else None)
        else:
            counts[status] += 1
    if not cancellation_coverage and counts["pending"]:
        counts["pending"] = counts["canceled"] = UNKNOWN
    value = None
    if durations and None not in durations:
        value = median(durations) / 3_600_000_000
    return {
        **counts,
        "median_hours": f"{value:.2f}" if value is not None else UNKNOWN,
        "approval_target_met": value <= 8 if value is not None else UNKNOWN,
    }


def funnel(companies, events, calendar, sources, start, end, as_of, cancellations):
    starts, uploads, submitted = {}, set(), {}
    seen, payments, requests, outcomes = {}, {}, {}, {}
    missing_start = missing_submission = missing_upload = False
    for event in events:
        company = event["company_id"]
        if company not in companies:
            continue
        at = _timestamp(event.get("occurred_at_sp"))
        if at and at > as_of:
            continue
        _unique(seen, event["event_id"], event)
        name, payload = event["event_name"], event["payload"]
        if not isinstance(payload, dict):
            raise TypeError("Expected event properties")
        batch = event.get("batch_id")
        draft = company, payload.get("draft_id")
        payment = company, payload.get("payment_id")
        key = (company, "batch", batch) if batch else (company, "payment", payment[1])
        if name == "ap_payment_draft_started":
            missing_start |= at is None
            _unique(starts, draft, at)
        elif name == "ap_bill_uploaded":
            missing_upload |= at is None
            uploads.add(draft)
        elif name == "ap_payment_submitted":
            if at is None:
                missing_submission = True
                continue
            rule = payload["approval_rule"]
            if rule not in ("one_approver", "none"):
                raise ValueError("Invalid approval rule")
            _unique(payments, payment, (key, draft, payload["bill_id"]))
            _unique(requests, key, (at, rule))
            if draft not in submitted or at < submitted[draft][0]:
                submitted[draft] = at, {payload["bill_id"]}
            elif at == submitted[draft][0]:
                submitted[draft][1].add(payload["bill_id"])
        elif name == "ap_batch_approved":
            if not batch or batch != payload["batch_id"]:
                raise ValueError("Inconsistent batch identity")
            _unique(outcomes, key, ("approved", at, payload["approval_rule"]))
        elif name == "ap_payment_approved" and not batch:
            _unique(outcomes, key, ("approved", at, "one_approver"))
        elif name == "ap_payment_rejected":
            _unique(outcomes, key, ("rejected", at, "one_approver"))

    for row in cancellations or ():
        payment = row["company_id"], row["payment_id"]
        if payment in payments:
            at = _timestamp(row.get("canceled_at_sp"))
            if at is None:
                cancellations = None
            elif at <= as_of:
                _unique(outcomes, payments[payment][0], ("canceled", at, None))

    drafts_by_week, requests_by_week = defaultdict(list), defaultdict(list)
    for draft, at in starts.items():
        if at and start <= at.date() <= end:
            drafts_by_week[(at.date() - start).days // 7].append((draft, at))
    for key, (at, rule) in requests.items():
        if key in outcomes and outcomes[key][2] not in (None, rule):
            raise ValueError("Conflicting approval policy")
        if rule == "one_approver" and start <= at.date() <= end:
            requests_by_week[(at.date() - start).days // 7].append((key, at))

    result = []
    for week in range((end - start).days // 7 + 1):
        conversion = _conversion(drafts_by_week[week], uploads, submitted, sources)
        approval = _approvals(
            requests_by_week[week], outcomes, calendar, cancellations is not None
        )
        if missing_start or missing_submission:
            conversion = dict.fromkeys(conversion, UNKNOWN)
        elif missing_upload:
            conversion["uploaded"] = conversion["by_source"] = UNKNOWN
        if missing_submission:
            approval = dict.fromkeys(approval, UNKNOWN)
        result.append(
            {
                "start": (start + timedelta(weeks=week)).isoformat(),
                **conversion,
                **approval,
            }
        )
    return result
