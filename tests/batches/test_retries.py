from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import uuid4

import pytest


def _race(run, db, wait_for_blocked, role, post):
    clients = [run.login(role, run.app.test_client()) for _ in range(2)]
    db.commit()
    with ThreadPoolExecutor(max_workers=2) as pool:
        with db.transaction():
            db.execute("SELECT FROM companies WHERE company_id='clara-demo' FOR UPDATE")
            first = pool.submit(post, clients[0])
            blocker = wait_for_blocked(first, db.info.backend_pid)
            second = pool.submit(post, clients[1])
            wait_for_blocked(second, blocker)
        responses = [future.result(timeout=10) for future in (first, second)]
    assert all(response.status_code == 200 for response in responses)
    return [response.json for response in responses]


def _denied(response, error, status=409):
    assert (response.status_code, response.json["error"]) == (status, error)


def _events(db, bid, pid, attempt, key):
    batch_key, digest = db.execute(
        "SELECT batch_idempotency_key, authorized_terms_hash FROM payment_batches WHERE batch_id=%s",
        (bid,),
    ).fetchone()
    logs = db.execute(
        """SELECT status, log_id FROM reconciliation_logs WHERE batch_id=%s AND payment_id=%s
           AND attempt_id=%s AND idempotency_key=%s AND attempt_number=2
           AND registry_quote_centavos=9790 ORDER BY status""",
        (bid, pid, attempt, key),
    ).fetchall()
    assert [status for status, _ in logs] == [
        "CLAIM_ACQUIRED",
        "CONFIRMED_PAID",
        "DISPATCH_STARTED",
    ]
    expected = [
        ("ap_batch_created", bid),
        ("ap_batch_approved", f"{bid}:{digest}"),
        ("ap_batch_dispatched", sha256(batch_key.encode()).hexdigest()),
        ("ap_batch_completed", bid),
        ("ap_payment_submitted", pid),
        ("ap_payment_approved", pid),
        ("ap_payment_execution_attempted", attempt),
        ("ap_payment_settled", attempt),
        *(("ap_reconciliation_logged", log_id) for _, log_id in logs),
    ]
    assert db.execute(
        """SELECT event_name, business_key FROM outbox_events WHERE batch_id=%s AND
           (event_name LIKE 'ap_batch_%%' OR event_name LIKE 'ap_payment_%%'
            OR event_name='ap_reconciliation_logged') ORDER BY event_name, business_key""",
        (bid,),
    ).fetchall() == sorted((name, f"clara-demo:{value}") for name, value in expected)


