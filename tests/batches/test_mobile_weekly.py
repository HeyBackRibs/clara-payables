import json
from functools import partial
from uuid import uuid4

import pytest

from tests.batches.test_atomicity import _compete
from tests.batches.test_review_guards import (
    _assert_no_dispatch,
    _assert_pix_key_private,
)
from tests.mobile_helpers import API, login

WEEKLY = f"{API}/weekly"
REVIEW = f"{WEEKLY}/review"
WEEK = "2026-12-21"
TODAY = "2026-12-24"


@pytest.fixture
def operator(mobile_client, db):
    yield mobile_client, login(mobile_client)
    _assert_no_dispatch(db)
    assert not db.execute("SELECT 1 FROM payment_otp").fetchone()


def _body(**fields):
    return {
        "request_id": str(uuid4()),
        "week_start": WEEK,
        "requested_date": TODAY,
        "bill_id": ["bill-1", "bill-2"],
        **fields,
    }


def _receipt(body):
    return f"{API}/requests/{body['request_id']}"


def _review(operator, body):
    client, headers = operator
    response = client.post(REVIEW, headers=headers, json=body)
    assert response.status_code == 200, response.text
    receipt = response.json
    assert receipt == {
        "action": "review",
        "applied": True,
        "request_id": body["request_id"],
        "batch_id": receipt["batch_id"],
        "week_start": body["week_start"],
    }
    return receipt


def test_operator_week_and_review_replay_are_scoped(operator, other_operator, db):
    client, headers = operator
    page = client.get(WEEKLY).json
    assert page == client.get(f"{WEEKLY}?week_start=2026-12-27").json
    assert page["viewer_user_id"] == "demo-001" and page["viewer_role"] == "operator"
    assert page["viewer_email"] == "operator@clara.test"
    assert page["workspace_id"] == client.get(f"{API}/account").json["workspace_id"]
    assert page["today"] == page["requested_date"] == TODAY
    assert (page["week_start"], page["week_end"]) == (WEEK, "2026-12-27")
    assert (page["previous_week"], page["next_week"]) == ("2026-12-14", "2026-12-28")
    assert client.get(f"{WEEKLY}?week_start=2026-12-28").json["eligible"] == []
    assert page["review"] is None and page["selected"] == page["excluded"] == []
    assert page["eligible"] == [
        {
            "bill_id": "bill-1",
            "payee_name": "Papelaria Demo",
            "payee_document": "00000000000002",
            "due_date": WEEK,
            "amount_centavos": "10001",
            "reason": None,
        },
        {
            "bill_id": "bill-2",
            "payee_name": "Embalagens Demo",
            "payee_document": "00000000000003",
            "due_date": TODAY,
            "amount_centavos": "9790",
            "reason": None,
        },
    ]
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()

    body = _body()
    receipt = _review(operator, body)
    assert _review(operator, body) == receipt
    page = client.get(WEEKLY).json
    assert sorted(page["selected"]) == body["bill_id"]
    review = page["review"]
    assert review["batch_id"] == receipt["batch_id"] and not review["stale"]
    assert review["requested_date"] == review["effective_settlement_date"] == TODAY
    assert review["total_centavos"] == "20000"
    assert review["retry_of_batch_id"] is None and not review["is_scheduled"]
    quotes = {q["bill_id"]: q for q in review["quotes"]}
    assert quotes["bill-1"] == {
        "bill_id": "bill-1",
        "quote_centavos": "10210",
        "fine_centavos": "200",
        "interest_centavos": "9",
        "rejection_code": None,
        "message": None,
    }
    assert quotes["bill-2"]["quote_centavos"] == "9790"
    assert quotes["bill-2"]["fine_centavos"] == "0"
    assert quotes["bill-2"]["interest_centavos"] == "0"

    for change in ({"bill_id": ["bill-1"]}, {"requested_date": "2026-12-25"}):
        conflict = client.post(REVIEW, headers=headers, json=body | change)
        assert conflict.status_code == 409
    peer = other_operator.application.test_client()
    peer_headers = login(peer, email="operator2@clara.test")
    assert peer.get(_receipt(body)).status_code == 404
    assert peer.get(WEEKLY).json["review"] is None
    assert peer.post(REVIEW, headers=peer_headers, json=body).status_code == 409
    restarted = client.application.test_client()
    login(restarted)
    assert restarted.get(_receipt(body)).json == receipt
    assert db.execute(
        "SELECT batch_id, status, total_centavos FROM payment_batches"
    ).fetchall() == [(receipt["batch_id"], "DRAFT", 20000)]
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (2,)
    assert dict(
        db.execute("SELECT event_name, count(*) FROM outbox_events GROUP BY 1")
    ) == {
        "ap_batch_created": 1,
        "ap_registry_quote_fetched": 2,
    }


