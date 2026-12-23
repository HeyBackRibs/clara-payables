"""Single-boleto handoff. No database lock spans a registry request."""

from datetime import datetime
from urllib.parse import quote

from . import authorization, reservation, settlement
from .capture import _audit
from .db import connect, lock_flags
from .decisions import DecisionError, decision_time


def lock(conn, company, pid):
    execution_enabled, _ = lock_flags(conn, company)
    p = authorization.payment(conn, company, pid)
    p["execution_enabled"] = execution_enabled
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
        **dates,
    )


def result(p):
    response = {"payment_id": p["payment_id"], "status": p["display_status"]}
    if p["rejection_code"]:
        response["rejection_code"] = p["rejection_code"]
    return response


def fence(conn, p, now, reason, changed_quote=None):
    # Compete with acceptance on the same durable key. Absence alone proves nothing.
    inserted = conn.execute(
        """INSERT INTO adapter_acceptance (company_id, idempotency_key, decision, decided_at_sp)
           VALUES (%s, %s, 'FENCED_UNSENT', %s) ON CONFLICT DO NOTHING""",
        (p["company_id"], p["idempotency_key"], now),
    )
    if not inserted.rowcount:
        return result(p)
    return settlement.resolve(conn, p, now, reason, quote=changed_quote)


def check(conn, p, action):
    """Run after locking the live owner's reservation, again at adapter acceptance."""
    dates = {"effective": p["settlement"]}
    changed = None
    try:
        if not p["execution_enabled"]:
            raise DecisionError("EXECUTION_PAUSED_BY_FLAG")
        if (
            not p["authorized_at_sp"]
            or p["scheduled"]
            or p["quote_error"]
            or p["reviewed_code"] != p["canonical_payment_code"]
            or p["payload_hash"] != reservation.fingerprint(p)
        ):
            raise DecisionError("AMOUNT_CHANGED")
        bill = authorization.eligible_bill(conn, p)
        # Our own HOLD is already included in the balance and daily usage.
        reservation.funds(conn, p["company_id"], 0, p["settlement"])
        now = decision_time()
        if now >= p["dispatch_lease_expires_at_sp"]:
            raise DecisionError("DISPATCH_FENCED_UNSENT")
        authorization.check_terms(conn, p, action, bill, now, dates)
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
        if now >= p["dispatch_lease_expires_at_sp"]:
            raise DecisionError("DISPATCH_FENCED_UNSENT")
        authorization.check_terms(conn, p, action, bill, now, dates)
    except DecisionError as exc:
        now = decision_time()
        reason = "AMOUNT_CHANGED" if str(exc) == "TERMS_CHANGED" else str(exc)
        audit(conn, p, action, now, reason, **dates)
        return None, fence(conn, p, now, reason, changed)
    return now, dates


def start(conn, company, claim):
    p = lock(conn, company, claim.payment_id)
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


def _apply(conn, company, pid, key, response):
    p = lock(conn, company, pid)
    if p["status"] not in ("PROCESSING", "PAID") or p["idempotency_key"] != key:
        return result(p)
    now = decision_time()
    decision = conn.execute(
        """SELECT decision, mock_request FROM adapter_acceptance
           WHERE company_id=%s AND idempotency_key=%s""",
        (company, key),
    ).fetchone()
    if not decision:
        if not p["execution_enabled"] or now >= p["dispatch_lease_expires_at_sp"]:
            reason = (
                "DISPATCH_FENCED_UNSENT"
                if p["execution_enabled"]
                else "EXECUTION_PAUSED_BY_FLAG"
            )
            audit(conn, p, "dispatch", now, reason, effective=p["settlement"])
            return fence(conn, p, now, reason)
        return result(p)
    if decision[0] != "ACCEPTED" or response.status_code == 404:
        return result(p)
    body = response.get_json(silent=True) or {}
    if (
        decision[1].get("payload") != reservation.payload(p)
        or p["payload_hash"] != reservation.fingerprint(p)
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


def send(dsn, registry, company, claim):
    with connect(dsn) as conn:
        payload, stopped = start(conn, company, claim)
    if stopped:
        return stopped
    response = registry.post(
        "/mock-registry/boletos/pay",
        json=payload,
        headers={"X-Dispatch-Owner": claim.owner},
    )
    with connect(dsn) as conn:
        return _apply(
            conn, company, claim.payment_id, payload["idempotency_key"], response
        )


def reconcile(dsn, registry, company, pid, key):
    response = registry.get(f"/mock-registry/boletos/status/{quote(key, safe='')}")
    with connect(dsn) as conn:
        return _apply(conn, company, pid, key, response)
