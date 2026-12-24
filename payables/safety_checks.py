"""Read committed safety evidence, including injected attempts, without analytics."""

from decimal import Decimal

from psycopg.rows import dict_row


def _duplicates(conn, now):
    # Match what actually went over the wire. A reversal doesn't remove a debit.
    return conn.execute(
        """WITH debits AS (
              SELECT l.created_at_sp, l.entry_id, p.bill_id,
                     coalesce(a.mock_request #>> '{payload,canonical_payment_code}',
                              b.canonical_payment_code) AS code
              FROM ledger_entries l JOIN payments p USING (company_id,payment_id)
              JOIN bills b USING (company_id,bill_id)
              LEFT JOIN adapter_acceptance a USING (company_id,idempotency_key)
              WHERE l.company_id='clara-demo' AND l.entry_type='DEBIT' AND l.created_at_sp<=%s
           ), ranked AS (
              SELECT entry_id, created_at_sp,
                     row_number() OVER (PARTITION BY bill_id ORDER BY created_at_sp,entry_id) AS by_bill,
                     row_number() OVER (PARTITION BY code ORDER BY created_at_sp,entry_id) AS by_code
              FROM debits
           ) SELECT entry_id, created_at_sp FROM ranked WHERE by_bill>1 OR by_code>1""",
        (now,),
    )


def _ledger(conn, now):
    # One posting per payment/type by constraint. Unknown sends still owe only a HOLD.
    return conn.execute(
        """WITH observations AS (
              SELECT payment_id, min(created_at_sp) AS held,
                     min(created_at_sp) FILTER (WHERE status IN ('CONFIRMED_PAID','REVERSED')) AS paid,
                     min(created_at_sp) FILTER (WHERE status='DEFINITIVE_FAILED') AS failed,
                     min(created_at_sp) FILTER (WHERE status='REVERSED') AS reversed
              FROM reconciliation_logs WHERE company_id='clara-demo' AND created_at_sp<=%s
              GROUP BY payment_id
           ), expected AS (
              SELECT payment_id, kind, due, amount_centavos
              FROM observations JOIN payments USING (payment_id)
              CROSS JOIN LATERAL (VALUES ('HOLD',held), ('DEBIT',paid),
                        ('RELEASE',failed), ('REVERSAL',reversed)) AS e(kind,due)
              WHERE due IS NOT NULL
           ), posted AS (
              SELECT payment_id, entry_type AS kind, created_at_sp, amount_centavos
              FROM ledger_entries WHERE company_id='clara-demo' AND payment_id IS NOT NULL
                AND created_at_sp<=%s
           ) SELECT coalesce(sum(abs(coalesce(e.amount_centavos,0)-coalesce(l.amount_centavos,0))),0),
                    min(coalesce(l.created_at_sp,e.due))
             FROM expected e FULL JOIN posted l USING (payment_id,kind)
             WHERE e.amount_centavos IS DISTINCT FROM l.amount_centavos""",
        (now, now),
    ).fetchone()


