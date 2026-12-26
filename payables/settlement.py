"""Post outcomes under the caller's company, bill and payment locks."""

from hashlib import sha256
from uuid import uuid4

from psycopg import sql

from .balances import balance
from .calendar import SP
from .capture import _event
from .schedule_rules import eligible_retry


def _attempt(p):
    return {
        "attempt_id": p["attempt_id"],
        "attempt_number": p["attempt_number"],
        "payment_id": p["payment_id"],
        "bill_id": p["bill_id"],
    }


def _key(p):
    return sha256(p["idempotency_key"].encode()).hexdigest()


def attempted(conn, p, now):
    _event(
        conn,
        p["company_id"],
        "ap_payment_execution_attempted",
        {
            **_attempt(p),
            "idempotency_key": _key(p),
            "cost_event_id": p["attempt_id"],
            "rail": p["rail"],
            "pix_entitlement_verified_at_dispatch": p[
                "pix_entitlement_verified_at_dispatch"
            ],
            "requested_date": p["requested"].isoformat(),
            "effective_settlement_date": p["settlement"].isoformat(),
            "clearing_cogs_centavos": None,
        },
        p["attempt_id"],
        at=now,
        batch_id=p["batch_id"],
    )


_LOG_SQL = """INSERT INTO reconciliation_logs
    (log_id, company_id, bill_id, payment_id, batch_id, attempt_id, idempotency_key,
     attempt_number, registry_quote_centavos, principal_centavos, fine_centavos,
     interest_centavos, status, provider_outcome, rejection_code, created_at_sp, settled_at_sp{})
    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s{})"""
_LOG_REVIEW = _LOG_SQL.format("", "")
_LOG_DRIFT = _LOG_SQL.format(", changed_quote_id", ", %s")


def _append(conn, p, now, status, provider, error, settled, quote):
    log_id = str(uuid4())
    if quote is None:
        total, principal, fine, interest = (
            p["total"],
            p["principal"],
            p["fine"],
            p["interest"],
        )
    else:
        total, principal = quote["quote_centavos"], quote["principal_centavos"]
        fine, interest = quote["fine_centavos"], quote["interest_centavos"]
    fields = (
        log_id,
        p["company_id"],
        p["bill_id"],
        p["payment_id"],
        p["batch_id"],
        p["attempt_id"],
        p["idempotency_key"],
        p["attempt_number"],
        total,
        principal,
        fine,
        interest,
        status,
        provider,
        error,
        now,
        settled,
    )
    if quote is None:
        conn.execute(_LOG_REVIEW, fields)
    else:
        conn.execute(_LOG_DRIFT, (*fields, quote["quote_id"]))
    return log_id, status, total


def _logged(conn, p, now, observation):
    log_id, status, total = observation
    # The ledger permits at most one entry per type. Never net mismatches across types.
    expected = {"HOLD": p["amount_centavos"]}
    if status in ("CONFIRMED_PAID", "REVERSED"):
        expected["DEBIT"] = p["amount_centavos"]
    if status == "REVERSED":
        expected["REVERSAL"] = p["amount_centavos"]
    if status == "DEFINITIVE_FAILED":
        expected["RELEASE"] = p["amount_centavos"]
    entries = conn.execute(
        """SELECT entry_type, amount_centavos FROM ledger_entries
           WHERE company_id=%s AND payment_id=%s""",
        (p["company_id"], p["payment_id"]),
    )
    delta = sum(abs(amount - expected.pop(kind, 0)) for kind, amount in entries)
    _event(
        conn,
        p["company_id"],
        "ap_reconciliation_logged",
        {
            "attempt_id": p["attempt_id"],
            "payment_id": p["payment_id"],
            "idempotency_key": _key(p),
            "registry_quote_centavos": total,
            "status": status,
            "ledger_delta_centavos": delta + sum(expected.values()),
        },
        log_id,
        at=now,
        batch_id=p["batch_id"],
    )


def observe(
    conn, p, now, status, *, provider=None, error=None, settled=None, quote=None
):
    observation = _append(conn, p, now, status, provider, error, settled, quote)
    _logged(conn, p, now, observation)


