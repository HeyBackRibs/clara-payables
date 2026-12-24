"""Single-boleto handoff. No database lock spans a registry request."""

from datetime import datetime
from urllib.parse import quote

from . import authorization, balances, batches, reservation, settlement
from .capture import _audit
from .db import connect, lock_flags
from .decisions import DecisionError, decision_time, execution_denial
from .schedule_rules import in_slot


def lock(conn, company, pid, *, batch_id=None):
    execution_enabled, schedule_enabled = lock_flags(conn, company)
    batch = batches.lock_batch(conn, company, batch_id) if batch_id else None
    p = authorization.payment(conn, company, pid, batch_id=batch_id)
    p["batch"] = batch
    p["execution_enabled"] = execution_enabled
    p["schedule_enabled"] = schedule_enabled
    return p


def audit(conn, p, action, now, error=None, **dates):
    _audit(
        conn,
        p["company_id"],
        p["approved_by_user_id"] or p["requester_user_id"],
        p["draft_id"],
        action,
        p["rail"],
        p["payment_id"],
        error,
        at=now,
        requested=p["requested"],
        batch_id=p["batch_id"],
        **dates,
    )


def result(p):
    response = {"payment_id": p["payment_id"], "status": p["display_status"]}
    if p["rejection_code"]:
        response["rejection_code"] = p["rejection_code"]
    return response


def fence(conn, p, now, reason, changed_quote=None, *, available=None):
    # Compete with acceptance on the same durable key. Absence alone proves nothing.
    inserted = conn.execute(
        """INSERT INTO adapter_acceptance (company_id, idempotency_key, decision, decided_at_sp)
           VALUES (%s, %s, 'FENCED_UNSENT', %s) ON CONFLICT DO NOTHING""",
        (p["company_id"], p["idempotency_key"], now),
    )
    if not inserted.rowcount:
        return result(p)
    return settlement.resolve(
        conn, p, now, reason, quote=changed_quote, available=available
    )


def _stop_reason(p):
    if p["batch"] and p["batch"]["authorization_invalidated_at_sp"]:
        return "AMOUNT_CHANGED"
    path = "member" if p["batch_id"] else "individual"
    if p["is_scheduled"]:
        path = "retry" if p["is_noon_retry"] else "schedule"
    return execution_denial(
        path, p["execution_enabled"], p["schedule_enabled"], paused=p["schedule_paused"]
    )


def _stop_batch(conn, batch, now, reason):
    company, bid = batch["company_id"], batch["batch_id"]
    if reason == "AMOUNT_CHANGED":
        conn.execute(
            """UPDATE payment_batches SET authorization_invalidated_at_sp=%s
               WHERE company_id=%s AND batch_id=%s AND authorization_invalidated_at_sp IS NULL""",
            (now, company, bid),
        )
        # Their original failure already released the hold.
        conn.execute(
            """UPDATE payments SET status='FAILED' WHERE company_id=%s AND batch_id=%s
               AND status='RETRY_SCHEDULED'""",
            (company, bid),
        )
    # Still compete on the adapter key, even for a live DISPATCHING owner.
    remaining = conn.execute(
        """SELECT payment_id FROM payments WHERE company_id=%s AND batch_id=%s
           AND dispatch_state IN ('RESERVED_UNSENT','DISPATCHING')
           AND attempted_at_sp IS NULL ORDER BY bill_id""",
        (company, bid),
    )
    if not remaining.rowcount:
        return
    # The company lock protects the running balance throughout the sweep.
    available = balances.balance(conn, company)["available_balance_centavos"]
    for (pid,) in remaining:
        member = authorization.payment(conn, company, pid, batch_id=bid)
        audit(conn, member, "dispatch", now, reason, effective=member["settlement"])
        if fence(conn, member, now, reason, available=available)["status"] == "FAILED":
            available += member["amount_centavos"]