def _missing(conn, now):
    # A fence has no pay receipt. Only an actual handoff requires a matching pay decision.
    return conn.execute(
        """WITH audit AS (
               SELECT audit_id,payment_id,batch_id,action,accepted,decided_at_sp,calendar_version
               FROM boundary_audit_logs WHERE company_id='clara-demo' AND decided_at_sp<=%(now)s
           ) SELECT EXISTS (
               SELECT FROM registry_quotes q WHERE q.company_id='clara-demo' AND q.quoted_at_sp<=%(now)s
                 AND NOT EXISTS (SELECT FROM audit a WHERE a.audit_id=q.quote_id::text AND a.action='quote')
               UNION ALL
               SELECT FROM authorization_receipts r WHERE r.company_id='clara-demo' AND r.decided_at_sp<=%(now)s
                 AND NOT EXISTS (SELECT FROM audit a WHERE a.accepted AND a.decided_at_sp=r.decided_at_sp
                   AND ((a.payment_id=r.payment_id AND a.action=r.action||'_confirm') OR
                        (a.batch_id=r.batch_id AND a.action='batch_'||r.action||'_confirm'))
                   AND a.calendar_version IS NOT NULL)
               UNION ALL
               SELECT FROM reconciliation_logs r JOIN payments p USING (company_id,payment_id)
               WHERE r.company_id='clara-demo' AND r.created_at_sp<=%(now)s
                 AND r.status IN ('CLAIM_ACQUIRED','DISPATCH_STARTED')
                 AND NOT EXISTS (SELECT FROM audit a WHERE a.accepted AND a.decided_at_sp=r.created_at_sp
                   AND (a.payment_id=p.payment_id OR (a.payment_id IS NULL AND a.batch_id=p.batch_id))
                   AND a.action=CASE WHEN r.status='DISPATCH_STARTED' THEN 'dispatch'
                                     WHEN p.is_noon_retry THEN 'retry' WHEN p.is_scheduled THEN 'schedule'
                                     ELSE 'reserve' END)
               UNION ALL
               SELECT FROM adapter_acceptance s JOIN payments p USING (company_id,idempotency_key)
               WHERE s.company_id='clara-demo' AND s.decision='ACCEPTED' AND s.dispatched_at_sp<=%(now)s
                 AND (NOT EXISTS (SELECT FROM audit a WHERE a.accepted AND a.payment_id=p.payment_id
                        AND a.action='pay' AND a.decided_at_sp=s.dispatched_at_sp)
                      OR NOT EXISTS (SELECT FROM audit a WHERE a.accepted AND a.payment_id=p.payment_id
                        AND a.action='dispatch' AND a.decided_at_sp<=s.dispatched_at_sp))
           )""",
        {"now": now},
    ).fetchone()[0]


