"""Deliver committed local observations without exporting restricted source data."""

import json
import re
from datetime import date, datetime

from psycopg.rows import dict_row

from .balances import balance
from .boletos import EXTENSIONS, MAX_BYTES
from .calendar import SP
from .db import connect

# Key components after the company prefix, then the complete allowed payload.
_EVENTS = {
    "ap_batch_created": ("batch_id", "batch_id week_start item_count requested_date"),
    "ap_batch_approved": (
        "batch_id authorized_terms_hash",
        "batch_id approval_rule approver_user_id total_centavos authorized_terms_hash",
    ),
    "ap_batch_dispatched": (
        "batch_idempotency_key",
        "batch_id batch_idempotency_key item_count total_centavos effective_settlement_date",
    ),
    "ap_batch_completed": (
        "batch_id",
        "batch_id status paid_count failed_count paid_centavos",
    ),
    "ap_dashboard_viewed": ("event_id", "user_role active_tab pending_count"),
    "ap_payment_draft_started": ("draft_id", "draft_id entry_channel source"),
    "ap_bill_uploaded": (
        "cost_event_id",
        "draft_id cost_event_id file_ext file_size_bytes extraction_status ocr_cogs_centavos",
    ),
    "ap_bill_validation_rejected": (
        "draft_id boundary event_id",
        "draft_id bill_type rejection_code boundary",
    ),
    "ap_registry_quote_fetched": (
        "cost_event_id",
        (
            "draft_id bill_id cost_event_id principal_centavos fine_centavos interest_centavos "
            "requested_date effective_settlement_date cutoff_rolled quote_cogs_centavos"
        ),
    ),
    "ap_payment_submitted": (
        "payment_id",
        (
            "draft_id payment_id bill_id rail principal_centavos amount_centavos requested_date "
            "effective_settlement_date is_scheduled approval_rule"
        ),
    ),
    "ap_approval_policy_updated": (
        "audit_id",
        "changed_by_user_id old_rule new_rule approver_user_id reassigned_payment_id",
    ),
    "ap_payment_approved": (
        "payment_id",
        "payment_id approver_user_id approval_latency_ms",
    ),
    "ap_payment_rejected": (
        "payment_id",
        "payment_id approver_user_id rejection_reason",
    ),
    "ap_payment_execution_attempted": (
        "attempt_id",
        (
            "attempt_id payment_id bill_id idempotency_key cost_event_id rail attempt_number "
            "pix_entitlement_verified_at_dispatch requested_date effective_settlement_date clearing_cogs_centavos"
        ),
    ),
    "ap_payment_timeout_observed": (
        "attempt_id",
        "attempt_id payment_id bill_id attempt_number idempotency_key",
    ),
    "ap_payment_settled": (
        "attempt_id",
        "attempt_id payment_id bill_id attempt_number rail principal_centavos amount_centavos settled_at_sp",
    ),
    "ap_payment_failed": (
        "attempt_id",
        "attempt_id payment_id bill_id attempt_number rail rejection_code external_paid_from",
    ),
    "ap_payment_reversed": (
        "reversal_entry_id",
        "payment_id bill_id reversal_entry_id amount_centavos reversal_reason",
    ),
    "ap_reconciliation_logged": (
        "log_id",
        "attempt_id payment_id idempotency_key registry_quote_centavos status ledger_delta_centavos",
    ),
    "ap_account_balance_snapshot": (
        "snapshot_date_sp",
        "posted_balance_centavos active_holds_centavos available_balance_centavos snapshot_date_sp",
    ),
}
_ENUMS = {
    "user_role": ("operator", "approver", "admin"),
    "active_tab": ("overview", "pending", "drafts"),
    "source": ("unselected",),
    "entry_channel": ("web",),
    "file_ext": (*EXTENSIONS, "unsupported"),
    "extraction_status": ("success", "failed"),
    "boundary": ("capture", "validation"),
    "rail": ("boleto",),
    "rejection_reason": ("INCORRECT_AMOUNT", "WRONG_PAYEE", "DUPLICATE", "OTHER"),
    "reversal_reason": ("PROVIDER_REVERSAL",),
}
_VALIDATION = {
    "invalid": "INVALID_PAYMENT_CODE",
    "pix": "PIX_RAIL_DISABLED",
    "utility_bill": "UNSUPPORTED_UTILITY_BILL",
}
_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_REFERENCE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")


