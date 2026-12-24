import csv
from datetime import datetime
from io import StringIO

from flask import Response
from psycopg import Connection

from .calendar import SP


def _cell(value):
    if isinstance(value, datetime):
        return value.astimezone(SP).isoformat()
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n"))
        or value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
    ):
        return "'" + value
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
    writer.writerow(column.name for column in rows.description)
    for row in rows:
        writer.writerow(_cell(value) for value in row)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": "attachment; filename=reconciliation.csv",
            "Cache-Control": "no-store",
        },
    )
