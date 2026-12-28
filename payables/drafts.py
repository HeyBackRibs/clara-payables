import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date
from uuid import uuid4

from psycopg import Connection, Cursor, sql
from psycopg.rows import dict_row

from . import boletos


class DraftError(ValueError):
    """A rejected draft operation, identified by a single public reason code."""


def _lock_company(conn: Connection, company: str) -> None:
    conn.execute(
        "SELECT FROM public.companies WHERE company_id = %s FOR UPDATE", (company,)
    )


def start(
    conn: Connection, company: str, user: str, *, entry_channel: str = "web"
) -> str:
    _lock_company(conn, company)
    draft_id = str(uuid4())
    conn.execute(
        """INSERT INTO public.payment_drafts (company_id, draft_id, requester_user_id, entry_channel)
           VALUES (%s, %s, %s, %s)""",
        (company, draft_id, user, entry_channel),
    )
    return draft_id


def _bill(cur: Cursor, company: str, code: str) -> dict | None:
    return cur.execute(
        """SELECT b.bill_id, coalesce(inv.payee_name, b.payee_name) AS payee_name,
                  b.payee_document, b.amount_centavos, b.due_date,
                  b.fine_centavos, b.daily_interest_centavos,
                  coalesce(b.late_terms_verified, b.installment_id IS NOT NULL) AS late_terms_verified
           FROM public.bills b
           LEFT JOIN public.installments i USING (company_id, installment_id)
           LEFT JOIN public.invoices inv USING (company_id, invoice_id)
           WHERE b.company_id = %s AND b.canonical_payment_code = %s
             AND b.type = 'boleto' AND NOT b.is_historical_import
           FOR UPDATE OF b""",
        (company, code),
    ).fetchone()


def _check_encoded_terms(code: str, terms: dict, *, stored: bool) -> None:
    amount, due_dates = boletos.encoded_terms(code)
    if amount is not None and amount != terms["amount_centavos"]:
        raise DraftError(
            "BILL_RECONCILIATION_REQUIRED" if stored else "AMOUNT_MISMATCH"
        )
    if due_dates and terms["due_date"] not in due_dates:
        raise DraftError(
            "BILL_RECONCILIATION_REQUIRED" if stored else "DUE_DATE_MISMATCH"
        )


# Only the payment being reviewed may pass the active-claim check.
_PAYMENT_BLOCK = sql.SQL("""
    CASE
      WHEN p.settled_at_sp IS NOT NULL OR EXISTS (
          SELECT FROM public.ledger_entries l
          WHERE l.company_id = p.company_id AND l.payment_id = p.payment_id
            AND l.entry_type = 'DEBIT'
      ) THEN 'SETTLED'
      WHEN p.status = 'FAILED' AND p.rejection_code = 'ALREADY_PAID_ELSEWHERE'
        THEN 'EXTERNAL'
      WHEN p.status = 'FAILED' AND p.rejection_code = 'EXPIRED_OR_CANCELED_BOLETO'
        THEN 'EXPIRED'
      WHEN p.status = 'FAILED' AND (
          p.dispatch_state IS DISTINCT FROM 'TERMINAL' OR NOT EXISTS (
              SELECT FROM public.reconciliation_logs r
              JOIN public.ledger_entries l USING (company_id, payment_id)
              WHERE r.company_id = p.company_id AND r.attempt_id = p.attempt_id
                AND r.payment_id = p.payment_id AND r.status = 'DEFINITIVE_FAILED'
                AND l.entry_type = 'RELEASE' AND l.amount_centavos = p.amount_centavos
          )
      ) THEN 'UNRESOLVED'
      WHEN p.payment_id IS DISTINCT FROM %s AND (
          p.status IN ('PENDING_APPROVAL', 'SCHEDULED', 'PROCESSING',
                       'RETRY_SCHEDULED', 'PAID', 'REVERSED')
          OR p.dispatch_state IN ('RESERVED_UNSENT', 'DISPATCHING', 'DISPATCH_SENT_UNKNOWN')
          OR (p.status = 'DRAFT' AND p.submitted_at_sp IS NOT NULL)
      ) THEN 'ACTIVE'
    END
""")