def finish(conn, p, now, outcome):
    batch = p["batch"]
    if not batch or batch["status"] != "PROCESSING":
        return
    reason = "AMOUNT_CHANGED" if outcome == "AMOUNT_CHANGED" else _stop_reason(p)
    if reason:
        _stop_batch(conn, batch, now, reason)
    settlement.complete_batch(conn, batch, now)


def committed_payload(p):
    # Reconcile the original instruction even if the live bill changed after handoff.
    if p["batch_id"] and p["canonical_payment_code"] != p["reviewed_code"]:
        return {**p, "canonical_payment_code": p["reviewed_code"]}
    return p


def _outside_slot(p, now):
    return p["is_scheduled"] and not in_slot(now, p["settlement"], p["is_noon_retry"])


def _check_time(conn, p, action, bill, now, dates):
    expired = now >= p["dispatch_lease_expires_at_sp"]
    # Batch rollover invalidates every member, even when this owner's lease also expired.
    if not expired or p["batch_id"]:
        authorization.check_terms(conn, p, action, bill, now, dates)
    if expired or _outside_slot(p, now):
        raise DecisionError("DISPATCH_FENCED_UNSENT")


def check(conn, p, action):
    """Run after locking the live owner's reservation, again at adapter acceptance."""
    dates = {"effective": p["settlement"]}
    changed = None
    try:
        batch = p["batch"]
        reason = _stop_reason(p)
        if reason:
            raise DecisionError(reason)
        if batch:
            # Freeze the calendar for every unsent sibling before validating the batch.
            conn.execute("LOCK TABLE public.provider_calendar IN SHARE MODE")
        if batch and (
            batch["status"] != "PROCESSING"
            or not batches.valid_binding(conn, batch, before_send=True)
        ):
            raise DecisionError("AMOUNT_CHANGED")
        if (
            not p["authorized_at_sp"]
            or p["scheduled"] != p["is_scheduled"]
            or p["requested"] != p["requested_date"]
            or p["settlement"] != p["effective_settlement_date"]
            or not p["review_quote_id"]
            or (
                p["rule"] == "one_approver"
                and p["approved_by_user_id"] != p["approver"]
            )
            or p["quote_error"]
            or p["reviewed_code"] != p["canonical_payment_code"]
            or p["payload_hash"] != reservation.fingerprint(p)
        ):
            raise DecisionError("AMOUNT_CHANGED")
        bill = authorization.eligible_bill(conn, p)
        # Our own HOLD is already included in the balance and daily usage.
        reservation.funds(conn, p["company_id"], 0, p["settlement"])
        now = decision_time()
        _check_time(conn, p, action, bill, now, dates)
        fresh = authorization.requote(
            conn,
            p,
            bill,
            p["approved_by_user_id"] or p["requester_user_id"],
            now,
            dates["version"],
        )
        if not authorization.matching_quote(p, fresh):
            changed = fresh
            raise DecisionError("AMOUNT_CHANGED")
        # Quote persistence can wait on locks. Neither the lease nor the cutoff stops.
        now = decision_time()
        _check_time(conn, p, action, bill, now, dates)
    except DecisionError as exc:
        now = decision_time()
        reason = str(exc)
        if reason == "TERMS_CHANGED" or (
            batch
            and reason
            in (
                "BILL_RECONCILIATION_REQUIRED",
                "DUE_CALENDAR_UNAVAILABLE",
                "QUOTE_OUT_OF_RANGE",
            )
        ):
            reason = "AMOUNT_CHANGED"
        audit(conn, p, action, now, reason, **dates)
        stopped = fence(conn, p, now, reason, changed)
        finish(conn, p, now, reason)
        return None, stopped
    return now, dates


