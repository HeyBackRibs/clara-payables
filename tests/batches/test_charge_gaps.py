import pytest
from flask import session

from payables import approvals, authorization, dispatch, reservation
from payables.adapter import local_registry
from payables.db import connect
from payables.scheduler import run_due
from tests.batches.test_charge_payment import QUOTE, SATURDAY, _save
from tests.batches.test_charge_upgrade import _open_saturday

HOLIDAY = "00190000330000000000000000000000116710000010001"


def _review(run, code, due, *, fixed_daily=None, **timing):
    run.policy("none")
    draft = run.post("/drafts").json["draft_id"]
    assert run.post(f"/drafts/{draft}/lookup", payment_code=code).status_code == 200
    saved = _save(run, draft, code, "100,01", due)
    pid = saved["payment_id"]
    settlement, total = "2026-12-29", "10214" if code == HOLIDAY else "10211"
    if fixed_daily is not None:
        run.db.execute(
            """UPDATE bills SET late_terms_verified=true, fine_centavos=0,
                      daily_interest_centavos=%s WHERE bill_id=%s""",
            (fixed_daily, saved["bill_id"]),
        )
        run.db.commit()
        settlement, total = "2026-12-28", "10001"
    quote = run.post(QUOTE, draft_id=draft, canonical_payment_code=code, **timing).json
    assert quote["settlement_date"] == settlement
    assert quote["quote_centavos"] == total
    otp = run.post(
        f"/payments/{pid}/code", action="submit", quote_id=quote["quote_id"]
    ).json
    return pid, {
        "action": "submit",
        "challenge_id": otp["challenge_id"],
        "code": otp["mock_code"],
    }


def _change_rate(db):
    # 330 and 331 ppm both display 3 cents and yield 10 over three days or 13 over four.
    assert (
        db.execute(
            "UPDATE bills SET daily_interest_ppm=331 WHERE daily_interest_ppm=330"
        ).rowcount
        == 1
    )
    db.commit()


def test_timeout_reconciles_original_holiday_price_without_resend(run, db, sends):
    run.now = run.now.replace(day=29)
    pid, form = _review(run, HOLIDAY, "2026-12-25", timing="now")
    (bill_id,) = db.execute(
        "SELECT bill_id FROM payments WHERE payment_id=%s", (pid,)
    ).fetchone()
    run.fault(bill_id, "REGISTRY_TIMEOUT")
    assert run.post(f"/payments/{pid}/confirm", **form).json["status"] == "PROCESSING"
    (key,) = db.execute(
        "SELECT idempotency_key FROM adapter_acceptance WHERE decision='ACCEPTED'"
    ).fetchone()
    _change_rate(db)
    _open_saturday(db)
    path = f"/payments/{pid}/reconcile"
    assert run.post(path).json["status"] == "PROCESSING"
    assert db.execute("""
        SELECT entry_type, amount_centavos FROM ledger_entries WHERE payment_id IS NOT NULL
    """).fetchall() == [("HOLD", 10214)]
    db.execute(
        "INSERT INTO mock_payment_updates (idempotency_key, outcome) VALUES (%s,'PAID')",
        (key,),
    )
    db.commit()
    for _ in range(2):
        assert run.post(path).json["status"] == "PAID"
    assert sends == [10214]
    assert db.execute("""
        SELECT entry_type, amount_centavos FROM ledger_entries
        WHERE payment_id IS NOT NULL ORDER BY entry_type
    """).fetchall() == [("DEBIT", 10214), ("HOLD", 10214)]
    assert db.execute("""
        SELECT DISTINCT idempotency_key, principal_centavos, fine_centavos,
               interest_centavos, registry_quote_centavos FROM reconciliation_logs
    """).fetchall() == [(key, 10001, 200, 13, 10214)]
    assert db.execute("""
        SELECT DISTINCT charge_from::text, daily_interest_ppm, quote_centavos
        FROM registry_quotes
    """).fetchall() == [("2026-12-28", 330, 10214)]


def _remove_sunday(db):
    db.execute("DELETE FROM provider_calendar WHERE business_date='2026-12-27'")
    db.commit()


def _reserve(run, database_url, pid, form):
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
        return claim


@pytest.mark.parametrize(
    "day,fixed_daily,total,old_terms,new_terms",
    [
        (28, 3, 10001, (None, 3), (None, 4)),
        (29, None, 10211, (330, 3), (331, 3)),
    ],
    ids=["fixed-within-grace", "percentage-after-grace"],
)
def test_equal_total_rate_drift_between_dispatch_and_acceptance(
    run, db, database_url, day, fixed_daily, total, old_terms, new_terms
):
    run.now = run.now.replace(day=day)
    pid, form = _review(
        run, SATURDAY, "2026-12-26", fixed_daily=fixed_daily, timing="now"
    )
    claim = _reserve(run, database_url, pid, form)
    with run.app.app_context(), connect(database_url) as conn:
        payload, stopped = dispatch.start(conn, "clara-demo", claim)
        assert not stopped and payload["amount_centavos"] == total
    if fixed_daily is None:
        _change_rate(db)
    else:
        db.execute(
            """UPDATE bills SET daily_interest_centavos=4
               WHERE bill_id=(SELECT bill_id FROM payments WHERE payment_id=%s)""",
            (pid,),
        )
        db.commit()

    # Check the registry's verdict independently of the adapter's amount comparisons.
    with db.transaction(force_rollback=True):
        payment = dispatch.lock(db, "clara-demo", pid)
        bill = authorization.eligible_bill(db, payment)
        audit = {}
        authorization.check_terms(db, payment, "pay", bill, run.now, audit)
        fresh = authorization.requote(
            db, payment, bill, payment["requester_user_id"], run.now, audit["version"]
        )
        assert fresh["quote_centavos"] == total
        assert fresh["terms_changed"] is True
    registry = local_registry(database_url, "clara-demo", run.app.config["QUOTE_CLOCK"])
    for _ in range(2):
        response = registry.post(
            "/mock-registry/boletos/pay",
            json=payload,
            headers={"X-Dispatch-Owner": claim.owner},
        )
        assert response.status_code == 409
    assert db.execute("""
        SELECT decision,status,rejection_code FROM adapter_acceptance
        JOIN payments USING (company_id,idempotency_key)
    """).fetchall() == [("FENCED_UNSENT", "FAILED", "AMOUNT_CHANGED")]
    assert db.execute("""
        SELECT entry_type,amount_centavos FROM ledger_entries
        WHERE payment_id IS NOT NULL ORDER BY entry_type
    """).fetchall() == [("HOLD", total), ("RELEASE", total)]
    assert db.execute("""
        SELECT l.status,q.daily_interest_ppm,q.daily_interest_centavos,q.quote_centavos
        FROM reconciliation_logs l JOIN payments p USING (company_id,payment_id)
        JOIN registry_quotes q ON q.quote_id=coalesce(l.changed_quote_id,p.review_quote_id)
        ORDER BY l.status
    """).fetchall() == [
        ("CLAIM_ACQUIRED", *old_terms, total),
        ("DEFINITIVE_FAILED", *new_terms, total),
        ("DISPATCH_STARTED", *old_terms, total),
    ]