def available_bill(
    cur: Cursor, company: str, code: str, *, reviewing: str | None = None
) -> dict | None:
    # Ignore the three field check digits and the general check digit in legacy codes.
    pattern = f"{code[:9]}_{code[10:20]}_{code[21:31]}__{code[33:]}"
    if cur.execute(
        """SELECT 1 FROM public.bills
           WHERE company_id = %s AND type = 'boleto' AND NOT is_historical_import
             AND canonical_payment_code LIKE %s AND canonical_payment_code <> %s
           LIMIT 1 FOR UPDATE""",
        (company, pattern, code),
    ).fetchone():
        raise DraftError("BILL_RECONCILIATION_REQUIRED")
    bill = _bill(cur, company, code)
    if not bill:
        return None
    _check_encoded_terms(code, bill, stored=True)
    identity = (company, bill["bill_id"])
    # Lock existing payments before checking for status changes or concurrent debits.
    payments = cur.execute(
        """SELECT payment_id, status, attempt_id, supersedes_payment_id FROM public.payments
           WHERE company_id = %s AND bill_id = %s ORDER BY payment_id FOR UPDATE""",
        identity,
    ).fetchall()
    if cur.execute(
        sql.SQL("""SELECT 1 FROM public.payments p
           WHERE p.company_id = %s AND p.bill_id = %s AND ({}) IS NOT NULL
           UNION ALL
           SELECT 1 FROM public.bill_external_settlements
           WHERE company_id = %s AND bill_id = %s
           LIMIT 1""").format(_PAYMENT_BLOCK),
        (*identity, reviewing, *identity),
    ).fetchone():
        raise DraftError("BILL_UNAVAILABLE")

    bill["supersedes_payment_id"] = _predecessor(payments, reviewing)
    return bill


def _predecessor(payments: list[dict], reviewing: str | None) -> str | None:
    # A canceled or rejected replacement still owns its unique predecessor link.
    predecessors = {}
    reviewed_parent = None
    for payment in payments:
        parent = payment["supersedes_payment_id"]
        if payment["payment_id"] == reviewing:
            reviewed_parent = parent
        elif (
            payment["status"] == "FAILED"
            or (payment["status"] == "CANCELED" and payment["attempt_id"] is not None)
            or (parent is not None and payment["status"] in ("CANCELED", "REJECTED"))
        ):
            predecessors[payment["payment_id"]] = parent
    tips = predecessors.keys() - predecessors.values()
    if predecessors and len(tips) != 1:
        raise DraftError("BILL_UNAVAILABLE")
    predecessor = tips.pop() if tips else None
    if reviewing is not None and reviewed_parent != predecessor:
        raise DraftError("BILL_UNAVAILABLE")
    return predecessor


