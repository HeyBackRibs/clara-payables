from datetime import date, datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import abort
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

STATUSES = (
    "DRAFT",
    "PENDING_APPROVAL",
    "AUTHORIZED",
    "SCHEDULED",
    "PROCESSING",
    "CANCELED",
    "REJECTED",
    "RETRY_SCHEDULED",
    "PAID",
    "FAILED",
    "REVERSED",
)
_TAB_STATUS = {"overview": "", "pending": "PENDING_APPROVAL", "drafts": "DRAFT"}
_DOCUMENT_FORMAT = str.maketrans("", "", " ./-")

# Strip decomposed accents before lower(): the C locale only folds ASCII.
_MATCHING = r"""
    FROM public.payment_overview p
    JOIN public.bills b USING (company_id, bill_id)
    LEFT JOIN public.installments i USING (company_id, installment_id)
    LEFT JOIN public.invoices inv USING (company_id, invoice_id)
    LEFT JOIN public.payment_drafts d ON d.company_id = p.company_id AND d.payment_id =
        CASE WHEN p.is_noon_retry THEN p.supersedes_payment_id ELSE p.payment_id END
    WHERE p.company_id = %(company)s
      AND (%(status)s = '' OR p.display_status = %(status)s)
      AND (%(rail)s = '' OR p.rail = %(rail)s)
      AND (%(start)s::date IS NULL OR b.due_date >= %(start)s)
      AND (%(end)s::date IS NULL OR b.due_date <= %(end)s)
      AND (%(q)s = ''
           OR strpos(
               lower(regexp_replace(normalize(coalesce(inv.payee_name, b.payee_name), NFD), '[\u0300-\u036f]', '', 'g')),
               nullif(lower(regexp_replace(normalize(%(q)s, NFD), '[\u0300-\u036f]', '', 'g')), '')
           ) > 0
           OR strpos(upper(translate(b.payee_document, ' ./-', '')), %(document)s) > 0)
"""


def payment_filters(args, tab: str) -> dict:
    # Payee names and documents stay out of access URLs.
    q = args.get("q", "").strip()
    status = args.get("status", "")
    rail = args.get("rail", "")
    if (
        tab not in _TAB_STATUS
        or len(q) > 150
        or "\x00" in q
        or (status and status not in STATUSES)
        or rail not in ("", "boleto")
    ):
        abort(400, "Invalid payment search or filter.")

    def parse_date(key: str) -> date | None:
        value = args.get(key)
        if not value:
            return None
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            abort(400, "Use a valid due date.")
        if value != parsed.isoformat():
            abort(400, "Use YYYY-MM-DD for the due date.")
        return parsed

    start, end = parse_date("due_from"), parse_date("due_to")
    if start and end and start > end:
        abort(400, "The first due date must be on or before the last.")
    return {
        "tab": tab,
        "q": q,
        "status": status,
        "rail": rail,
        "due_from": start,
        "due_to": end,
    }


def payments(
    conn: Connection,
    company_id: str,
    *,
    tab: str,
    q: str,
    status: str,
    rail: str,
    due_from: date | None,
    due_to: date | None,
    limit: int | None = None,
) -> dict:
    document = q.translate(_DOCUMENT_FORMAT)
    params = {
        "company": company_id,
        "tab_status": _TAB_STATUS[tab],
        "q": q,
        "document": document.upper()
        if document.isascii() and document.isalnum()
        else None,
        "status": status,
        "rail": rail,
        "start": due_from,
        "end": due_to,
        "limit": limit,
    }
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT sum(amount_centavos) FILTER (WHERE display_status IN ('PROCESSING', 'SCHEDULED')) AS sent,
                   sum(amount_centavos) FILTER (WHERE display_status = 'PENDING_APPROVAL') AS pending,
                   count(*) FILTER (WHERE display_status = 'PENDING_APPROVAL') AS pending_count
            FROM public.payment_overview WHERE company_id = %s
            """,
            (company_id,),
        )
        totals = cur.fetchone()
        cur.execute(
            """
            SELECT count(*) AS overview,
                   count(*) FILTER (WHERE p.display_status = 'PENDING_APPROVAL') AS pending,
                   count(*) FILTER (WHERE p.display_status = 'DRAFT') AS drafts
            """
            + _MATCHING,
            params,
        )
        counts = cur.fetchone()
        if counts[tab]:
            cur.execute(
                """
                SELECT p.payment_id, p.draft_id, p.requester_user_id, p.designated_approver_id, p.batch_id,
                       coalesce(inv.payee_name, b.payee_name) AS payee_name, b.payee_document,
                       coalesce(d.source, b.source) AS source, p.rail, b.due_date, p.amount_centavos, p.entry_channel,
                       p.display_status AS status, p.schedule_paused, p.review_quote_id IS NOT NULL AS has_quote,
                       p.effective_settlement_date, p.is_scheduled, p.rejection_code
                """
                + _MATCHING
                + """
                  AND (%(tab_status)s = '' OR p.display_status = %(tab_status)s)
                ORDER BY b.due_date, p.payment_id
                LIMIT %(limit)s
                """,
                params,
            )
            rows = cur.fetchall()
        else:
            rows = []
    return {
        "payments": rows,
        "counts": counts,
        "sent": int(totals["sent"] or 0),
        "pending": int(totals["pending"] or 0),
        "pending_count": totals["pending_count"],
    }


def record_view(
    conn: Connection, company_id: str, role: str, tab: str, pending_count: int
) -> None:
    event_id = uuid4()
    conn.execute(
        """
        INSERT INTO public.outbox_events
            (event_id, company_id, event_name, business_key, occurred_at_sp, payload)
        VALUES (%s, %s, 'ap_dashboard_viewed', %s, %s, %s)
        """,
        (
            event_id,
            company_id,
            f"{company_id}:{event_id}",
            datetime.now(ZoneInfo("America/Sao_Paulo")),
            Jsonb(
                {"user_role": role, "active_tab": tab, "pending_count": pending_count}
            ),
        ),
    )
