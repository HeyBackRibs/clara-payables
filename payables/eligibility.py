"""Read-only weekly selection, also used after the review transaction takes locks."""

from datetime import date

from psycopg import Connection, sql
from psycopg.rows import dict_row

from . import boletos, drafts

# Compare legacy codes without their four check digits, even across due weeks.
_WEEK = sql.SQL("""
    WITH codes AS (
        SELECT b.*, count(*) OVER (
            PARTITION BY type, left(canonical_payment_code, 9),
                         substr(canonical_payment_code, 11, 10),
                         substr(canonical_payment_code, 22, 10),
                         substr(canonical_payment_code, 34)
        ) > 1 AS duplicate
        FROM public.bills b WHERE company_id = %s AND NOT is_historical_import
    ), due AS (
        SELECT * FROM codes WHERE due_date BETWEEN %s AND %s::date + 6
    ), claims AS (
        SELECT p.bill_id, p.payment_id, p.status, p.display_status, p.supersedes_payment_id, p.attempt_id,
               CASE WHEN p.status = 'DRAFT' AND p.requester_user_id = %s
                         AND p.batch_id IS NULL AND p.submitted_at_sp IS NULL
                    THEN p.draft_id END AS draft_id,
               {} AS blocked
        FROM public.payment_overview p JOIN due USING (company_id, bill_id)
    )
    SELECT b.bill_id, b.type, b.source, b.canonical_payment_code, b.duplicate,
           coalesce(inv.payee_name, b.payee_name) AS payee_name,
           b.payee_document, b.amount_centavos, b.due_date,
           b.fine_centavos, b.daily_interest_centavos, b.fine_ppm, b.daily_interest_ppm,
           coalesce(b.late_terms_verified, b.installment_id IS NOT NULL) AS late_terms_verified,
           EXISTS (SELECT FROM public.bill_external_settlements e
                   WHERE e.company_id = b.company_id AND e.bill_id = b.bill_id) AS external,
           attempts.payments
    FROM due b
    LEFT JOIN public.installments i USING (company_id, installment_id)
    LEFT JOIN public.invoices inv USING (company_id, invoice_id)
    LEFT JOIN (SELECT bill_id, jsonb_agg(c ORDER BY payment_id) AS payments
               FROM claims c GROUP BY bill_id) attempts USING (bill_id)
    ORDER BY b.due_date, b.bill_id
""").format(drafts._PAYMENT_BLOCK)


def _exclusion(bill: dict, payments: list[dict]) -> tuple[str | None, str | None]:
    code = bill["canonical_payment_code"]
    try:
        if boletos.canonical(code, bill["type"]) != code or bill["duplicate"]:
            return (
                "BILL_RECONCILIATION_REQUIRED",
                "Check for a duplicate or conflicting boleto.",
            )
        drafts._check_encoded_terms(code, bill, stored=True)
    except ValueError as exc:
        if str(exc) == "PIX_RAIL_DISABLED":
            return str(exc), "Pix is not supported in weekly runs."
        if str(exc) == "UNSUPPORTED_UTILITY_BILL":
            return str(exc), "Utility bills are not supported in weekly runs."
        return (
            "BILL_RECONCILIATION_REQUIRED",
            "Check the boleto code, amount and due date.",
        )

    if bill["external"] or any(p["blocked"] == "EXTERNAL" for p in payments):
        return "ALREADY_PAID_ELSEWHERE", "Already paid at another bank."
    reviewing = None
    for p in payments:
        if p["blocked"] == "SETTLED" or p["status"] in ("PAID", "REVERSED"):
            return "BILL_UNAVAILABLE", "Previously paid or reversed."
        if p["blocked"] == "EXPIRED":
            return (
                "BILL_UNAVAILABLE",
                "This boleto expired or was canceled. Request a new one.",
            )
        if p["blocked"] == "UNRESOLVED":
            return "BILL_UNAVAILABLE", "The previous payment outcome is unconfirmed."
        if p["blocked"]:
            reason = {
                "AUTHORIZED": "Already authorized. Execution is paused.",
                "PENDING_APPROVAL": "Waiting for approval.",
                "PROCESSING": "Payment in progress.",
                "SCHEDULED": "Payment already scheduled.",
                "RETRY_SCHEDULED": "Retry already scheduled.",
            }.get(p["display_status"], "Already submitted.")
            return "BILL_UNAVAILABLE", reason
        if p["status"] == "DRAFT":
            if not p["draft_id"]:
                return "BILL_UNAVAILABLE", "Reserved by another draft."
            reviewing = p["payment_id"]
    try:
        drafts._predecessor(payments, reviewing)
    except drafts.DraftError:
        return "BILL_UNAVAILABLE", "The previous payments need reconciliation."
    return None, None


def week_bills(conn: Connection, company: str, user: str, start: date) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        bills = cur.execute(_WEEK, (company, start, start, user, None)).fetchall()
    for bill in bills:
        payments = bill.pop("payments") or []
        bill["draft_id"] = next(
            (p["draft_id"] for p in payments if p["draft_id"]), None
        )
        bill["error"], bill["reason"] = _exclusion(bill, payments)
        del bill["type"], bill["duplicate"], bill["external"]
    return bills
