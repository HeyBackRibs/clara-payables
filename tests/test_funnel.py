from datetime import date, datetime, time, timedelta
from uuid import uuid4

import pytest

from payables.calendar import SP
from payables.funnel import funnel

FRIDAY = date(2026, 1, 9)
MONDAY = FRIDAY + timedelta(days=3)
HOURS = True, time(9), time(17)
CALENDAR = {
    FRIDAY: HOURS,
    FRIDAY + timedelta(days=1): (False, None, None),
    FRIDAY + timedelta(days=2): (False, None, None),
    MONDAY: HOURS,
}
UNKNOWN = "INSUFFICIENT_DATA"


def event(name, at, batch=None, **payload):
    return {
        "company_id": "co",
        "event_id": str(uuid4()),
        "event_name": f"ap_{name}",
        "occurred_at_sp": at,
        "batch_id": batch,
        "payload": payload,
    }


def submit(payment, batch=None, rule="one_approver", at="2026-01-09T15:00-03:00"):
    return event(
        "payment_submitted",
        at,
        batch,
        payment_id=payment,
        draft_id=f"d-{payment}",
        bill_id=f"b-{payment}",
        approval_rule=rule,
    )


def report(events, calendar=CALENDAR, sources=None, cancellations=()):
    return funnel(
        {"co"},
        events,
        calendar,
        sources or {},
        FRIDAY - timedelta(days=6),
        FRIDAY + timedelta(days=83),
        datetime(2026, 4, 3, tzinfo=SP),
        cancellations,
    )


def test_two_starts_abandoned_and_typed_switched_to_upload():
    at = "2026-01-09T14:00-03:00"
    closed = event("payment_draft_started", at, draft_id="closed", source="unselected")
    opened = event("payment_draft_started", at, draft_id="d-a", source="unselected")
    events = [
        closed,
        opened,
        opened,
        event("registry_quote_fetched", at, draft_id="d-a", bill_id="typed"),
        event("bill_uploaded", at, draft_id="d-a", cost_event_id="1"),
        event("bill_uploaded", at, draft_id="d-a", cost_event_id="2"),
        submit("a", at="2026-01-12T09:00-03:00"),
        submit("weekly-without-modal"),
    ]
    weeks = report(events, sources={("co", "typed"): "typed", ("co", "b-a"): "upload"})
    assert len(weeks) == 13
    first = weeks[0]
    assert (first["starts"], first["submitted"], first["uploaded"]) == (2, 1, 1)
    assert first["conversion_pct"] == "50.00"
    assert first["conversion_target_met"] is False
    assert first["by_source"] == {
        "unselected": {"starts": 1, "submitted": 0},
        "upload": {"starts": 1, "submitted": 1},
        "typed": {"starts": 0, "submitted": 0},
        "dda": {"starts": 0, "submitted": 0},
    }
    assert weeks[1]["conversion_pct"] == UNKNOWN
    assert weeks[1]["pending"] == 1
    missing = report(events)[0]
    assert missing["by_source"] == UNKNOWN
    assert missing["conversion_pct"] == "50.00"


def test_future_events_are_excluded_but_cannot_reuse_an_event_id():
    submission = submit("a")
    future = event("payment_approved", "2026-04-04T15:00-03:00", payment_id="a")
    assert report([submission, future])[0]["pending"] == 1
    future["event_id"] = submission["event_id"]
    for events in ([submission, future], [future, submission]):
        with pytest.raises(ValueError, match="Conflicting workflow evidence"):
            report(events)


def test_two_approvers_convert_without_affecting_one_approver_metrics():
    at = "2026-01-09T16:00-03:00"
    later = "2026-01-09T17:00-03:00"
    events = [
        submit("measured"),
        event("payment_approved", at, payment_id="measured"),
        submit("pending"),
        event("payment_draft_started", "2026-01-09T14:00-03:00", draft_id="d-a"),
        submit("a", rule="two_approvers"),
        event("payment_approved", at, payment_id="a", approver_user_id="first"),
        event("payment_approved", later, payment_id="a", approver_user_id="second"),
        submit("b", rule="two_approvers"),
        event("payment_rejected", at, payment_id="b"),
        submit("c", "run", rule="two_approvers"),
        event("payment_approved", later, "run", payment_id="c"),
        event(
            "batch_approved",
            later,
            "run",
            batch_id="run",
            approval_rule="two_approvers",
        ),
        submit("d", rule="two_approvers"),
    ]
    for ordered in (events, events[::-1]):
        first = report(ordered, sources={("co", "b-a"): "typed"})[0]
        assert first["conversion_pct"] == "100.00"
        assert first["by_source"]["typed"] == {"starts": 1, "submitted": 1}
        assert first["median_hours"] == "1.00"
        assert (first["pending"], first["rejected"], first["canceled"]) == (1, 0, 0)


