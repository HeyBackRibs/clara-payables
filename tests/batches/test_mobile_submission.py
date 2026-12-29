from collections import Counter
from datetime import timedelta
from functools import partial
from uuid import uuid4

import pytest

from payables.balances import balance
from payables.seed import DEMO_USERS
from tests.batches.test_approval import _unreserved
from tests.batches.test_atomicity import FIRST, _compete, _individual
from tests.batches.test_outcomes import _blocked, _completed, _member
from tests.batches.test_review_guards import _assert_no_dispatch, _refused
from tests.mobile_helpers import API, login

WEEK = "2026-12-21"
REVIEW = f"{API}/weekly/review"


@pytest.fixture
def post(mobile_client):
    return partial(mobile_client.post, headers=login(mobile_client))


def _selection():
    return {
        "request_id": str(uuid4()),
        "week_start": WEEK,
        "requested_date": "2026-12-24",
        "bill_id": ["bill-1", "bill-2"],
    }


def _review(post, *, prior=None):
    body = _selection()
    if prior:
        body["prior_batch_id"] = prior
    response = post(REVIEW, json=body)
    assert response.status_code == 200, response.text
    bid = response.json["batch_id"]
    assert response.json == {
        "action": "review",
        "applied": True,
        "request_id": body["request_id"],
        "batch_id": bid,
        "week_start": WEEK,
    }
    return bid


def _code(post, bid):
    response = post(f"{API}/batches/{bid}/code", json={"action": "submit"})
    assert response.status_code == 200, response.text
    data = response.json
    assert (data["status"], data["viewer_role"], data["week_start"]) == (
        "DRAFT",
        "operator",
        WEEK,
    )
    return {
        "action": "submit",
        "challenge_id": data["challenge_id"],
        "code": data["mock_code"],
    }


def test_draft_read_reports_only_submission_code_activity(run, post, mobile_client):
    bid = _review(post)
    path = f"{API}/batches/{bid}"
    draft = mobile_client.get(path).json
    assert draft["status"] == "DRAFT"
    assert draft["submission_code_active"] is False
    otp_fields = {"challenge_id", "mock_code", "code", "code_digest", "expires_at_sp"}
    assert otp_fields.isdisjoint(draft)

    _code(post, bid)
    active = mobile_client.get(path).json
    assert active["submission_code_active"] is True
    assert active == {**draft, "submission_code_active": True}
    run.now += timedelta(seconds=120)
    assert mobile_client.get(path).json == draft


@pytest.mark.preflight
def test_mobile_review_and_submission_web_approval(run, post, mobile_client, db, sends):
    bid = _review(post)
    path = f"{API}/batches/{bid}"
    submit = _code(post, bid)
    _assert_no_dispatch(db)
    assert not sends
    pending = post(f"{path}/confirm", json=submit).json
    assert (pending["status"], pending["approver_email"]) == (
        "PENDING_APPROVAL",
        DEMO_USERS["approver"][1],
    )
    _unreserved(db)
    assert not sends
    run.login("approver")
    approve = run.code(bid, "approve")
    assert run.confirm(bid, approve).json["status"] == "SETTLED"
    result = mobile_client.get(path).json
    assert (result["status"], result["paid_centavos"]) == ("SETTLED", "20000")
    assert post(f"{path}/confirm", json=submit).json == result
    assert sends == [10210, 9790]
    _completed(db, bid, "SETTLED", 2, 20000)
    _member(db, bid, "bill-1", 10210, "PAID")
    _member(db, bid, "bill-2", 9790, "PAID")
    assert db.execute(
        """SELECT action, user_id, challenge_id::text FROM authorization_receipts
           WHERE batch_id=%s ORDER BY action""",
        (bid,),
    ).fetchall() == [
        ("approve", DEMO_USERS["approver"][0], approve["challenge_id"]),
        ("submit", DEMO_USERS["operator"][0], submit["challenge_id"]),
    ]
    assert (
        db.execute(
            """SELECT p.entry_channel, d.entry_channel, p.approved_by_user_id
           FROM payments p JOIN payment_drafts d USING (company_id, payment_id, draft_id)
           WHERE p.batch_id=%s""",
            (bid,),
        ).fetchall()
        == [("mobile", "mobile", DEMO_USERS["approver"][0])] * 2
    )
    assert dict(
        db.execute(
            """SELECT event_name, count(*) FROM outbox_events
               WHERE batch_id=%s GROUP BY event_name""",
            (bid,),
        )
    ) == {
        "ap_batch_created": 1,
        "ap_registry_quote_fetched": 12,
        "ap_batch_approved": 1,
        "ap_batch_dispatched": 1,
        "ap_batch_completed": 1,
        "ap_payment_submitted": 2,
        "ap_payment_approved": 2,
        "ap_payment_execution_attempted": 2,
        "ap_payment_settled": 2,
        "ap_reconciliation_logged": 6,
    }