@pytest.mark.preflight
def test_incomplete_review_keeps_price_and_excludes_external_payment(operator, db):
    db.execute("""
        INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
        VALUES ('clara-demo', 'bill-2', 'ALREADY_PAID_ELSEWHERE')
    """)
    db.commit()
    client, headers = operator
    receipt = _review(operator, _body())
    page = client.get(WEEKLY).json
    assert page["selected"] == ["bill-1"]
    assert [bill["bill_id"] for bill in page["eligible"]] == ["bill-1"]
    (excluded,) = page["excluded"]
    assert excluded["bill_id"] == "bill-2"
    assert "paid at another bank" in excluded["reason"]
    review = page["review"]
    assert not review["stale"] and review["total_centavos"] is None
    quotes = {q["bill_id"]: q for q in review["quotes"]}
    assert quotes["bill-1"]["quote_centavos"] == "10210"
    refusal = quotes["bill-2"]
    assert refusal["quote_centavos"] is None
    assert "paid at another bank" in refusal["message"]
    assert refusal["rejection_code"] == "ALREADY_PAID_ELSEWHERE"
    body = _body(prior_batch_id=receipt["batch_id"])
    response = client.post(REVIEW, headers=headers, json=body)
    assert (response.status_code, response.json["error"]) == (409, "BILL_UNAVAILABLE")
    assert client.get(_receipt(body)).status_code == 404
    assert client.get(WEEKLY).json["review"] == review
    assert db.execute("""
        SELECT q.bill_id, a.accepted, a.rejection_code FROM registry_quotes q
        JOIN boundary_audit_logs a ON a.audit_id = q.quote_id::text ORDER BY q.bill_id
    """).fetchall() == [
        ("bill-1", True, None),
        ("bill-2", False, "ALREADY_PAID_ELSEWHERE"),
    ]


def test_cutoff_requires_repricing_and_preserves_old_receipt(operator, run, db):
    client, headers = operator
    run.now = run.now.replace(hour=17)
    body = _body()
    original = _review(operator, body)
    assert client.get(WEEKLY).json["review"]["effective_settlement_date"] == TODAY
    run.now = run.now.replace(second=1)
    stale = client.get(WEEKLY).json["review"]
    assert stale["stale"] and stale["total_centavos"] is None
    for attempt in (body, _body()):
        response = client.post(REVIEW, headers=headers, json=attempt)
        assert (response.status_code, response.json["error"]) == (409, "STALE_REVIEW")
    updated = _review(operator, _body(prior_batch_id=original["batch_id"]))
    review = client.get(WEEKLY).json["review"]
    assert review["batch_id"] == updated["batch_id"] and not review["stale"]
    assert review["requested_date"] == TODAY
    assert review["effective_settlement_date"] == "2026-12-28"
    assert review["total_centavos"] == "20012"
    assert client.get(_receipt(body)).json == original
    assert db.execute(
        "SELECT batch_id, status FROM payment_batches ORDER BY status"
    ).fetchall() == [
        (original["batch_id"], "CANCELED"),
        (updated["batch_id"], "DRAFT"),
    ]


def test_future_date_is_a_preview_without_scheduling(operator):
    client, _ = operator
    _review(operator, _body(requested_date="2026-12-26"))
    page = client.get(WEEKLY).json
    assert page["execution_enabled"] and not page["schedule_enabled"]
    assert page["requested_date"] == page["review"]["requested_date"] == "2026-12-26"
    assert page["review"]["effective_settlement_date"] == "2026-12-28"
    assert not page["review"]["is_scheduled"]


