from payables.scheduler import run_due
from tests.stop_cases import _code


def prepare_retry(run, db, database_url):
    initial = run.now
    run.now = initial.replace(day=23)
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    code = _code(104)
    db.execute(
        """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
               canonical_payment_code, due_date, amount_centavos, fine_centavos,
               daily_interest_centavos, payee_document, payee_name, late_terms_verified)
           VALUES ('clara-demo','probe-retry','boleto','typed',%s,%s,'2026-12-24',
                   1,0,0,'00000000000002','Demo',true)""",
        (code, code),
    )
    db.execute("""INSERT INTO safety_faults (company_id, bill_id)
                  VALUES ('clara-demo','probe-retry')""")
    run.policy("none")
    bid = run.review(ids=("probe-retry",))
    assert run.confirm(bid, run.code(bid)).json["status"] == "SCHEDULED"
    run.now = initial.replace(hour=8)
    run.fault("probe-retry", "PROVIDER_INTERNAL_ERROR")
    run_due(database_url, clock=lambda: run.now)
    assert db.execute(
        """SELECT p.status, p.rejection_code, p.attempted_at_sp, p.schedule_paused,
                  l.entry_type, l.amount_centavos FROM payments p
           JOIN ledger_entries l USING (company_id, payment_id)
           WHERE p.batch_id=%s ORDER BY l.entry_type""",
        (bid,),
    ).fetchall() == [
        ("RETRY_SCHEDULED", "PROVIDER_INTERNAL_ERROR", run.now, False, kind, 1)
        for kind in ("HOLD", "RELEASE")
    ]
    db.execute("DELETE FROM mock_payment_outcomes WHERE bill_id='probe-retry'")
    db.commit()
    run.now = initial


def probe_slots(run, db, database_url):
    counts = """SELECT (SELECT count(*) FROM payments),
                       (SELECT count(*) FROM ledger_entries),
                       (SELECT count(*) FROM adapter_acceptance WHERE decision='ACCEPTED')"""
    before = db.execute(counts).fetchone()
    denials = {}
    for action, bill, hour, status in (
        ("schedule", "schedule", 8, "SCHEDULED"),
        ("retry", "probe-retry", 12, "RETRY_SCHEDULED"),
    ):
        # Exercise each provider window without rewinding the incident clock.
        slot = run.now.replace(hour=hour, minute=0, second=0, microsecond=0)
        ((pid, bid),) = db.execute(
            """SELECT payment_id, batch_id FROM payments
               WHERE company_id='clara-demo' AND bill_id=%s AND status=%s
                 AND effective_settlement_date=%s AND schedule_paused""",
            (bill, status, slot.date()),
        ).fetchall()
        run_due(database_url, clock=lambda slot=slot: slot)
        rows = db.execute(
            """SELECT decided_at_sp, accepted, rejection_code, ap_payment_execution_enabled
               FROM boundary_audit_logs WHERE company_id='clara-demo' AND payment_id=%s
                 AND batch_id=%s AND action=%s AND decided_at_sp=%s""",
            (pid, bid, action, slot),
        ).fetchall()
        assert rows == [(slot, False, "EXECUTION_PAUSED_BY_FLAG", False)]
        denials[action] = rows[0][0]
        assert db.execute(counts).fetchone() == before
    return denials
