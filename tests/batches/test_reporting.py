from datetime import timedelta
from unittest.mock import patch

from payables.pilot import html_report, report
from payables.publisher import publish


def _approval_counts(run, db):
    publish()
    with patch("payables.pilot.datetime") as clock:
        clock.now.return_value = run.now + timedelta(days=1)
        result = report(db, run.now.date(), workspace=True)
    week = result["workflow"][-1]
    assert week["start"] in html_report(result)
    return week["pending"], week["canceled"], week["rejected"]


def test_canceled_batch_counts_as_one_closed_approval(run, db):
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    assert run.post(f"/batches/{bid}/cancel").json["status"] == "CANCELED"
    assert _approval_counts(run, db) == (0, 1, 0)


def test_canceled_automatic_schedule_is_not_an_approval(run, db):
    run.now = run.now.replace(day=23)
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.policy("none")
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "SCHEDULED"
    assert run.post(f"/batches/{bid}/cancel").json["status"] == "CANCELED"
    assert _approval_counts(run, db) == (0, 0, 0)


def test_superseded_weekly_review_is_not_an_approval(run, db):
    bid = run.review()
    run.review(ids=("bill-1",), prior=bid)
    assert db.execute(
        "SELECT status FROM payment_batches WHERE batch_id=%s", (bid,)
    ).fetchone() == ("CANCELED",)
    db.commit()
    assert _approval_counts(run, db) == (0, 0, 0)