@pytest.mark.parametrize("action, path", [("fund", "demo/fund"), ("start", "drafts")])
@pytest.mark.parametrize("review_first", [True, False])
def test_request_id_cannot_cross_actions(
    operator, db, wait_for_blocked, action, path, review_first
):
    client, headers = operator
    peer = client.application.test_client()
    body = _body()
    key = {"request_id": body["request_id"]}
    review = partial(client.post, REVIEW, headers=headers, json=body)
    other = partial(peer.post, f"{API}/{path}", headers=login(peer), json=key)
    first, second = (review, other) if review_first else (other, review)
    winner, loser = _compete(db, wait_for_blocked, first, second)
    assert (winner.status_code, loser.status_code) == (200, 409)

    receipt = key | {"action": "review" if review_first else action, "applied": True}
    batches, drafts, quotes, events = [], [], [], {}
    ledger = [("demo-funding", "FUNDING", 20_000)]
    audit_id = f"demo:{body['request_id']}"
    if review_first:
        receipt.update(batch_id=winner.json["batch_id"], week_start=WEEK)
        assert winner.json == receipt
        batches = [(receipt["batch_id"], "DRAFT", body["request_id"])]
        quotes = [("bill-1",), ("bill-2",)]
        events = {"ap_batch_created": 1, "ap_registry_quote_fetched": 2}
    elif action == "start":
        receipt.update(draft_id=winner.json["draft_id"])
        assert winner.json == {"draft_id": receipt["draft_id"]}
        drafts = [(receipt["draft_id"], "DRAFT", "mobile")]
        events = {"ap_payment_draft_started": 1}
    else:
        amount = winner.json["amount_centavos"]
        assert winner.json == receipt | {"amount_centavos": amount}
        ledger.append((audit_id, "FUNDING", int(amount)))

    assert client.get(_receipt(body)).json == peer.get(_receipt(body)).json == receipt
    assert db.execute(
        "SELECT action FROM boundary_audit_logs WHERE audit_id = %s AND accepted",
        (audit_id,),
    ).fetchall() == ([] if review_first else [(action,)])
    assert (
        db.execute(
            "SELECT batch_id, status, request_id::text FROM payment_batches"
        ).fetchall()
        == batches
    )
    assert (
        db.execute(
            "SELECT draft_id, status, entry_channel FROM payment_drafts"
        ).fetchall()
        == drafts
    )
    assert (
        db.execute("SELECT bill_id FROM registry_quotes ORDER BY bill_id").fetchall()
        == quotes
    )
    assert (
        db.execute("""
        SELECT entry_id, entry_type, amount_centavos FROM ledger_entries
        ORDER BY entry_id <> 'demo-funding'
    """).fetchall()
        == ledger
    )
    assert (
        dict(db.execute("SELECT event_name, count(*) FROM outbox_events GROUP BY 1"))
        == events
    )


def test_invalid_week_selection_and_json_never_quote(operator, db):
    client, headers = operator
    assert client.get(f"{WEEKLY}?company_id=x").status_code == 403
    for query in ("week_start=2026-02-29", f"week_start={WEEK}&week_start={WEEK}"):
        assert client.get(f"{WEEKLY}?{query}").status_code == 400
    body = _body()
    assert client.post(REVIEW, json=body).status_code == 403
    for change in (
        {"week_start": TODAY},
        {"requested_date": "2026-12-23"},
        {"request_id": "not-a-uuid"},
        {"bill_id": []},
        {"bill_id": ["bill-1", "bill-1"]},
        {"bill_id": "bill-1"},
        {"bill_id": ["bill-1", 2]},
        {"requested_date": [TODAY]},
        {"total_centavos": "1"},
    ):
        assert (
            client.post(REVIEW, headers=headers, json=body | change).status_code == 400
        )
    duplicate = '{"bill_id":["bill-1"],' + json.dumps(body)[1:]
    for raw in ("{", "[]", duplicate):
        response = client.post(
            REVIEW, headers=headers, data=raw, content_type="application/json"
        )
        assert response.status_code == 400
    assert client.get(_receipt(body)).status_code == 404
    assert not db.execute(
        "SELECT 1 FROM payment_batches UNION ALL SELECT 1 FROM registry_quotes"
    ).fetchone()


@pytest.mark.parametrize("role", ["admin", "approver"])
def test_only_operators_may_review(mobile_client, role):
    headers = login(mobile_client, role)
    assert mobile_client.get(WEEKLY).status_code == 403
    assert mobile_client.post(REVIEW, headers=headers, json=_body()).status_code == 403


@pytest.mark.parametrize(
    "query,fields,rail,error",
    [
        ("", {"pix_key": "private-key@example.test"}, "pix", "PIX_RAIL_DISABLED"),
        ("?rail=utility_bill", {}, "utility_bill", "UNSUPPORTED_UTILITY_BILL"),
        (
            "",
            {"canonical_payment_code": "8" * 48},
            "utility_bill",
            "UNSUPPORTED_UTILITY_BILL",
        ),
    ],
)
def test_rail_override_is_audited_without_replacing_review(
    operator, db, query, fields, rail, error
):
    client, headers = operator
    original = _review(operator, _body())
    before = client.get(WEEKLY).json
    body = _body(prior_batch_id=original["batch_id"], bill_id=["bill-1"], **fields)
    response = client.post(REVIEW + query, headers=headers, json=body)
    assert (response.status_code, response.json["error"]) == (400, error)
    assert "private-key@example.test" not in response.text
    assert client.get(_receipt(body)).status_code == 404
    assert client.get(WEEKLY).json == before
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (2,)
    assert db.execute("""
        SELECT actor_user_id, rail_classification, rejection_code FROM boundary_audit_logs
        WHERE action='batch_review' AND NOT accepted
    """).fetchall() == [("demo-001", rail, error)]
    _assert_pix_key_private(db)
