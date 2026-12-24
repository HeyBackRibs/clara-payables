import re
from uuid import uuid4

import pytest


def _refused(db, response, error, reviews):
    assert (response.status_code, response.json["error"]) == (409, error)
    assert (
        db.execute("""
        SELECT batch_id, status, reviewed_terms_hash IS NOT NULL
        FROM payment_batches ORDER BY status
    """).fetchall()
        == reviews
    )
    _assert_no_dispatch(db)


def _assert_no_dispatch(db):
    assert not db.execute("""
        SELECT 1 FROM payments
        UNION ALL SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL
        UNION ALL SELECT 1 FROM reconciliation_logs
        UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM outbox_events WHERE event_name = 'ap_batch_dispatched'
    """).fetchone()


def test_future_review_is_preview_only(run, db):
    bid = run.review(requested="2026-12-25")
    response = run.post(f"/batches/{bid}/code", action="submit")
    _refused(db, response, "SCHEDULING_DISABLED", [(bid, "DRAFT", True)])


def test_registry_recovery_does_not_complete_an_incomplete_review(run, db):
    db.execute("""
        INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
        VALUES ('clara-demo', 'bill-2', 'REGISTRY_TIMEOUT')
    """)
    db.commit()
    bid = run.review()
    db.execute(
        "DELETE FROM mock_quote_failures WHERE company_id='clara-demo' AND bill_id='bill-2'"
    )
    db.commit()
    response = run.post(f"/batches/{bid}/code", action="submit")
    _refused(db, response, "REVIEW_REQUIRED", [(bid, "DRAFT", False)])


def _assert_actionable(page, bid):
    assert page.status_code == 200 and "out of date" not in page.text
    button = re.search(r'<button[^>]*id="submit-batch"[^>]*>', page.text)
    assert button and f'data-batch="{bid}"' in button[0] and "disabled" not in button[0]


def test_refusal_on_unselected_bill_does_not_stale_saved_review(run, db):
    bid = run.review(ids=("bill-1",))
    db.execute("""INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
                  VALUES ('clara-demo','bill-2','INVALID_PAYEE_DATA')""")
    db.commit()
    _assert_actionable(run.client.get("/weekly"), bid)


def test_refusal_before_code_invalidates_saved_review_without_issuing_otp(run, db):
    bid = run.review()
    page = run.client.get("/weekly")
    _assert_actionable(page, bid)
    assert "R$ 200,00" in page.text
    db.execute("""INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
                  VALUES ('clara-demo','bill-1','INVALID_PAYEE_DATA')""")
    db.commit()
    # The registry can report availability for display without a new quote or authorization.
    page = run.client.get("/weekly")
    assert page.status_code == 200 and "out of date" in page.text
    assert 'id="submit-batch"' not in page.text and "Submit Batch" not in page.text
    assert "review-total" not in page.text and "R$ 200,00" not in page.text
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (2,)
    assert not db.execute("SELECT 1 FROM payment_otp").fetchone()

    # An older tab can still request a code directly.
    denied = run.post(f"/batches/{bid}/code", action="submit")
    _refused(db, denied, "INVALID_PAYEE_DATA", [(bid, "DRAFT", True)])
    assert denied.json["review_required"]
    assert not db.execute("SELECT FROM payment_otp").fetchall()
    assert db.execute("""SELECT bill_id, rejection_code FROM registry_quotes
                     WHERE is_recheck ORDER BY bill_id""").fetchall() == [
        ("bill-1", "INVALID_PAYEE_DATA"),
        ("bill-2", None),
    ]
    page = run.client.get("/weekly")
    assert page.status_code == 200 and "out of date" in page.text
    assert "R$ 200,00" not in page.text and "Submit Batch" not in page.text
    db.execute("DELETE FROM mock_quote_failures")
    db.commit()
    assert (
        run.post(f"/batches/{bid}/code", action="submit").json["error"]
        == "REVIEW_REQUIRED"
    )


def test_editing_members_supersedes_review_even_after_code_issued(run, db):
    bid = run.review()
    form = run.code(bid)
    current = run.review(ids=("bill-1",), prior=bid)
    _refused(
        db,
        run.confirm(bid, form),
        "REVIEW_REQUIRED",
        [(bid, "CANCELED", True), (current, "DRAFT", True)],
    )


def _assert_pix_key_private(db):
    for (row,) in db.execute("""
        SELECT row_to_json(a)::text FROM boundary_audit_logs a
        UNION ALL SELECT row_to_json(e)::text FROM outbox_events e
    """):
        assert "private-key@example.test" not in row