def test_independent_sessions_replay_review_and_submit_once(
    run, post, db, sends, wait_for_blocked
):
    peer = run.app.test_client()
    other = partial(peer.post, headers=login(peer))
    body = _selection()
    review, duplicate = _compete(
        db,
        wait_for_blocked,
        partial(post, REVIEW, json=body),
        partial(other, REVIEW, json=body),
    )
    assert review.status_code == duplicate.status_code == 200
    assert review.json == duplicate.json
    bid = review.json["batch_id"]
    assert db.execute("SELECT batch_id FROM payment_batches").fetchall() == [(bid,)]
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (2,)
    _assert_no_dispatch(db)
    assert not sends
    path = f"{API}/batches/{bid}/confirm"
    form = _code(post, bid)
    first, replay = _compete(
        db,
        wait_for_blocked,
        partial(post, path, json=form),
        partial(other, path, json=form),
    )
    assert first.status_code == replay.status_code == 200
    assert first.json == replay.json and first.json["status"] == "PENDING_APPROVAL"
    assert peer.get(f"{API}/requests/{body['request_id']}").json == review.json
    assert db.execute(
        "SELECT action, challenge_id::text FROM authorization_receipts"
    ).fetchall() == [("submit", form["challenge_id"])]
    assert Counter(
        db.execute(
            """SELECT action, accepted, actor_user_id FROM boundary_audit_logs
               WHERE batch_id=%s AND action LIKE 'batch_%%'""",
            (bid,),
        )
    ) == {
        ("batch_review", True, "demo-001"): 2,
        ("batch_submit_code", True, "demo-001"): 1,
        ("batch_submit_confirm", True, "demo-001"): 2,
    }
    _unreserved(db)
    assert not sends


@pytest.mark.parametrize("abandon_first", [True, False])
def test_abandon_races_mobile_submission(
    run, post, mobile_client, db, sends, wait_for_blocked, abandon_first
):
    run.policy("none")
    bid = _review(post)
    path = f"{API}/batches/{bid}"
    form = _code(post, bid)
    peer = run.app.test_client()
    abandon = partial(
        peer.post,
        f"{path}/invalidate",
        headers=login(peer),
        json={"challenge_id": form["challenge_id"]},
    )
    confirm = partial(post, f"{path}/confirm", json=form)
    if abandon_first:
        abandoned, submitted = _compete(db, wait_for_blocked, abandon, confirm)
        assert abandoned.json["status"] == "DRAFT"
        _blocked(db, submitted, "STALE_OTP")
        repeated = abandon()
        assert repeated.status_code == 200
        assert repeated.json == abandoned.json
        draft = mobile_client.get(path).json
        assert draft["status"] == "DRAFT"
        assert draft["submission_code_active"] is False
        _blocked(db, confirm(), "STALE_OTP")
        assert not db.execute("SELECT 1 FROM authorization_receipts").fetchone()
        _assert_no_dispatch(db)
        assert not sends
    else:
        submitted, abandoned = _compete(db, wait_for_blocked, confirm, abandon)
        assert (abandoned.status_code, abandoned.json["error"]) == (403, "FORBIDDEN")
        assert submitted.json["status"] == "SETTLED"
        assert mobile_client.get(path).json == submitted.json == confirm().json
        assert db.execute(
            "SELECT batch_id, action, challenge_id::text FROM authorization_receipts"
        ).fetchall() == [(bid, "submit", form["challenge_id"])]
        _completed(db, bid, "SETTLED", 2, 20000)
        assert sends == [10210, 9790]


def test_owner_can_abandon_after_bill_becomes_unavailable(
    run, post, mobile_client, db, sends
):
    bid = _review(post)
    path = f"{API}/batches/{bid}"
    form = _code(post, bid)
    _individual(run, FIRST)
    _blocked(db, post(f"{path}/code", json={"action": "submit"}), "BILL_UNAVAILABLE")
    response = post(f"{path}/invalidate", json={"challenge_id": form["challenge_id"]})
    assert response.json["status"] == mobile_client.get(path).json["status"] == "DRAFT"
    assert db.execute(
        "SELECT challenge_id, code_digest FROM payment_otp WHERE batch_id=%s", (bid,)
    ).fetchone() == (None, None)
    assert not sends