@pytest.mark.parametrize(
    "day, code, due, zero_rates, change, rejection, total",
    [
        (
            29,
            HOLIDAY,
            "2026-12-25",
            False,
            _remove_sunday,
            "DUE_CALENDAR_UNAVAILABLE",
            10214,
        ),
        (28, SATURDAY, "2026-12-26", True, _open_saturday, "AMOUNT_CHANGED", 10001),
        (29, HOLIDAY, "2026-12-25", False, _change_rate, "AMOUNT_CHANGED", 10214),
    ],
    ids=["missing-sunday", "reclassified-saturday-zero-rates", "same-total-new-rate"],
)
def test_terms_change_after_reservation_fences_once(
    run, db, sends, database_url, day, code, due, zero_rates, change, rejection, total
):
    run.now = run.now.replace(day=day)
    pid, form = _review(
        run, code, due, fixed_daily=0 if zero_rates else None, timing="now"
    )
    claim = _reserve(run, database_url, pid, form)
    change(db)
    registry = local_registry(database_url, "clara-demo", run.app.config["QUOTE_CLOCK"])
    with run.app.app_context():
        for _ in range(2):
            assert dispatch.send(database_url, registry, "clara-demo", claim) == {
                "payment_id": pid,
                "status": "FAILED",
                "rejection_code": rejection,
            }
    assert not sends
    assert db.execute("SELECT decision FROM adapter_acceptance").fetchall() == [
        ("FENCED_UNSENT",)
    ]
    assert db.execute(
        """SELECT entry_type, amount_centavos FROM ledger_entries
           WHERE payment_id=%s ORDER BY entry_type""",
        (pid,),
    ).fetchall() == [("HOLD", total), ("RELEASE", total)]


def test_noon_retry_cannot_reuse_equal_total_after_rate_change(
    run, db, sends, database_url
):
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.now = run.now.replace(day=28)
    pid, form = _review(
        run, SATURDAY, "2026-12-26", timing="schedule", settlement_date="2026-12-29"
    )
    assert run.post(f"/payments/{pid}/confirm", **form).json["status"] == "SCHEDULED"
    (bid,) = db.execute(
        "SELECT bill_id FROM payments WHERE payment_id=%s", (pid,)
    ).fetchone()
    run.fault(bid, "PROVIDER_INTERNAL_ERROR")
    run.now = run.now.replace(day=29, hour=8)
    run_due(database_url, clock=run.app.config["QUOTE_CLOCK"])
    assert db.execute("SELECT status FROM payments").fetchall() == [
        ("RETRY_SCHEDULED",)
    ]
    db.execute("DELETE FROM mock_payment_outcomes")
    _change_rate(db)
    run.now = run.now.replace(hour=12)
    for _ in range(2):
        run_due(database_url, clock=run.app.config["QUOTE_CLOCK"])
    assert sends == [10211]
    assert db.execute("SELECT payment_id,status FROM payments").fetchall() == [
        (pid, "FAILED")
    ]
    assert db.execute("""
        SELECT entry_type,amount_centavos FROM ledger_entries
        WHERE payment_id IS NOT NULL ORDER BY entry_type
    """).fetchall() == [("HOLD", 10211), ("RELEASE", 10211)]
    assert db.execute("""
        SELECT accepted,rejection_code FROM boundary_audit_logs WHERE action='retry'
    """).fetchall() == [(False, "AMOUNT_CHANGED")]


@pytest.mark.parametrize("change", [_remove_sunday, _change_rate, _open_saturday])
def test_scheduled_terms_change_pauses_before_hold(
    run, db, sends, database_url, change
):
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    run.now = run.now.replace(day=28)
    pid, form = _review(
        run, SATURDAY, "2026-12-26", timing="schedule", settlement_date="2026-12-29"
    )
    assert run.post(f"/payments/{pid}/confirm", **form).json["status"] == "SCHEDULED"

    change(db)
    run.now = run.now.replace(day=29, hour=8)
    for _ in range(2):
        run_due(database_url, clock=run.app.config["QUOTE_CLOCK"])
    assert db.execute("""
        SELECT status, schedule_paused, rejection_code, attempt_id FROM payments
    """).fetchall() == [("SCHEDULED", True, "AMOUNT_CHANGED", None)]
    if change is _remove_sunday:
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
