"""Operator-only sample data for the local workspace. Never dispatch payments."""

from datetime import datetime
from secrets import randbelow
from uuid import UUID

from flask import abort, request
from psycopg import Connection

from . import balances, boletos, calendar, drafts, weekly
from .capture import _MESSAGES, _audit, start_draft
from .decisions import decision_time


def ingest(conn: Connection, company: str, user: str, now: datetime) -> int:
    settlement, _ = calendar.resolve(conn, now.date(), now)
    monday = weekly.week_start(now.date())
    # Leave room for late charges under the demo's R$200 daily limit.
    samples = [
        boletos.demo_boleto(monday, max_centavos=1900) for _ in range(5 + randbelow(6))
    ]
    if conn.execute(
        """SELECT 1 FROM unnest(%s::date[]) AS due
           WHERE public.boleto_charge_date(due, %s) IS NULL LIMIT 1""",
        ([sample["due_date"] for sample in samples], settlement),
    ).fetchone():
        raise drafts.DraftError("DUE_CALENDAR_UNAVAILABLE")
    for fields in samples:
        code = boletos.canonical(fields["payment_code"])
        cents, _ = boletos.encoded_terms(code)
        fields["amount"] = f"{cents // 100},{cents % 100:02d}"
        draft = start_draft(conn, company, user)
        _audit(conn, company, user, draft, "start", "unselected", None, None, at=now)
        if drafts.lookup(conn, company, user, draft, code, "typed")["bill"]:
            raise drafts.DraftError("BILL_UNAVAILABLE")
        _audit(conn, company, user, draft, "lookup", "boleto", None, None, at=now)
        saved = drafts.save(conn, company, user, draft, code, fields)
        _audit(
            conn,
            company,
            user,
            draft,
            "save",
            "boleto",
            saved["payment_id"],
            None,
            at=now,
        )
    return len(samples)


def fund(conn: Connection, company: str, now: datetime, entry_id: str) -> int:
    amount = 20_000 + randbelow(30_001)
    funds = balances.balance(conn, company)
    if funds["posted_balance_centavos"] + amount >= 2**63:
        abort(409, "This credit exceeds the demo account's balance limit.")
    conn.execute(
        """INSERT INTO public.ledger_entries (entry_id, company_id, entry_type,
               amount_centavos, available_balance_after_centavos, created_at_sp)
           VALUES (%s, %s, 'FUNDING', %s, %s, %s)""",
        (entry_id, company, amount, funds["available_balance_centavos"] + amount, now),
    )
    return amount


def apply(conn: Connection, company: str, user: str, action: str) -> int | None:
    """The caller holds the company lock through the action and its audit receipt."""
    form = request.form
    if (
        request.args
        or request.files
        or set(form) != {"csrf_token", "request_id"}
        or any(len(values) != 1 for _, values in form.lists())
    ):
        abort(400)
    try:
        key = UUID(form["request_id"])
    except ValueError:
        abort(400)
    if key.version != 4 or str(key) != form["request_id"]:
        abort(400)
    receipt = f"demo:{key}"
    previous = conn.execute(
        """SELECT actor_user_id, action FROM public.boundary_audit_logs
           WHERE company_id = %s AND audit_id = %s""",
        (company, receipt),
    ).fetchone()
    if previous:
        if previous != (user, action):
            abort(409, "This request has already been used for a different action.")
        return None

    try:
        now = decision_time()
        if action == "ingest":
            result = ingest(conn, company, user, now)
        elif action == "fund":
            result = fund(conn, company, now, receipt)
        else:
            abort(404)
    except ValueError as exc:
        abort(409, _MESSAGES[str(exc)])
    conn.execute(
        """INSERT INTO public.boundary_audit_logs (audit_id, company_id, actor_user_id,
               boundary, action, rail_classification, accepted, decided_at_sp)
           VALUES (%s, %s, %s, 'demo', %s, %s, true, %s)""",
        (
            receipt,
            company,
            user,
            action,
            "boleto" if action == "ingest" else "unselected",
            now,
        ),
    )
    return result
