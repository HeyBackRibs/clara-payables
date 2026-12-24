import os
from ipaddress import ip_address
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict

from .calendar import resolve


class LegacyWorkspaceError(Exception):
    """An upgrade needs operator intervention before activation."""


def connect(dsn: str | None = None) -> psycopg.Connection:
    if dsn is None:
        dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise ValueError("DATABASE_URL is required")
    params = conninfo_to_dict(dsn)
    if not params.get("dbname"):
        raise ValueError("DATABASE_URL must name a database")

    # libpq can redirect even a socket DSN via a service or hostaddr override.
    if "service" in params or os.getenv("PGSERVICE") or os.getenv("PGHOSTADDR"):
        raise ValueError("Use a direct local PostgreSQL connection")
    host = params.get("host") or os.getenv("PGHOST", "")
    if "," in host or "," in params.get("hostaddr", ""):
        raise ValueError("Use one local PostgreSQL host")
    if host == "localhost":
        params["host"] = "127.0.0.1"
    elif host and not host.startswith("/") and not ip_address(host).is_loopback:
        raise ValueError("Only local PostgreSQL connections are allowed")
    if params.get("hostaddr") and not ip_address(params["hostaddr"]).is_loopback:
        raise ValueError("Only local PostgreSQL connections are allowed")

    params["options"] = (
        "-c search_path=public -c timezone=America/Sao_Paulo "
        "-c default_transaction_isolation=read\\ committed"
    )
    return psycopg.connect(**params)


def lock_flags(conn: psycopg.Connection, company: str) -> tuple[bool, bool]:
    # Combined shutdown writes take the singleton before the company, too.
    master = conn.execute(
        """SELECT ap_payment_execution_enabled, ap_scheduled_payments_enabled
           FROM public.global_flags FOR SHARE"""
    ).fetchone()
    allowed = conn.execute(
        """SELECT ap_payment_execution_enabled, ap_scheduled_payments_enabled
           FROM public.companies WHERE company_id=%s FOR UPDATE""",
        (company,),
    ).fetchone()
    if not master or not allowed:
        return False, False
    return master[0] and allowed[0], master[1] and allowed[1]


def _restore_calendar_evidence(conn):
    # The new trigger holds off concurrent audit writers until this upgrade commits.
    rows = conn.execute("""
        SELECT audit_id, requested_date, decided_at_sp, calendar_version
        FROM public.boundary_audit_logs
        WHERE company_id='clara-demo' AND rail_classification='boleto'
          AND boundary NOT IN ('import','history') AND action NOT IN ('import','reconcile')
          AND (calendar_version IS NOT NULL OR rejection_code='CALENDAR_UNAVAILABLE'
               OR (accepted AND action IN ('quote','submit','approve','submit_code','approve_code',
                    'batch_submit_code','batch_approve_code','reserve','schedule','retry',
                    'dispatch','pay','batch_review','batch_retry')))
    """)
    for audit, requested, at, original in rows:
        error = "Cannot verify historical calendar. Restore the original provider calendar or see README.md before upgrading."
        if not requested or not original:
            raise LegacyWorkspaceError(error)
        try:
            expected, version = resolve(conn, requested, at)
        except ValueError as exc:
            raise LegacyWorkspaceError(error) from exc
        if version != original:
            raise LegacyWorkspaceError(error)
        conn.execute(
            "INSERT INTO public.safety_calendar (audit_id,expected_date) VALUES (%s,%s)",
            (audit, expected),
        )


def migrate(conn: psycopg.Connection) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('payables.migrations'))")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS public.schema_migrations (version text PRIMARY KEY)"
    )
    applied = {
        row[0] for row in conn.execute("SELECT version FROM public.schema_migrations")
    }
    if "002_payments.sql" in applied and conn.execute(
        "SELECT to_regclass('public.companies') IS NULL"
        " OR to_regclass('public.payments') IS NULL"
        " OR to_regprocedure('public.reject_mutation()') IS NULL"
    ).fetchone() == (True,):
        raise LegacyWorkspaceError(
            "Recorded workspace migrations are missing objects in public. "
            "Stop the service, back up the database and see README.md before "
            "running scripts/recover-legacy-workspace.sql as the original role."
        )
    directory = Path(__file__).resolve().parents[1] / "sql"
    for path in sorted(directory.glob("*.sql")):
        if path.name not in applied:
            conn.execute(path.read_text(encoding="utf-8"))
            if path.name == "030_calendar_evidence.sql":
                _restore_calendar_evidence(conn)
            conn.execute(
                "INSERT INTO public.schema_migrations VALUES (%s)", (path.name,)
            )