def _field(key, value, payload):
    if key in _ENUMS:
        return value in _ENUMS[key]
    if key.endswith("_centavos"):
        return (type(value) is int and -(2**63) <= value < 2**63) or (
            key.endswith("_cogs_centavos") and value is None
        )
    if key.endswith("_count") or key in (
        "file_size_bytes",
        "approval_latency_ms",
        "attempt_number",
    ):
        # A refused upload may report a known content length above the read cap.
        if type(value) is not int or not 0 <= value < 2**63:
            return False
        if key == "file_size_bytes" and payload.get("extraction_status") == "success":
            return value <= MAX_BYTES
        if key == "attempt_number":
            return 1 <= value < 2**31
        return True
    if key in ("cutoff_rolled", "is_scheduled", "file_size_is_lower_bound"):
        return type(value) is bool
    if key == "pix_entitlement_verified_at_dispatch":
        return value is False
    if key.endswith("_rule"):
        return value in ("none", "one_approver")
    if key == "external_paid_from":
        return value == (
            "other_bank"
            if payload["rejection_code"] == "ALREADY_PAID_ELSEWHERE"
            else None
        )
    if key == "reassigned_payment_id" and value is None:
        return True
    if (
        key == "approver_user_id"
        and payload.get("approval_rule", payload.get("new_rule")) == "none"
    ):
        return value is None
    if not isinstance(value, str):
        return False
    if key.endswith("_user_id") or key in ("bill_id", "company_id"):
        return bool(
            _UUID.fullmatch(value)
            or (_REFERENCE.fullmatch(value) and not re.search(r"[0-9]{6}", value))
        )
    if key.endswith("_id"):
        return bool(_UUID.fullmatch(value))
    if key.endswith(("_key", "_hash")):
        return bool(re.fullmatch(r"[a-f0-9]{64}", value))
    if key == "status":
        if "batch_id" in payload:
            return value in ("SETTLED", "PARTIALLY_SETTLED", "FAILED")
        return value in (
            "CLAIM_ACQUIRED",
            "DISPATCH_STARTED",
            "UNKNOWN_TIMEOUT",
            "CONFIRMED_PAID",
            "DEFINITIVE_FAILED",
            "REVERSED",
        )
    if key == "bill_type":
        return value in _VALIDATION
    if key == "rejection_code":
        if "bill_type" in payload:
            return value == _VALIDATION.get(str(payload["bill_type"]))
        return value in (
            "EXPIRED_OR_CANCELED_BOLETO",
            "INVALID_PAYEE_DATA",
            "AMOUNT_CHANGED",
            "ALREADY_PAID_ELSEWHERE",
            "PROVIDER_INTERNAL_ERROR",
            # A local refusal also emits a failure after fencing the reservation.
            "DISPATCH_FENCED_UNSENT",
            "EXECUTION_PAUSED_BY_FLAG",
            "SCHEDULING_DISABLED",
            "BILL_RECONCILIATION_REQUIRED",
            "BILL_UNAVAILABLE",
            "CALENDAR_UNAVAILABLE",
            "DAILY_LIMIT_EXCEEDED",
            "INSUFFICIENT_BALANCE",
            "INVALID_APPROVER",
            "REQUESTER_INACTIVE",
            "SELF_APPROVAL",
            "DUE_CALENDAR_UNAVAILABLE",
            "LATE_TERMS_UNKNOWN",  # Pre-migration receipts can still await publication.
            "QUOTE_OUT_OF_RANGE",
            "REGISTRY_TIMEOUT",
            *_VALIDATION.values(),
        )
    try:
        if key == "settled_at_sp":
            stamp = datetime.fromisoformat(value)
            return (
                stamp.utcoffset() is not None
                and stamp.astimezone(SP).isoformat() == value
            )
        return (
            key
            in (
                "week_start",
                "requested_date",
                "effective_settlement_date",
                "snapshot_date_sp",
            )
            and date.fromisoformat(value).isoformat() == value
        )
    except (ValueError, OverflowError):
        return False


