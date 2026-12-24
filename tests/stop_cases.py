"""Committed source observations for isolated stop drills, never controller inputs."""

from datetime import timedelta
from uuid import uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from payables import (
    authorization,
    balances,
    boletos,
    calendar,
    capture,
    dispatch,
    registry,
    reservation,
    settlement,
)

COMPANY = "clara-demo"


def _code(index):
    fields = ("000900000", "0000000000", f"{1000000000 + index:010d}")
    prefix = "".join(field + str(boletos._field_digit(field)) for field in fields)
    suffix = "00000000000001"  # No fixed date, one centavo.
    digit = boletos._general_digit(prefix + "0" + suffix)
    return boletos.canonical(f"{prefix}{digit}{suffix}")


def _payment(db, index, attempt, at, fault):
    bid = f"drill-{index}"
    pid = f"{bid}-{attempt}"
    day = at.date()
    effective, version = calendar.resolve(db, day, at)
    if attempt == 1:
        code = _code(index)
        db.execute(
            """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
                   canonical_payment_code, due_date, amount_centavos, fine_centavos,
                   daily_interest_centavos, payee_document, payee_name, late_terms_verified)
               VALUES ('clara-demo',%s,'boleto','typed',%s,%s,%s,1,0,0,'00000000000002','Demo',true)""",
            (bid, code, code, day),
        )
        if fault:
            db.execute(
                "INSERT INTO safety_faults (company_id,bill_id) VALUES ('clara-demo',%s)",
                (bid,),
            )
    with db.cursor(row_factory=dict_row) as cur:
        bill = cur.execute(
            "SELECT * FROM bills WHERE company_id='clara-demo' AND bill_id=%s", (bid,)
        ).fetchone()
    terms = authorization.terms_hash(bid, bill["payee_document"], 1, effective)
    db.execute(
        """INSERT INTO payments (company_id, payment_id, bill_id, supersedes_payment_id,
               requester_user_id, idempotency_key, payload_hash, amount_centavos, rail,
               entry_channel, status, requested_date, effective_settlement_date)
           VALUES ('clara-demo',%s,%s,%s,'demo-001',%s,%s,1,'boleto','web','DRAFT',%s,%s)""",
        (
            pid,
            bid,
            f"{bid}-{attempt - 1}" if attempt > 1 else None,
            str(uuid4()),
            terms,
            day,
            effective,
        ),
    )
    quote = registry.quote(
        db, COMPANY, {"bill": bill, "payment_id": pid}, day, effective, False, at
    )
    db.execute(
        """UPDATE payments SET review_quote_id=%s, authorized_terms_hash=%s,
               approval_rule_snapshot='one_approver', designated_approver_id='demo-002',
               approved_by_user_id='demo-002', submitted_at_sp=%s, approved_at_sp=%s,
               authorized_at_sp=%s WHERE payment_id=%s""",
        (quote["quote_id"], terms, at, at, at, pid),
    )
    p = authorization.payment(db, COMPANY, pid)
    capture._audit(
        db,
        COMPANY,
        "demo-001",
        None,
        "quote",
        "boleto",
        pid,
        None,
        quote_id=str(quote["quote_id"]),
        at=at,
        requested=day,
        effective=effective,
        version=version,
    )
    capture._audit(
        db,
        COMPANY,
        "demo-001",
        None,
        "submit",
        "boleto",
        pid,
        None,
        at=at,
        requested=day,
        effective=effective,
        version=version,
    )
    dispatch.audit(db, p, "approve", at, effective=effective, version=version)
    reservation.claim(db, p, at, reservation.funds(db, COMPANY, 1, effective))
    for action in ("reserve", "dispatch"):
        dispatch.audit(db, p, action, at, effective=effective, version=version)
    db.execute(
        "UPDATE payments SET dispatch_state='DISPATCHING' WHERE payment_id=%s", (pid,)
    )
    p["dispatch_state"] = "DISPATCHING"
    return p, version