def start(conn, company, claim, *, batch_id=None):
    p = lock(conn, company, claim.payment_id, batch_id=batch_id)
    if (
        p["dispatch_state"] != "RESERVED_UNSENT"
        or p["dispatch_owner_id"] != claim.owner
    ):
        return None, result(p)
    now, decision = check(conn, p, "dispatch")
    if now is None:
        return None, decision
    updated = conn.execute(
        """UPDATE payments SET dispatch_state='DISPATCHING'
           WHERE company_id=%s AND payment_id=%s AND dispatch_state='RESERVED_UNSENT'
             AND dispatch_owner_id=%s AND dispatch_lease_expires_at_sp > %s""",
        (company, claim.payment_id, claim.owner, now),
    )
    if not updated.rowcount:
        return None, result(p)
    audit(conn, p, "dispatch", now, **decision)
    settlement.observe(conn, p, now, "DISPATCH_STARTED")
    return reservation.payload(p), None


def _apply(conn, company, pid, key, response, batch_id):
    p = lock(conn, company, pid, batch_id=batch_id)
    if p["idempotency_key"] != key:
        return result(p)
    now = decision_time()
    resolved = _record(conn, p, key, response, now)
    finish(conn, p, now, resolved.get("rejection_code"))
    return resolved


def _record(conn, p, key, response, now):
    if p["status"] not in ("PROCESSING", "PAID"):
        return result(p)
    company = p["company_id"]
    decision = conn.execute(
        """SELECT decision, mock_request FROM adapter_acceptance
           WHERE company_id=%s AND idempotency_key=%s""",
        (company, key),
    ).fetchone()
    if not decision:
        dates = {"effective": p["settlement"]}
        reason = _stop_reason(p)
        if not reason:
            if now < p["dispatch_lease_expires_at_sp"] and not _outside_slot(p, now):
                return result(p)
            reason = "DISPATCH_FENCED_UNSENT"
            if p["batch"]:
                try:
                    batches.check_calendar(conn, p["batch"], now, dates)
                except DecisionError as exc:
                    reason = str(exc)
        audit(conn, p, "dispatch", now, reason, **dates)
        return fence(conn, p, now, reason)
    if decision[0] != "ACCEPTED" or response.status_code == 404:
        return result(p)
    body = response.get_json(silent=True) or {}
    original = committed_payload(p)
    if (
        decision[1].get("payload") != reservation.payload(original)
        or p["payload_hash"] != reservation.fingerprint(original)
        or (response.status_code == 200 and body.get("idempotency_key") != key)
    ):
        audit(
            conn,
            p,
            "reconcile",
            now,
            "IDEMPOTENCY_PAYLOAD_CONFLICT",
            effective=p["settlement"],
        )
        return result(p)
    if response.status_code == 504:
        outcome = "REGISTRY_TIMEOUT"
    elif response.status_code != 200:
        outcome = "AMBIGUOUS_PROVIDER_ERROR"
    else:
        outcome = body.get("rejection_code") or body["status"]
    if p["status"] == "PAID":
        if not body.get("reversed"):
            return result(p)
        return settlement.resolve(conn, p, now, "REVERSED")
    settled = (
        datetime.fromisoformat(body["settled_at_sp"]) if outcome == "PAID" else None
    )
    resolved = settlement.resolve(conn, p, now, outcome, settled=settled)
    if settled and body.get("reversed"):
        p["settled_at_sp"] = settled
        return settlement.resolve(conn, p, now, "REVERSED")
    return resolved


def send(dsn, registry, company, claim, *, batch_id=None):
    with connect(dsn) as conn:
        payload, stopped = start(conn, company, claim, batch_id=batch_id)
    if stopped:
        return stopped
    response = registry.post(
        "/mock-registry/boletos/pay",
        json=payload,
        headers={"X-Dispatch-Owner": claim.owner},
    )
    with connect(dsn) as conn:
        return _apply(
            conn,
            company,
            claim.payment_id,
            payload["idempotency_key"],
            response,
            batch_id,
        )


def reconcile(dsn, registry, company, pid, key, *, batch_id=None):
    response = registry.get(f"/mock-registry/boletos/status/{quote(key, safe='')}")
    with connect(dsn) as conn:
        conn.execute("SET LOCAL lock_timeout='2s'")
        return _apply(conn, company, pid, key, response, batch_id)