def _payment_decision(conn, event):
    # Members share the batch's receipt or rejection audit, not a payment-level one.
    name, batch = event["event_name"], event["batch_id"]
    args = {
        **event["payload"],
        "company": event["company_id"],
        "batch": batch,
        "target": None if batch else event["payload"]["payment_id"],
        "at": event["occurred_at_sp"],
    }
    if name == "ap_payment_submitted":
        sql = """SELECT 1 FROM payments p
            JOIN registry_quotes q ON q.quote_id=p.review_quote_id
            JOIN authorization_receipts r ON r.company_id=p.company_id
            WHERE p.company_id=%(company)s AND p.payment_id=%(payment_id)s
              AND p.batch_id IS NOT DISTINCT FROM %(batch)s AND p.submitted_at_sp=%(at)s
              AND p.draft_id=%(draft_id)s AND p.bill_id=%(bill_id)s AND p.rail=%(rail)s
              AND p.approval_rule_snapshot=%(approval_rule)s AND p.is_scheduled=%(is_scheduled)s
              AND p.requested_date=%(requested_date)s AND p.effective_settlement_date=%(effective_settlement_date)s
              AND p.amount_centavos=%(amount_centavos)s AND q.principal_centavos=%(principal_centavos)s
              AND r.action='submit' AND r.decided_at_sp=p.submitted_at_sp AND r.user_id=p.requester_user_id
              AND r.payment_id IS NOT DISTINCT FROM %(target)s AND r.batch_id IS NOT DISTINCT FROM %(batch)s"""
    elif name == "ap_payment_approved":
        sql = """SELECT 1 FROM payments p
            JOIN authorization_receipts r ON r.company_id=p.company_id
            WHERE p.company_id=%(company)s AND p.payment_id=%(payment_id)s
              AND p.batch_id IS NOT DISTINCT FROM %(batch)s AND p.approval_rule_snapshot='one_approver'
              AND p.approved_by_user_id=%(approver_user_id)s AND p.designated_approver_id=p.approved_by_user_id
              AND p.approved_at_sp=%(at)s AND p.authorized_at_sp=p.approved_at_sp
              AND floor(extract(epoch FROM p.approved_at_sp-p.submitted_at_sp)*1000)=%(approval_latency_ms)s
              AND r.action='approve' AND r.decided_at_sp=p.approved_at_sp AND r.user_id=p.approved_by_user_id
              AND r.payment_id IS NOT DISTINCT FROM %(target)s AND r.batch_id IS NOT DISTINCT FROM %(batch)s"""
    else:
        sql = """SELECT 1 FROM payments p
            JOIN boundary_audit_logs a ON a.company_id=p.company_id
            WHERE p.company_id=%(company)s AND p.payment_id=%(payment_id)s
              AND p.batch_id IS NOT DISTINCT FROM %(batch)s AND p.approval_rule_snapshot='one_approver'
              AND p.designated_approver_id=%(approver_user_id)s AND p.requester_user_id<>p.designated_approver_id
              AND p.status='REJECTED' AND p.rejection_code=%(rejection_reason)s AND p.submitted_at_sp<=%(at)s
              AND p.approved_by_user_id IS NULL AND p.authorized_at_sp IS NULL
              AND a.boundary='authorization' AND a.accepted AND a.decided_at_sp=%(at)s
              AND a.actor_user_id=p.designated_approver_id AND a.action=%(action)s
              AND a.payment_id IS NOT DISTINCT FROM %(target)s AND a.batch_id IS NOT DISTINCT FROM %(batch)s"""
        args["action"] = "batch_reject" if batch else "reject"
    return conn.execute(sql, args).fetchone() is not None