def send(db, index, at, outcome="PAID", *, attempt=1, fault=False, incident=None):
    """Record a synthetic adapter handoff and use the ordinary posting machinery."""
    at = at.astimezone(calendar.SP)
    p, version = _payment(db, index, attempt, at, fault)
    payload = reservation.payload(p)
    effective = p["settlement"]
    if incident == "duplicate":
        # Bills and claims are unique. The second handoff misroutes to the first code.
        payload["canonical_payment_code"] = _code(index - 1)
    elif incident == "cutoff":
        effective, _ = calendar.resolve(db, at.date() + timedelta(days=1), at)
        payload["settlement_date"] = effective.isoformat()
    db.execute(
        """INSERT INTO adapter_acceptance (idempotency_key, company_id, decision,
               decided_at_sp, dispatched_at_sp, mock_request)
           VALUES (%s,'clara-demo','ACCEPTED',%s,%s,%s)""",
        (p["idempotency_key"], at, at, Jsonb({"payload": payload, "outcome": outcome})),
    )
    if incident == "unauthorized":
        # Snapshot a disabled handoff without changing either live flag.
        db.execute(
            """INSERT INTO boundary_audit_logs (audit_id, company_id, payment_id, boundary,
                   decided_at_sp, rail_classification, accepted, action, requested_date,
                   effective_settlement_date, calendar_version, ap_payment_execution_enabled,
                   ap_pix_rail_enabled, ap_scheduled_payments_enabled, actor_user_id)
               VALUES (%s,'clara-demo',%s,'execution',%s,'boleto',true,'pay',%s,%s,%s,
                       false,false,false,'demo-002')""",
            (str(uuid4()), p["payment_id"], at, p["requested"], effective, version),
        )
    else:
        dispatch.audit(db, p, "pay", at, effective=effective, version=version)
    db.execute(
        "UPDATE payments SET attempted_at_sp=%s WHERE payment_id=%s",
        (at, p["payment_id"]),
    )
    settlement.attempted(db, p, at)
    settled = at if outcome == "PAID" else None
    result = settlement.resolve(db, p, at, outcome, settled=settled)
    p.update(result, attempted_at_sp=at, settled_at_sp=settled)
    p["dispatch_state"] = (
        "DISPATCH_SENT_UNKNOWN" if p["status"] == "PROCESSING" else "TERMINAL"
    )
    return p


def inject(db, reason, at):
    if reason == "rate":
        for i in range(20):
            outcome = "PAID" if i < 17 else "INVALID_PAYEE_DATA"
            send(db, i, at - timedelta(seconds=19 - i), outcome)
    elif reason in ("utility", "batch_pix"):
        action, rail = (
            ("save", "utility_bill") if reason == "utility" else ("batch_review", "pix")
        )
        capture._audit(db, COMPANY, "demo-001", None, action, rail, None, None, at=at)
    elif reason in ("unauthorized", "cutoff"):
        send(db, 0, at, "INVALID_PAYEE_DATA", fault=True, incident=reason)
    elif reason == "duplicate":
        p = send(db, 0, at - timedelta(seconds=2), fault=True)
        reversed_at = at - timedelta(seconds=1)
        db.execute(
            """INSERT INTO mock_payment_updates (idempotency_key, outcome, recorded_at_sp)
               VALUES (%s,'REVERSED',%s)""",
            (p["idempotency_key"], reversed_at),
        )
        settlement.resolve(db, p, reversed_at, "REVERSED")
        send(db, 1, at, fault=True, incident=reason)
    elif reason == "ledger":
        p = send(db, 0, at - timedelta(seconds=1), fault=True)
        # An extra credit without a corresponding reversal observation.
        available = balances.balance(db, COMPANY)["available_balance_centavos"]
        db.execute(
            """INSERT INTO ledger_entries (entry_id, company_id, payment_id, entry_type,
                   amount_centavos, available_balance_after_centavos, created_at_sp)
               VALUES (%s,'clara-demo',%s,'REVERSAL',1,%s,%s)""",
            (str(uuid4()), p["payment_id"], available + 1, at),
        )
    else:
        raise ValueError(reason)
    db.commit()
