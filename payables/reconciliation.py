import csv
from datetime import datetime
from hashlib import sha256
from io import StringIO

from flask import Response
from psycopg import Connection

from .calendar import SP
from .publisher import RECONCILIATION_STATUSES, REJECTION_CODES, UUID_PATTERN

_DASHBOARD_IDS = tuple(f"dashboard-{n}" for n in range(3, 10))
_SEEDED_IDS = {
    "bill_id": ("bill-1", "bill-2", *_DASHBOARD_IDS),
    "payment_id": _DASHBOARD_IDS,
    "attempt_id": ("attempt-dashboard-3",),
    "log_id": ("dashboard-claim",),
}

_CODES = {
    "status": RECONCILIATION_STATUSES,
    "rejection_code": REJECTION_CODES,
    "provider_outcome": (
        "REGISTRY_TIMEOUT",
        "PROCESSING",
        "PROVIDER_INTERNAL_ERROR",
        "FENCED_UNSENT",
        "PAID",
        "FAILED",
        "REVERSED",
    ),
}


def _cell(column, value):
    if isinstance(value, datetime):
        return value.astimezone(SP).isoformat()
    if not isinstance(value, str):
        return value
    if column in _CODES:
        return value if value in _CODES[column] else "OTHER"
    if column.endswith("_id"):
        if UUID_PATTERN.fullmatch(value) or value in _SEEDED_IDS.get(column, ()):
            return value
        # Preserve joins without exporting legacy free text or spreadsheet formulas.
        return "ref:" + sha256(value.encode()).hexdigest()
    return value


def download(conn: Connection, company: str) -> Response:
    rows = conn.execute(
        """SELECT l.log_id, l.batch_id, l.bill_id, l.payment_id, l.attempt_id, l.attempt_number,
                  encode(sha256(convert_to(l.idempotency_key, 'UTF8')), 'hex') AS idempotency_fingerprint,
                  l.registry_quote_centavos, l.principal_centavos, l.fine_centavos, l.interest_centavos,
                  l.status, l.rejection_code, l.provider_outcome, l.clearing_cogs_centavos,
                  l.created_at_sp, l.settled_at_sp,
                  q.pricing_version, q.due_date, q.charge_from AS effective_due_date, q.settlement_date,
                  days_late, CASE WHEN q.pricing_version = 2 AND days_late > 0
                                  THEN q.settlement_date - q.due_date ELSE days_late END AS interest_days,
                  q.fine_ppm, q.daily_interest_ppm,
                  CASE WHEN q.fine_ppm IS NULL THEN q.nominal_fine_centavos END AS nominal_fine_centavos,
                  CASE WHEN q.daily_interest_ppm IS NULL THEN q.daily_interest_centavos END AS daily_interest_centavos
           FROM public.reconciliation_logs l
           LEFT JOIN public.payments p USING (company_id, bill_id, payment_id)
           LEFT JOIN public.registry_quotes q ON q.company_id=l.company_id AND q.bill_id=l.bill_id
                -- Equal amounts do not identify the grace date or rates of a refused recheck.
                AND q.quote_id=CASE WHEN l.rejection_code='AMOUNT_CHANGED' THEN l.changed_quote_id
                                    ELSE p.review_quote_id END
                AND q.quote_centavos=l.registry_quote_centavos
                AND q.fine_centavos=l.fine_centavos AND q.interest_centavos=l.interest_centavos
           -- Before grace dates were recorded, quotes accrued from the printed date.
           CROSS JOIN LATERAL (
               SELECT CASE WHEN q.quote_centavos IS NOT NULL
                           THEN greatest(0, q.settlement_date - coalesce(q.charge_from, q.due_date))
                      END AS days_late
           ) d
           WHERE l.company_id = %s
           ORDER BY l.created_at_sp, l.payment_id,
                    CASE l.status WHEN 'CLAIM_ACQUIRED' THEN 0 WHEN 'DISPATCH_STARTED' THEN 1
                         WHEN 'UNKNOWN_TIMEOUT' THEN 2 WHEN 'REVERSED' THEN 4 ELSE 3 END,
                    l.log_id""",
        (company,),
    )
    output = StringIO(newline="")
    writer = csv.writer(output)
    columns = [column.name for column in rows.description]
    writer.writerow(columns)
    for row in rows:
        writer.writerow(_cell(column, value) for column, value in zip(columns, row))
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=reconciliation.csv",
            "Cache-Control": "no-store",
        },
    )