@pytest.mark.parametrize("rule", ["two_approvers", "none"])
def test_missing_historical_times_do_not_hide_measured_pending_requests(rule):
    events = [
        submit("pending"),
        submit("measured"),
        event("payment_approved", "2026-01-09T16:00-03:00", payment_id="measured"),
        submit("a", rule=rule, at=None),
    ]
    canceled = {"company_id": "co", "payment_id": "a", "canceled_at_sp": None}
    for ordered in (events, events[::-1]):
        first = report(ordered, cancellations=[canceled])[0]
        assert first["conversion_pct"] == UNKNOWN
        assert first["median_hours"] == "1.00"
        assert (first["pending"], first["canceled"]) == (1, 0)


def test_upload_cost_cannot_be_assigned_to_two_drafts_in_any_event_order():
    at = "2026-01-09T15:00-03:00"
    starts = [event("payment_draft_started", at, draft_id=d) for d in ("a", "b")]
    upload = event("bill_uploaded", at, draft_id="a", cost_event_id="1")
    replay = event("bill_uploaded", at, draft_id="a", cost_event_id="1")
    conflict = event("bill_uploaded", at, draft_id="b", cost_event_id="1")
    assert report([*starts, upload, replay])[0]["uploaded"] == 1
    for events in ([*starts, upload, conflict], [conflict, upload, *starts]):
        with pytest.raises(ValueError, match="Conflicting workflow evidence"):
            report(events)


def test_earliest_upload_must_not_precede_start_in_any_event_order():
    at = "2026-01-09T15:00-03:00"
    start = event("payment_draft_started", at, draft_id="a")
    upload = event("bill_uploaded", at, draft_id="a", cost_event_id="1")
    early = event("bill_uploaded", "2026-01-09T17:59Z", draft_id="a", cost_event_id="2")
    assert report([upload, start])[0]["uploaded"] == 1
    for events in ([early, upload, start], [start, upload, early]):
        with pytest.raises(ValueError, match="Upload precedes draft"):
            report(events)


@pytest.mark.parametrize(
    "policy",
    [
        {},
        {"approval_rule": None},
        {"approval_rule": "other"},
        {"approval_rule": "none"},
    ],
)
def test_batch_approval_requires_the_submitted_policy(policy):
    approval = event(
        "batch_approved", "2026-01-09T16:00-03:00", "run", batch_id="run", **policy
    )
    submission = submit("a", "run")
    for events in ([approval, submission], [submission, approval]):
        with pytest.raises(ValueError, match="approval"):
            report(events)


@pytest.mark.parametrize(
    ("name", "batch", "field", "original", "changed"),
    [
        ("payment_submitted", None, "amount_centavos", 100, 101),
        ("payment_submitted", "run", "rail", "boleto", "pix"),
        ("payment_approved", None, "approver_user_id", "first", "second"),
        ("payment_approved", "run", "approval_latency_ms", 100, 101),
        ("payment_rejected", None, "rejection_reason", "WRONG_PAYEE", "OTHER"),
        ("payment_rejected", "run", "approver_user_id", "first", "second"),
        ("batch_approved", "run", "authorized_terms_hash", "terms", "other"),
        ("batch_approved", "run", "approver_user_id", "first", "second"),
        ("batch_approved", "run", "total_centavos", 100, 101),
    ],
)
def test_business_key_replays_must_agree_in_any_order(
    name, batch, field, original, changed
):
    at = "2026-01-09T16:00-03:00"
    events = [submit("a", batch)]
    if batch and name in ("payment_approved", "batch_approved"):
        events.append(
            event(
                "batch_approved",
                at,
                batch,
                batch_id=batch,
                approval_rule="one_approver",
            )
        )
    if name in ("payment_approved", "payment_rejected"):
        events.append(event(name, at, batch, payment_id="a"))
    observed = events[-1]
    observed["payload"][field] = original
    replay = dict(observed, event_id=str(uuid4()))
    conflict = dict(replay, payload={**observed["payload"], field: changed})
    expected = report(events)
    for ordered in ([*events, replay], [replay, *events[::-1]]):
        assert report(ordered) == expected
    for ordered in ([*events, conflict], [conflict, *events[::-1]]):
        with pytest.raises(ValueError, match="Conflicting workflow evidence"):
            report(ordered)


