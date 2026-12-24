from flask import session

from payables import approvals, dispatch, reservation
from payables.adapter import local_registry
from payables.db import connect
from payables.scheduler import run_due
from tests.batches.test_charge_payment import QUOTE, SATURDAY, _save

HOLIDAY = "00190000330000000000000000000000116710000010001"


def _review(run, code, due, **timing):
    run.policy("none")
    draft = run.post("/drafts").json["draft_id"]
    assert run.post(f"/drafts/{draft}/lookup", payment_code=code).status_code == 200
    pid = _save(run, draft, code, "100,01", due)["payment_id"]
    quote = run.post(QUOTE, draft_id=draft, canonical_payment_code=code, **timing).json
    assert quote["settlement_date"] == "2026-12-29"
    assert quote["quote_centavos"] == "10204"
    otp = run.post(
        f"/payments/{pid}/code", action="submit", quote_id=quote["quote_id"]
    ).json
    return pid, {
        "action": "submit",
        "challenge_id": otp["challenge_id"],
        "code": otp["mock_code"],
    }


def _remove_sunday(db):
    db.execute("DELETE FROM provider_calendar WHERE business_date='2026-12-27'")
    db.commit()


def test_due_calendar_gap_after_reservation_fences_once(run, db, sends, database_url):
    run.now = run.now.replace(day=29)
    pid, form = _review(run, HOLIDAY, "2026-12-25", timing="now")
    # Commit authorization without handing the claim to the adapter yet.
    with run.client.session_transaction() as state:
        identity = dict(state)
    with run.app.test_request_context(
        method="POST", data={**form, "csrf_token": identity["csrf_token"]}
    ):
        session.update(identity)
        with connect(database_url) as conn:
            claim = approvals.handle(conn, "clara-demo", "confirm", pid)
        assert isinstance(claim, reservation.Claim)

    _remove_sunday(db)
    registry = local_registry(database_url, "clara-demo", run.app.config["QUOTE_CLOCK"])
    with run.app.app_context():
        for _ in range(2):
            assert dispatch.send(database_url, registry, "clara-demo", claim) == {
                "payment_id": pid,
                "status": "FAILED",
                "rejection_code": "DUE_CALENDAR_UNAVAILABLE",
            }
    assert not sends
    assert db.execute("SELECT decision FROM adapter_acceptance").fetchall() == [
        ("FENCED_UNSENT",)
    ]
    assert db.execute(
        """SELECT entry_type, amount_centavos FROM ledger_entries
           WHERE payment_id=%s ORDER BY entry_type""",
        (pid,),
    ).fetchall() == [("HOLD", 10204), ("RELEASE", 10204)]


def test_scheduled_due_gap_pauses_before_hold(run, db, sends, database_url):
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.now = run.now.replace(day=28)
    pid, form = _review(
        run, SATURDAY, "2026-12-26", timing="schedule", settlement_date="2026-12-29"
    )
    assert run.post(f"/payments/{pid}/confirm", **form).json["status"] == "SCHEDULED"

    _remove_sunday(db)
    run.now = run.now.replace(day=29, hour=8)
    for _ in range(2):
        run_due(database_url, clock=run.app.config["QUOTE_CLOCK"])
    assert db.execute("""
        SELECT status, schedule_paused, rejection_code, attempt_id FROM payments
    """).fetchall() == [("SCHEDULED", True, "AMOUNT_CHANGED", None)]
    assert db.execute(
        """SELECT rejection_code FROM registry_quotes
           WHERE payment_id=%s AND rejection_code IS NOT NULL""",
        (pid,),
    ).fetchall() == [("DUE_CALENDAR_UNAVAILABLE",)]
    assert not sends
    assert not db.execute("""
        SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL
        UNION ALL SELECT 1 FROM adapter_acceptance
    """).fetchone()
