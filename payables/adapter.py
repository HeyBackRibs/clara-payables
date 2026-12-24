"""Private in-process HTTP mock. The browser cannot mint a dispatch or an outcome."""

from datetime import datetime

from flask import Flask, request
from psycopg.types.json import Jsonb
from werkzeug.test import Client

from . import boletos, dispatch, reservation, settlement
from .calendar import SP
from .db import connect
from .decisions import decision_time


def reversed_keys(conn, company):
    """Local provider notifications only identify keys; confirm via status."""
    return [
        key
        for (key,) in conn.execute(
            """SELECT u.idempotency_key FROM mock_payment_updates u
           JOIN payments p USING (idempotency_key)
           WHERE p.company_id=%s AND p.status='PAID' AND u.outcome='REVERSED'""",
            (company,),
        )
    ]


def _status(conn, company, key):
    row = conn.execute(
        """SELECT a.decision, a.dispatched_at_sp, a.mock_request->>'outcome',
                  u.outcome, r.outcome IS NOT NULL, p.effective_settlement_date
           FROM adapter_acceptance a
           JOIN payments p USING (company_id, idempotency_key)
           LEFT JOIN mock_payment_updates u ON u.idempotency_key=a.idempotency_key AND u.outcome <> 'REVERSED'
           LEFT JOIN mock_payment_updates r ON r.idempotency_key=a.idempotency_key AND r.outcome = 'REVERSED'
           WHERE a.company_id=%s AND a.idempotency_key=%s""",
        (company, key),
    ).fetchone()
    if not row:
        return {"error": "NO_RECEIPT"}, 404
    decision, dispatched, outcome, update, reversed_payment, effective = row
    if decision == "FENCED_UNSENT":
        return {"error": "DISPATCH_FENCED_UNSENT"}, 409
    if outcome in ("PROCESSING", "REGISTRY_TIMEOUT", "AMBIGUOUS_PROVIDER_ERROR"):
        outcome = update or outcome
    if outcome == "REGISTRY_TIMEOUT":
        return "", 504
    if outcome == "AMBIGUOUS_PROVIDER_ERROR":
        return {"error": "PROVIDER_INTERNAL_ERROR"}, 502
    if outcome == "PAID":
        # A rolled Pay Now can be accepted today but cannot settle before its quoted date.
        settled = max(dispatched, datetime.combine(effective, datetime.min.time(), SP))
        if decision_time() < settled:
            return {"idempotency_key": key, "status": "PROCESSING"}
        return {
            "idempotency_key": key,
            "status": "PAID",
            "settled_at_sp": settled.isoformat(),
            "reversed": reversed_payment,
        }
    if outcome == "PROCESSING":
        return {"idempotency_key": key, "status": outcome}
    return {"idempotency_key": key, "status": "FAILED", "rejection_code": outcome}


def _pay(conn, company, data, owner):
    key = data.get("idempotency_key")
    row = conn.execute(
        "SELECT payment_id, batch_id FROM payments WHERE company_id=%s AND idempotency_key=%s",
        (company, key),
    ).fetchone()
    if not row:
        return {"error": "PAYMENT_NOT_FOUND"}, 404
    p = dispatch.lock(conn, company, row[0], batch_id=row[1])
    original = dispatch.committed_payload(p)
    try:
        boletos.canonical(
            data.get("canonical_payment_code"), data.get("rail", "boleto")
        )
    except ValueError as exc:
        error = str(exc)
    else:
        error = None
        if (
            not p["review_quote_id"]
            or type(data.get("amount_centavos")) is not int
            or data != reservation.payload(original)
            or p["payload_hash"] != reservation.fingerprint(original)
        ):
            error = "IDEMPOTENCY_PAYLOAD_CONFLICT"
        elif not owner or owner != p["dispatch_owner_id"]:
            error = "DISPATCH_NOT_OWNED"
    if error:
        dispatch.audit(
            conn, p, "pay", decision_time(), error, effective=p["settlement"]
        )
        return {"error": error}, 409
    if p["dispatch_state"] != "DISPATCHING" or p["attempted_at_sp"]:
        return _status(conn, company, key)
    fault = conn.execute(
        "SELECT outcome FROM mock_payment_outcomes WHERE company_id=%s AND bill_id=%s",
        (company, p["bill_id"]),
    ).fetchone()
    mock = {"payload": data, "outcome": fault[0] if fault else "PAID"}
    # Acquire the insert's table lock before taking the final decision timestamp.
    conn.execute("LOCK TABLE adapter_acceptance IN ROW EXCLUSIVE MODE")
    now, decision = dispatch.check(conn, p, "pay")
    if now is None:
        return {"error": "DISPATCH_FENCED_UNSENT"}, 409
    accepted = conn.execute(
        """INSERT INTO adapter_acceptance (idempotency_key, company_id, decision, decided_at_sp,
                  dispatched_at_sp, mock_request) VALUES (%s,%s,'ACCEPTED',%s,%s,%s)
           ON CONFLICT DO NOTHING""",
        (key, company, now, now, Jsonb(mock)),
    )
    if accepted.rowcount:
        dispatch.audit(conn, p, "pay", now, **decision)
        conn.execute(
            "UPDATE payments SET attempted_at_sp=%s WHERE company_id=%s AND payment_id=%s",
            (now, company, p["payment_id"]),
        )
        settlement.attempted(conn, p, now)
        if p["batch_id"] and mock["outcome"] == "AMOUNT_CHANGED":
            # A lost HTTP reply must not leave the next member authorized.
            settlement.resolve(conn, p, now, "AMOUNT_CHANGED")
            dispatch.finish(conn, p, now, "AMOUNT_CHANGED")
    return _status(conn, company, key)


def local_registry(dsn, company, clock):
    # A separate WSGI app keeps the two registry routes off the public Flask server.
    mock = Flask(__name__, static_folder=None)
    mock.config.update(QUOTE_CLOCK=clock, PROPAGATE_EXCEPTIONS=True)

    @mock.post("/mock-registry/boletos/pay")
    def pay():
        data = request.get_json()
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("idempotency_key"), str)
            or "\x00" in data["idempotency_key"]
        ):
            return {"error": "INVALID_FORM"}, 400
        with connect(dsn) as conn:
            return _pay(conn, company, data, request.headers.get("X-Dispatch-Owner"))

    @mock.get("/mock-registry/boletos/status/<key>")
    def status(key):
        with connect(dsn) as conn:
            return _status(conn, company, key)

    return Client(mock, use_cookies=False)
