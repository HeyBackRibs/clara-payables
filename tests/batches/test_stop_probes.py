import pytest

from payables import dispatch
from payables.adapter import local_registry
from payables.scheduler import run_due

COMPANY = "clara-demo"
PAUSED = "EXECUTION_PAUSED_BY_FLAG"


def _disable_master(db):
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    db.commit()
    (enabled,) = db.execute(
        "SELECT ap_payment_execution_enabled FROM global_flags"
    ).fetchone()
    assert enabled is False


def _denied(run, action, *, bid=None, pid=None):
    assert run.db.execute(
        """SELECT accepted, rejection_code, ap_payment_execution_enabled
           FROM boundary_audit_logs WHERE company_id=%s AND action=%s AND decided_at_sp=%s
             AND batch_id IS NOT DISTINCT FROM %s AND payment_id IS NOT DISTINCT FROM %s""",
        (COMPANY, action, run.now, bid, pid),
    ).fetchall() == [(False, PAUSED, False)]


def _ledger(db):
    return db.execute("""
        SELECT bill_id, entry_type, l.amount_centavos FROM ledger_entries l
        JOIN payments USING (company_id, payment_id) ORDER BY bill_id, entry_type
    """).fetchall()


def test_stop_denies_batch_release_with_issued_approval(run, db, sends):
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    run.login("approver")
    form = run.code(bid, "approve")
    _disable_master(db)
    response = run.confirm(bid, form)
    assert (response.status_code, response.json["error"]) == (409, PAUSED)
    _denied(run, "batch_approve_confirm", bid=bid)
    assert sends == [] and _ledger(db) == []


@pytest.mark.parametrize("prior", ["PAID", "PROCESSING"])
def test_stop_denies_delayed_member_but_preserves_accepted_send(
    run, db, database_url, reserved, sends, prior
):
    run.policy("none")
    bid = run.review()
    if prior == "PROCESSING":
        run.fault("bill-1", "REGISTRY_TIMEOUT")
    first, delayed = reserved(bid, run.code(bid))
    registry = local_registry(database_url, COMPANY, lambda: run.now)
    with run.app.app_context():
        result = dispatch.send(database_url, registry, COMPANY, first, batch_id=bid)
        assert result["status"] == prior
        assert sends == [10210]
        # Do not sweep: the delayed owner must encounter the stop at handoff.
        _disable_master(db)
        result = dispatch.send(database_url, registry, COMPANY, delayed, batch_id=bid)
    assert (result["status"], result["rejection_code"]) == ("FAILED", PAUSED)
    _denied(run, "dispatch", bid=bid, pid=delayed.payment_id)
    assert sends == [10210]
    assert db.execute("""
        SELECT status, decision FROM payments JOIN adapter_acceptance
        USING (company_id, idempotency_key) ORDER BY bill_id
    """).fetchall() == [(prior, "ACCEPTED"), ("FAILED", "FENCED_UNSENT")]
    expected = [
        ("bill-1", "HOLD", 10210),
        ("bill-2", "HOLD", 9790),
        ("bill-2", "RELEASE", 9790),
    ]
    if prior == "PAID":
        expected.insert(0, ("bill-1", "DEBIT", 10210))
    assert _ledger(db) == expected


def test_stop_denies_individual_reservation_after_valid_code(run, db, sends):
    run.policy("none")
    (code,) = db.execute(
        "SELECT canonical_payment_code FROM bills WHERE bill_id='bill-1'"
    ).fetchone()
    draft = run.post("/drafts").json["draft_id"]
    for action in ("lookup", "save"):
        response = run.post(f"/drafts/{draft}/{action}", payment_code=code)
        assert response.status_code == 200
    quote = run.post(
        "/mock-registry/boletos/quote",
        draft_id=draft,
        canonical_payment_code=code,
        timing="now",
    ).json
    pid = quote["payment_id"]
    # The OTP binds to the flag state; an earlier code would only test STALE_OTP.
    _disable_master(db)
    challenge = run.post(
        f"/payments/{pid}/code", action="submit", quote_id=quote["quote_id"]
    ).json
    result = run.post(
        f"/payments/{pid}/confirm",
        action="submit",
        challenge_id=challenge["challenge_id"],
        code=challenge["mock_code"],
    )
    assert result.json["status"] == "AUTHORIZED"
    _denied(run, "reserve", pid=pid)
    assert sends == [] and _ledger(db) == []


@pytest.mark.parametrize("action", ["schedule", "retry"])
def test_stop_denies_due_scheduled_work(run, db, database_url, sends, action):
    run.now = run.now.replace(day=23)
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.policy("none")
    bid = run.review(ids=("bill-1",))
    assert run.confirm(bid, run.code(bid)).json["status"] == "SCHEDULED"
    run.now = run.now.replace(day=24, hour=8)
    retry = action == "retry"
    if retry:
        run.fault("bill-1", "PROVIDER_INTERNAL_ERROR")
        run_due(database_url, clock=lambda: run.now)
        db.execute("DELETE FROM mock_payment_outcomes")
        db.commit()
        run.now = run.now.replace(hour=12)
    pid, status, paused = db.execute(
        "SELECT payment_id, status, schedule_paused FROM payments WHERE batch_id=%s",
        (bid,),
    ).fetchone()
    assert not paused and status == ("RETRY_SCHEDULED" if retry else "SCHEDULED")
    _disable_master(db)
    run_due(database_url, clock=lambda: run.now)
    _denied(run, action, bid=bid, pid=pid)
    assert sends == ([10210] if retry else [])
    assert _ledger(db) == (
        [("bill-1", "HOLD", 10210), ("bill-1", "RELEASE", 10210)] if retry else []
    )
    assert db.execute("SELECT schedule_paused FROM payments").fetchall() == [(True,)]
