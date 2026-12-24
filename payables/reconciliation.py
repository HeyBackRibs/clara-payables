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
        """SELECT log_id, batch_id, bill_id, payment_id, attempt_id, attempt_number,
                  encode(sha256(convert_to(idempotency_key, 'UTF8')), 'hex') AS idempotency_fingerprint,
                  registry_quote_centavos, principal_centavos, fine_centavos, interest_centavos,
                  status, rejection_code, provider_outcome, clearing_cogs_centavos,
                  created_at_sp, settled_at_sp
           FROM public.reconciliation_logs WHERE company_id = %s
           ORDER BY created_at_sp, payment_id,
                    CASE status WHEN 'CLAIM_ACQUIRED' THEN 0 WHEN 'DISPATCH_STARTED' THEN 1
                         WHEN 'UNKNOWN_TIMEOUT' THEN 2 WHEN 'REVERSED' THEN 4 ELSE 3 END,
                    log_id""",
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
