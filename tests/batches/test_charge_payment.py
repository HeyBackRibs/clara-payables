import pytest

from tests.batches.test_charge_upgrade import _open_code, _open_saturday
from tests.batches.test_outcomes import _blocked

TYPED = "00190000330000000000000000000000116700000001999"
EARLIER = "00190000330000000000000000000000516560000001999"
SATURDAY = "00190000330000000000000000000000716720000010001"
QUOTE = "/mock-registry/boletos/quote"


def _save(run, draft, code, amount, due):
    saved = run.post(
        f"/drafts/{draft}/save",
        payment_code=code,
        amount=amount,
        due_date=due,
        payee_name="Gráfica Ipê",
        payee_document="00000000000004",
    )
    assert saved.status_code == 200, saved.text
    return saved.json


def _paid_once(db, sends, pid, principal, fine, interest, total):
    assert sends == [total]
    assert db.execute(
        """SELECT entry_type, amount_centavos FROM ledger_entries
           WHERE payment_id=%s ORDER BY entry_type""",
        (pid,),
    ).fetchall() == [("DEBIT", total), ("HOLD", total)]
    assert db.execute(
        """SELECT status, principal_centavos, fine_centavos, interest_centavos,
                  registry_quote_centavos FROM reconciliation_logs
           WHERE payment_id=%s ORDER BY status""",
        (pid,),
    ).fetchall() == [
        (status, principal, fine, interest, total)
        for status in ("CLAIM_ACQUIRED", "CONFIRMED_PAID", "DISPATCH_STARTED")
    ]


@pytest.mark.parametrize(
    "code, due, pay_day, days_late, verified, fine, daily, interest, total",
    [
        (TYPED, "2026-12-24", 28, 4, False, 40, 1, 3, 2042),
        (TYPED, "2026-12-24", 28, 4, True, 0, 0, 0, 1999),
        (EARLIER, "2026-12-10", 24, 14, False, 40, 1, 9, 2048),
    ],
)
def test_overdue_typed_boleto_pays_registry_terms_once(
    run,
    db,
    sends,
    code,
    due,
    pay_day,
    days_late,
    verified,
    fine,
    daily,
    interest,
    total,
):
    run.policy("none")
    run.now = run.now.replace(day=pay_day)
    draft = run.post("/drafts").json["draft_id"]
    lookup = run.post(f"/drafts/{draft}/lookup", payment_code=code)
    assert lookup.json["bill"] is None
    saved = _save(run, draft, code, "19,99", due)
    if verified:
        db.execute(
            "UPDATE bills SET late_terms_verified=true WHERE bill_id=%s",
            (saved["bill_id"],),
        )
        db.commit()
    review = {"draft_id": draft, "canonical_payment_code": code, "timing": "now"}
    forged = run.post(QUOTE, **review, fine_centavos="1", daily_interest_centavos="9")
    assert (forged.status_code, forged.json["error"]) == (400, "INVALID_FORM")
    quote = run.post(QUOTE, **review).json
    assert (quote["days_late"], quote["quote_centavos"]) == (days_late, str(total))
    assert (quote["fine_ppm"], quote["daily_interest_ppm"]) == (
        (None, None) if verified else (20000, 330)
    )
    assert db.execute(
        """SELECT late_terms_verified, fine_centavos, daily_interest_centavos
           FROM bills WHERE bill_id=%s""",
        (saved["bill_id"],),
    ).fetchone() == (True, fine, daily)
    _confirm_twice(run, db, sends, saved["payment_id"], quote, fine, interest, total)


def test_early_typed_boleto_pays_without_future_calendar(run, db, sends):
    db.execute("DELETE FROM provider_calendar WHERE business_date > '2026-12-24'")
    run.policy("none")
    code = _open_code(1)
    draft = run.post("/drafts").json["draft_id"]
    lookup = run.post(f"/drafts/{draft}/lookup", payment_code=code)
    assert lookup.json["bill"] is None
    due = "2027-01-10"
    saved = _save(run, draft, code, "19,99", due)
    response = run.post(
        QUOTE, draft_id=draft, canonical_payment_code=code, timing="now"
    )
    assert response.status_code == 200, response.text
    quote = response.json
    assert quote["settlement_date"] == "2026-12-24"
    assert quote["effective_due_date"] == due
    assert quote["days_late"] == quote["interest_days"] == 0
    assert quote["fine_centavos"] == quote["interest_centavos"] == "0"
    assert quote["quote_centavos"] == "1999"
    _confirm_twice(run, db, sends, saved["payment_id"], quote, 0, 0, 1999)