def test_batch_and_member_approvers_must_agree_in_any_order():
    at = "2026-01-09T16:00-03:00"
    batch = event(
        "batch_approved",
        at,
        "run",
        batch_id="run",
        approval_rule="one_approver",
        approver_user_id="first",
    )
    member = event(
        "payment_approved", at, "run", payment_id="a", approver_user_id="second"
    )
    events = [submit("a", "run"), batch, member]
    for ordered in (events, events[::-1]):
        with pytest.raises(ValueError, match="Conflicting workflow evidence"):
            report(ordered)
    member["payload"]["approver_user_id"] = "first"
    for ordered in (events, events[::-1]):
        assert report(ordered)[0]["median_hours"] == "1.00"


def test_three_hour_batch_counts_once_across_weekend_and_week_boundary():
    at = "2026-01-12T13:00Z"
    approved = event(
        "batch_approved", at, "run", batch_id="run", approval_rule="one_approver"
    )
    events = [approved, approved]
    for member in "abc":
        events.append(submit(member, "run"))
        events.append(event("payment_approved", at, "run", payment_id=member))
    first = report(events)[0]
    assert first["median_hours"] == "3.00"
    assert first["approval_target_met"] is True
    assert first["pending"] == 0
    # A second, one-hour request exposes any repeated batch observations.
    events += [
        submit("solo"),
        event("payment_approved", "2026-01-09T16:00-03:00", payment_id="solo"),
    ]
    assert report(events)[0]["median_hours"] == "2.00"


@pytest.mark.parametrize(
    "missing", [None, (True, None, time(17)), (True, time(9), None)]
)
def test_incomplete_calendar_blocks_median_even_with_another_valid_approval(missing):
    calendar = CALENDAR.copy()
    if missing is None:
        del calendar[FRIDAY + timedelta(days=1)]
    else:
        calendar[MONDAY] = missing
    events = [
        submit("a"),
        event("payment_approved", "2026-01-12T10:00-03:00", payment_id="a"),
        submit("b"),
        event("payment_approved", "2026-01-09T16:00-03:00", payment_id="b"),
    ]
    first = report(events, calendar)[0]
    assert first["median_hours"] == first["approval_target_met"] == UNKNOWN


@pytest.mark.parametrize(
    ("at", "hours", "met"),
    [
        ("2026-01-12T15:00-03:00", "8.00", True),
        ("2026-01-12T15:00:01-03:00", "8.00", False),
        (None, UNKNOWN, UNKNOWN),
    ],
)
def test_target_uses_unrounded_duration_and_requires_approval_time(at, hours, met):
    first = report([submit("a"), event("payment_approved", at, payment_id="a")])[0]
    assert first["median_hours"] == hours
    assert first["approval_target_met"] == met


def test_pending_rejected_and_canceled_are_distinct_from_automatic_and_approved():
    at = "2026-01-09T16:00-03:00"
    events = [
        submit("a", "run"),
        submit("b", "run"),
        event("payment_rejected", at, "run", payment_id="a"),
        event("payment_rejected", at, "run", payment_id="b"),
        submit("c"),
        submit("d"),
        event("approval_policy_updated", at, reassigned_payment_id="d"),
        submit("auto", rule="none"),
    ]
    cancellations = [{"company_id": "co", "payment_id": "c", "canceled_at_sp": at}]
    first = report(events, cancellations=cancellations)[0]
    assert (first["pending"], first["rejected"], first["canceled"]) == (1, 1, 1)
    assert first["median_hours"] == first["approval_target_met"] == UNKNOWN
    assert report(events, cancellations=None)[0]["pending"] == UNKNOWN


@pytest.mark.parametrize(
    "field",
    ["event_id", "event_name", "company_id", "draft_id", "payment_id", "bill_id"],
)
@pytest.mark.parametrize("invalid", [None, " \t", 123])
def test_invalid_submission_identity_is_not_a_join_key(field, invalid):
    submission = submit("a")
    row = submission if field in submission else submission["payload"]
    row[field] = invalid
    with pytest.raises(ValueError, match=field):
        report([submission])