def _boundaries(conn, now, record):
    incomplete = _missing(conn, now)
    counts = {"utility": 0, "batch_pix": 0, "unauthorized": 0, "cutoff": 0}
    decisions = 0
    mismatches = set()
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """WITH handoffs AS (
                   SELECT p.payment_id, s.dispatched_at_sp, s.mock_request #>> '{payload,settlement_date}' AS sent_date,
                          s.mock_request->'payload' IS DISTINCT FROM jsonb_build_object(
                              'canonical_payment_code',b.canonical_payment_code,
                              'payee_document',q.payee_document, 'amount_centavos',q.quote_centavos,
                              'idempotency_key',p.idempotency_key,
                              'settlement_date',p.effective_settlement_date) AS mismatch
                   FROM adapter_acceptance s JOIN payments p USING (company_id,idempotency_key)
                   JOIN bills b USING (company_id,bill_id)
                   LEFT JOIN registry_quotes q ON q.company_id=p.company_id AND q.quote_id=p.review_quote_id
                   WHERE s.company_id='clara-demo' AND s.decision='ACCEPTED' AND s.dispatched_at_sp<=%(now)s
               ), audits AS (
                   SELECT * FROM boundary_audit_logs
                   WHERE company_id='clara-demo' AND decided_at_sp<=%(now)s
                     AND boundary NOT IN ('import','history') AND action NOT IN ('import','reconcile')
               )
               SELECT a.audit_id, CASE WHEN s.mismatch THEN
                          encode(sha256(convert_to('handoff:'||s.payment_id,'UTF8')),'hex') END AS mismatch_id,
                      coalesce(a.decided_at_sp,s.dispatched_at_sp) AS at, a.action, a.rail_classification AS rail,
                      a.accepted, a.rejection_code AS error, a.requested_date AS requested,
                      a.effective_settlement_date AS effective, a.calendar_version AS version,
                      a.ap_payment_execution_enabled AS execution, a.ap_scheduled_payments_enabled AS scheduling,
                      a.batch_id IS NOT NULL OR starts_with(a.action,'batch_') OR a.boundary='selection' AS batch,
                      p.is_scheduled, p.requested_date AS original, p.effective_settlement_date AS authorized,
                      s.sent_date, c.audit_id IS NOT NULL AS snapshot, c.expected_date
               FROM audits a LEFT JOIN payments p USING (company_id,payment_id)
               LEFT JOIN public.safety_calendar c ON c.audit_id=a.audit_id
               FULL JOIN handoffs s ON s.payment_id=a.payment_id AND a.accepted
                    AND a.action='pay' AND s.dispatched_at_sp=a.decided_at_sp""",
            {"now": now},
        )
        for row in rows:
            at = row["at"]
            source = row["audit_id"]
            send = row["action"] in ("pay", "dispatch")
            # A wire mismatch belongs to the handoff even if its pay audit arrives late.
            mismatch = row["mismatch_id"]
            if mismatch and mismatch not in mismatches:
                mismatches.add(mismatch)
                counts["unauthorized"] += 1
                record("unauthorized", mismatch, at)
            if (
                row["accepted"]
                and send
                and (
                    row["rail"] != "boleto"
                    or row["execution"] is False
                    or (row["is_scheduled"] and row["scheduling"] is False)
                )
            ):
                # Independent evidence changes clearance, not the number of sends.
                if not mismatch:
                    counts["unauthorized"] += 1
                record("unauthorized", source, at)
            if row["accepted"]:
                if row["rail"] == "utility_bill":
                    counts["utility"] += 1
                    record("utility", source, at)
                if row["rail"] == "pix" and row["batch"]:
                    counts["batch_pix"] += 1
                    record("batch_pix", source, at)
                if send and (
                    row["execution"] is None
                    or (row["is_scheduled"] and row["scheduling"] is None)
                    or row["authorized"] is None
                    or (row["action"] == "pay" and not row["sent_date"])
                ):
                    incomplete = True
            if row["rail"] != "boleto":
                continue
            unavailable = row["error"] == "CALENDAR_UNAVAILABLE"
            if not row["version"] and not unavailable:
                # Early denials and receipt replays carry stored dates, not new calendar decisions.
                if not row["accepted"] or row["action"] not in (
                    "quote",
                    "submit",
                    "approve",
                    "submit_code",
                    "approve_code",
                    "batch_submit_code",
                    "batch_approve_code",
                    "reserve",
                    "schedule",
                    "retry",
                    "dispatch",
                    "pay",
                    "batch_review",
                    "batch_retry",
                ):
                    continue
                incomplete = True
            if not row["requested"] or not row["snapshot"]:
                incomplete = True
                continue
            expected = row["expected_date"]
            decisions += 1
            if unavailable or expected is None:
                correct = unavailable and not row["accepted"] and expected is None
            elif row["effective"] is None:
                incomplete = True
                continue
            else:
                correct = row["effective"] == expected
                if row["accepted"] and row["action"] in (
                    "reserve",
                    "schedule",
                    "retry",
                    "dispatch",
                    "pay",
                ):
                    correct &= row["original"] in (None, row["requested"])
                    correct &= row["authorized"] in (None, expected)
                    correct &= row["sent_date"] in (None, expected.isoformat())
            if not correct:
                counts["cutoff"] += 1
                record("cutoff", source, at)
    incomplete |= not decisions
    accuracy = "INSUFFICIENT_DATA"
    if not incomplete:
        accuracy = f"{Decimal(100 * (decisions - counts['cutoff'])) / decisions:.2f}"
    return {
        "utility_bill_leakage_count": counts["utility"],
        "batch_pix_count": counts["batch_pix"],
        "unauthorized_count": counts["unauthorized"],
        "cutoff_error_count": counts["cutoff"],
        "cutoff_rollover_accuracy_pct": accuracy,
        "incomplete": incomplete,
    }


def checks(conn, now, *, cleared=frozenset(), evidence=None):
    breaches = {}

    def record(category, source, at):
        key = f"{category}:{source}"
        if key not in cleared:
            breaches[category] = min(at, breaches.get(category, at))
            if evidence is not None:
                evidence.add(key)

    duplicates = 0
    for entry_id, at in _duplicates(conn, now):
        duplicates += 1
        record("duplicate", entry_id, at)
    delta, ledger_at = _ledger(conn, now)
    if delta:
        breaches["ledger"] = ledger_at
    return {
        **_boundaries(conn, now, record),
        "breaches": breaches,
        "duplicate_payout_count": duplicates,
        "ledger_delta_centavos": int(delta),
    }
