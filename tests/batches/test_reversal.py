from payables import balances


def test_reversal_before_sibling_settles_preserves_batch_paid_total(run, db):
    run.policy("none")
    bid = run.review()
    run.fault("bill-2", "REGISTRY_TIMEOUT")
    path = f"/batches/{bid}/reconcile"

    def update(bill, outcome):
        db.execute(
            """INSERT INTO mock_payment_updates (idempotency_key, outcome)
               SELECT idempotency_key, %s FROM payments
               WHERE company_id='clara-demo' AND batch_id=%s AND bill_id=%s""",
            (outcome, bid, bill),
        )
        db.commit()

    result = run.confirm(bid, run.code(bid)).json
    assert [item["status"] for item in result["items"]] == ["PAID", "PROCESSING"]
    update("bill-1", "REVERSED")
    result = run.post(path).json
    assert result["status"] == "PROCESSING"
    assert [item["status"] for item in result["items"]] == ["REVERSED", "PROCESSING"]
    assert balances.balance(db, "clara-demo") == {
        "posted_balance_centavos": 20000,
        "active_holds_centavos": 9790,
        "available_balance_centavos": 10210,
    }

    update("bill-2", "PAID")
    for _ in range(3):
        result = run.post(path).json
        assert (result["status"], result["paid_centavos"]) == ("SETTLED", "20000")
        assert [item["status"] for item in result["items"]] == ["REVERSED", "PAID"]
    assert balances.balance(db, "clara-demo") == {
        "posted_balance_centavos": 10210,
        "active_holds_centavos": 0,
        "available_balance_centavos": 10210,
    }
    assert db.execute(
        """SELECT status, paid_count, failed_count, paid_centavos FROM payment_batches
           WHERE batch_id=%s AND completed_at_sp IS NOT NULL""",
        (bid,),
    ).fetchone() == ("SETTLED", 2, 0, 20000)
    assert db.execute(
        """SELECT event_name FROM outbox_events WHERE batch_id=%s
           AND event_name IN ('ap_batch_completed', 'ap_payment_reversed') ORDER BY event_name""",
        (bid,),
    ).fetchall() == [("ap_batch_completed",), ("ap_payment_reversed",)]
    assert db.execute(
        """SELECT bill_id FROM reconciliation_logs WHERE batch_id=%s
           AND status='DISPATCH_STARTED' ORDER BY bill_id""",
        (bid,),
    ).fetchall() == [("bill-1",), ("bill-2",)]
    assert db.execute(
        """SELECT p.bill_id, l.entry_type, l.amount_centavos FROM payments p
           JOIN ledger_entries l USING (company_id, payment_id)
           WHERE p.batch_id=%s ORDER BY p.bill_id, l.entry_type""",
        (bid,),
    ).fetchall() == [
        ("bill-1", "DEBIT", 10210),
        ("bill-1", "HOLD", 10210),
        ("bill-1", "REVERSAL", 10210),
        ("bill-2", "DEBIT", 9790),
        ("bill-2", "HOLD", 9790),
    ]
