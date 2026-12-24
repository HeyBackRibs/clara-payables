from collections import Counter
from datetime import date, datetime, time, timedelta

from payables import publisher
from payables.calendar import SP

_START = date(2026, 12, 21)
_COMPANY = "clara-demo"
_FUNDING = 20000


def _members(db, expected, events):
    members = {}
    rows = db.execute("""SELECT p.company_id, p.batch_id, p.bill_id, p.payment_id, p.attempt_id,
            p.amount_centavos, p.status, p.dispatch_state, p.approval_rule_snapshot, p.is_scheduled,
            a.decision, a.mock_request->>'outcome',
            a.mock_request #>> '{payload,idempotency_key}' = p.idempotency_key,
            a.mock_request #> '{payload,amount_centavos}' = to_jsonb(p.amount_centavos),
            p.requested_date = p.effective_settlement_date AND p.settled_at_sp::date = p.requested_date
        FROM payments p LEFT JOIN adapter_acceptance a USING (company_id,idempotency_key)""")
    for company, bid, bill, pid, attempt, amount, *state in rows:
        assert company == _COMPANY and amount == expected[bid][bill]
        assert state == [
            "PAID",
            "TERMINAL",
            "one_approver",
            False,
            "ACCEPTED",
            "PAID",
            True,
            True,
            True,
        ]
        assert (bid, bill) not in members
        members[bid, bill] = pid
        events.update(
            {
                (bid, "ap_payment_submitted", pid),
                (bid, "ap_payment_approved", pid),
                (bid, "ap_payment_execution_attempted", attempt),
                (bid, "ap_payment_settled", attempt),
            }
        )
    assert members.keys() == {
        (bid, bill) for bid, bills in expected.items() for bill in bills
    }

    quotes = Counter()
    for company, bid, bill, ref, recheck, amount, principal, matches in db.execute("""
        SELECT q.company_id, q.batch_id, q.bill_id, q.quote_id::text, q.is_recheck,
               q.quote_centavos, q.principal_centavos,
               (q.fine_centavos,q.interest_centavos) = (review.fine_centavos,review.interest_centavos)
        FROM registry_quotes q LEFT JOIN registry_quotes review
          ON (q.company_id,q.batch_id,q.bill_id) = (review.company_id,review.batch_id,review.bill_id)
         AND NOT review.is_recheck"""):
        assert company == _COMPANY and amount == expected[bid][bill]
        assert principal == 1 and matches
        quotes[bid, bill, recheck] += 1
        events.add((bid, "ap_registry_quote_fetched", ref))
    # Review, submit code, both confirmations, dispatch and adapter acceptance.
    for bid, bill in members:
        assert (quotes[bid, bill, False], quotes[bid, bill, True]) == (1, 5)

    logs = Counter()
    for bid, bill, pid, ref, status, amount, number, original in db.execute("""
        SELECT r.batch_id, r.bill_id, r.payment_id, r.log_id, r.status, r.registry_quote_centavos,
               r.attempt_number, (r.attempt_id,r.idempotency_key,r.principal_centavos,r.fine_centavos,r.interest_centavos)
                   = (p.attempt_id,p.idempotency_key,q.principal_centavos,q.fine_centavos,q.interest_centavos)
        FROM reconciliation_logs r JOIN payments p USING (company_id,payment_id)
        LEFT JOIN registry_quotes q ON q.quote_id=p.review_quote_id"""):
        assert pid == members[bid, bill] and original and number == 1
        assert amount == expected[bid][bill]
        logs[pid, status] += 1
        events.add((bid, "ap_reconciliation_logged", ref))
    assert logs == Counter(
        (pid, status)
        for pid in members.values()
        for status in ("CLAIM_ACQUIRED", "DISPATCH_STARTED", "CONFIRMED_PAID")
    )
    return members


def _postings(db, expected, events):
    members = _members(db, expected, events)
    available = _FUNDING
    ledger = [(_COMPANY, None, "FUNDING", available, available, _START)]
    debits = Counter()
    batches = db.execute("""SELECT company_id, batch_id, week_start, requested_date,
            authorized_terms_hash, encode(sha256(convert_to(batch_idempotency_key,'UTF8')),'hex'),
            status, approval_rule_snapshot, item_count, paid_count, failed_count, total_centavos, paid_centavos
        FROM payment_batches ORDER BY week_start""")
    assert batches.rowcount == len(expected) == 13
    for week, (company, bid, start, day, terms, key, *result) in enumerate(batches):
        assert company == _COMPANY and start == _START + timedelta(weeks=week)
        assert start <= day < start + timedelta(days=7)
        bills = expected[bid]
        total = sum(bills.values())
        assert len(bills) == 2
        assert result == ["SETTLED", "one_approver", 2, 2, 0, total, total]
        events.update(
            {
                (bid, "ap_batch_created", bid),
                (bid, "ap_batch_approved", f"{bid}:{terms}"),
                (bid, "ap_batch_dispatched", key),
                (bid, "ap_batch_completed", bid),
            }
        )
        # Both reservations precede either debit, even with a frozen clock.
        ordered = sorted(bills.items())
        for kind in ("HOLD", "DEBIT"):
            for bill, amount in ordered:
                if kind == "HOLD":
                    available -= amount
                else:
                    debits[day] += amount
                ledger.append(
                    (_COMPANY, members[bid, bill], kind, amount, available, day)
                )
    assert (
        db.execute("""SELECT company_id, payment_id, entry_type, l.amount_centavos,
            available_balance_after_centavos, l.created_at_sp::date
        FROM ledger_entries l LEFT JOIN payments p USING (company_id,payment_id)
        ORDER BY l.created_at_sp, entry_type='DEBIT', p.bill_id""").fetchall()
        == ledger
    )
    return debits


def reconcile_weeks(db, expected):
    events = set()
    debits = _postings(db, expected, events)
    delivered = 0
    while count := publisher.publish():
        delivered += count
    assert not db.execute("SELECT 1 FROM event_quarantine").fetchone()
    assert not db.execute("""SELECT 1 FROM outbox_events o FULL JOIN report_events r USING (event_id)
        WHERE o.delivered_at_sp IS NULL OR to_jsonb(o) - 'delivered_at_sp' IS DISTINCT FROM to_jsonb(r)""").fetchone()

    posted = _FUNDING
    snapshots = db.execute("""SELECT occurred_at_sp, payload FROM report_events
        WHERE event_name='ap_account_balance_snapshot' ORDER BY occurred_at_sp""")
    assert snapshots.rowcount == 90
    for offset, (at, payload) in enumerate(snapshots):
        day = _START + timedelta(days=offset)
        assert at == datetime.combine(day, time(23, 59), SP)
        posted -= debits[day]
        assert payload == {
            "snapshot_date_sp": day.isoformat(),
            "posted_balance_centavos": posted,
            "active_holds_centavos": 0,
            "available_balance_centavos": posted,
        }
        events.add((None, "ap_account_balance_snapshot", day.isoformat()))

    # Publication validates each payload against its source; also require every identity exactly once.
    assert delivered == len(events)
    assert set(
        db.execute("""SELECT company_id, batch_id, event_name, business_key,
            coalesce((payload->>'ledger_delta_centavos')::bigint, 0) FROM report_events""")
    ) == {(_COMPANY, bid, name, f"{_COMPANY}:{ref}", 0) for bid, name, ref in events}
    return delivered