def _execution(conn, name, args):
    # The adapter accepts after DISPATCH_STARTED. Settlement and reversal can
    # share a timestamp, but each has its own observation and posting.
    sql = """SELECT 1 FROM payments p
        JOIN reconciliation_logs r USING (company_id, payment_id, bill_id, attempt_id, idempotency_key)
        JOIN adapter_acceptance a USING (company_id, idempotency_key)
        JOIN ledger_entries h ON h.company_id=p.company_id AND h.payment_id=p.payment_id
            AND h.entry_type='HOLD' AND h.amount_centavos=p.amount_centavos
        WHERE p.company_id=%(company)s AND p.payment_id=%(payment_id)s AND p.bill_id=%(bill_id)s
          AND p.batch_id IS NOT DISTINCT FROM %(batch)s
          AND a.dispatched_at_sp IS NOT DISTINCT FROM p.attempted_at_sp
          AND (r.registry_quote_centavos=p.amount_centavos OR r.rejection_code='AMOUNT_CHANGED')"""
    if name != "ap_payment_reversed":
        sql += (
            " AND r.attempt_id=%(attempt_id)s AND r.attempt_number=%(attempt_number)s"
        )
    if "rail" in args:
        sql += " AND p.rail=%(rail)s"
    if "idempotency_key" in args:
        sql += """ AND a.decision='ACCEPTED'
            AND encode(sha256(convert_to(p.idempotency_key,'UTF8')),'hex')=%(idempotency_key)s"""
    if name == "ap_payment_execution_attempted":
        sql += """ AND r.status='DISPATCH_STARTED' AND a.dispatched_at_sp=%(at)s
            AND r.attempt_id=%(cost_event_id)s AND p.requested_date=%(requested_date)s
            AND p.effective_settlement_date=%(effective_settlement_date)s
            AND p.pix_entitlement_verified_at_dispatch=%(pix_entitlement_verified_at_dispatch)s
            AND r.clearing_cogs_centavos IS NOT DISTINCT FROM %(clearing_cogs_centavos)s"""
    elif name == "ap_payment_timeout_observed":
        sql += """ AND r.status='UNKNOWN_TIMEOUT' AND r.provider_outcome='REGISTRY_TIMEOUT'
            AND r.created_at_sp=%(at)s AND a.mock_request->>'outcome'='REGISTRY_TIMEOUT'"""
    elif name == "ap_payment_reversed":
        sql += """ AND a.decision='ACCEPTED' AND r.status='REVERSED' AND r.provider_outcome='REVERSED'
            AND r.created_at_sp=%(at)s AND r.settled_at_sp=p.settled_at_sp AND p.amount_centavos=%(amount_centavos)s
            AND EXISTS (SELECT FROM ledger_entries l WHERE l.entry_id=%(reversal_entry_id)s
                AND l.company_id=p.company_id AND l.payment_id=p.payment_id AND l.entry_type='REVERSAL'
                AND l.amount_centavos=p.amount_centavos AND l.created_at_sp=r.created_at_sp)"""
    else:
        sql += """ AND r.created_at_sp=%(at)s AND r.hold_entry_id=h.entry_id AND EXISTS (
            SELECT FROM ledger_entries l WHERE l.company_id=p.company_id AND l.payment_id=p.payment_id
              AND l.amount_centavos=p.amount_centavos AND l.created_at_sp=r.created_at_sp
              AND l.entry_type=%(posting)s)"""
        if name == "ap_payment_settled":
            args["posting"] = "DEBIT"
            sql += """ AND a.decision='ACCEPTED' AND r.status='CONFIRMED_PAID' AND r.provider_outcome='PAID'
                AND r.settled_at_sp=p.settled_at_sp AND r.settled_at_sp=%(settled_at_sp)s
                AND r.principal_centavos=%(principal_centavos)s AND p.amount_centavos=%(amount_centavos)s"""
        else:
            args["posting"] = "RELEASE"
            sql += """ AND r.status='DEFINITIVE_FAILED' AND r.rejection_code=%(rejection_code)s AND (
                    (a.decision='ACCEPTED' AND r.provider_outcome='FAILED') OR
                    (a.decision='FENCED_UNSENT' AND a.decided_at_sp=r.created_at_sp
                     AND (r.provider_outcome IS NULL OR r.provider_outcome='FENCED_UNSENT')))"""
    return conn.execute(sql, args).fetchone() is not None