def _post(conn, p, now, kind, available=None):
    entry_id = str(uuid4())
    if available is None:
        available = balance(conn, p["company_id"])["available_balance_centavos"]
    # A debit replaces the existing hold; only a release or reversal restores funds.
    if kind != "DEBIT":
        available += p["amount_centavos"]
    conn.execute(
        """INSERT INTO ledger_entries
           (entry_id, company_id, payment_id, entry_type, amount_centavos,
            available_balance_after_centavos, created_at_sp)
           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (
            entry_id,
            p["company_id"],
            p["payment_id"],
            kind,
            p["amount_centavos"],
            available,
            now,
        ),
    )
    return entry_id


def _reverse(conn, p, now):
    company, pid = p["company_id"], p["payment_id"]
    entry_id = _post(conn, p, now, "REVERSAL")
    conn.execute(
        """UPDATE payments SET status='REVERSED'
           WHERE company_id=%s AND payment_id=%s AND status='PAID'""",
        (company, pid),
    )
    observe(conn, p, now, "REVERSED", provider="REVERSED", settled=p["settled_at_sp"])
    _event(
        conn,
        company,
        "ap_payment_reversed",
        {
            "payment_id": pid,
            "bill_id": p["bill_id"],
            "reversal_entry_id": entry_id,
            "amount_centavos": p["amount_centavos"],
            "reversal_reason": "PROVIDER_REVERSAL",
        },
        entry_id,
        at=now,
        batch_id=p["batch_id"],
    )
    return {"payment_id": pid, "status": "REVERSED"}


def _unknown(conn, p, now, outcome):
    company, pid = p["company_id"], p["payment_id"]
    if p["dispatch_state"] == "DISPATCHING":
        conn.execute(
            """UPDATE payments SET dispatch_state='DISPATCH_SENT_UNKNOWN'
               WHERE company_id=%s AND payment_id=%s AND dispatch_state='DISPATCHING'""",
            (company, pid),
        )
        if outcome == "REGISTRY_TIMEOUT":
            _event(
                conn,
                company,
                "ap_payment_timeout_observed",
                {**_attempt(p), "idempotency_key": _key(p)},
                p["attempt_id"],
                at=now,
                batch_id=p["batch_id"],
            )
    provider = (
        "PROVIDER_INTERNAL_ERROR" if outcome == "AMBIGUOUS_PROVIDER_ERROR" else outcome
    )
    observe(conn, p, now, "UNKNOWN_TIMEOUT", provider=provider)
    return {"payment_id": pid, "status": "PROCESSING"}


def resolve(conn, p, now, outcome, *, settled=None, quote=None, available=None):
    if outcome == "REVERSED":
        return _reverse(conn, p, now)

    company, pid = p["company_id"], p["payment_id"]
    (decision,) = conn.execute(
        """SELECT decision FROM adapter_acceptance
           WHERE company_id=%s AND idempotency_key=%s""",
        (company, p["idempotency_key"]),
    ).fetchone()
    if decision == "ACCEPTED" and outcome in (
        "PROCESSING",
        "REGISTRY_TIMEOUT",
        "AMBIGUOUS_PROVIDER_ERROR",
    ):
        return _unknown(conn, p, now, outcome)

    paid = outcome == "PAID"
    status = "PAID" if paid else "FAILED"
    error = None if paid else outcome
    provider = status
    if decision == "FENCED_UNSENT":
        provider = None if p["dispatch_state"] == "RESERVED_UNSENT" else decision
    elif decision == "ACCEPTED" and eligible_retry(p, now, outcome):
        status = "RETRY_SCHEDULED"

    # Resolution needs the immutable observation first; measure the ledger only after posting.
    observation = _append(
        conn,
        p,
        now,
        "CONFIRMED_PAID" if paid else "DEFINITIVE_FAILED",
        provider,
        error,
        settled,
        quote,
    )
    # A stop can precede the first definitive reply for an accepted send.
    pause_retry = status == "RETRY_SCHEDULED" and not (
        p["execution_enabled"] and p["schedule_enabled"]
    )
    conn.execute(
        """UPDATE payments SET status=%s, rejection_code=%s, settled_at_sp=%s,
           dispatch_state='TERMINAL', schedule_paused=schedule_paused OR %s
           WHERE company_id=%s AND payment_id=%s AND status='PROCESSING'""",
        (status, error, settled, pause_retry, company, pid),
    )
    _post(conn, p, now, "DEBIT" if paid else "RELEASE", available)
    _logged(conn, p, now, observation)

    result = {"payment_id": pid, "status": status}
    payload = {**_attempt(p), "rail": p["rail"]}
    if paid:
        event = "ap_payment_settled"
        payload.update(
            principal_centavos=p["principal"],
            amount_centavos=p["amount_centavos"],
            settled_at_sp=settled.astimezone(SP).isoformat(),
        )
    else:
        event = "ap_payment_failed"
        result["rejection_code"] = error
        external = error == "ALREADY_PAID_ELSEWHERE"
        if external:
            conn.execute(
                """INSERT INTO bill_external_settlements
                   (external_settlement_id, company_id, bill_id, paid_from, detected_source,
                    effective_at_sp, recorded_at_sp)
                   SELECT %s,%s,%s,'other_bank','registry_pay',%s,%s
                   WHERE NOT EXISTS (SELECT 1 FROM bill_external_settlements
                                     WHERE company_id=%s AND bill_id=%s)""",
                (str(uuid4()), company, p["bill_id"], now, now, company, p["bill_id"]),
            )
        payload.update(
            rejection_code=error, external_paid_from="other_bank" if external else None
        )
    _event(
        conn, company, event, payload, p["attempt_id"], at=now, batch_id=p["batch_id"]
    )
    return result


UNRESOLVED_MEMBER = sql.SQL(
    "p.status NOT IN ('PAID','REVERSED','FAILED','CANCELED') OR p.dispatch_state IS DISTINCT FROM 'TERMINAL'"
)


def complete_batch(conn, batch, now):
    """The caller holds the batch and its members through the completion event."""
    if not batch or batch["status"] != "PROCESSING":
        return
    company, bid = batch["company_id"], batch["batch_id"]
    if conn.execute(
        sql.SQL("""SELECT 1 FROM payments p WHERE company_id=%s AND batch_id=%s
           AND ({}) LIMIT 1""").format(UNRESOLVED_MEMBER),
        (company, bid),
    ).fetchone():
        return
    # A reversal compensates a debit; it never erases the original settlement.
    paid, failed, total = conn.execute(
        """SELECT count(p.settled_at_sp), count(*) - count(p.settled_at_sp),
                  coalesce(sum(l.amount_centavos), 0)::bigint
           FROM payments p LEFT JOIN ledger_entries l
             ON l.company_id=p.company_id AND l.payment_id=p.payment_id AND l.entry_type='DEBIT'
           WHERE p.company_id=%s AND p.batch_id=%s AND NOT EXISTS (
               SELECT FROM payments s WHERE s.company_id=p.company_id AND s.batch_id=p.batch_id
                 AND s.supersedes_payment_id=p.payment_id
           )""",
        (company, bid),
    ).fetchone()
    if paid + failed != batch["item_count"]:
        return
    status = "SETTLED" if not failed else "PARTIALLY_SETTLED" if paid else "FAILED"
    updated = conn.execute(
        """UPDATE payment_batches SET completed_at_sp=%s, status=%s,
                  paid_count=%s, failed_count=%s, paid_centavos=%s
           WHERE company_id=%s AND batch_id=%s AND status='PROCESSING' AND completed_at_sp IS NULL""",
        (now, status, paid, failed, total, company, bid),
    )
    if updated.rowcount:
        _event(
            conn,
            company,
            "ap_batch_completed",
            {
                "batch_id": bid,
                "status": status,
                "paid_count": paid,
                "failed_count": failed,
                "paid_centavos": total,
            },
            bid,
            at=now,
            batch_id=bid,
        )
