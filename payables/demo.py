"""Operator-only sample data for the local workspace. Never dispatch payments."""

from datetime import datetime
from secrets import randbelow
from uuid import UUID

from flask import abort, request
from psycopg import Connection
from werkzeug.datastructures import MultiDict

from . import balances, boletos, calendar, drafts, weekly
from .capture import _MESSAGES, _audit, start_draft
from .decisions import DecisionError, decision_time, require_boleto_request


def ingest(
    conn: Connection,
    company: str,
    user: str,
    now: datetime,
    *,
    entry_channel: str = "web",
) -> int:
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
        draft = start_draft(conn, company, user, entry_channel=entry_channel)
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


def _audit_id(request_id: str, invalid_status: int) -> str:
    try:
        key = UUID(request_id)
    except ValueError:
        abort(invalid_status)
    if key.version != 4 or str(key) != request_id:
        abort(invalid_status)
    return f"demo:{key}"


def _applied(conn: Connection, company: str, request_id: str) -> tuple | None:
    return conn.execute(
        """SELECT actor_user_id, action, draft_id, NULL FROM public.boundary_audit_logs
           WHERE company_id = %s AND audit_id = %s AND accepted
             AND (boundary = 'demo' OR (boundary = 'capture' AND action = 'start'))
           UNION ALL
           SELECT requester_user_id, 'review', batch_id, week_start FROM public.payment_batches
           WHERE company_id = %s AND request_id = %s""",
        (company, f"demo:{request_id}", company, request_id),
    ).fetchone()


def receipt(conn: Connection, company: str, user: str, request_id: str) -> dict:
    _audit_id(request_id, 404)
    previous = _applied(conn, company, request_id)
    if not previous or previous[0] != user:
        abort(404)
    result = {"request_id": request_id, "action": previous[1], "applied": True}
    if previous[1] == "start":
        result["draft_id"] = previous[2]
    elif previous[1] == "review":
        result.update(batch_id=previous[2], week_start=previous[3].isoformat())
    return result


def _request(conn, company, user, action, form):
    """The caller holds the company lock through the action and its audit receipt."""
    expected = {"request_id"}
    if form is None:
        if request.files:
            abort(400)
        form = request.form
        expected.add("csrf_token")
    if (
        request.args
        or form.keys() != expected
        or any(len(values) != 1 for _, values in form.lists())
    ):
        abort(400)
    audit_id = _audit_id(form["request_id"], 400)
    previous = _applied(conn, company, form["request_id"])
    if previous and previous[:2] != (user, action):
        abort(409, "This request has already been used for a different action.")
    return audit_id, previous


def open_draft(conn: Connection, company: str, user: str, form: MultiDict[str, str]):
    try:
        require_boleto_request(form)
    except DecisionError as exc:
        error = str(exc)
        _audit(conn, company, user, None, "start", "unselected", None, error)
        return {"error": error, "message": _MESSAGES[error]}, exc.status

    audit_id, previous = _request(conn, company, user, "start", form)
    if previous:
        return {"draft_id": previous[2]}
    draft_id = start_draft(conn, company, user, entry_channel="mobile")
    _audit(
        conn,
        company,
        user,
        draft_id,
        "start",
        "unselected",
        None,
        None,
        audit_id=audit_id,
    )
    return {"draft_id": draft_id}


def apply(
    conn: Connection,
    company: str,
    user: str,
    action: str,
    *,
    form: MultiDict[str, str] | None = None,
    entry_channel: str = "web",
) -> int | None:
    audit_id, previous = _request(conn, company, user, action, form)
    if previous:
        return None

    try:
        now = decision_time()
        if action == "ingest":
            result = ingest(conn, company, user, now, entry_channel=entry_channel)
        elif action == "fund":
            result = fund(conn, company, now, audit_id)
        else:
            abort(404)
    except ValueError as exc:
        abort(409, _MESSAGES[str(exc)])
    conn.execute(
        """INSERT INTO public.boundary_audit_logs (audit_id, company_id, actor_user_id,
               boundary, action, rail_classification, accepted, decided_at_sp)
           VALUES (%s, %s, %s, 'demo', %s, %s, true, %s)""",
        (
            audit_id,
            company,
            user,
            action,
            "boleto" if action == "ingest" else "unselected",
            now,
        ),
    )
    return result