def _confirm_twice(run, db, sends, pid, quote, fine, interest, total):
    otp = run.post(
        f"/payments/{pid}/code", action="submit", quote_id=quote["quote_id"]
    ).json
    assert not sends
    for _ in range(2):
        paid = run.post(
            f"/payments/{pid}/confirm",
            action="submit",
            challenge_id=otp["challenge_id"],
            code=otp["mock_code"],
        )
        assert paid.json["status"] == "PAID"
        _paid_once(db, sends, pid, 1999, fine, interest, total)


@pytest.fixture
def saturday_approval(run, db, sends):
    run.now = run.now.replace(day=28)
    draft = run.post("/drafts").json["draft_id"]
    upload = run.client.post(
        f"/drafts/{draft}/upload",
        data=f"<boleto><payment_code>{SATURDAY}</payment_code></boleto>".encode(),
        headers={"X-CSRF-Token": "private-batch-token", "X-File-Extension": ".xml"},
    )
    assert upload.status_code == 200, upload.text
    assert upload.json["bill"] is None
    saved = _save(run, draft, SATURDAY, "100,01", "2026-12-26")
    bid = run.review([saved["bill_id"]], requested="2026-12-28", week="2026-12-21")
    assert db.execute(
        """SELECT b.source, b.fine_centavos, b.daily_interest_centavos,
                  q.due_date::text, q.charge_from::text, q.settlement_date::text,
                  q.fine_centavos, q.interest_centavos, q.quote_centavos
           FROM bills b JOIN registry_quotes q USING (company_id, bill_id)
           WHERE q.batch_id=%s AND NOT q.is_recheck
             AND b.fine_ppm=20000 AND b.daily_interest_ppm=330
             AND q.fine_ppm=b.fine_ppm AND q.daily_interest_ppm=b.daily_interest_ppm
             AND q.nominal_fine_centavos=200 AND q.pricing_version=2""",
        (bid,),
    ).fetchall() == [
        ("upload", 200, 3, "2026-12-26", "2026-12-28", "2026-12-28", 0, 0, 10001)
    ]
    pending = run.confirm(bid, run.code(bid)).json
    assert pending["status"] == "PENDING_APPROVAL"
    assert pending["total_centavos"] == "10001"
    run.login("approver")
    form = run.code(bid, "approve")
    assert not sends
    return bid, form, saved["payment_id"]


def test_uploaded_saturday_bill_settles_on_time_in_printed_week_run(
    run, db, sends, saturday_approval
):
    bid, form, pid = saturday_approval
    for _ in range(2):
        result = run.confirm(bid, form).json
        assert (result["status"], result["paid_centavos"]) == ("SETTLED", "10001")
    _paid_once(db, sends, pid, 10001, 0, 0, 10001)


