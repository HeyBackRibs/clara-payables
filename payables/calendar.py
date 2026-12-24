from datetime import date, datetime
from hashlib import sha256
from zoneinfo import ZoneInfo

from psycopg import Connection

SP = ZoneInfo("America/Sao_Paulo")


def resolve(conn: Connection, requested: date, now: datetime) -> tuple[date, str]:
    if now.utcoffset() is None:
        raise ValueError("CALENDAR_UNAVAILABLE")
    local = now.astimezone(SP)
    today = local.date()
    start = max(requested, today)
    # Keep even missing dates stable until the boundary audit captures its own evidence.
    conn.execute("""
        DO $$ BEGIN
            IF NOT current_setting('transaction_read_only')::boolean THEN
                LOCK TABLE public.provider_calendar IN SHARE MODE;
            END IF;
        END $$
    """)
    rows = conn.execute(
        """
        SELECT business_date, is_business_day, boleto_cutoff_time, timezone
        FROM public.provider_calendar
        WHERE business_date BETWEEN %(start)s AND (
            SELECT min(business_date) FROM public.provider_calendar
            WHERE business_date >= %(start)s AND is_business_day
              AND (business_date > %(today)s OR boleto_cutoff_time >= %(clock)s)
        )
          AND boleto_cutoff_time IS DISTINCT FROM time '24:00'
        ORDER BY business_date
        """,
        {"start": start, "today": today, "clock": local.time()},
    )
    version = sha256()
    for offset, (day, business, cutoff, zone) in enumerate(rows):
        if (
            (day - start).days != offset
            or zone != SP.key
            or (business and cutoff is None)
        ):
            break
        version.update(f"{day}|{business}|{cutoff}|{zone}\n".encode())
        if business and (day > today or local.time() <= cutoff):
            return day, version.hexdigest()
    raise ValueError("CALENDAR_UNAVAILABLE")