def _owned(
    cur: Cursor,
    company: str,
    user: str,
    draft_id: str,
    *,
    allow_canceled: bool = False,
    review: bool = False,
) -> dict:
    if not draft_id or "\x00" in draft_id:
        raise DraftError("DRAFT_NOT_FOUND")
    _lock_company(cur.connection, company)
    identity = (company, user, draft_id)
    draft = cur.execute(
        """SELECT source, canonical_payment_code AS payment_code, payment_id,
                  expense_details, status, entry_channel
           FROM public.payment_drafts
           WHERE company_id = %s AND requester_user_id = %s AND draft_id = %s
           FOR UPDATE""",
        identity,
    ).fetchone()
    legacy = not draft
    if legacy:
        # Dashboard fixtures can be installed before or after this migration.
        draft = cur.execute(
            """SELECT b.source, b.canonical_payment_code AS payment_code, p.payment_id,
                      '' AS expense_details, p.status, p.entry_channel
               FROM public.payments p JOIN public.bills b USING (company_id, bill_id)
               WHERE p.company_id = %s AND p.requester_user_id = %s AND p.draft_id = %s
                 AND p.status = 'DRAFT' AND p.batch_id IS NULL AND p.submitted_at_sp IS NULL
                 AND NOT EXISTS (SELECT FROM public.payment_drafts d
                                 WHERE d.company_id = p.company_id AND d.draft_id = p.draft_id)""",
            identity,
        ).fetchone()
    if not draft:
        raise DraftError("DRAFT_NOT_FOUND")
    if draft["status"] != "DRAFT" and not (
        allow_canceled and draft["status"] == "CANCELED"
    ):
        raise DraftError("DRAFT_CLOSED")
    if draft["payment_id"] is not None:
        bill = (
            available_bill(
                cur, company, draft["payment_code"], reviewing=draft["payment_id"]
            )
            if review
            else _bill(cur, company, draft["payment_code"])
        )
        if (
            not bill
            or not cur.execute(
                """SELECT 1 FROM public.payments
               WHERE company_id = %s AND requester_user_id = %s AND draft_id = %s
                 AND payment_id = %s AND bill_id = %s AND status = %s
                 AND batch_id IS NULL AND submitted_at_sp IS NULL FOR UPDATE""",
                (*identity, draft["payment_id"], bill["bill_id"], draft["status"]),
            ).fetchone()
        ):
            raise DraftError("DRAFT_CLOSED")
        draft["bill"] = bill
        if legacy and review:
            # Give the review audit a tenant-bound draft reference for pre-capture payments.
            cur.execute(
                """INSERT INTO public.payment_drafts (company_id, requester_user_id, draft_id,
                          payment_id, source, canonical_payment_code)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (
                    *identity,
                    draft["payment_id"],
                    draft["source"],
                    draft["payment_code"],
                ),
            )
    return draft


def for_review(conn: Connection, company: str, user: str, draft_id: str) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        draft = _owned(cur, company, user, draft_id, review=True)
        if not draft["payment_id"]:
            raise DraftError("DRAFT_NOT_SAVED")
        return draft


def _public_bill(bill: dict) -> dict:
    return {
        "payee_name": bill["payee_name"],
        "payee_document": bill["payee_document"],
        "amount_centavos": bill["amount_centavos"],
        "due_date": bill["due_date"].isoformat(),
    }


def lookup(
    conn: Connection, company: str, user: str, draft_id: str, code: str, source: str
) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        draft = _owned(cur, company, user, draft_id)
        if draft["payment_id"]:
            raise DraftError("DRAFT_CLOSED")
        bill = available_bill(cur, company, code)
        cur.execute(
            """UPDATE public.payment_drafts SET source = %s, canonical_payment_code = %s
               WHERE company_id = %s AND requester_user_id = %s AND draft_id = %s""",
            (source, code, company, user, draft_id),
        )
        return {
            "payment_code": code,
            "source": source,
            "bill": _public_bill(bill) if bill else None,
        }


def load(conn: Connection, company: str, user: str, draft_id: str) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        draft = _owned(cur, company, user, draft_id)
        if not draft["payment_id"]:
            raise DraftError("DRAFT_NOT_FOUND")
        draft["draft_id"] = draft_id
        draft["bill"] = _public_bill(draft["bill"])
        return draft


def _field(fields: Mapping[str, str], key: str) -> str:
    value = fields.get(key, "")
    if not isinstance(value, str) or "\x00" in value:
        raise DraftError(f"INVALID_{key.upper()}")
    return value.strip()


def _amount(value: str) -> int:
    parts = re.fullmatch(r"([0-9]{1,17})(?:[.,]([0-9]{1,2}))?", value)
    if not parts:
        raise DraftError("INVALID_AMOUNT")
    cents = int(parts[1]) * 100 + int((parts[2] or "").ljust(2, "0"))
    if not 0 < cents <= 2**63 - 1:
        raise DraftError("INVALID_AMOUNT")
    return cents


def _document(value: str) -> str:
    if not re.fullmatch(
        r"[0-9]{11}|[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}"
        r"|[A-Za-z0-9]{12}[0-9]{2}"
        r"|[A-Za-z0-9]{2}\.[A-Za-z0-9]{3}\.[A-Za-z0-9]{3}/[A-Za-z0-9]{4}-[0-9]{2}",
        value,
    ):
        raise DraftError("INVALID_PAYEE_DOCUMENT")
    return value.upper().translate(str.maketrans("", "", "./-"))


def _terms(fields: Mapping[str, str], bill: dict | None, saved: bool) -> dict:
    terms = {}
    if not bill or "payee_name" in fields:
        name = _field(fields, "payee_name")
        if not name or len(name) > 160 or "\r" in name or "\n" in name:
            raise DraftError("INVALID_PAYEE_NAME")
        terms["payee_name"] = name
    if not bill or "payee_document" in fields:
        terms["payee_document"] = _document(_field(fields, "payee_document"))
    if not bill or "amount" in fields:
        terms["amount_centavos"] = _amount(_field(fields, "amount"))
    if not bill or "due_date" in fields:
        due = _field(fields, "due_date")
        try:
            parsed = date.fromisoformat(due)
        except ValueError:
            raise DraftError("INVALID_DUE_DATE") from None
        if parsed.isoformat() != due:
            raise DraftError("INVALID_DUE_DATE")
        terms["due_date"] = parsed
    if bill:
        for key, value in terms.items():
            stored = _document(bill[key]) if key == "payee_document" else bill[key]
            if stored != value:
                raise DraftError("DRAFT_CONFLICT" if saved else "BILL_CONFLICT")
    return terms


def save(
    conn: Connection,
    company: str,
    user: str,
    draft_id: str,
    code: str,
    fields: Mapping[str, str],
) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        draft = _owned(cur, company, user, draft_id)
        payment_id = draft["payment_id"]
        if not code or draft["payment_code"] != code:
            raise DraftError("DRAFT_CONFLICT" if payment_id else "LOOKUP_REQUIRED")
        details = _field(fields, "expense_details")
        if len(details) > 500:
            raise DraftError("INVALID_EXPENSE_DETAILS")
        if payment_id:
            bill = draft["bill"]
            _check_encoded_terms(code, bill, stored=True)
        else:
            bill = available_bill(cur, company, code)
        terms = _terms(fields, bill, bool(payment_id))
        if not bill:
            _check_encoded_terms(code, terms, stored=False)
            bill = cur.execute(
                """INSERT INTO public.bills (company_id, bill_id, type, source, payment_code,
                       canonical_payment_code, payee_name, payee_document, amount_centavos,
                       due_date, fine_centavos, daily_interest_centavos, late_terms_verified)
                   VALUES (%s, %s, 'boleto', %s, %s, %s, %s, %s, %s, %s, 0, 0, false)
                   ON CONFLICT (company_id, canonical_payment_code)
                     WHERE type = 'boleto' AND NOT is_historical_import DO NOTHING
                   RETURNING bill_id, payee_name, payee_document, amount_centavos, due_date""",
                (
                    company,
                    str(uuid4()),
                    draft["source"],
                    code,
                    code,
                    terms["payee_name"],
                    terms["payee_document"],
                    terms["amount_centavos"],
                    terms["due_date"],
                ),
            ).fetchone()
            if not bill:
                bill = available_bill(cur, company, code)
                _terms(fields, bill, False)
        if payment_id:
            if details != draft["expense_details"]:
                raise DraftError("DRAFT_CONFLICT")
        else:
            payment_id = str(uuid4())
            payload = json.dumps(
                [company, user, code, draft["source"], _public_bill(bill), details]
            )
            cur.execute(
                """INSERT INTO public.payments (company_id, payment_id, bill_id, draft_id,
                       requester_user_id, idempotency_key, payload_hash, amount_centavos,
                       rail, entry_channel, status, supersedes_payment_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'boleto', %s, 'DRAFT', %s)
                   ON CONFLICT (company_id, bill_id) WHERE status = 'DRAFT' DO NOTHING""",
                (
                    company,
                    payment_id,
                    bill["bill_id"],
                    draft_id,
                    user,
                    str(uuid4()),
                    hashlib.sha256(payload.encode()).hexdigest(),
                    bill["amount_centavos"],
                    draft["entry_channel"],
                    bill.get("supersedes_payment_id"),
                ),
            )
            if not cur.rowcount:
                raise DraftError("DUPLICATE_DRAFT")
            cur.execute(
                """UPDATE public.payment_drafts SET payment_id = %s, expense_details = %s
                   WHERE company_id = %s AND requester_user_id = %s AND draft_id = %s""",
                (payment_id, details, company, user, draft_id),
            )
        return {
            "draft_id": draft_id,
            "payment_id": payment_id,
            "bill_id": bill["bill_id"],
            "status": "DRAFT",
        }


def cancel(
    conn: Connection, company: str, user: str, draft_id: str, *, saved: bool
) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        draft = _owned(cur, company, user, draft_id, allow_canceled=True)
        if saved != (draft["payment_id"] is not None):
            raise DraftError("DRAFT_NOT_SAVED" if saved else "DRAFT_SAVED")
        result = {
            "draft_id": draft_id,
            "status": "CANCELED",
            "payment_id": draft["payment_id"],
        }
        if draft["status"] == "CANCELED":
            return result
        if saved:
            cur.execute(
                """UPDATE public.payments SET status = 'CANCELED'
                   WHERE company_id = %s AND requester_user_id = %s AND draft_id = %s
                     AND payment_id = %s AND status = 'DRAFT'""",
                (company, user, draft_id, draft["payment_id"]),
            )
        cur.execute(
            """INSERT INTO public.payment_drafts (company_id, requester_user_id, draft_id,
                   payment_id, source, canonical_payment_code, status)
               VALUES (%s, %s, %s, %s, %s, %s, 'CANCELED')
               ON CONFLICT (company_id, draft_id) DO UPDATE SET status = 'CANCELED'
               WHERE payment_drafts.requester_user_id = EXCLUDED.requester_user_id""",
            (
                company,
                user,
                draft_id,
                draft["payment_id"],
                draft["source"],
                draft["payment_code"],
            ),
        )
        return result
