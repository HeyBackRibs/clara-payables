"""Run one São Paulo scheduling pass. The web request only records consent."""

from datetime import datetime
from uuid import uuid4

import psycopg

from . import authorization, batches, dispatch, reservation, settlement
from .adapter import local_registry
from .calendar import SP
from .db import connect, lock_flags
from .decisions import PAUSED, DecisionError, decision_time, execution_denial
from .schedule_rules import in_slot

COMPANY = "clara-demo"


def _check(conn, p, now, noon, audit):
    if (
        not p["is_scheduled"]
        or not p["scheduled"]
        or p["is_noon_retry"]
        or p["quote_error"]
        or p["reviewed_code"] != p["canonical_payment_code"]
        or p["requested"] != p["requested_date"]
        or p["settlement"] != p["effective_settlement_date"]
        or not p["authorized_at_sp"]
        or p["authorized_at_sp"] > now
        or p["rule"] not in ("none", "one_approver")
        or (
            p["rule"] == "one_approver"
            and (not p["approved_at_sp"] or p["approved_by_user_id"] != p["approver"])
        )
    ):
        raise DecisionError("AMOUNT_CHANGED")
    if noon:
        if (
            p["dispatch_state"] != "TERMINAL"
            or p["rejection_code"] != "PROVIDER_INTERNAL_ERROR"
            or not p["attempted_at_sp"]
            or not in_slot(p["attempted_at_sp"], p["settlement"])
            or not conn.execute(
                """SELECT 1 FROM reconciliation_logs r JOIN ledger_entries l USING(company_id,payment_id)
                 WHERE r.company_id=%s AND r.payment_id=%s AND r.attempt_id=%s AND r.idempotency_key=%s
                   AND r.status='DEFINITIVE_FAILED' AND r.provider_outcome='FAILED'
                   AND r.rejection_code='PROVIDER_INTERNAL_ERROR' AND l.entry_type='RELEASE' AND l.amount_centavos=%s""",
                (
                    COMPANY,
                    p["payment_id"],
                    p["attempt_id"],
                    p["idempotency_key"],
                    p["amount_centavos"],
                ),
            ).fetchone()
        ):
            raise DecisionError("PAYMENT_RESERVED")
    else:
        authorization.require_unreserved(conn, p)
    bill = authorization.eligible_bill(conn, p)
    authorization.check_terms(
        conn, p, "retry" if noon else "schedule", bill, now, audit
    )
    quote = authorization.requote(
        conn,
        p,
        bill,
        p["approved_by_user_id"] or p["requester_user_id"],
        now,
        audit["version"],
    )
    if not authorization.matching_quote(p, quote):
        raise DecisionError("AMOUNT_CHANGED")
    return bill


def _replace(conn, p, bill, now, version):
    # Transfer the unique live slot under the company and bill locks. The old
    # attempt's release is immutable and must not be repeated.
    old = p["payment_id"]
    child = {
        **p,
        "payment_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "old": old,
    }
    child["payload_hash"] = reservation.fingerprint(child)
    conn.execute(
        "UPDATE payments SET status='FAILED' WHERE company_id=%s AND payment_id=%s AND status='RETRY_SCHEDULED'",
        (COMPANY, old),
    )
    conn.execute(
        """INSERT INTO payments(company_id,payment_id,bill_id,batch_id,draft_id,supersedes_payment_id,
          idempotency_key,payload_hash,requester_user_id,approval_rule_snapshot,designated_approver_id,
          approved_by_user_id,submitted_at_sp,approved_at_sp,authorized_terms_hash,authorized_at_sp,
          requested_date,effective_settlement_date,amount_centavos,rail,entry_channel,is_scheduled,
          is_noon_retry,status,review_quote_id)
        SELECT company_id,%(payment_id)s,bill_id,batch_id,draft_id,payment_id,%(idempotency_key)s,%(payload_hash)s,
          requester_user_id,approval_rule_snapshot,designated_approver_id,approved_by_user_id,submitted_at_sp,
          approved_at_sp,authorized_terms_hash,authorized_at_sp,requested_date,effective_settlement_date,
          amount_centavos,rail,entry_channel,true,true,'PROCESSING',CASE WHEN batch_id IS NOT NULL THEN review_quote_id END
        FROM payments WHERE company_id=%(company_id)s AND payment_id=%(old)s""",
        child,
    )
    if not p["batch_id"]:
        # A standalone quote belongs to exactly one payment. Never weaken its FK.
        quote = authorization.requote(
            conn,
            child,
            bill,
            p["approved_by_user_id"] or p["requester_user_id"],
            now,
            version,
        )
        if not authorization.matching_quote(p, quote):
            raise DecisionError("AMOUNT_CHANGED")
        conn.execute(
            "UPDATE payments SET review_quote_id=%s WHERE company_id=%s AND payment_id=%s",
            (quote["quote_id"], COMPANY, child["payment_id"]),
        )
    return authorization.payment(
        conn, COMPANY, child["payment_id"], batch_id=p["batch_id"]
    )


def _deny(conn, members, batch, now, noon, reason, audit):
    if reason in (
        "TERMS_CHANGED",
        "BILL_RECONCILIATION_REQUIRED",
        "QUOTE_OUT_OF_RANGE",
        "DUE_CALENDAR_UNAVAILABLE",
    ):
        reason = "AMOUNT_CHANGED"
    if batch and reason == "AMOUNT_CHANGED":
        conn.execute(
            """UPDATE payment_batches SET authorization_invalidated_at_sp=%s WHERE company_id=%s AND batch_id=%s
               AND authorization_invalidated_at_sp IS NULL""",
            (now, COMPANY, batch["batch_id"]),
        )
    for p in members:
        dispatch.audit(conn, p, "retry" if noon else "schedule", now, reason, **audit)
        if noon:
            conn.execute(
                "UPDATE payments SET status='FAILED' WHERE company_id=%s AND payment_id=%s AND status='RETRY_SCHEDULED'",
                (COMPANY, p["payment_id"]),
            )
        else:
            conn.execute(
                "UPDATE payments SET schedule_paused=true,rejection_code=%s WHERE company_id=%s AND payment_id=%s AND status='SCHEDULED'",
                (reason, COMPANY, p["payment_id"]),
            )
    if noon and batch:
        settlement.complete_batch(conn, batch, now)


