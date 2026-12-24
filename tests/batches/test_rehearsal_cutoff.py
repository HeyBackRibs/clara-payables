from datetime import timedelta

from tests.batches.test_outcomes import _completed, _member
from tests.batches.test_retry_refresh import _quotes


def _authorize(run, db, bid):
    submit = run.code(bid)
    assert run.confirm(bid, submit).json["status"] == "PENDING_APPROVAL"
    run.login("approver")
    approve = run.code(bid, "approve")
    result = run.confirm(bid, approve).json
    assert db.execute(
        """SELECT action, user_id, challenge_id::text FROM authorization_receipts
           WHERE batch_id=%s ORDER BY action DESC""",
        (bid,),
    ).fetchall() == [
        ("submit", "demo-001", submit["challenge_id"]),
        ("approve", "demo-002", approve["challenge_id"]),
    ]
    return result, {submit["challenge_id"], approve["challenge_id"]}


def test_stage_two_cutoff_requires_new_approved_terms_for_unsent_member(run, db, sends):
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
        INSERT INTO safety_faults (company_id, bill_id)
        VALUES ('clara-demo','bill-1'), ('clara-demo','bill-2');
    """)
    run.policy("one_approver")
    cutoff = run.now = run.now.replace(hour=17)
    source = run.review()
    assert _quotes(db, source) == [
        ("bill-1", "2026-12-24", "2026-12-24", 10210),
        ("bill-2", "2026-12-24", "2026-12-24", 9790),
    ]

    def clock():
        # Advance only once the first settlement is visible on another connection.
        if run.now != cutoff:
            return run.now
        settled = db.execute(
            "SELECT 1 FROM payments WHERE bill_id='bill-1' AND settled_at_sp IS NOT NULL"
        ).fetchone()
        if settled:
            run.now += timedelta(seconds=1)
        return run.now

    run.app.config["QUOTE_CLOCK"] = clock
    result, original = _authorize(run, db, source)
    assert result["status"] == "PARTIALLY_SETTLED" and result["invalidated"]
    assert (result["total_centavos"], result["paid_centavos"]) == ("20000", "10210")
    assert db.execute(
        """SELECT bill_id, decided_at_sp, settled_at_sp FROM payments
           JOIN adapter_acceptance USING (company_id, idempotency_key)
           WHERE batch_id=%s ORDER BY bill_id""",
        (source,),
    ).fetchall() == [
        ("bill-1", cutoff, cutoff),
        ("bill-2", cutoff + timedelta(seconds=1), None),
    ]
    assert sends == [10210]
    old_key = _member(db, source, "bill-2", 9790, "AMOUNT_CHANGED", sent=False)

    run.login("operator")
    retry = run.post(f"/batches/{source}/retry").json["batch_id"]
    assert _quotes(db, retry) == [("bill-2", "2026-12-24", "2026-12-28", 9790)]
    pending, fresh = _authorize(run, db, retry)
    assert len(original | fresh) == 4
    assert pending["status"] == "PROCESSING"
    key = _member(db, retry, "bill-2", 9790, "PROCESSING", timeout=True)
    assert key != old_key

    run.now = cutoff.replace(day=28, hour=0)
    result = run.post(f"/batches/{retry}/reconcile").json
    assert result["status"] == "SETTLED"
    assert result["total_centavos"] == result["paid_centavos"] == "9790"
    assert sends == [10210, 9790]
    assert db.execute(
        """SELECT p.bill_id, p.settled_at_sp FROM payments p
           JOIN payments old ON old.company_id=p.company_id AND old.bill_id=p.bill_id
             AND old.payment_id=p.supersedes_payment_id
           JOIN payment_batches b ON b.batch_id=p.batch_id AND b.retry_of_batch_id=old.batch_id
           WHERE p.batch_id=%s AND old.batch_id=%s AND p.review_quote_id<>old.review_quote_id
             AND p.attempt_id<>old.attempt_id""",
        (retry, source),
    ).fetchall() == [("bill-2", run.now)]
    _completed(db, source, "PARTIALLY_SETTLED", 1, 10210)
    _member(db, source, "bill-1", 10210, "PAID")
    assert _member(db, source, "bill-2", 9790, "AMOUNT_CHANGED", sent=False) == old_key
    assert _member(db, retry, "bill-2", 9790, "PAID", timeout=True) == key