def _valid(conn, event):
    name, p = event["event_name"], event["payload"]
    company, batch = event["company_id"], event["batch_id"]
    if (
        not event["occurred_at_sp"]
        or name not in _EVENTS
        or not isinstance(p, dict)
        or not _field("company_id", company, p)
    ):
        return False
    key, fields = _EVENTS[name]
    if name == "ap_bill_uploaded" and "file_size_is_lower_bound" in p:
        fields += " file_size_is_lower_bound"
    if p.keys() != set(fields.split()) or not all(
        _field(k, v, p) for k, v in p.items()
    ):
        return False
    if batch is not None and not _UUID.fullmatch(batch):
        return False
    ref = event["business_key"].removeprefix(company + ":")
    if key in ("audit_id", "log_id"):
        if not _UUID.fullmatch(ref):
            return False
    else:
        ref = ":".join(
            str(event["event_id"]) if k == "event_id" else p[k] for k in key.split()
        )
    if event["business_key"] != f"{company}:{ref}":
        return False

    # Bind immutable observations by source row, never by status or payment alone.
    at = event["occurred_at_sp"].astimezone(SP)
    args = {**p, "company": company, "batch": batch, "at": at}
    if key == "audit_id":
        return (
            conn.execute(
                """SELECT 1 FROM approval_policy_audit_logs WHERE company_id=%s AND audit_id=%s
               AND reassigned_batch_id IS NOT DISTINCT FROM %s AND changed_at_sp=%s
               AND changed_by_user_id=%s AND old_rule=%s AND new_rule=%s
               AND new_approver_id IS NOT DISTINCT FROM %s AND reassigned_payment_id IS NOT DISTINCT FROM %s""",
                (
                    company,
                    ref,
                    batch,
                    event["occurred_at_sp"],
                    p["changed_by_user_id"],
                    p["old_rule"],
                    p["new_rule"],
                    p["approver_user_id"],
                    p["reassigned_payment_id"],
                ),
            ).fetchone()
            is not None
        )
    if key == "log_id":
        # Later postings can share the observation's timestamp. Include only
        # the entries due at that stage, plus strictly earlier discrepancies.
        return (
            conn.execute(
                """SELECT 1 FROM reconciliation_logs r JOIN payments p USING (company_id,payment_id)
                   WHERE r.company_id=%(company)s AND r.log_id=%(ref)s AND r.created_at_sp=%(at)s
                     AND r.batch_id IS NOT DISTINCT FROM %(batch)s AND r.payment_id=%(payment_id)s
                     AND r.attempt_id=%(attempt_id)s AND r.status=%(status)s
                     AND r.registry_quote_centavos=%(registry_quote_centavos)s
                     AND encode(sha256(convert_to(r.idempotency_key,'UTF8')),'hex')=%(idempotency_key)s
                     AND %(ledger_delta_centavos)s=(
                         SELECT sum(abs(CASE WHEN e.due THEN p.amount_centavos::numeric ELSE 0 END
                                        - coalesce(l.amount_centavos,0)))
                         FROM (VALUES ('HOLD',true), ('DEBIT',r.status IN ('CONFIRMED_PAID','REVERSED')),
                             ('RELEASE',r.status='DEFINITIVE_FAILED'), ('REVERSAL',r.status='REVERSED')) e(kind,due)
                         LEFT JOIN ledger_entries l ON l.company_id=r.company_id AND l.payment_id=r.payment_id
                             AND l.entry_type=e.kind AND l.created_at_sp<=r.created_at_sp
                         WHERE e.due OR l.created_at_sp<r.created_at_sp)""",
                {**args, "ref": ref},
            ).fetchone()
            is not None
        )
    if name == "ap_registry_quote_fetched":
        return (
            conn.execute(
                """SELECT 1 FROM registry_quotes q
                   JOIN boundary_audit_logs a ON a.company_id=q.company_id AND a.audit_id=q.quote_id::text
                   LEFT JOIN payments p ON p.company_id=q.company_id AND p.payment_id=q.payment_id
                   WHERE q.company_id=%(company)s AND q.quote_id=%(cost_event_id)s AND q.bill_id=%(bill_id)s
                     AND q.batch_id IS NOT DISTINCT FROM %(batch)s AND coalesce(q.draft_id,p.draft_id)=%(draft_id)s
                     AND a.action='quote' AND a.accepted AND a.decided_at_sp=q.quoted_at_sp
                     AND a.batch_id IS NOT DISTINCT FROM q.batch_id AND a.requested_date=q.requested_date
                     AND a.effective_settlement_date=q.settlement_date
                     AND q.quoted_at_sp=%(at)s AND q.rejection_code IS NULL
                     AND q.requested_date=%(requested_date)s AND q.settlement_date=%(effective_settlement_date)s
                     AND (q.settlement_date<>q.requested_date)=%(cutoff_rolled)s
                     AND q.principal_centavos=%(principal_centavos)s AND q.fine_centavos=%(fine_centavos)s
                     AND q.interest_centavos=%(interest_centavos)s
                     AND q.quote_cogs_centavos IS NOT DISTINCT FROM %(quote_cogs_centavos)s""",
                args,
            ).fetchone()
            is not None
        )
    if name in ("ap_payment_submitted", "ap_payment_approved", "ap_payment_rejected"):
        return _payment_decision(conn, event)
    if "payment_id" in p:
        return _execution(conn, name, args)
    if batch != p.get("batch_id"):
        return False
    if name == "ap_account_balance_snapshot":
        return (
            (at.hour, at.minute) == (23, 59)
            and p["snapshot_date_sp"] == at.date().isoformat()
            and p == {"snapshot_date_sp": ref, **balance(conn, company, as_of=at)}
        )
    if name == "ap_bill_uploaded":
        return p["ocr_cogs_centavos"] is None
    if name == "ap_batch_created":
        return (
            conn.execute(
                """SELECT 1 FROM payment_batches WHERE company_id=%(company)s AND batch_id=%(batch)s
                   AND week_start=%(week_start)s AND requested_date=%(requested_date)s AND item_count=%(item_count)s""",
                args,
            ).fetchone()
            is not None
        )
    if name == "ap_batch_completed":
        return (
            conn.execute(
                """SELECT 1 FROM payment_batches WHERE company_id=%(company)s AND batch_id=%(batch)s
                   AND completed_at_sp=%(at)s AND status=%(status)s AND paid_count=%(paid_count)s
                   AND failed_count=%(failed_count)s AND paid_centavos=%(paid_centavos)s""",
                args,
            ).fetchone()
            is not None
        )
    if name == "ap_batch_dispatched":
        return (
            conn.execute(
                """SELECT 1 FROM payment_batches WHERE company_id=%(company)s AND batch_id=%(batch)s
                   AND dispatched_at_sp=%(at)s AND effective_settlement_date=%(effective_settlement_date)s
                   AND item_count=%(item_count)s AND total_centavos=%(total_centavos)s
                   AND encode(sha256(convert_to(batch_idempotency_key,'UTF8')),'hex')=%(batch_idempotency_key)s""",
                args,
            ).fetchone()
            is not None
        )
    if name == "ap_batch_approved":
        return (
            conn.execute(
                """SELECT 1 FROM payment_batches b
                   JOIN authorization_receipts r USING (company_id,batch_id)
                   WHERE b.company_id=%(company)s AND b.batch_id=%(batch_id)s
                     AND b.authorized_terms_hash=%(authorized_terms_hash)s AND b.total_centavos=%(total_centavos)s
                     AND b.approval_rule_snapshot=%(approval_rule)s AND b.submitted_at_sp<=%(at)s
                     AND b.designated_approver_id IS NOT DISTINCT FROM %(approver_user_id)s
                     AND b.approved_by_user_id IS NOT DISTINCT FROM %(approver_user_id)s
                     AND r.decided_at_sp=%(at)s AND (
                       (b.approval_rule_snapshot='none' AND b.approved_at_sp IS NULL
                        AND r.action='submit' AND r.user_id=b.requester_user_id AND b.submitted_at_sp=%(at)s)
                       OR (b.approval_rule_snapshot='one_approver' AND b.approved_at_sp=%(at)s
                           AND r.action='approve' AND r.user_id=b.approved_by_user_id))""",
                args,
            ).fetchone()
            is not None
        )
    return True


