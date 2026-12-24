import pytest

from payables.balances import balance


def _refused(run, bills=("bill-1",)):
    run.policy("none")
    source = run.review(bills)
    for bill in bills:
        run.fault(bill, "INVALID_PAYEE_DATA")
    assert run.confirm(source, run.code(source)).json["status"] == "FAILED"
    return source


def _quotes(db, bid):
    return db.execute(
        """SELECT bill_id, requested_date::text, settlement_date::text, quote_centavos
           FROM registry_quotes WHERE batch_id=%s AND NOT is_recheck ORDER BY bill_id""",
        (bid,),
    ).fetchall()


def _ledger(db, bid):
    return db.execute(
        """SELECT entry_type, l.amount_centavos FROM ledger_entries l
           JOIN payments p USING (company_id, payment_id)
           WHERE p.batch_id=%s ORDER BY entry_type, l.amount_centavos""",
        (bid,),
    ).fetchall()


def test_retry_requotes_on_new_day_and_settles_only_on_business_day(run, db, sends):
    source = _refused(run)
    path = f"/batches/{source}/retry"
    db.execute("DELETE FROM mock_payment_outcomes")
    db.commit()
    first = run.post(path).json["batch_id"]
    assert run.post(path).json["batch_id"] == first
    original = [("bill-1", "2026-12-24", "2026-12-24", 10210)]
    assert _quotes(db, first) == original

    run.now = run.now.replace(day=25)
    retry = run.post(path).json["batch_id"]
    assert retry != first
    assert _quotes(db, retry) == [("bill-1", "2026-12-25", "2026-12-28", 10222)]
    assert db.execute(
        """SELECT batch_id, status FROM payment_batches
           WHERE retry_of_batch_id=%s ORDER BY requested_date""",
        (source,),
    ).fetchall() == [(first, "CANCELED"), (retry, "DRAFT")]
    assert db.execute("SELECT batch_id FROM payments").fetchall() == [(source,)]
    assert sends == [10210]
    assert run.confirm(retry, run.code(retry)).json["status"] == "PROCESSING"
    assert _ledger(db, retry) == [("HOLD", 10222)]

    run.now = run.now.replace(day=28)
    result = run.post(f"/batches/{retry}/reconcile").json
    assert (result["status"], result["paid_centavos"]) == ("SETTLED", "10222")
    assert sends == [10210, 10222]
    assert _ledger(db, retry) == [("DEBIT", 10222), ("HOLD", 10222)]
    assert _ledger(db, source) == [("HOLD", 10210), ("RELEASE", 10210)]
    assert _quotes(db, source) == _quotes(db, first) == original
    assert db.execute(
        "SELECT status, rejection_code, amount_centavos FROM payments WHERE batch_id=%s",
        (source,),
    ).fetchall() == [("FAILED", "INVALID_PAYEE_DATA", 10210)]


@pytest.mark.parametrize(
    "edit", ["none", "save_after_refusal", "narrow_before_refusal"]
)
def test_retry_includes_newly_confirmed_refusal_without_resending(run, db, sends, edit):
    bills = ["bill-1", "bill-2"]
    expected_sends = [10210, 9790]
    if edit == "narrow_before_refusal":
        code = "00190000330000000000000000000000900000000000000"
        db.execute("UPDATE companies SET daily_limit_centavos=50000")
        db.execute(
            "INSERT INTO ledger_entries VALUES ('top-up','clara-demo',NULL,'FUNDING',30000,50000,%s)",
            (run.now,),
        )
        db.execute(
            """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
                   canonical_payment_code, due_date, amount_centavos, fine_centavos,
                   daily_interest_centavos, payee_document, payee_name)
               VALUES ('clara-demo', 'bill-0', 'boleto', 'typed', %s, %s, '2026-12-24',
                       100, 0, 0, '00000000000004', 'Paper')""",
            (code, code),
        )
        bills.insert(0, "bill-0")
        expected_sends.insert(0, 100)
        run.fault("bill-0", "INVALID_PAYEE_DATA")
    run.policy("none")
    source = run.review(bills)
    run.fault("bill-1", "REGISTRY_TIMEOUT")
    run.fault("bill-2", "INVALID_PAYEE_DATA")
    assert run.confirm(source, run.code(source)).json["status"] == "PROCESSING"
    path = f"/batches/{source}/retry"
    first = run.post(path).json["batch_id"]
    second_bill = ("bill-2", "2026-12-24", "2026-12-24", 9790)
    if edit == "narrow_before_refusal":
        assert _quotes(db, first) == [
            ("bill-0", "2026-12-24", "2026-12-24", 100),
            second_bill,
        ]
        first = run.review(["bill-2"], prior=first)
    assert _quotes(db, first) == [second_bill]
    db.execute("""INSERT INTO mock_payment_updates (idempotency_key, outcome)
                  SELECT idempotency_key, 'INVALID_PAYEE_DATA' FROM payments
                  WHERE bill_id='bill-1'""")
    db.commit()
    assert run.post(f"/batches/{source}/reconcile").json["status"] == "FAILED"
    if edit == "save_after_refusal":
        first = run.review(["bill-2"], prior=first)
        assert _quotes(db, first) == [second_bill]
    retry = run.post(path).json["batch_id"]
    assert retry != first
    assert _quotes(db, retry) == [
        ("bill-1", "2026-12-24", "2026-12-24", 10210),
        second_bill,
    ]
    assert run.post(path).json["batch_id"] == retry
    assert sends == expected_sends