def test_concurrent_retry_requires_fresh_approval_and_sends_only_failed_item(
    run, db, sends, wait_for_blocked
):
    source = run.review()
    run.fault("bill-2", "PROVIDER_INTERNAL_ERROR")
    original = run.code(source)
    assert run.confirm(source, original).json["status"] == "PENDING_APPROVAL"
    run.login("approver")
    approval = run.code(source, "approve")
    result = run.confirm(source, approval).json
    assert result["status"] == "PARTIALLY_SETTLED" and not result["can_retry"]
    assert [(item["status"], item["amount_centavos"]) for item in result["items"]] == [
        ("PAID", "10210"),
        ("FAILED", "9790"),
    ]
    path = f"/batches/{source}"
    run.login("operator")
    assert run.client.get(path).json["can_retry"]
    db.execute("DELETE FROM mock_payment_outcomes")
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    db.commit()
    drafts = _race(
        run, db, wait_for_blocked, "operator", lambda c: run.post(f"{path}/retry", c)
    )
    retry = drafts[0]["batch_id"]
    assert retry != source
    assert (
        drafts
        == [{"batch_id": retry, "week_start": "2026-12-21", "status": "DRAFT"}] * 2
    )
    assert run.post(f"{path}/retry").json == drafts[0]
    assert db.execute(
        """SELECT bill_id, quote_centavos, is_recheck, requested_date
           FROM registry_quotes WHERE batch_id=%s""",
        (retry,),
    ).fetchall() == [("bill-2", 9790, False, run.now.date())]
    _denied(
        run.post(f"/batches/{retry}/code", action="submit"), "EXECUTION_PAUSED_BY_FLAG"
    )
    assert not db.execute(
        """SELECT 1 FROM payment_otp WHERE batch_id=%s
           UNION ALL SELECT 1 FROM payments WHERE batch_id=%s
           UNION ALL SELECT 1 FROM authorization_receipts WHERE batch_id=%s""",
        (retry, retry, retry),
    ).fetchone()
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.commit()
    submit = run.code(retry)
    assert submit["challenge_id"] != original["challenge_id"]
    _denied(run.confirm(retry, original), "STALE_OTP")
    for _ in range(2):
        assert run.confirm(retry, submit).json["status"] == "PENDING_APPROVAL"
    assert not db.execute(
        "SELECT 1 FROM payments WHERE batch_id=%s AND attempt_id IS NOT NULL", (retry,)
    ).fetchone()
    assert sends == [10210, 9790]
    run.login("approver")
    form = run.code(retry, "approve")
    assert form["challenge_id"] != approval["challenge_id"]
    _denied(run.confirm(retry, approval), "STALE_OTP")
    results = _race(
        run, db, wait_for_blocked, "approver", lambda c: run.confirm(retry, form, c)
    )
    statuses = {r["status"] for r in results}
    assert "SETTLED" in statuses and statuses <= {"PROCESSING", "SETTLED"}
    assert run.confirm(retry, form).json["paid_centavos"] == "9790"
    assert run.confirm(source, approval).json["paid_centavos"] == "10210"
    run.login("operator")
    assert not run.client.get(path).json["can_retry"]
    _denied(run.post(f"{path}/retry"), "NO_RETRYABLE_ITEMS")
    assert sends == [10210, 9790, 9790]
    assert db.execute(
        """SELECT batch_id, status, paid_count, failed_count, paid_centavos
           FROM payment_batches ORDER BY item_count DESC"""
    ).fetchall() == [
        (source, "PARTIALLY_SETTLED", 1, 1, 10210),
        (retry, "SETTLED", 1, 0, 9790),
    ]
    assert db.execute(
        """SELECT action, user_id, challenge_id::text FROM authorization_receipts
           WHERE batch_id=%s ORDER BY action DESC""",
        (retry,),
    ).fetchall() == [
        ("submit", "demo-001", submit["challenge_id"]),
        ("approve", "demo-002", form["challenge_id"]),
    ]
    [(pid, attempt, key)] = db.execute(
        """SELECT p.payment_id, p.attempt_id, p.idempotency_key FROM payments p
           JOIN payments old ON old.payment_id=p.supersedes_payment_id
           JOIN payment_batches b ON b.batch_id=p.batch_id
           JOIN payment_batches parent ON parent.batch_id=old.batch_id
           WHERE p.batch_id=%s AND old.batch_id=%s AND old.bill_id=p.bill_id AND p.bill_id='bill-2'
             AND old.status='FAILED' AND old.rejection_code='PROVIDER_INTERNAL_ERROR'
             AND p.status='PAID' AND p.review_quote_id<>old.review_quote_id
             AND p.attempt_id<>old.attempt_id AND p.idempotency_key<>old.idempotency_key
             AND b.batch_idempotency_key<>parent.batch_idempotency_key""",
        (retry, source),
    ).fetchall()
    assert db.execute("""
        SELECT p.batch_id, p.bill_id, l.entry_type, l.amount_centavos FROM ledger_entries l
        JOIN payments p USING (company_id, payment_id)
        ORDER BY p.supersedes_payment_id IS NOT NULL, p.bill_id, l.entry_type
    """).fetchall() == [
        (source, "bill-1", "DEBIT", 10210),
        (source, "bill-1", "HOLD", 10210),
        (source, "bill-2", "HOLD", 9790),
        (source, "bill-2", "RELEASE", 9790),
        (retry, "bill-2", "DEBIT", 9790),
        (retry, "bill-2", "HOLD", 9790),
    ]
    _events(db, retry, pid, attempt, key)


@pytest.mark.parametrize(
    "outcome, status",
    [
        ("ALREADY_PAID_ELSEWHERE", "FAILED"),
        ("EXPIRED_OR_CANCELED_BOLETO", "FAILED"),
        ("REGISTRY_TIMEOUT", "PROCESSING"),
        ("REVERSED", "REVERSED"),
        ("PAID", "PAID"),
    ],
)
def test_no_review_for_ineligible_outcome(run, db, sends, outcome, status):
    run.policy("none")
    source = run.review(["bill-1"])
    if outcome not in ("REVERSED", "PAID"):
        run.fault("bill-1", outcome)
    result = run.confirm(source, run.code(source)).json
    if outcome == "REVERSED":
        db.execute("""INSERT INTO mock_payment_updates (idempotency_key, outcome)
                      SELECT idempotency_key, 'REVERSED' FROM payments""")
        db.commit()
        result = run.post(f"/batches/{source}/reconcile").json
    assert result["items"][0]["status"] == status
    assert not result["can_retry"]
    _denied(run.post(f"/batches/{source}/retry"), "NO_RETRYABLE_ITEMS")
    assert db.execute("SELECT batch_id FROM payment_batches").fetchall() == [(source,)]
    assert sends == [10210]