@pytest.mark.parametrize("timeout", [False, True])
def test_concurrent_mobile_submission_without_approval_dispatches_once(
    run, post, db, sends, wait_for_blocked, timeout
):
    run.policy("none")
    peer = run.app.test_client()
    other = partial(peer.post, headers=login(peer))
    bid = _review(post)
    form = _code(post, bid)
    if timeout:
        run.fault("bill-2", "REGISTRY_TIMEOUT")
    path = f"{API}/batches/{bid}/confirm"
    results = _compete(
        db,
        wait_for_blocked,
        partial(post, path, json=form),
        partial(other, path, json=form),
    )
    assert all(response.status_code == 200 for response in results)
    # A replay can see the reservation before the winning request finishes sending.
    statuses = {response.json["status"] for response in results}
    final = "PROCESSING" if timeout else "SETTLED"
    assert final in statuses and statuses <= {"PROCESSING", final}
    assert db.execute(
        """SELECT batch_id, action, user_id, challenge_id::text
           FROM authorization_receipts"""
    ).fetchall() == [(bid, "submit", DEMO_USERS["operator"][0], form["challenge_id"])]
    assert sends == [10210, 9790]
    _member(db, bid, "bill-1", 10210, "PAID")
    _member(
        db, bid, "bill-2", 9790, "PROCESSING" if timeout else "PAID", timeout=timeout
    )
    assert balance(db, "clara-demo")["active_holds_centavos"] == (
        9790 if timeout else 0
    )
    if timeout:
        assert db.execute(
            "SELECT status, completed_at_sp FROM payment_batches WHERE batch_id=%s",
            (bid,),
        ).fetchone() == ("PROCESSING", None)
    else:
        _completed(db, bid, "SETTLED", 2, 20000)
    assert dict(
        db.execute(
            """SELECT event_name, count(*) FROM outbox_events
               WHERE batch_id=%s AND event_name <> 'ap_registry_quote_fetched'
               GROUP BY event_name""",
            (bid,),
        )
    ) == {
        "ap_batch_created": 1,
        "ap_batch_approved": 1,
        "ap_batch_dispatched": 1,
        "ap_payment_submitted": 2,
        "ap_payment_execution_attempted": 2,
        "ap_payment_settled": 1 if timeout else 2,
        "ap_reconciliation_logged": 6,
        ("ap_payment_timeout_observed" if timeout else "ap_batch_completed"): 1,
    }


@pytest.mark.parametrize(
    "change,error",
    [
        ("UPDATE companies SET approver_user_id='backup'", "STALE_OTP"),
        (
            "UPDATE global_flags SET ap_payment_execution_enabled=false",
            "EXECUTION_PAUSED_BY_FLAG",
        ),
    ],
)
def test_change_after_mobile_submission_code_blocks_confirmation(
    post, db, sends, change, error
):
    bid = _review(post)
    form = _code(post, bid)
    db.execute(change)
    db.commit()
    _assert_submission_refused(post, db, sends, bid, form, error)


def _assert_submission_refused(post, db, sends, bid, form, error):
    _blocked(db, post(f"{API}/batches/{bid}/confirm", json=form), error)
    assert db.execute(
        """SELECT actor_user_id, accepted, rejection_code FROM boundary_audit_logs
           WHERE batch_id=%s AND action='batch_submit_confirm'""",
        (bid,),
    ).fetchall() == [("demo-001", False, error)]
    assert not db.execute("SELECT 1 FROM authorization_receipts").fetchone()
    _assert_no_dispatch(db)
    assert not sends