def test_repriced_retry_reserves_both_bills_only_after_top_up(run, db, sends):
    source = _refused(run, ("bill-1", "bill-2"))
    assert _ledger(db, source) == [
        ("HOLD", 9790),
        ("HOLD", 10210),
        ("RELEASE", 9790),
        ("RELEASE", 10210),
    ]
    run.now = run.now.replace(day=28)
    db.execute("DELETE FROM mock_payment_outcomes")
    db.execute("UPDATE companies SET daily_limit_centavos=20012")
    db.commit()
    retry = run.post(f"/batches/{source}/retry").json["batch_id"]
    assert _quotes(db, retry) == [
        ("bill-1", "2026-12-28", "2026-12-28", 10222),
        ("bill-2", "2026-12-28", "2026-12-28", 9790),
    ]
    denied = run.confirm(retry, run.code(retry))
    assert (denied.status_code, denied.json["error"]) == (409, "INSUFFICIENT_BALANCE")
    assert _ledger(db, retry) == []
    assert balance(db, "clara-demo")["available_balance_centavos"] == 20000
    assert sends == [10210, 9790]

    db.execute(
        "INSERT INTO ledger_entries VALUES ('top-up','clara-demo',NULL,'FUNDING',12,20012,%s)",
        (run.now,),
    )
    db.commit()
    result = run.confirm(retry, run.code(retry)).json
    assert result["status"] == "SETTLED"
    assert result["total_centavos"] == result["paid_centavos"] == "20012"
    assert sends == [10210, 9790, 10222, 9790]
    assert _ledger(db, retry) == [
        ("DEBIT", 9790),
        ("DEBIT", 10222),
        ("HOLD", 9790),
        ("HOLD", 10222),
    ]
    assert balance(db, "clara-demo")["available_balance_centavos"] == 0


def test_removed_bill_stays_removed_after_temporary_ineligibility(run, db, sends):
    source = _refused(run, ("bill-1", "bill-2"))
    path = f"/batches/{source}/retry"
    first = run.post(path).json["batch_id"]
    narrowed = run.review(["bill-2"], prior=first)

    # The encoded due date temporarily disagrees with the bill.
    db.execute("UPDATE bills SET due_date='2026-12-22' WHERE bill_id='bill-1'")
    db.commit()
    run.now = run.now.replace(day=28)
    refreshed = run.post(path).json["batch_id"]
    assert refreshed != narrowed
    assert _quotes(db, refreshed) == [("bill-2", "2026-12-28", "2026-12-28", 9790)]

    db.execute("UPDATE bills SET due_date='2026-12-21' WHERE bill_id='bill-1'")
    db.commit()
    assert run.post(path).json["batch_id"] == refreshed
    assert _quotes(db, refreshed) == [("bill-2", "2026-12-28", "2026-12-28", 9790)]
    assert sends == [10210, 9790]


def test_retry_denies_missing_calendar_without_creating_review(run, db, sends):
    source = _refused(run)
    path = f"/batches/{source}/retry"
    quotes = db.execute(
        "SELECT quote_id FROM registry_quotes ORDER BY quote_id"
    ).fetchall()
    calendar = db.execute(
        "DELETE FROM provider_calendar WHERE business_date='2026-12-24' RETURNING *"
    ).fetchone()
    db.commit()
    denied = run.post(path)
    assert (denied.status_code, denied.json["error"]) == (409, "CALENDAR_UNAVAILABLE")
    assert db.execute("""SELECT accepted, rejection_code FROM boundary_audit_logs
                         WHERE action='batch_retry'""").fetchall() == [
        (False, "CALENDAR_UNAVAILABLE")
    ]
    assert db.execute("SELECT batch_id FROM payment_batches").fetchall() == [(source,)]
    assert db.execute("SELECT batch_id FROM payments").fetchall() == [(source,)]
    assert (
        db.execute("SELECT quote_id FROM registry_quotes ORDER BY quote_id").fetchall()
        == quotes
    )
    db.execute("INSERT INTO provider_calendar VALUES (%s,%s,%s,%s,%s,%s)", calendar)
    db.commit()
    retry = run.post(path).json["batch_id"]
    assert retry != source
    assert _quotes(db, retry) == [("bill-1", "2026-12-24", "2026-12-24", 10210)]
    assert sends == [10210]
