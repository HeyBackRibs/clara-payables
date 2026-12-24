from datetime import timedelta
from unittest.mock import patch

from payables.pilot import report
from payables.publisher import publish


def test_canceled_batch_counts_as_one_closed_approval(run, db):
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    assert run.post(f"/batches/{bid}/cancel").json["status"] == "CANCELED"
    publish()
    with patch("payables.pilot.datetime") as clock:
        clock.now.return_value = run.now + timedelta(days=1)
        week = report(db, run.now.date(), workspace=True)["workflow"][-1]
    assert (week["pending"], week["canceled"], week["rejected"]) == (0, 1, 0)
