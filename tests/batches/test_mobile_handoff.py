from collections import Counter
from datetime import timedelta
from functools import partial

import pytest

from payables.seed import DEMO_USERS
from tests.batches.test_approval import _pending
from tests.batches.test_atomicity import _compete
from tests.batches.test_charge_payment import SATURDAY, _save
from tests.batches.test_outcomes import _blocked, _completed, _member
from tests.mobile_helpers import API, login


@pytest.fixture
def mobile(mobile_client):
    return mobile_client, login(mobile_client, "approver")


def _issue_code(mobile, path, now):
    client, headers = mobile
    response = client.post(f"{path}/code", headers=headers, json={"action": "approve"})
    assert response.status_code == 200, response.text
    data = response.json
    assert data["expires_at_sp"] == (now + timedelta(seconds=120)).isoformat()
    assert len(data["mock_code"]) == 5 and data["mock_code"].isdigit()
    return data


def _code(mobile, path, now):
    data = _issue_code(mobile, path, now)
    return {
        "action": "approve",
        "challenge_id": data["challenge_id"],
        "code": data["mock_code"],
    }


def _settled_once(db, bid, submit, form, sends):
    assert sends == [10210, 9790]
    _completed(db, bid, "SETTLED", 2, 20000)
    _member(db, bid, "bill-1", 10210, "PAID")
    _member(db, bid, "bill-2", 9790, "PAID")
    assert db.execute(
        """SELECT action, user_id, challenge_id::text FROM authorization_receipts
           WHERE batch_id=%s ORDER BY action""",
        (bid,),
    ).fetchall() == [
        ("approve", DEMO_USERS["approver"][0], form["challenge_id"]),
        ("submit", DEMO_USERS["operator"][0], submit["challenge_id"]),
    ]
    assert (
        db.execute(
            "SELECT entry_channel, approved_by_user_id FROM payments WHERE batch_id=%s",
            (bid,),
        ).fetchall()
        == [("web", DEMO_USERS["approver"][0])] * 2
    )
    assert dict(
        db.execute(
            """SELECT event_name, count(*) FROM outbox_events
               WHERE batch_id=%s GROUP BY event_name""",
            (bid,),
        )
    ) == {
        "ap_batch_created": 1,
        # Per member: review, submission code, both confirmations and two dispatch checks.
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


@pytest.mark.preflight
def test_web_submission_mobile_approval_and_lost_reply(run, mobile, db, sends):
    bid = run.review()
    submit = run.code(bid)
    assert run.confirm(bid, submit).json["status"] == "PENDING_APPROVAL"
    client, headers = mobile
    path = f"{API}/batches/{bid}"
    assert client.get(f"{API}/approvals").json["approvals"] == [
        {
            "kind": "batch",
            "batch_id": bid,
            "requester_email": DEMO_USERS["operator"][1],
            "item_count": 2,
            "total_centavos": "20000",
            "effective_settlement_date": "2026-12-24",
        }
    ]
    review = client.get(path).json
    assert review["approver_email"] == DEMO_USERS["approver"][1]
    assert [
        (i["bill_id"], i["due_date"], i["effective_due_date"], i["amount_centavos"])
        for i in review["items"]
    ] == [
        ("bill-1", "2026-12-21", "2026-12-21", "10210"),
        ("bill-2", "2026-12-24", "2026-12-24", "9790"),
    ]
    form = _code(mobile, path, run.now)
    assert sends == []
    confirm = f"{path}/confirm"
    assert client.post(confirm, headers=headers, json=form).status_code == 200

    # Discard the reply and recover with only the batch ID in a fresh cookie jar.
    reconnected = client.application.test_client()
    fresh = login(reconnected, "approver")
    assert reconnected.get(f"{API}/approvals").json["approvals"] == []
    detail = reconnected.get(path).json
    assert (detail["status"], detail["paid_centavos"]) == ("SETTLED", "20000")
    assert run.client.get(f"/batches/{bid}").json["status"] == "SETTLED"
    assert reconnected.post(confirm, headers=fresh, json=form).json == detail
    wrong = "00000" if form["code"] != "00000" else "00001"
    for change, error in (
        ({"code": wrong}, "STALE_OTP"),
        ({"total_centavos": "19999"}, "IDEMPOTENCY_PAYLOAD_CONFLICT"),
    ):
        denied = client.post(confirm, headers=headers, json={**form, **change})
        assert (denied.status_code, denied.json["error"]) == (409, error)
    assert Counter(
        db.execute(
            """SELECT accepted, rejection_code FROM boundary_audit_logs
               WHERE batch_id=%s AND action='batch_approve_confirm' AND actor_user_id=%s""",
            (bid, DEMO_USERS["approver"][0]),
        )
    ) == {
        (True, None): 2,
        (False, "STALE_OTP"): 1,
        (False, "IDEMPOTENCY_PAYLOAD_CONFLICT"): 1,
    }
    _settled_once(db, bid, submit, form, sends)


def test_web_and_mobile_race_same_approval(run, mobile, db, sends, wait_for_blocked):
    bid = run.review()
    submit = run.code(bid)
    assert run.confirm(bid, submit).json["status"] == "PENDING_APPROVAL"
    client, headers = mobile
    path = f"{API}/batches/{bid}"
    form = _code(mobile, path, run.now)
    web = run.login("approver", run.app.test_client())
    results = _compete(
        db,
        wait_for_blocked,
        partial(run.confirm, bid, form, web),
        partial(client.post, f"{path}/confirm", headers=headers, json=form),
    )
    assert all(r.status_code == 200 for r in results)
    statuses = {r.json["status"] for r in results}
    assert "SETTLED" in statuses and statuses <= {"PROCESSING", "SETTLED"}
    _settled_once(db, bid, submit, form, sends)


def test_invalidate_then_reject_as_a_unit(run, mobile, db, sends):
    bid = _pending(run)
    client, headers = mobile
    path = f"{API}/batches/{bid}"
    form = _code(mobile, path, run.now)
    abandoned = client.post(
        f"{path}/invalidate",
        headers=headers,
        json={"challenge_id": form["challenge_id"]},
    )
    assert abandoned.json["status"] == "PENDING_APPROVAL"
    _blocked(
        db, client.post(f"{path}/confirm", headers=headers, json=form), "STALE_OTP"
    )
    reject = partial(client.post, f"{path}/reject", headers=headers)
    assert reject(json={"reason": "OTHER_PAYEE"}).status_code == 400
    rejected = reject(json={"reason": "WRONG_PAYEE"}).json
    assert rejected["status"] == "REJECTED"
    assert [i["rejection_code"] for i in rejected["items"]] == ["WRONG_PAYEE"] * 2
    assert run.client.get(f"/batches/{bid}").json["status"] == "REJECTED"
    _blocked(db, reject(json={"reason": "WRONG_PAYEE"}), "NOT_PENDING_APPROVAL")
    assert (
        db.execute(
            """SELECT payload->>'rejection_reason' FROM outbox_events
           WHERE batch_id=%s AND event_name='ap_payment_rejected'""",
            (bid,),
        ).fetchall()
        == [("WRONG_PAYEE",)] * 2
    )
    assert sends == []


@pytest.mark.parametrize("late", [None, "INVALID_PAYEE_DATA", "PAID"])
def test_only_a_definitive_refusal_releases_funds(run, mobile, db, sends, late):
    bid = _pending(run)
    client, headers = mobile
    path = f"{API}/batches/{bid}"
    form = _code(mobile, path, run.now)
    refusal = "INVALID_PAYEE_DATA"
    run.fault("bill-1", "REGISTRY_TIMEOUT" if late else refusal)
    result = client.post(f"{path}/confirm", headers=headers, json=form).json
    if late:
        assert (result["status"], result["paid_centavos"]) == ("PROCESSING", "9790")
        key = _member(db, bid, "bill-1", 10210, "PROCESSING", timeout=True)
        _member(db, bid, "bill-2", 9790, "PAID")
        held = client.get(f"{API}/account").json
        assert (
            held["posted_balance_centavos"],
            held["active_holds_centavos"],
            held["available_balance_centavos"],
        ) == ("10210", "10210", "0")
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
        db.execute(
            "INSERT INTO mock_payment_updates (idempotency_key, outcome) VALUES (%s,%s)",
            (key, late),
        )
        db.commit()
        run.now += timedelta(minutes=10)
        for _ in range(2):
            result = client.post(f"{path}/reconcile", headers=headers, json={}).json
            assert result["status"] == (
                "SETTLED" if late == "PAID" else "PARTIALLY_SETTLED"
            )
    paid = late == "PAID"
    assert result["paid_centavos"] == ("20000" if paid else "9790")
    assert [(i["status"], i["rejection_code"]) for i in result["items"]] == [
        ("PAID", None) if paid else ("FAILED", refusal),
        ("PAID", None),
    ]
    final_key = _member(db, bid, "bill-1", 10210, late or refusal, timeout=bool(late))
    if late:
        assert final_key == key
    _member(db, bid, "bill-2", 9790, "PAID")
    if paid:
        _completed(db, bid, "SETTLED", 2, 20000)
    else:
        _completed(db, bid, "PARTIALLY_SETTLED", 1, 9790)
    assert sends == [10210, 9790]


@pytest.mark.parametrize(
    "day,effective_due,fine,interest,total",
    [
        (23, "2026-12-26", "0", "0", "10001"),
        (24, "2026-12-26", "0", "0", "10001"),
        (28, "2026-12-28", "0", "0", "10001"),
        (29, "2026-12-28", "200", "10", "10211"),
    ],
)
def test_mobile_batch_distinguishes_grace_from_interest_start(
    run, mobile, sends, day, effective_due, fine, interest, total
):
    run.now = run.now.replace(day=day)
    draft = run.post("/drafts").json["draft_id"]
    lookup = run.post(f"/drafts/{draft}/lookup", payment_code=SATURDAY)
    assert lookup.status_code == 200
    saved = _save(run, draft, SATURDAY, "100,01", "2026-12-26")
    requested = run.now.date().isoformat()
    bid = run.review([saved["bill_id"]], requested=requested)
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    client, _ = mobile
    path = f"{API}/batches/{bid}"
    review = client.get(path)
    assert review.status_code == 200, review.text
    for detail in (review.json, _issue_code(mobile, path, run.now)):
        (item,) = detail["items"]
        assert detail["effective_settlement_date"] == requested
        assert item["due_date"] == "2026-12-26"
        assert item["effective_due_date"] == effective_due
        assert item["principal_centavos"] == "10001"
        assert item["fine_centavos"] == fine
        assert item["interest_centavos"] == interest
        assert item["amount_centavos"] == detail["total_centavos"] == total
    assert not sends


@pytest.mark.parametrize(
    "query,rail,error",
    [
        ("rail=pix", "pix", "PIX_RAIL_DISABLED"),
        ("rail=utility_bill", "utility_bill", "UNSUPPORTED_UTILITY_BILL"),
        ("extra=field", "boleto", "INVALID_FORM"),
    ],
)
def test_mobile_batch_query_cannot_bypass_denial_evidence(
    run, mobile, db, sends, query, rail, error
):
    bid = _pending(run)
    client, headers = mobile
    path = f"{API}/batches/{bid}"
    form = _code(mobile, path, run.now)
    rejected = client.post(f"{path}/confirm?{query}", headers=headers, json=form)
    assert (rejected.status_code, rejected.json["error"]) == (400, error)
    assert db.execute(
        """SELECT actor_user_id, rail_classification, rejection_code
           FROM boundary_audit_logs WHERE batch_id=%s AND action='batch_approve_confirm'
           AND NOT accepted""",
        (bid,),
    ).fetchall() == [(DEMO_USERS["approver"][0], rail, error)]
    assert client.get(f"{path}?{query}").status_code == 400
    assert not db.execute(
        "SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL"
    ).fetchone()
    assert not sends
    assert (
        client.post(f"{path}/confirm", headers=headers, json=form).json["status"]
        == "SETTLED"
    )
    assert sends == [10210, 9790]


def test_only_assigned_signer_can_decide_boleto_batch(run, mobile, db, sends):
    bid = _pending(run)
    client, headers = mobile
    path = f"{API}/batches/{bid}"
    form = _code(mobile, path, run.now)

    def assert_viewer(viewer, role):
        response = viewer.get(path)
        assert response.status_code == 200, response.text
        detail = response.json
        assert detail["approver_email"] == DEMO_USERS["approver"][1]
        assert detail["viewer_role"] == role
        assert (detail["viewer_user_id"], detail["viewer_email"]) == DEMO_USERS[role]

    assert_viewer(client, "approver")
    for operation, body in (
        ("code", {"action": "submit"}),
        ("confirm", {**form, "action": "submit"}),
        ("cancel", {"cancel_scope": "0" * 64}),
        ("retry", {}),
    ):
        denied = client.post(f"{path}/{operation}", headers=headers, json=body)
        assert (denied.status_code, denied.json["error"]) == (403, "FORBIDDEN")
    for role in ("operator", "admin"):
        peer = client.application.test_client()
        other = login(peer, role)
        assert_viewer(peer, role)
        for operation, body in (
            ("code", {"action": "approve"}),
            ("confirm", form),
            ("invalidate", {"challenge_id": form["challenge_id"]}),
            ("reject", {"reason": "WRONG_PAYEE"}),
        ):
            denied = peer.post(f"{path}/{operation}", headers=other, json=body)
            assert (denied.status_code, denied.json["error"]) == (403, "FORBIDDEN")
    for rail, code in (
        ("pix", "PIX_RAIL_DISABLED"),
        ("utility_bill", "UNSUPPORTED_UTILITY_BILL"),
    ):
        denied = client.post(
            f"{path}/confirm", headers=headers, json={**form, "rail": rail}
        )
        assert (denied.status_code, denied.json["error"]) == (400, code)
    assert db.execute(
        """SELECT rejection_code, count(*) FROM boundary_audit_logs
           WHERE batch_id=%s AND NOT accepted GROUP BY rejection_code ORDER BY rejection_code""",
        (bid,),
    ).fetchall() == [
        ("FORBIDDEN", 12),
        ("PIX_RAIL_DISABLED", 1),
        ("UNSUPPORTED_UTILITY_BILL", 1),
    ]
    assert sends == []
    assert (
        client.post(f"{path}/confirm", headers=headers, json=form).json["status"]
        == "SETTLED"
    )
    assert sends == [10210, 9790]


def test_web_reassignment_revokes_mobile_challenge(run, mobile, db, sends):
    bid = _pending(run)
    client, headers = mobile
    path = f"{API}/batches/{bid}"
    form = _code(mobile, path, run.now)
    admin = run.login("admin", run.app.test_client())
    changed = run.post(f"/batches/{bid}/reassign", admin, approver_user_id="backup")
    assert changed.status_code == 200
    assert client.get(f"{API}/approvals").json["approvals"] == []
    assert client.get(path).status_code == 403
    assert client.post(f"{path}/confirm", headers=headers, json=form).status_code == 403
    backup = client.application.test_client()
    fresh = login(backup, "approver", email="backup@clara.test")
    _blocked(db, backup.post(f"{path}/confirm", headers=fresh, json=form), "STALE_OTP")
    assert sends == []


@pytest.mark.parametrize(
    "error", ["AMOUNT_CHANGED", "EXECUTION_PAUSED_BY_FLAG", "OTP_EXPIRED"]
)
def test_live_terms_and_flag_rechecked_after_review(run, mobile, db, sends, error):
    bid = _pending(run)
    client, headers = mobile
    path = f"{API}/batches/{bid}"
    assert client.get(path).json["total_centavos"] == "20000"
    form = _code(mobile, path, run.now)
    if error == "AMOUNT_CHANGED":
        db.execute("UPDATE bills SET fine_centavos=201 WHERE bill_id='bill-1'")
    elif error == "OTP_EXPIRED":
        run.now += timedelta(seconds=120)
    else:
        db.execute("UPDATE companies SET ap_payment_execution_enabled=false")
    db.commit()
    _blocked(db, client.post(f"{path}/confirm", headers=headers, json=form), error)
    detail = run.client.get(f"/batches/{bid}").json
    assert detail["status"] == "PENDING_APPROVAL"
    assert detail["invalidated"] is (error == "AMOUNT_CHANGED")
    assert db.execute(
        "SELECT action FROM authorization_receipts WHERE batch_id=%s", (bid,)
    ).fetchall() == [("submit",)]
    assert sends == []