def _reserve(conn, pid, bid, noon):
    enabled, scheduling = lock_flags(conn, COMPANY)
    batch = batches.lock_batch(conn, COMPANY, bid) if bid else None
    if batch:
        if (
            batch["status"] != ("PROCESSING" if noon else "SCHEDULED")
            or not batch["is_scheduled"]
        ):
            return []
        ids = [
            row[0]
            for row in conn.execute(
                "SELECT payment_id FROM payments WHERE company_id=%s AND batch_id=%s AND status=%s ORDER BY bill_id",
                (COMPANY, bid, "RETRY_SCHEDULED" if noon else "SCHEDULED"),
            )
        ]
    else:
        ids = [pid]
    members = [authorization.payment(conn, COMPANY, mid, batch_id=bid) for mid in ids]
    if not members or any(
        p["status"] != ("RETRY_SCHEDULED" if noon else "SCHEDULED") for p in members
    ):
        return []
    now = decision_time()
    day = members[0]["settlement"]
    action = "retry" if noon else "schedule"
    denied = execution_denial(
        action, enabled, scheduling, paused=any(p["schedule_paused"] for p in members)
    )
    if denied:
        if denied == PAUSED:
            for member in members:
                dispatch.audit(conn, member, action, now, denied, effective=day)
        return []
    audit = {"effective": day}
    try:
        if not in_slot(now, day, noon):
            raise DecisionError("SCHEDULE_WINDOW_MISSED")
        if batch and (
            batch["authorization_invalidated_at_sp"]
            or not batches.valid_binding(conn, batch)
            or (not noon and len(members) != batch["item_count"])
        ):
            raise DecisionError("AMOUNT_CHANGED")
        bills = [_check(conn, p, now, noon, audit) for p in members]
        total = sum(p["amount_centavos"] for p in members)
        if batch and not noon and total != batch["total_centavos"]:
            raise DecisionError("AMOUNT_CHANGED")
        available = reservation.funds(conn, COMPANY, total, day)
        # Locks and quote persistence can cross the authorized calendar or clock window.
        now = decision_time()
        if not in_slot(now, day, noon):
            raise DecisionError("SCHEDULE_WINDOW_MISSED")
        for p, bill in zip(members, bills, strict=True):
            authorization.check_terms(
                conn, p, "retry" if noon else "schedule", bill, now, audit
            )
        with conn.transaction():
            if noon:
                targets = [
                    _replace(conn, p, bill, now, audit["version"])
                    for p, bill in zip(members, bills, strict=True)
                ]
            else:
                targets = members
            for p in targets:
                dispatch.audit(conn, p, "retry" if noon else "schedule", now, **audit)
            if batch and not noon:
                return batches.release(conn, batch, targets, now, available)
            claims = []
            for p in targets:
                claims.append(reservation.claim(conn, p, now, available))
                available -= p["amount_centavos"]
            return claims
    except DecisionError as exc:
        _deny(conn, members, batch, decision_time(), noon, str(exc), audit)
        return []


def run_due(dsn=None, *, clock=None):
    """Schedule externally every minute. Missed windows never become catch-up sends."""
    registry = local_registry(dsn, COMPANY, clock or (lambda: datetime.now(SP)))
    with registry.application.app_context():
        now = decision_time()
        with connect(dsn) as conn:
            work = conn.execute(
                """SELECT DISTINCT CASE WHEN p.batch_id IS NULL THEN p.payment_id END AS pid,
                p.batch_id, p.status='RETRY_SCHEDULED' AS noon
                FROM payments p LEFT JOIN payment_batches b USING(company_id,batch_id)
                WHERE p.company_id=%s AND p.is_scheduled AND p.rail='boleto'
                  AND (NOT p.schedule_paused OR NOT EXISTS (
                     SELECT FROM global_flags g CROSS JOIN companies c WHERE c.company_id=p.company_id
                     AND g.ap_payment_execution_enabled AND c.ap_payment_execution_enabled))
                  AND p.review_quote_id IS NOT NULL AND p.authorized_at_sp IS NOT NULL
                  AND (p.batch_id IS NULL OR b.request_id IS NOT NULL)
                  AND p.status IN ('SCHEDULED','RETRY_SCHEDULED') AND NOT p.is_noon_retry
                  AND (p.effective_settlement_date<%s OR (p.effective_settlement_date=%s
                   AND %s>=CASE WHEN p.status='SCHEDULED' THEN 8 ELSE 12 END))
                ORDER BY noon,p.batch_id,pid""",
                (COMPANY, now.date(), now.date(), now.hour),
            ).fetchall()
        failures = 0
        for pid, bid, noon in work:
            try:
                with connect(dsn) as conn:
                    conn.execute("SET LOCAL lock_timeout='3s'")
                    claims = _reserve(conn, pid, bid, noon)
                for claim in claims:
                    dispatch.send(dsn, registry, COMPANY, claim, batch_id=bid)
            except psycopg.Error:
                # Leave any committed claim to original-key recovery, never a resend.
                failures += 1
        if failures:
            raise psycopg.OperationalError(
                "Scheduling failed. Reconcile outstanding payments."
            )