@pytest.mark.parametrize(
    "query,fields,rail,error",
    [
        ("", {"pix_key": "private-key@example.test"}, "pix", "PIX_RAIL_DISABLED"),
        ("?rail=pix", {}, "pix", "PIX_RAIL_DISABLED"),
        ("?rail=utility_bill", {}, "utility_bill", "UNSUPPORTED_UTILITY_BILL"),
    ],
)
def test_rail_override_cannot_supersede_weekly_review(
    run, db, sends, query, fields, rail, error
):
    db.execute(
        "UPDATE companies SET ap_pix_rail_enabled=true WHERE company_id='clara-demo'"
    )
    db.commit()
    bid = run.review()
    form = run.code(bid)
    review = db.execute("SELECT * FROM payment_batches").fetchall()
    otp = db.execute("SELECT * FROM payment_otp").fetchall()
    assert db.execute("""
        SELECT batch_id, status, challenge_id::text FROM payment_batches
        JOIN payment_otp USING (company_id, batch_id)
    """).fetchall() == [(bid, "DRAFT", form["challenge_id"])]
    quote_ids = "SELECT quote_id FROM registry_quotes ORDER BY quote_id"
    quotes = db.execute(quote_ids).fetchall()

    response = run.post(
        "/weekly/review" + query,
        week_start="2026-12-21",
        requested_date="2026-12-24",
        request_id=str(uuid4()),
        prior_batch_id=bid,
        bill_id=["bill-1"],
        **fields,
    )
    assert response.status_code == 400 and f'data-error="{error}"' in response.text
    assert "private-key@example.test" not in response.text
    assert db.execute("""
        SELECT rail_classification, rejection_code, ap_pix_rail_enabled
        FROM boundary_audit_logs WHERE action='batch_review' AND NOT accepted
    """).fetchall() == [(rail, error, True)]
    _assert_pix_key_private(db)
    assert db.execute("SELECT * FROM payment_batches").fetchall() == review
    assert db.execute("SELECT * FROM payment_otp").fetchall() == otp
    assert db.execute(quote_ids).fetchall() == quotes
    _assert_actionable(run.client.get("/weekly"), bid)
    assert not sends
    _assert_no_dispatch(db)


@pytest.mark.parametrize(
    "injected,rail,error",
    [
        ({"rail": "pix"}, "pix", "PIX_RAIL_DISABLED"),
        ({"pix_key": "private-key@example.test"}, "pix", "PIX_RAIL_DISABLED"),
        ({"rail": "utility_bill"}, "utility_bill", "UNSUPPORTED_UTILITY_BILL"),
    ],
)
def test_rail_override_cannot_replace_code_or_redirect_review(
    run, db, sends, injected, rail, error
):
    db.execute(
        "UPDATE companies SET ap_pix_rail_enabled=true WHERE company_id='clara-demo'"
    )
    run.policy("none")
    bid = run.review()
    form = run.code(bid)
    otp = db.execute("SELECT * FROM payment_otp").fetchall()
    for step, fields in (("code", {"action": "submit"}), ("confirm", form)):
        response = run.post(f"/batches/{bid}/{step}", **fields, **injected)
        assert (response.status_code, response.json["error"]) == (400, error)
        assert "private-key@example.test" not in response.text
        assert db.execute("SELECT * FROM payment_otp").fetchall() == otp
        assert not sends
        assert not db.execute("SELECT 1 FROM payments").fetchone()

    assert (
        db.execute(
            """SELECT rail_classification, rejection_code, ap_pix_rail_enabled
           FROM boundary_audit_logs WHERE batch_id=%s AND NOT accepted""",
            (bid,),
        ).fetchall()
        == [(rail, error, True)] * 2
    )
    assert run.confirm(bid, form).json["status"] == "SETTLED"
    assert sends == [10210, 9790]
    assert db.execute("""
        SELECT bill_id, rail, status FROM payments ORDER BY bill_id
    """).fetchall() == [("bill-1", "boleto", "PAID"), ("bill-2", "boleto", "PAID")]
    _assert_pix_key_private(db)


def test_automatic_submission_replay_cannot_change_members_or_amount(run, db, sends):
    run.policy("none")
    bid = run.review()
    form = run.code(bid)
    assert run.confirm(bid, form).json["status"] == "SETTLED"
    for change in ({"bill_id": "bill-1"}, {"amount_centavos": "19999"}):
        response = run.confirm(bid, {**form, **change})
        assert (response.status_code, response.json["error"]) == (
            409,
            "IDEMPOTENCY_PAYLOAD_CONFLICT",
        )
    assert sends == [10210, 9790]
    assert db.execute("SELECT batch_id, status FROM payment_batches").fetchall() == [
        (bid, "SETTLED")
    ]
    assert db.execute("""
        SELECT batch_id, bill_id, status FROM payments ORDER BY bill_id
    """).fetchall() == [(bid, "bill-1", "PAID"), (bid, "bill-2", "PAID")]