def test_retry_leaves_unknown_sibling_held_and_only_latest_failure_retryable(
    run, db, sends
):
    run.policy("none")
    source = run.review()
    run.fault("bill-1", "REGISTRY_TIMEOUT")
    run.fault("bill-2", "INVALID_PAYEE_DATA")
    result = run.confirm(source, run.code(source)).json
    assert result["status"] == "PROCESSING" and result["can_retry"]
    path = f"/batches/{source}/retry"
    retry = run.post(path).json["batch_id"]
    result = run.confirm(retry, run.code(retry)).json
    assert result["status"] == "FAILED" and result["can_retry"]
    _denied(run.post(path), "NO_RETRYABLE_ITEMS")
    assert not run.client.get(f"/batches/{source}").json["can_retry"]
    assert db.execute("""
        SELECT p.status, l.entry_type, l.amount_centavos FROM payments p
        JOIN ledger_entries l USING (company_id, payment_id) WHERE p.bill_id='bill-1'
    """).fetchall() == [("PROCESSING", "HOLD", 10210)]
    assert sends == [10210, 9790, 9790]


def _narrowed_retry(run, selected):
    run.policy("none")
    source = run.review()
    for bill in ("bill-1", "bill-2"):
        run.fault(bill, "INVALID_PAYEE_DATA")
    assert run.confirm(source, run.code(source)).json["status"] == "FAILED"
    first = run.post(f"/batches/{source}/retry").json["batch_id"]
    return source, run.review([selected], prior=first)


def _draft_quotes(db, source):
    return db.execute(
        """SELECT b.batch_id, q.bill_id, q.requested_date, q.quote_centavos
           FROM payment_batches b JOIN registry_quotes q USING (company_id,batch_id)
           WHERE b.retry_of_batch_id=%s AND b.status='DRAFT' AND NOT q.is_recheck""",
        (source,),
    ).fetchall()


def test_next_day_retry_requotes_only_the_narrowed_selection(run, db, sends):
    source, narrowed = _narrowed_retry(run, "bill-1")
    run.now = run.now.replace(day=25)
    refreshed = run.post(f"/batches/{source}/retry").json["batch_id"]
    assert refreshed != narrowed
    assert _draft_quotes(db, source) == [(refreshed, "bill-1", run.now.date(), 10222)]
    assert sends == [10210, 9790]


def test_narrowed_retry_keeps_source_and_rejects_a_newer_failure(
    run, db, other_operator, sends
):
    source, narrowed = _narrowed_retry(run, "bill-2")
    path = f"/batches/{source}/retry"
    assert run.post(path).json["batch_id"] == narrowed
    assert db.execute(
        """SELECT retry_of_batch_id,item_count,total_centavos FROM payment_batches
        WHERE batch_id=%s""",
        (narrowed,),
    ).fetchone() == (source, 1, 9790)
    code = run.code(narrowed)
    owner, run.client = run.client, other_operator
    later = run.review(["bill-2"])
    assert run.confirm(later, run.code(later)).json["status"] == "FAILED"
    run.client = owner
    _denied(run.post(path), "RETRY_SELECTION_CHANGED")
    assert _draft_quotes(db, source) == [(narrowed, "bill-2", run.now.date(), 9790)]
    _denied(run.confirm(narrowed, code), "BILL_UNAVAILABLE")
    reselected = run.review(["bill-1"], prior=narrowed)
    assert _draft_quotes(db, source) == [(reselected, "bill-1", run.now.date(), 10210)]
    assert sends == [10210, 9790, 9790]
    assert not db.execute(
        "SELECT FROM payments WHERE batch_id=%s", (narrowed,)
    ).fetchall()
    submit = run.code(reselected)
    assert run.post(path).json["batch_id"] == reselected
    assert run.confirm(reselected, submit).json["status"] == "FAILED"
    assert sends == [10210, 9790, 9790, 10210]


def test_new_run_cannot_requote_expired_sibling_from_retry(run, db, sends):
    run.policy("none")
    source = run.review()
    run.fault("bill-1", "EXPIRED_OR_CANCELED_BOLETO")
    run.fault("bill-2", "INVALID_PAYEE_DATA")
    assert run.confirm(source, run.code(source)).json["status"] == "FAILED"
    retry = run.post(f"/batches/{source}/retry").json["batch_id"]

    denied = run.post(
        "/weekly/review",
        bill_id="bill-1",
        prior_batch_id=retry,
        week_start="2026-12-21",
        requested_date="2026-12-24",
        request_id=str(uuid4()),
        new_run="yes",
    )
    assert denied.status_code == 409 and "BILL_UNAVAILABLE" in denied.text
    assert db.execute(
        "SELECT batch_id, bill_id FROM registry_quotes WHERE batch_id<>%s", (source,)
    ).fetchall() == [(retry, "bill-2")]
    assert db.execute("SELECT count(attempt_id) FROM payments").fetchone() == (2,)
    assert db.execute(
        "SELECT count(*) FROM ledger_entries WHERE entry_type='HOLD'"
    ).fetchone() == (2,)
    assert sends == [10210, 9790]