def test_same_total_rate_change_requires_new_mobile_review(
    run, post, mobile_client, db, sends
):
    run.policy("none")
    db.execute("""
        UPDATE bills SET late_terms_verified=true, fine_ppm=20000, daily_interest_ppm=300
        WHERE bill_id='bill-1'
    """)
    db.commit()
    bid = _review(post)
    form = _code(post, bid)
    db.execute("UPDATE bills SET daily_interest_ppm=301 WHERE bill_id='bill-1'")
    db.commit()
    _assert_submission_refused(post, db, sends, bid, form, "AMOUNT_CHANGED")
    assert db.execute(
        """SELECT DISTINCT daily_interest_ppm, quote_centavos FROM registry_quotes
           WHERE batch_id=%s AND bill_id='bill-1' ORDER BY daily_interest_ppm""",
        (bid,),
    ).fetchall() == [(300, 10210), (301, 10210)]

    fresh = _review(post, prior=bid)
    old = mobile_client.get(f"{API}/batches/{bid}").json
    assert old["status"] == "CANCELED"
    assert [item["status"] for item in old["items"]] == ["CANCELED"] * 2
    confirm = f"{API}/batches/{fresh}/confirm"
    submit = _code(post, fresh)
    result = post(confirm, json=submit).json
    assert (result["status"], result["paid_centavos"]) == ("SETTLED", "20000")
    assert post(confirm, json=submit).json == result
    assert db.execute(
        "SELECT batch_id, action, challenge_id::text FROM authorization_receipts"
    ).fetchall() == [(fresh, "submit", submit["challenge_id"])]
    _completed(db, fresh, "SETTLED", 2, 20000)
    assert sends == [10210, 9790]


@pytest.mark.parametrize("op", ["code", "confirm"])
def test_future_mobile_submission_requires_scheduling(run, post, db, sends, op):
    run.now = run.now.replace(day=23)
    scheduled = op == "confirm"
    if scheduled:
        db.execute("""
            UPDATE global_flags SET ap_scheduled_payments_enabled=true;
            UPDATE companies SET ap_scheduled_payments_enabled=true;
        """)
    run.policy("none")
    before = balance(db, "clara-demo")
    bid = _review(post)
    form = {"action": "submit"}
    if scheduled:
        form = _code(post, bid)
        db.execute("UPDATE global_flags SET ap_scheduled_payments_enabled=false")
        db.commit()

    response = post(f"{API}/batches/{bid}/{op}", json=form)
    _refused(db, response, "SCHEDULING_DISABLED", [(bid, "DRAFT", True)])
    assert db.execute(
        """SELECT actor_user_id, accepted, rejection_code FROM boundary_audit_logs
           WHERE batch_id=%s AND action=%s""",
        (bid, f"batch_submit_{op}"),
    ).fetchall() == [("demo-001", False, "SCHEDULING_DISABLED")]
    assert db.execute(
        """SELECT is_scheduled, submitted_at_sp, dispatched_at_sp
           FROM payment_batches WHERE batch_id=%s""",
        (bid,),
    ).fetchone() == (scheduled, None, None)
    assert db.execute(
        "SELECT challenge_id, code_digest FROM payment_otp WHERE batch_id=%s", (bid,)
    ).fetchall() == ([(None, None)] if scheduled else [])
    assert not db.execute("""
        SELECT 1 FROM authorization_receipts
        UNION ALL SELECT 1 FROM outbox_events
        WHERE event_name LIKE 'ap_payment_%' OR event_name = 'ap_batch_approved'
    """).fetchone()
    assert balance(db, "clara-demo") == before
    assert not sends


@pytest.mark.parametrize("scheduled", [False, True])
def test_owner_cancels_before_release(run, post, mobile_client, db, sends, scheduled):
    if scheduled:
        run.now = run.now.replace(day=23)
        db.execute("""
            UPDATE global_flags SET ap_scheduled_payments_enabled=true;
            UPDATE companies SET ap_scheduled_payments_enabled=true;
        """)
        run.policy("none")
    bid = _review(post)
    path = f"{API}/batches/{bid}"
    result = post(f"{path}/confirm", json=_code(post, bid)).json
    assert result["status"] == ("SCHEDULED" if scheduled else "PENDING_APPROVAL")
    assert result["is_scheduled"] is scheduled
    assert "cancel_scope" not in result
    detail = mobile_client.get(path).json
    missing = post(f"{path}/cancel", json={})
    assert (missing.status_code, missing.json["error"]) == (400, "INVALID_FORM")
    mismatch = post(f"{path}/cancel", json={"cancel_scope": "0" * 64})
    _blocked(db, mismatch, "CANCEL_SCOPE_CHANGED")
    assert mobile_client.get(path).json == detail
    canceled = post(f"{path}/cancel", json={"cancel_scope": detail["cancel_scope"]})
    assert canceled.json["status"] == "CANCELED"
    assert run.client.get(f"/batches/{bid}").json["status"] == "CANCELED"
    assert db.execute("SELECT status FROM payments").fetchall() == [("CANCELED",)] * 2
    _unreserved(db)
    assert not sends


