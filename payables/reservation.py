import json
from datetime import timedelta
from hashlib import sha256
from typing import NamedTuple
from uuid import uuid4

from . import balances, settlement
from .decisions import DecisionError


class Claim(NamedTuple):
    payment_id: str
    owner: str


def payload(p):
    return {
        "canonical_payment_code": p["canonical_payment_code"],
        "payee_document": p["payee_document"],
        "settlement_date": p["settlement"].isoformat(),
        "amount_centavos": p["total"],
        "idempotency_key": p["idempotency_key"],
    }


def fingerprint(p):
    binding = [p["company_id"], p["payment_id"], p["authorized_terms_hash"], payload(p)]
    if p.get("batch_id") is not None:
        binding.append(p["batch_id"])
    return sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()


def funds(conn, company, amount, settlement):
    available = balances.balance(conn, company)["available_balance_centavos"]
    if amount > available:
        raise DecisionError("INSUFFICIENT_BALANCE")
    (remaining,) = conn.execute(
        """SELECT daily_limit_centavos - coalesce((
               SELECT sum(l.amount_centavos)
               FROM public.ledger_entries l JOIN public.payments p USING (company_id, payment_id)
               WHERE p.company_id = c.company_id AND p.effective_settlement_date = %s
                 AND (l.entry_type = 'DEBIT' OR (l.entry_type = 'HOLD' AND NOT EXISTS (
                     SELECT FROM public.ledger_entries r WHERE r.payment_id = l.payment_id
                       AND r.entry_type IN ('DEBIT', 'RELEASE')
                 )))
           ), 0) FROM public.companies c WHERE company_id = %s""",
        (settlement, company),
    ).fetchone()
    if amount > remaining:
        raise DecisionError("DAILY_LIMIT_EXCEEDED")
    return available


def claim(conn, p, now, available):
    owner = str(uuid4())
    (number,) = conn.execute(
        """SELECT 1 + count(*) FROM reconciliation_logs
           WHERE company_id=%s AND bill_id=%s AND status='CLAIM_ACQUIRED'""",
        (p["company_id"], p["bill_id"]),
    ).fetchone()
    p.update(
        attempt_number=number,
        payload_hash=fingerprint(p),
        status="PROCESSING",
        attempt_id=str(uuid4()),
        dispatch_state="RESERVED_UNSENT",
        dispatch_owner_id=owner,
        dispatch_lease_expires_at_sp=now + timedelta(seconds=30),
    )
    conn.execute(
        """UPDATE public.payments SET status = %(status)s, attempt_id = %(attempt_id)s,
                  payload_hash = %(payload_hash)s,
                  dispatch_state = %(dispatch_state)s, dispatch_owner_id = %(dispatch_owner_id)s,
                  dispatch_lease_expires_at_sp = %(dispatch_lease_expires_at_sp)s
           WHERE company_id = %(company_id)s AND payment_id = %(payment_id)s""",
        p,
    )
    amount = p["amount_centavos"]
    conn.execute(
        """INSERT INTO public.ledger_entries (entry_id, company_id, payment_id, entry_type,
                  amount_centavos, available_balance_after_centavos, created_at_sp)
           VALUES (%s, %s, %s, 'HOLD', %s, %s, %s)""",
        (
            str(uuid4()),
            p["company_id"],
            p["payment_id"],
            amount,
            available - amount,
            now,
        ),
    )
    settlement.observe(conn, p, now, "CLAIM_ACQUIRED")
    return Claim(p["payment_id"], owner)