def test_canceled_retry_requires_ordinary_review_and_fresh_approval(run, db, sends):
    run.policy("none")
    source = run.review(["bill-2"])
    run.fault("bill-2", "INVALID_PAYEE_DATA")
    assert run.confirm(source, run.code(source)).json["status"] == "FAILED"
    db.execute("DELETE FROM mock_payment_outcomes")
    run.policy("one_approver")
    path = f"/batches/{source}/retry"
    retry = run.post(path).json["batch_id"]
    assert run.confirm(retry, run.code(retry)).json["status"] == "PENDING_APPROVAL"
    assert run.post(f"/batches/{retry}/cancel").json["status"] == "CANCELED"
    _denied(run.post(path), "NO_RETRYABLE_ITEMS")

    fresh = run.review(["bill-2"])
    assert run.confirm(fresh, run.code(fresh)).json["status"] == "PENDING_APPROVAL"
    assert sends == [9790]
    run.login("approver")
    approval = run.code(fresh, "approve")
    for _ in range(2):
        assert run.confirm(fresh, approval).json["status"] == "SETTLED"
    assert sends == [9790, 9790]
    assert db.execute(
        """SELECT old.batch_id, old.status FROM payments p
           JOIN payments old ON old.payment_id=p.supersedes_payment_id
           WHERE p.batch_id=%s AND p.status='PAID'""",
        (fresh,),
    ).fetchall() == [(retry, "CANCELED")]


def test_failed_quote_keeps_evidence_and_an_unrelated_bill_needs_an_explicit_new_run(
    run, db, sends
):
    run.policy("none")
    source = run.review(["bill-2"])
    run.fault("bill-2", "INVALID_PAYEE_DATA")
    run.confirm(source, run.code(source))
    db.execute(
        "INSERT INTO mock_quote_failures VALUES ('clara-demo','bill-2','REGISTRY_TIMEOUT')"
    )
    db.commit()
    failed = run.post(f"/batches/{source}/retry").json["batch_id"]
    _denied(run.post(f"/batches/{failed}/code", action="submit"), "REVIEW_REQUIRED")
    assert db.execute(
        """SELECT b.status,b.total_centavos,q.rejection_code,a.accepted FROM payment_batches b
        JOIN registry_quotes q USING (company_id,batch_id)
        JOIN boundary_audit_logs a ON a.audit_id=q.quote_id::text WHERE b.batch_id=%s""",
        (failed,),
    ).fetchall() == [("DRAFT", None, "REGISTRY_TIMEOUT", False)]
    fields = {
        "bill_id": "bill-1",
        "prior_batch_id": failed,
        "week_start": "2026-12-21",
        "requested_date": "2026-12-24",
    }
    denied = run.post("/weekly/review", **fields, request_id=str(uuid4()))
    assert denied.status_code == 409 and "BILL_UNAVAILABLE" in denied.text
    assert (
        run.post(
            "/weekly/review", **fields, request_id=str(uuid4()), new_run="yes"
        ).status_code
        == 303
    )
    assert db.execute(
        "SELECT retry_of_batch_id,total_centavos FROM payment_batches WHERE status='DRAFT'"
    ).fetchall() == [(None, 10210)]
    assert sends == [9790]


def test_retry_rejects_foreign_actor_overrides_and_unrelated_open_review(
    run, db, other_operator, sends
):
    run.policy("none")
    source = run.review(["bill-2"])
    run.fault("bill-2", "INVALID_PAYEE_DATA")
    assert run.confirm(source, run.code(source)).json["can_retry"]
    path = f"/batches/{source}/retry"
    assert run.client.post(path).status_code == 403
    assert run.post(path, other_operator).status_code == 403
    assert run.post(path, run.login("admin", run.app.test_client())).status_code == 403
    for change in ({"bill_id": "bill-1"}, {"total_centavos": "1"}):
        _denied(run.post(path, **change), "IDEMPOTENCY_PAYLOAD_CONFLICT")
    _denied(run.post(path, action="submit"), "INVALID_FORM", 400)
    other = run.review(["bill-1"])
    _denied(run.post(path), "REVIEW_IN_PROGRESS")
    assert db.execute(
        "SELECT batch_id, status FROM payment_batches ORDER BY status"
    ).fetchall() == [(other, "DRAFT"), (source, "FAILED")]
    assert db.execute(
        "SELECT batch_id, bill_id FROM registry_quotes WHERE NOT is_recheck ORDER BY bill_id"
    ).fetchall() == [(other, "bill-1"), (source, "bill-2")]
    assert sends == [9790]
