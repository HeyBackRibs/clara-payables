def _refused(db, response, error, reviews):
    assert (response.status_code, response.json["error"]) == (409, error)
    assert (
        db.execute("""
        SELECT batch_id, status, reviewed_terms_hash IS NOT NULL
        FROM payment_batches ORDER BY status
    """).fetchall()
        == reviews
    )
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


def test_refusal_before_code_invalidates_saved_review_without_issuing_otp(run, db):
    bid = run.review()
    db.execute("""INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
                  VALUES ('clara-demo','bill-1','INVALID_PAYEE_DATA')""")
    db.commit()
    # Reading a saved snapshot must not call the registry or inspect its fault controls.
    run.client.get("/weekly")
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (2,)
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
