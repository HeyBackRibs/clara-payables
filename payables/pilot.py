"""Internal reporting only. Never join the demo workspace to pilot companies."""

import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from psycopg.rows import dict_row

from .adoption import adoption
from .calendar import SP
from .economics import economics
from .funnel import funnel
from .history import history_counts
from .history_safety import summarize

UNKNOWN = "INSUFFICIENT_DATA"
_SEGMENTS = {
    "tech",
    "health",
    "industry",
    "construction",
    "retail",
    "education",
    "logistics",
    "food",
    "services",
}
_THEMES = {
    "Batch & file": r"\blotes?\b|arquivo|cnab|planilha|massa",
    "Approval": r"aprov|alçada",
    "Due dates & charges": r"venc|atras|juros|multa|atualiz",
    "Scheduling & cutoff": r"agend|horário|corte|17h",
    "Reconciliation": r"concili|comprovante|extrato|retorno|status",
    "Other rails": r"\bpix\b|concession|consumo|48 dígit",
}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate evidence key")
    return result


def _invalid_number(value):
    raise ValueError("Amounts and basis points must be integers")


def read_evidence(path):
    data = json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=_unique,
        parse_float=_invalid_number,
        parse_constant=_invalid_number,
    )
    if not isinstance(data, dict):
        raise TypeError("Invalid evidence")
    for key in (
        "events",
        "cancellations",
        "entitlements",
        "ledger",
        "costs",
        "snapshots",
    ):
        if key in data and (
            not isinstance(data[key], list)
            or not all(isinstance(row, dict) for row in data[key])
        ):
            raise ValueError("Invalid evidence rows")
    return data


def _workflow(conn):
    # A previous publisher's acknowledgment is not a receipt for this consumer.
    if conn.execute("""SELECT 1 FROM public.outbox_events o
        FULL JOIN public.report_events r USING (company_id,event_name,business_key)
        LEFT JOIN public.event_quarantine q ON q.event_id=o.event_id
        WHERE coalesce(o.company_id,r.company_id)='clara-demo' AND (
            o.delivered_at_sp IS NULL OR q.event_id IS NOT NULL OR r.event_id IS NULL
            OR (o.batch_id,o.occurred_at_sp,o.payload)
               IS DISTINCT FROM (r.batch_id,r.occurred_at_sp,r.payload))
        LIMIT 1""").fetchone():
        return UNKNOWN
    with conn.cursor(row_factory=dict_row) as cur:
        events = cur.execute("""SELECT event_id::text,company_id,batch_id,event_name,occurred_at_sp,payload
                             FROM public.report_events WHERE company_id='clara-demo' ORDER BY occurred_at_sp,event_id""").fetchall()
        canceled = cur.execute("""SELECT p.company_id,p.payment_id,a.decided_at_sp AS canceled_at_sp
            FROM public.payments p JOIN public.boundary_audit_logs a ON p.company_id=a.company_id AND a.accepted AND
                ((a.action='batch_cancel' AND a.batch_id=p.batch_id) OR
                 (a.action='payment_cancel' AND p.batch_id IS NULL AND a.payment_id=p.payment_id))
            WHERE p.company_id='clara-demo' AND p.status='CANCELED' AND p.approved_at_sp IS NULL
              AND p.submitted_at_sp IS NOT NULL AND p.approval_rule_snapshot='one_approver'""").fetchall()
    for row in events:
        row["occurred_at_sp"] = row["occurred_at_sp"].isoformat()
    for row in canceled:
        row["canceled_at_sp"] = row["canceled_at_sp"].isoformat()
    calendar = conn.execute(
        "SELECT business_date,is_business_day,business_open_time,business_close_time FROM public.provider_calendar"
    )
    hours = {
        day: (business, opening, closing)
        for day, business, opening, closing in calendar
    }
    sources = {
        (company, bill): source
        for company, bill, source in conn.execute(
            "SELECT company_id,bill_id,source FROM public.bills WHERE company_id='clara-demo'"
        )
    }
    return events, canceled, hours, sources


def _themes(conn, start, end):
    totals = dict.fromkeys((*_THEMES, "Unclassified"), 0)
    for (note,) in conn.execute(
        """SELECT note_pt_br FROM history.requests WHERE
           coalesce(created_date,(created_at_sp AT TIME ZONE 'America/Sao_Paulo')::date)
           BETWEEN %s AND %s""",
        (start, end),
    ):
        matches = [
            name
            for name, regex in _THEMES.items()
            if re.search(regex, note, re.IGNORECASE)
        ]
        for name in matches or ["Unclassified"]:
            totals[name] += 1
    return totals