def _consume(conn, event):
    event_id = event["event_id"]
    try:
        event["payload"] = json.loads(event["payload"])
    except (ValueError, RecursionError, OverflowError):
        valid = False
    else:
        valid = _valid(conn, event)
    if not valid:
        reason = "INVALID_EVENT"
    else:
        inserted = conn.execute(
            """INSERT INTO report_events
               SELECT event_id, company_id, batch_id, event_name, business_key, occurred_at_sp, payload
               FROM outbox_events WHERE event_id=%s ON CONFLICT DO NOTHING""",
            (event_id,),
        )
        if inserted.rowcount:
            return
        # Both identities must agree, including when a business replay has a new UUID.
        if conn.execute(
            """SELECT bool_and((r.company_id,r.batch_id,r.event_name,r.business_key,r.occurred_at_sp,r.payload)
                   IS NOT DISTINCT FROM (o.company_id,o.batch_id,o.event_name,o.business_key,o.occurred_at_sp,o.payload))
               FROM outbox_events o JOIN report_events r ON r.event_id=o.event_id OR
                 (r.company_id,r.event_name,r.business_key)=(o.company_id,o.event_name,o.business_key)
               WHERE o.event_id=%s""",
            (event_id,),
        ).fetchone()[0]:
            return
        reason = "CONFLICT"
    conn.execute(
        "INSERT INTO event_quarantine VALUES (%s,%s) ON CONFLICT DO NOTHING",
        (event_id, reason),
    )


def publish(dsn=None, *, limit=100) -> int:
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    with connect(dsn) as source, source.cursor(row_factory=dict_row) as rows:
        # Leave a day at either UTC edge for session and São Paulo offsets.
        rows.execute(
            """SELECT event_id, company_id, batch_id, event_name, business_key, payload::text,
                      CASE WHEN occurred_at_sp >= timestamptz '0001-01-02 00:00:00+00'
                             AND occurred_at_sp < timestamptz '9999-12-31 00:00:00+00'
                           THEN occurred_at_sp END AS occurred_at_sp
               FROM outbox_events o WHERE delivered_at_sp IS NULL
               ORDER BY o.occurred_at_sp,event_id LIMIT %s FOR UPDATE SKIP LOCKED""",
            (limit,),
        )
        if not rows.rowcount:
            return 0
        # Consumer commit must survive a publisher crash before acknowledgment.
        ids = []
        with connect(dsn) as consumer:
            for event in rows:
                _consume(consumer, event)
                ids.append(event["event_id"])
        return source.execute(
            "UPDATE outbox_events SET delivered_at_sp=clock_timestamp() WHERE event_id=ANY(%s)",
            (ids,),
        ).rowcount
