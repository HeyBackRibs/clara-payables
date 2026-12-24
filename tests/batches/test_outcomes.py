from datetime import timedelta

import pytest

from payables import safety


def _challenge(run, action):
    bid = run.review()
    if action == "approve":
        pending = run.confirm(bid, run.code(bid))
        assert pending.json["status"] == "PENDING_APPROVAL"
        run.login("approver")
    return bid, run.code(bid, action)


def _blocked(db, response, error):
    assert (response.status_code, response.json["error"]) == (409, error)
    assert not db.execute("""
        SELECT 1 FROM payments WHERE attempt_id IS NOT NULL OR dispatch_state IS NOT NULL
        UNION ALL SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL
        UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM reconciliation_logs
        UNION ALL SELECT 1 FROM outbox_events WHERE event_name = 'ap_batch_dispatched'
    """).fetchone()


@pytest.mark.parametrize("action", ["submit", "approve"])
@pytest.mark.parametrize("master", [True, False])
def test_execution_disabled_after_code(run, db, action, master):
    bid, form = _challenge(run, action)
    if master:
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    else:
        db.execute("UPDATE companies SET ap_payment_execution_enabled=false")
    db.commit()
    _blocked(db, run.confirm(bid, form), "EXECUTION_PAUSED_BY_FLAG")
    response = run.post(f"/batches/{bid}/code", action=action)
    _blocked(db, response, "EXECUTION_PAUSED_BY_FLAG")
    expected = "PENDING_APPROVAL" if action == "approve" else "DRAFT"
    assert run.client.get(f"/batches/{bid}").json["status"] == expected


@pytest.mark.parametrize("action", ["submit", "approve"])
def test_quote_timeout_rechecks_every_member_before_release(run, db, action):
    bid, form = _challenge(run, action)
    db.execute("""INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
                  VALUES ('clara-demo', 'bill-1', 'REGISTRY_TIMEOUT')""")
    db.commit()
    run.now += timedelta(seconds=1)
    _blocked(db, run.confirm(bid, form), "REGISTRY_TIMEOUT")
    assert db.execute(
        """SELECT q.bill_id, q.quote_centavos, q.rejection_code, a.accepted
           FROM registry_quotes q JOIN boundary_audit_logs a USING (company_id, batch_id)
           WHERE q.batch_id=%s AND q.quoted_at_sp=%s AND q.is_recheck
             AND q.payment_id IS NULL AND a.action='quote' AND a.audit_id=q.quote_id::text
           ORDER BY q.bill_id""",
        (bid, run.now),
    ).fetchall() == [
        ("bill-1", None, "REGISTRY_TIMEOUT", False),
        ("bill-2", 9790, None, True),
    ]


@pytest.mark.parametrize("action", ["submit", "approve"])
def test_changed_price_cannot_use_reviewed_amount(run, db, action):
    bid, form = _challenge(run, action)
    db.execute("UPDATE bills SET fine_centavos=201 WHERE bill_id='bill-1'")
    db.commit()
    _blocked(db, run.confirm(bid, form), "AMOUNT_CHANGED")
    # The requester checks the saved review before receiving a code.
    expected = [(False, 10210), (True, 10210)]
    if action == "approve":
        expected.append((True, 10210))
    assert db.execute(
        """SELECT is_recheck, quote_centavos FROM registry_quotes
           WHERE batch_id=%s AND bill_id='bill-1' ORDER BY is_recheck, quote_centavos""",
        (bid,),
    ).fetchall() == expected + [(True, 10211)]
    if action == "approve":
        assert run.client.get(f"/batches/{bid}").json["invalidated"]


@pytest.mark.parametrize("action", ["submit", "approve"])
def test_calendar_disappears_after_code(run, db, action):
    bid, form = _challenge(run, action)
    db.execute("DELETE FROM provider_calendar WHERE business_date='2026-12-24'")
    db.commit()
    _blocked(db, run.confirm(bid, form), "CALENDAR_UNAVAILABLE")


def _member(db, bid, bill, amount, result, *, sent=True, timeout=False):
    paid = result == "PAID"
    pending = result == "PROCESSING"
    error = None if paid or pending else result
    pid, attempt, key, status, rejection, decision, payload_key = db.execute(
        """SELECT payment_id, attempt_id, idempotency_key, status, rejection_code,
                  decision, mock_request->'payload'->>'idempotency_key'
           FROM payments JOIN adapter_acceptance USING (company_id, idempotency_key)
           WHERE batch_id=%s AND bill_id=%s""",
        (bid, bill),
    ).fetchone()
    assert (status, rejection) == ("FAILED" if error else result, error)
    assert (decision, payload_key) == (
        ("ACCEPTED", key) if sent else ("FENCED_UNSENT", None)
    )
    entries = [("HOLD", amount)]
    logs = [("CLAIM_ACQUIRED", None)]
    if sent:
        logs.append(("DISPATCH_STARTED", None))
    if timeout:
        logs.append(("UNKNOWN_TIMEOUT", None))
    if not pending:
        entries.append(("DEBIT" if paid else "RELEASE", amount))
        logs.append(("CONFIRMED_PAID" if paid else "DEFINITIVE_FAILED", error))
    assert db.execute(
        """SELECT entry_type, amount_centavos FROM ledger_entries
           WHERE payment_id=%s ORDER BY entry_type""",
        (pid,),
    ).fetchall() == sorted(entries)
    assert db.execute(
        """SELECT status, rejection_code FROM reconciliation_logs
           WHERE batch_id=%s AND bill_id=%s AND payment_id=%s AND attempt_id=%s
             AND idempotency_key=%s ORDER BY status""",
        (bid, bill, pid, attempt, key),
    ).fetchall() == sorted(logs)
    assert db.execute(
        """SELECT count(*) FROM outbox_events WHERE batch_id=%s
           AND event_name='ap_payment_execution_attempted' AND payload->>'payment_id'=%s""",
        (bid, pid),
    ).fetchone() == (int(sent),)
    return key