def report(conn, through: date, *, workspace=False, evidence=None):
    start = through - timedelta(days=89)
    now = datetime.now(SP)
    if through >= now.date() or (workspace and evidence is not None):
        raise ValueError("Invalid observation window or source")
    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    result = {
        "as_of": now.isoformat(),
        "start": start.isoformat(),
        "through": through.isoformat(),
        "source": "Local rehearsal" if workspace else "Read-only pilot import",
        "workflow": UNKNOWN,
    }
    if workspace:
        rows = _workflow(conn)
        if rows != UNKNOWN:
            events, canceled, hours, sources = rows
            result["workflow"] = funnel(
                {"clara-demo"}, events, hours, sources, start, through, now, canceled
            )
        return result
    evidence = evidence or {}
    groups = defaultdict(set)
    companies = set()
    for company, segment, by_file in conn.execute(
        "SELECT company_id,segment,pays_by_file_other_bank FROM history.companies"
    ):
        companies.add(company)
        groups[segment if segment in _SEGMENTS else "other"].add(company)
        groups["Pays by file elsewhere" if by_file else "No external file"].add(company)
    rejected = conn.execute("SELECT count(*) FROM history.quarantine").fetchone()[0]
    result.update(
        companies=len(companies),
        quarantined_rows=rejected,
        adoption=UNKNOWN,
        economics=UNKNOWN,
        historical_safety=UNKNOWN,
    )
    coverage = conn.execute(
        "SELECT through_date,row_counts FROM history.snapshot_coverage"
    ).fetchone()
    result["snapshot_through"] = coverage[0].isoformat() if coverage else UNKNOWN
    if (
        len(companies) != 40
        or rejected
        or not coverage
        or coverage[0] != through
        or coverage[1] != history_counts(conn)
    ):
        return result
    with conn.cursor(row_factory=dict_row) as cur:
        bills = cur.execute(
            """SELECT company_id,bill_id,type,source,payment_code,due_date,amount_centavos,
                      installment_id,payee_document FROM history.bills"""
        ).fetchall()
        payments = cur.execute(
            "SELECT company_id,bill_id,payment_id,rail,status,paid_from,settled_at_sp,amount_centavos FROM history.payments"
        ).fetchall()
    result.update(
        bills=len(bills), attempts=len(payments), themes=_themes(conn, start, through)
    )
    entitlements = evidence.get("entitlements", [])
    metrics = adoption(companies, bills, payments, start, through, now, entitlements)
    result["historical_safety"] = summarize(
        bills, payments, start, through, now, entitlements
    )
    result["economics"] = economics(
        companies,
        metrics.pop("settled"),
        start,
        through,
        evidence,
        payments=payments,
        as_of=now,
    )
    result["adoption"] = metrics
    result["groups"] = {}
    for name, group in sorted(groups.items()):
        subset = adoption(group, bills, payments, start, through, now, entitlements)
        subset.pop("settled")
        result["groups"][name] = {"companies": len(group), **subset}
    if "events" in evidence:
        hours = {
            day: (business, opening, closing)
            for day, business, opening, closing in conn.execute(
                "SELECT business_date,is_business_day,business_open_time,business_close_time FROM history.provider_calendar"
            )
        }
        sources = {(b["company_id"], b["bill_id"]): b["source"] for b in bills}
        try:
            result["workflow"] = funnel(
                companies,
                evidence["events"],
                hours,
                sources,
                start,
                through,
                now,
                evidence.get("cancellations"),
            )
        except (ValueError, TypeError, KeyError, OverflowError):
            # Invalid supplemental workflow rows do not invalidate settled principal.
            result["workflow"] = UNKNOWN
    return result


def html_report(result):
    env = Environment(
        loader=FileSystemLoader(Path(__file__).with_name("templates")),
        autoescape=True,
        undefined=StrictUndefined,
    )
    tokens = (Path(__file__).parent / "static/tokens.css").read_text(encoding="utf-8")
    return env.get_template("pilot.html").render(
        data=result, unknown=UNKNOWN, tokens=tokens
    )