def test_mobile_retry_can_reselect_a_removed_failure(
    run, post, mobile_client, db, sends
):
    run.policy("none")
    bid = _review(post)
    path = f"{API}/batches/{bid}"
    bills = ["bill-1", "bill-2"]
    for bill in bills:
        run.fault(bill, "PROVIDER_INTERNAL_ERROR")
    assert post(f"{path}/confirm", json=_code(post, bid)).json["status"] == "FAILED"
    before = balance(db, "clara-demo")
    retry = post(f"{path}/retry", json={}).json
    narrow = dict(_selection(), prior_batch_id=retry["batch_id"], bill_id=["bill-1"])
    saved = post(REVIEW, json=narrow).json
    page = mobile_client.get(f"{API}/weekly").json
    assert page["selected"] == ["bill-1"]
    assert page["review"]["batch_id"] == saved["batch_id"]
    assert page["review"]["retry_eligible_ids"] == bills
    assert page["review"]["total_centavos"] == "10210"

    expanded = post(REVIEW, json=dict(_selection(), prior_batch_id=saved["batch_id"]))
    page = mobile_client.get(f"{API}/weekly").json
    assert page["selected"] == bills
    review = page["review"]
    assert review["batch_id"] == expanded.json["batch_id"]
    assert review["retry_of_batch_id"] == bid
    assert review["total_centavos"] == "20000"
    assert not review["stale"]

    # A separate draft claims the replacement, even though the weekly bill is eligible.
    _individual(run, FIRST)
    stale = mobile_client.get(f"{API}/weekly").json["review"]
    assert stale["retry_eligible_ids"] == ["bill-2"]
    assert stale["stale"] and stale["total_centavos"] is None
    assert {q["bill_id"]: q for q in stale["quotes"]} == {
        q["bill_id"]: q for q in review["quotes"]
    }
    assert balance(db, "clara-demo") == before
    assert sends == [10210, 9790]


@pytest.mark.parametrize("timeout", [False, True])
def test_retry_only_definitive_unpaid_member_preserves_existing_web_origin(
    run, post, mobile_client, db, sends, timeout
):
    run.policy("none")
    pid, _ = _individual(run, FIRST)
    bid = _review(post)
    path = f"{API}/batches/{bid}"
    run.fault("bill-1", "PROVIDER_INTERNAL_ERROR")
    if timeout:
        run.fault("bill-2", "REGISTRY_TIMEOUT")
    result = post(f"{path}/confirm", json=_code(post, bid)).json
    assert result["status"] == ("PROCESSING" if timeout else "PARTIALLY_SETTLED")
    assert result["can_retry"]
    _member(db, bid, "bill-1", 10210, "PROVIDER_INTERNAL_ERROR")

    def sibling_attempt():
        status = "PROCESSING" if timeout else "PAID"
        key = _member(db, bid, "bill-2", 9790, status, timeout=timeout)
        payment_id, attempt_id = db.execute(
            """SELECT payment_id, attempt_id FROM payments
               WHERE batch_id=%s AND bill_id='bill-2'""",
            (bid,),
        ).fetchone()
        return payment_id, attempt_id, key

    original = sibling_attempt()
    assert db.execute(
        """SELECT p.payment_id, p.entry_channel, d.entry_channel FROM payments p
           JOIN payment_drafts d USING (company_id, payment_id, draft_id)
           WHERE p.batch_id=%s AND p.bill_id='bill-1'""",
        (bid,),
    ).fetchall() == [(pid, "web", "web")]
    retry = post(f"{path}/retry", json={}).json
    replacement = retry["batch_id"]
    assert replacement != bid
    assert retry == {"batch_id": replacement, "week_start": WEEK, "status": "DRAFT"}
    assert post(f"{path}/retry", json={}).json == retry
    draft = mobile_client.get(f"{API}/weekly").json
    assert draft["review"]["retry_of_batch_id"] == bid
    assert draft["review"]["batch_id"] == replacement
    assert draft["selected"] == ["bill-1"]
    assert sends == [10210, 9790]
    db.execute("DELETE FROM mock_payment_outcomes")
    db.commit()
    paid = post(f"{API}/batches/{replacement}/confirm", json=_code(post, replacement))
    assert paid.json["paid_centavos"] == "10210"
    assert sends == [10210, 9790, 10210]
    assert db.execute(
        """SELECT bill_id, supersedes_payment_id, entry_channel FROM payments
           WHERE batch_id=%s""",
        (replacement,),
    ).fetchall() == [("bill-1", pid, "web")]
    _member(db, replacement, "bill-1", 10210, "PAID")
    assert sibling_attempt() == original
