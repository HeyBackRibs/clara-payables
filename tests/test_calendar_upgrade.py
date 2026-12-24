from datetime import datetime
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from payables import calendar, db, safety
from payables.seed import DEMO_PASSWORD, DEMO_USERS, seed


def _assert_upgrade_blocked(conn: psycopg.Connection) -> None:
    with pytest.raises(db.LegacyWorkspaceError, match="calendar"), conn.transaction():
        db.migrate(conn)
    assert conn.execute("SELECT to_regclass('public.safety_calendar')").fetchone() == (
        None,
    )
    assert (
        conn.execute(
            "SELECT version FROM schema_migrations WHERE version >= '030'"
        ).fetchall()
        == []
    )


def test_upgrade_requires_original_calendar_and_allows_restart(
    _cluster: psycopg.Connection,
) -> None:
    dsn = make_conninfo(_cluster.info.dsn, dbname="payables_calendar_upgrade")
    directory = Path(__file__).resolve().parents[1] / "sql"
    at = datetime(2026, 12, 24, 17, 1, tzinfo=calendar.SP)
    requested = at.date()
    _cluster.execute("CREATE DATABASE payables_calendar_upgrade")
    try:
        with db.connect(dsn) as conn:
            with conn.transaction():
                conn.execute(
                    "CREATE TABLE schema_migrations (version text PRIMARY KEY)"
                )
                for path in sorted(directory.glob("*.sql")):
                    if path.name >= "030":
                        break
                    conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute(
                        "INSERT INTO schema_migrations VALUES (%s)", (path.name,)
                    )
                seed(conn)
                conn.execute(
                    "UPDATE global_flags SET ap_payment_execution_enabled=true"
                )
                effective, version = calendar.resolve(conn, requested, at)
                conn.execute(
                    """INSERT INTO boundary_audit_logs
                       (audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,
                        action,requested_date,effective_settlement_date,calendar_version)
                       VALUES ('legacy','clara-demo','validation',%s,'boleto',true,'quote',%s,%s,%s)""",
                    (at, requested, effective, version),
                )

            # The same rollover date is not proof that the observed calendar matches.
            with conn.transaction():
                conn.execute("""UPDATE provider_calendar SET boleto_cutoff_time='16:00'
                                WHERE business_date='2026-12-24'""")
                observed, changed = calendar.resolve(conn, requested, at)
                assert observed == effective and changed != version
            with conn.transaction():
                _assert_upgrade_blocked(conn)
                conn.execute("""UPDATE provider_calendar SET boleto_cutoff_time='17:00'
                                WHERE business_date='2026-12-24'""")
                assert calendar.resolve(conn, requested, at) == (effective, version)

            # Repairing a gap cannot supply a version for a historic refusal.
            with conn.transaction(force_rollback=True):
                missing = conn.execute("""DELETE FROM provider_calendar
                    WHERE business_date='2026-12-26' RETURNING *""").fetchone()
                with pytest.raises(ValueError, match="^CALENDAR_UNAVAILABLE$"):
                    calendar.resolve(conn, requested, at)
                refusal = conn.execute(
                    """INSERT INTO boundary_audit_logs
                       (audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,
                        action,requested_date,rejection_code,calendar_version)
                       VALUES ('refused','clara-demo','validation',%s,'boleto',false,
                               'quote',%s,'CALENDAR_UNAVAILABLE',NULL) RETURNING *""",
                    (at, requested),
                ).fetchone()
                conn.execute(
                    "INSERT INTO provider_calendar VALUES (%s,%s,%s,%s,%s,%s)", missing
                )
                assert calendar.resolve(conn, requested, at) == (effective, version)
                _assert_upgrade_blocked(conn)
                assert (
                    conn.execute(
                        "SELECT * FROM boundary_audit_logs WHERE audit_id='refused'"
                    ).fetchone()
                    == refusal
                )

            with conn.transaction():
                db.migrate(conn)
                assert conn.execute(
                    "SELECT audit_id, expected_date FROM safety_calendar"
                ).fetchall() == [("legacy", effective)]

        admin = {"email": DEMO_USERS["admin"][1], "password": DEMO_PASSWORD}
        assert safety.stop(dsn, clock=lambda: at, **admin)["enabled"] is False
        restarted = safety.restart(
            dsn,
            clock=lambda: at,
            product="PM-15",
            engineering="ENG-15",
            regressions=True,
            **admin,
        )
        assert restarted["enabled"] is True
    finally:
        _cluster.execute("DROP DATABASE payables_calendar_upgrade WITH (FORCE)")