@pytest.mark.parametrize("action", ["submit", "approve"])
@pytest.mark.parametrize("fine, daily", [(20001, 330), (20000, 331)])
def test_weekly_confirmation_rejects_same_centavo_rate_drift(
    run, db, sends, action, fine, daily
):
    run.now = run.now.replace(day=29)
    draft = run.post("/drafts").json["draft_id"]
    assert run.post(f"/drafts/{draft}/lookup", payment_code=SATURDAY).status_code == 200
    saved = _save(run, draft, SATURDAY, "100,01", "2026-12-26")
    bid = run.review([saved["bill_id"]], requested="2026-12-29")
    receipts = []
    if action == "approve":
        submit = run.code(bid)
        assert run.confirm(bid, submit).json["status"] == "PENDING_APPROVAL"
        receipts.append(("submit", submit["challenge_id"]))
        run.login("approver")
    form = run.code(bid, action)
    db.execute(
        "UPDATE bills SET fine_ppm=%s, daily_interest_ppm=%s WHERE bill_id=%s",
        (fine, daily, saved["bill_id"]),
    )
    db.commit()

    _blocked(db, run.confirm(bid, form), "AMOUNT_CHANGED")
    assert not sends
    status = "DRAFT" if action == "submit" else "PENDING_APPROVAL"
    assert db.execute(
        """SELECT b.status, p.status, b.authorization_invalidated_at_sp IS NOT NULL,
                  p.authorized_at_sp, b.dispatched_at_sp
           FROM payment_batches b JOIN payments p USING (company_id)
           WHERE b.batch_id=%s AND p.payment_id=%s""",
        (bid, saved["payment_id"]),
    ).fetchone() == (status, status, True, None, None)
    assert db.execute(
        "SELECT challenge_id, code_digest FROM payment_otp WHERE batch_id=%s", (bid,)
    ).fetchall() == [(None, None)]
    assert (
        db.execute(
            "SELECT action, challenge_id::text FROM authorization_receipts WHERE batch_id=%s",
            (bid,),
        ).fetchall()
        == receipts
    )
    assert db.execute(
        """SELECT accepted, rejection_code FROM boundary_audit_logs
           WHERE batch_id=%s AND action=%s""",
        (bid, f"batch_{action}_confirm"),
    ).fetchall() == [(False, "AMOUNT_CHANGED")]
    charges = (10001, 200, 3, 200, 10, 10211)
    assert db.execute(
        """SELECT is_recheck, fine_ppm, daily_interest_ppm, principal_centavos,
                  nominal_fine_centavos, daily_interest_centavos, fine_centavos,
                  interest_centavos, quote_centavos
           FROM registry_quotes WHERE batch_id=%s
             AND (NOT is_recheck OR fine_ppm<>20000 OR daily_interest_ppm<>330)
           ORDER BY is_recheck""",
        (bid,),
    ).fetchall() == [(False, 20000, 330, *charges), (True, fine, daily, *charges)]


@pytest.mark.parametrize("pending", [False, True], ids=["submit", "approve"])
def test_reclassified_due_day_invalidates_zero_rate_review(run, db, sends, pending):
    run.now = run.now.replace(day=28)
    draft = run.post("/drafts").json["draft_id"]
    lookup = run.post(f"/drafts/{draft}/lookup", payment_code=SATURDAY)
    assert lookup.json["bill"] is None
    saved = _save(run, draft, SATURDAY, "100,01", "2026-12-26")
    db.execute(
        """UPDATE bills SET late_terms_verified=true, fine_centavos=0,
                  daily_interest_centavos=0 WHERE bill_id=%s""",
        (saved["bill_id"],),
    )
    db.commit()
    bid = run.review([saved["bill_id"]], requested="2026-12-28", week="2026-12-21")
    weekly = "/weekly?week_start=2026-12-21"
    page = run.client.get(weekly)
    assert page.status_code == 200 and f'data-batch="{bid}"' in page.text
    assert "review-total" in page.text and "R$ 100,01" in page.text
    if pending:
        assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
        run.login("approver")
        form = run.code(bid, "approve")

    _open_saturday(db)
    if pending:
        denied = run.confirm(bid, form)
    else:
        page = run.client.get(weekly)
        assert page.status_code == 200 and "out of date" in page.text
        assert "review-total" not in page.text and 'id="submit-batch"' not in page.text
        denied = run.post(f"/batches/{bid}/code", action="submit")
        assert denied.json["review_required"]
        assert not db.execute("SELECT 1 FROM payment_otp").fetchone()
    assert (denied.status_code, denied.json["error"]) == (409, "AMOUNT_CHANGED")
    assert not sends
    assert db.execute(
        """SELECT q.charge_from::text, q.settlement_date::text, q.quote_centavos,
                  b.fine_centavos, b.daily_interest_centavos
           FROM registry_quotes q JOIN bills b USING (company_id, bill_id)
           WHERE q.batch_id=%s AND NOT q.is_recheck""",
        (bid,),
    ).fetchall() == [("2026-12-28", "2026-12-28", 10001, 0, 0)]


def test_reclassified_due_day_blocks_approval_even_with_same_settlement(
    run, db, sends, saturday_approval
):
    bid, form, _ = saturday_approval
    _open_saturday(db)
    denied = run.confirm(bid, form)
    assert (denied.status_code, denied.json["error"]) == (409, "AMOUNT_CHANGED")
    assert not sends
    assert not db.execute("""
        SELECT 1 FROM payments WHERE attempt_id IS NOT NULL
        UNION ALL SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL
        UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM reconciliation_logs
    """).fetchone()