def _completed(db, bid, status, paid, amount):
    assert db.execute(
        """SELECT status, paid_count, failed_count, paid_centavos FROM payment_batches
           WHERE batch_id=%s AND completed_at_sp IS NOT NULL""",
        (bid,),
    ).fetchone() == (status, paid, 2 - paid, amount)
    assert db.execute(
        """SELECT event_name FROM outbox_events WHERE batch_id=%s
           AND event_name IN ('ap_batch_dispatched','ap_batch_completed') ORDER BY event_name""",
        (bid,),
    ).fetchall() == [("ap_batch_completed",), ("ap_batch_dispatched",)]


@pytest.mark.parametrize(
    "refusal",
    [
        "INVALID_PAYEE_DATA",
        "AMOUNT_CHANGED",
        "ALREADY_PAID_ELSEWHERE",
        "EXPIRED_OR_CANCELED_BOLETO",
        "PROVIDER_INTERNAL_ERROR",
    ],
)
def test_only_material_refusal_stops_next_member(run, db, refusal):
    db.execute(
        """INSERT INTO safety_faults (company_id,bill_id) VALUES ('clara-demo','bill-1')"""
    )
    run.policy("none")
    bid, form = _challenge(run, "submit")
    run.fault("bill-1", refusal)
    changed = refusal == "AMOUNT_CHANGED"
    status = "FAILED" if changed else "PARTIALLY_SETTLED"
    for _ in range(2):
        result = run.confirm(bid, form).json
        assert result["status"] == status
        assert result["invalidated"] is changed
    _member(db, bid, "bill-1", 10210, refusal)
    _member(db, bid, "bill-2", 9790, refusal if changed else "PAID", sent=not changed)
    _completed(db, bid, status, 0 if changed else 1, 0 if changed else 9790)
    # Exclude only the preassigned fixture, never its independently paid sibling.
    facts = safety.dashboard(db, run.now)
    assert facts["first"] == facts["paid"] == int(not changed)
    assert facts["sample_50"] == "HOLD"
    assert not facts["incomplete"] and not facts["breaches"]


@pytest.mark.parametrize("late", ["PAID", "INVALID_PAYEE_DATA"])
def test_timeout_holds_until_original_key_resolves_while_off(run, db, late):
    bid, form = _challenge(run, "approve")
    run.fault("bill-1", "REGISTRY_TIMEOUT")
    for _ in range(2):
        assert run.confirm(bid, form).json["status"] == "PROCESSING"
    key = _member(db, bid, "bill-1", 10210, "PROCESSING", timeout=True)
    _member(db, bid, "bill-2", 9790, "PAID")
    assert not db.execute(
        "SELECT 1 FROM payment_batches WHERE completed_at_sp IS NOT NULL"
    ).fetchone()
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    db.execute(
        "INSERT INTO mock_payment_updates (idempotency_key, outcome) VALUES (%s,%s)",
        (key, late),
    )
    db.commit()
    run.now += timedelta(minutes=10)
    paid = late == "PAID"
    status = "SETTLED" if paid else "PARTIALLY_SETTLED"
    for _ in range(2):
        result = run.post(f"/batches/{bid}/reconcile").json
        assert result["status"] == status and not result["execution_enabled"]
    assert _member(db, bid, "bill-1", 10210, late, timeout=True) == key
    _member(db, bid, "bill-2", 9790, "PAID")
    _completed(db, bid, status, 2 if paid else 1, 20000 if paid else 9790)


@pytest.mark.parametrize("stop", ["AMOUNT_CHANGED", "EXECUTION_PAUSED_BY_FLAG"])
def test_stop_between_handoffs_preserves_first_debit(run, db, stop):
    run.now = run.now.replace(hour=17)
    run.policy("none")
    bid, form = _challenge(run, "submit")
    cutoff = stop == "AMOUNT_CHANGED"
    if cutoff:
        # This connection cannot see bill-1's settlement until its transaction commits.
        def clock():
            settled = db.execute(
                "SELECT 1 FROM payments WHERE bill_id='bill-1' AND settled_at_sp IS NOT NULL"
            ).fetchone()
            return run.now + timedelta(seconds=int(settled is not None))

        run.app.config["QUOTE_CLOCK"] = clock
    else:
        db.execute("""
            CREATE FUNCTION stop_after_first() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                UPDATE global_flags SET ap_payment_execution_enabled=false;
                RETURN NEW;
            END $$;
            CREATE TRIGGER stop_after_first AFTER UPDATE OF status ON payments FOR EACH ROW
            WHEN (NEW.bill_id='bill-1' AND NEW.status='PAID') EXECUTE FUNCTION stop_after_first()
        """)
        db.commit()
    result = run.confirm(bid, form).json
    assert result["status"] == "PARTIALLY_SETTLED"
    assert result["invalidated"] is cutoff
    assert run.post(f"/batches/{bid}/reconcile").json["status"] == "PARTIALLY_SETTLED"
    assert db.execute("""
        SELECT decision, decided_at_sp FROM adapter_acceptance
        JOIN payments USING (company_id, idempotency_key) ORDER BY bill_id
    """).fetchall() == [
        ("ACCEPTED", run.now),
        ("FENCED_UNSENT", run.now + timedelta(seconds=int(cutoff))),
    ]
    _member(db, bid, "bill-1", 10210, "PAID")
    _member(db, bid, "bill-2", 9790, stop, sent=False)
    _completed(db, bid, "PARTIALLY_SETTLED", 1, 10210)
