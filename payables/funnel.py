"""Weekly draft conversion and request-level approval turnaround."""

from collections import Counter, defaultdict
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


def _identity(row, field):
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid workflow {field}")
    return value


def _approval_rule(payload):
    rule = payload.get("approval_rule")
    if rule not in ("one_approver", "two_approvers", "none"):
        raise ValueError("Invalid approval rule")
    return rule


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
    starts, uploads, upload_events, submitted = {}, {}, {}, {}
    seen, payments, requests, outcomes, decisions = {}, {}, {}, {}, {}
    batch_approvals, approvers = {}, {}
    payment_decisions = []
    missing_start = missing_submission = missing_upload = False
    missing_approval_submission = False
    for event in events:
        company = _identity(event, "company_id")
        if company not in companies:
            continue
        _unique(seen, _identity(event, "event_id"), event)
        at = _timestamp(event.get("occurred_at_sp"))
        if at and at > as_of:
            continue
        name, payload = _identity(event, "event_name"), event["payload"]
        if not isinstance(payload, dict):
            raise TypeError("Expected event properties")
        batch = event.get("batch_id")
        if batch is not None:
            _identity(event, "batch_id")
        if name == "ap_payment_draft_started":
            missing_start |= at is None
            _unique(starts, (company, _identity(payload, "draft_id")), at)
        elif name == "ap_bill_uploaded":
            draft = company, _identity(payload, "draft_id")
            cost = company, _identity(payload, "cost_event_id")
            _unique(upload_events, cost, (at, batch, payload))
            if at is None:
                missing_upload = True
            elif draft not in uploads or at < uploads[draft]:
                uploads[draft] = at
        elif name == "ap_batch_approved":
            if batch != _identity(payload, "batch_id"):
                raise ValueError("Inconsistent batch identity")
            key = company, "batch", batch
            rule = _approval_rule(payload)
            approved_at = None if rule == "two_approvers" else at
            _unique(outcomes, key, ("approved", approved_at, rule))
            if rule == "one_approver":
                _unique(batch_approvals, key, payload)
                if payload.get("approver_user_id") is not None:
                    _unique(approvers, key, payload["approver_user_id"])

        if name not in (
            "ap_payment_submitted",
            "ap_payment_approved",
            "ap_payment_rejected",
        ):
            continue
        payment = company, _identity(payload, "payment_id")
        key = (company, "batch", batch) if batch else (company, "payment", payment[1])
        if name == "ap_payment_submitted":
            draft = company, _identity(payload, "draft_id")
            bill = _identity(payload, "bill_id")
            rule = _approval_rule(payload)
            _unique(payments, payment, (key, payload))
            _unique(requests, key, (at, rule))
            if at is None:
                missing_submission = True
                missing_approval_submission |= rule == "one_approver"
                continue
            if draft not in submitted or at < submitted[draft][0]:
                submitted[draft] = at, {bill}
            elif at == submitted[draft][0]:
                submitted[draft][1].add(bill)
        else:
            payment_decisions.append((payment, key, name, at, payload))

    for payment, key, name, at, payload in payment_decisions:
        if payment not in payments or payments[payment][0] != key:
            raise ValueError("Decision does not match submitted payment")
        if requests[key][1] == "two_approvers":
            continue
        _unique(decisions, payment, (name, at, payload))
        if key[1] == "batch" and payload.get("approver_user_id") is not None:
            _unique(approvers, key, payload["approver_user_id"])
        if name == "ap_payment_rejected":
            _unique(outcomes, key, ("rejected", at, "one_approver"))
        elif key[1] == "payment":
            _unique(outcomes, key, ("approved", at, "one_approver"))
        elif outcomes.get(key) != (
            "approved",
            at,
            "one_approver",
        ):
            raise ValueError("Member approval does not match request")
    if not outcomes.keys() <= requests.keys():
        raise ValueError("Decision without submission")

    canceled = defaultdict(dict)
    for row in cancellations or ():
        company = _identity(row, "company_id")
        if company not in companies:
            continue
        at = _timestamp(row.get("canceled_at_sp"))
        if at and at > as_of:
            continue
        payment = company, _identity(row, "payment_id")
        if payment not in payments:
            raise ValueError("Cancellation without submission")
        key = payments[payment][0]
        if row.get("batch_id") is not None and key != (
            company,
            "batch",
            _identity(row, "batch_id"),
        ):
            raise ValueError("Cancellation does not match submitted payment")
        if requests[key][1] != "one_approver":
            continue
        if payment in decisions:
            decision, decided, _ = decisions[payment]
            if decision == "ap_payment_rejected":
                raise ValueError("Rejected payment cannot be canceled")
            if not at or not decided or decided > at:
                raise ValueError("Approval after cancellation")
        if key in outcomes and outcomes[key][0] == "approved":
            # Canceling a previously approved schedule does not undo its approval.
            approved = outcomes[key][1]
            if at and approved and approved <= at:
                continue
        if at is None:
            cancellations = None
        elif requests[key][0] and at < requests[key][0]:
            raise ValueError("Cancellation precedes submission")
        else:
            _unique(canceled[key], payment, at)
    if canceled:
        sizes = Counter(key for key, _ in payments.values())
        for key, members in canceled.items():
            if len(members) == sizes[key]:
                _unique(outcomes, key, ("canceled", max(members.values()), None))

    drafts_by_week, requests_by_week = defaultdict(list), defaultdict(list)
    for draft, at in starts.items():
        if at and draft in uploads and uploads[draft] < at:
            raise ValueError("Upload precedes draft")
        if at and start <= at.date() <= end:
            drafts_by_week[(at.date() - start).days // 7].append((draft, at))
    for key, (at, rule) in requests.items():
        if key in outcomes and outcomes[key][2] not in (None, rule):
            raise ValueError("Conflicting approval policy")
        if rule == "one_approver" and at and start <= at.date() <= end:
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
        if missing_approval_submission:
            approval = dict.fromkeys(approval, UNKNOWN)
        result.append(
            {
                "start": (start + timedelta(weeks=week)).isoformat(),
                **conversion,
                **approval,
            }
        )
    return result