@pytest.mark.parametrize("batch", ["", " ", 0])
def test_invalid_batch_does_not_become_an_individual_request(batch):
    with pytest.raises(ValueError, match="batch_id"):
        report([submit("a", batch)])


def test_absent_ids_cannot_link_unrelated_starts_uploads_or_decisions():
    at = "2026-01-09T15:00-03:00"
    submission = submit("a")
    del submission["payload"]["draft_id"]
    with pytest.raises(ValueError, match="draft_id"):
        report([event("payment_draft_started", at), submission])
    with pytest.raises(ValueError, match="draft_id"):
        report([event("bill_uploaded", at)])
    with pytest.raises(ValueError, match="cost_event_id"):
        report([event("bill_uploaded", at, draft_id="a")])
    submission = submit("b")
    del submission["payload"]["payment_id"]
    with pytest.raises(ValueError, match="payment_id"):
        report([submission, event("payment_approved", at)])


@pytest.mark.parametrize("name", ["payment_approved", "payment_rejected"])
@pytest.mark.parametrize("payment", ["wrong-batch", "orphan", "individual"])
def test_decision_requires_a_submitted_member_in_any_order(name, payment):
    decision = event(name, "2026-01-09T16:00-03:00", "run", payment_id=payment)
    submissions = [
        submit("a", "run"),
        submit("wrong-batch", "other"),
        submit("individual"),
    ]
    for events in ([decision, *submissions], [*submissions, decision]):
        with pytest.raises(ValueError, match="submitted payment"):
            report(events)


def test_orphan_batch_approval_is_not_a_request():
    decision = event(
        "batch_approved",
        "2026-01-09T16:00-03:00",
        "run",
        batch_id="run",
        approval_rule="one_approver",
    )
    with pytest.raises(ValueError, match="without submission"):
        report([decision, submit("run")])


@pytest.mark.parametrize("batch", [None, "run"])
def test_explicit_approval_must_precede_cancellation_in_any_event_order(batch):
    at = "2026-01-09T16:00-03:00"
    events = [submit("a", batch)]
    if batch:
        events.append(submit("b", batch))
    events.append(event("payment_approved", at, batch, payment_id="a"))
    if batch:
        events.append(
            event(
                "batch_approved",
                at,
                batch,
                batch_id=batch,
                approval_rule="one_approver",
            )
        )
    cancellation = {"company_id": "co", "payment_id": "a"}
    before = dict(cancellation, canceled_at_sp="2026-01-09T15:30-03:00")
    after = dict(cancellation, canceled_at_sp="2026-01-09T16:30-03:00")
    for ordered in (events, events[::-1]):
        with pytest.raises(ValueError):
            report(ordered, cancellations=[before])
        approved = report(ordered, cancellations=[after])[0]
        assert approved["median_hours"] == "1.00"
        assert approved["canceled"] == 0


def test_only_the_last_member_cancellation_closes_the_request():
    events = [submit("a", "run"), submit("b", "run")]
    at = "2026-01-09T16:00-03:00"
    first = {"company_id": "co", "payment_id": "a", "canceled_at_sp": at}
    pending = report(events, cancellations=[first, first])[0]
    assert (pending["pending"], pending["canceled"]) == (1, 0)

    later = "2026-01-09T16:30-03:00"
    approval = event(
        "batch_approved", later, "run", batch_id="run", approval_rule="one_approver"
    )
    member = event("payment_approved", later, "run", payment_id="b")
    for approvals in ([approval], [member, approval]):
        approved = report([*events, *approvals], cancellations=[first])[0]
        assert (approved["pending"], approved["canceled"]) == (0, 0)
        assert approved["median_hours"] == "1.50"

    rejection = event("payment_rejected", later, "run", payment_id="b")
    rejected = report([*events, rejection], cancellations=[first])[0]
    assert (rejected["pending"], rejected["canceled"], rejected["rejected"]) == (
        0,
        0,
        1,
    )

    last = {"company_id": "co", "payment_id": "b", "canceled_at_sp": later}
    with pytest.raises(ValueError, match="Rejected payment"):
        report([*events, rejection], cancellations=[last])
    canceled = report(events, cancellations=[last, first])[0]
    assert (canceled["pending"], canceled["canceled"]) == (0, 1)
