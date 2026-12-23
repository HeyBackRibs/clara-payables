from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

_SP = ZoneInfo("America/Sao_Paulo")


def balance(
    conn: Connection, company_id: str, *, as_of: datetime | None = None
) -> dict[str, int]:
    posted, held = conn.execute(
        """
        SELECT sum(CASE WHEN entry_type IN ('FUNDING', 'REVERSAL') THEN amount_centavos
                        WHEN entry_type = 'DEBIT' THEN -amount_centavos END),
               sum(amount_centavos) FILTER (WHERE entry_type = 'HOLD' AND NOT EXISTS (
                   SELECT 1 FROM public.ledger_entries AS resolution
                   WHERE resolution.company_id = entry.company_id
                     AND resolution.payment_id = entry.payment_id
                     AND resolution.entry_type IN ('DEBIT', 'RELEASE')
                     AND resolution.created_at_sp <= coalesce(%(cutoff)s, 'infinity'::timestamptz)
               ))
        FROM public.ledger_entries AS entry
        WHERE company_id = %(company)s
          AND created_at_sp <= coalesce(%(cutoff)s, 'infinity'::timestamptz)
        """,
        {"company": company_id, "cutoff": as_of},
    ).fetchone()
    posted, held = int(posted or 0), int(held or 0)
    return {
        "posted_balance_centavos": posted,
        "active_holds_centavos": held,
        "available_balance_centavos": posted - held,
    }


def entries(conn: Connection, company_id: str) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT entry_id, payment_id, entry_type, amount_centavos, created_at_sp
            FROM public.ledger_entries WHERE company_id = %s
            ORDER BY created_at_sp DESC, entry_id DESC
            """,
            (company_id,),
        )
        rows = cursor.fetchall()
    for row in rows:
        row["created_at_sp"] = row["created_at_sp"].astimezone(_SP)
    return rows


def snapshot(conn: Connection, company_id: str, now: datetime) -> bool:
    if now.utcoffset() is None:
        raise ValueError("Snapshot time must be timezone-aware")
    local = now.astimezone(_SP)
    if (local.hour, local.minute) != (23, 59):
        return False

    day = local.date().isoformat()
    payload = {"snapshot_date_sp": day, **balance(conn, company_id, as_of=local)}
    result = conn.execute(
        """
        INSERT INTO public.outbox_events
            (event_id, company_id, event_name, business_key, occurred_at_sp, payload)
        VALUES (%s, %s, 'ap_account_balance_snapshot', %s, %s, %s)
        ON CONFLICT (company_id, event_name, business_key) DO NOTHING
        """,
        (uuid4(), company_id, f"{company_id}:{day}", local, Jsonb(payload)),
    )
    return result.rowcount == 1
