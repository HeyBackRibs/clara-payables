import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from payables.app import create_app
from payables.db import connect, migrate
from payables.seed import seed


@pytest.fixture
def local_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for key in ("DATABASE_URL", "PGHOST", "PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


@pytest.mark.parametrize(
    ("dsn", "env"),
    [
        (None, {}),
        ("host=localhost", {}),
        ("postgresql://192.0.2.1/demo", {}),
        ("dbname=demo", {"PGHOST": "192.0.2.1"}),
        ("dbname=demo service=other", {}),
        ("dbname=demo", {"PGSERVICE": "other"}),
        ("dbname=demo host=/tmp", {"PGHOSTADDR": "192.0.2.1"}),
        ("dbname=demo host=localhost hostaddr=192.0.2.1", {}),
        ("dbname=demo host=localhost,127.0.0.1", {}),
        ("dbname=demo hostaddr=127.0.0.1,127.0.0.2", {}),
    ],
)
def test_rejects_unsafe_connections_before_dialing(
    local_env: pytest.MonkeyPatch, dsn: str | None, env: dict[str, str]
) -> None:
    for key, value in env.items():
        local_env.setenv(key, value)
    with patch("psycopg.connect") as dial:
        with pytest.raises(ValueError):
            connect(dsn)
        dial.assert_not_called()


@pytest.mark.parametrize("source", ["dsn", "PGHOST"])
def test_localhost_bypasses_dns(local_env: pytest.MonkeyPatch, source: str) -> None:
    dsn = "dbname=demo"
    if source == "PGHOST":
        local_env.setenv("PGHOST", "localhost")
    else:
        dsn += " host=localhost"
    local_env.setenv("DATABASE_URL", dsn)
    with patch("psycopg.connect") as dial:
        connect()
        assert dial.call_args.kwargs["host"] == "127.0.0.1"


def test_init_and_login_ignore_user_schema(_cluster: psycopg.Connection) -> None:
    dsn = make_conninfo(_cluster.info.dsn, dbname="payables_shadow")
    _cluster.execute("CREATE DATABASE payables_shadow")
    try:
        with psycopg.connect(dsn) as setup:
            setup.execute("CREATE SCHEMA AUTHORIZATION CURRENT_USER")
            assert setup.execute("SELECT current_schema = current_user").fetchone() == (
                True,
            )
            setup.execute("ALTER DATABASE payables_shadow SET timezone = 'UTC'")
            setup.execute(
                "ALTER DATABASE payables_shadow SET default_transaction_isolation = 'serializable'"
            )

        with connect(dsn) as conn:
            assert conn.execute("SHOW search_path").fetchone() == ("public",)
            assert conn.execute("SHOW TimeZone").fetchone() == ("America/Sao_Paulo",)
            assert conn.execute("SHOW default_transaction_isolation").fetchone() == (
                "read committed",
            )
            migrate(conn)
            seed(conn)

        client = create_app(dsn).test_client()
        client.get("/login")
        with client.session_transaction() as session:
            token = session["csrf_token"]
        response = client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "operator@clara.test",
                "role": "operator",
                "password": "clara-demo",
            },
        )
        assert response.status_code == 303 and response.location == "/"
        assert "operator@clara.test" in client.get("/").text
    finally:
        _cluster.execute("DROP DATABASE payables_shadow WITH (FORCE)")


def test_recover_legacy_role_workspace(_cluster: psycopg.Connection) -> None:
    root = Path(__file__).resolve().parents[1]
    dsn = make_conninfo(_cluster.info.dsn, dbname="payables_legacy")
    legacy = ["001_workspace.sql", "002_payments.sql", "003_history.sql"]
    versions = "SELECT version FROM public.schema_migrations ORDER BY version"
    recover = [
        "psql",
        "-X",
        "-v",
        "ON_ERROR_STOP=1",
        "-d",
        dsn,
        "-f",
        root / "scripts" / "recover-legacy-workspace.sql",
    ]
    _cluster.execute("CREATE DATABASE payables_legacy")
    try:
        with psycopg.connect(dsn) as setup:
            setup.execute("CREATE SCHEMA AUTHORIZATION CURRENT_USER")
            assert setup.execute("SELECT current_schema").fetchone() == (
                "payables_test",
            )
            setup.execute(
                "CREATE TABLE public.schema_migrations (version text PRIMARY KEY)"
            )
            for name in legacy:
                setup.execute((root / "sql" / name).read_text(encoding="utf-8"))
                setup.execute(
                    "INSERT INTO public.schema_migrations VALUES (%s)", (name,)
                )
            seed(setup)
            setup.execute(
                """
                UPDATE users SET active = false WHERE user_id = 'demo-001';
                UPDATE companies SET balance_centavos = 20123;
                INSERT INTO ledger_entries VALUES
                    ('top-up', 'clara-demo', NULL, 'FUNDING', 123, 20123,
                     TIMESTAMPTZ '2026-12-22 08:00:00 America/Sao_Paulo');
                CREATE TABLE unrelated AS SELECT 42 AS marker;
                SET LOCAL history.importing = 'on';
                INSERT INTO history.companies VALUES
                    ('archive', '00000000000002', 'retail', 'small', 1, 'none', false)
                """
            )

        result = subprocess.run(
            [sys.executable, "-m", "payables", "init"],
            check=False,
            cwd=root,
            env={**os.environ, "DATABASE_URL": dsn},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 2
        assert "recover-legacy-workspace.sql" in result.stderr

        with psycopg.connect(dsn, autocommit=True) as db:
            public_tables = (
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
            assert db.execute(public_tables).fetchall() == [("schema_migrations",)]
            assert db.execute(versions).fetchall() == [(name,) for name in legacy]
            db.execute("CREATE TABLE public.users AS SELECT 17 AS marker")
            result = subprocess.run(recover, check=False, capture_output=True)
            assert result.returncode == 3
            assert db.execute("SELECT * FROM public.users").fetchall() == [(17,)]
            db.execute("DROP TABLE public.users")
            assert db.execute(public_tables).fetchall() == [("schema_migrations",)]
            db.execute("ALTER TABLE ledger_entries RENAME TO missing_ledger")
            result = subprocess.run(recover, check=False, capture_output=True)
            assert result.returncode == 3
            assert db.execute(public_tables).fetchall() == [("schema_migrations",)]
            assert db.execute(versions).fetchall() == [(name,) for name in legacy]
            db.execute("ALTER TABLE missing_ledger RENAME TO ledger_entries")

        subprocess.run(recover, check=True)
        with connect(dsn) as db:
            migrate(db)
            seed(db)
            db.commit()
            expected = [
                *legacy,
                "004_payment_integrity.sql",
                "005_dispatch_evidence.sql",
            ]
            assert db.execute(versions).fetchall() == [(name,) for name in expected]
            assert db.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = current_user"
            ).fetchall() == [("unrelated",)]
            assert db.execute("SELECT * FROM payables_test.unrelated").fetchall() == [
                (42,)
            ]
            assert db.execute("SELECT balance_centavos FROM companies").fetchall() == [
                (20123,)
            ]
            assert db.execute(
                "SELECT user_id FROM users WHERE NOT active"
            ).fetchall() == [("demo-001",)]
            assert db.execute(
                """
                SELECT entry_id, entry_type, amount_centavos, available_balance_after_centavos
                FROM ledger_entries ORDER BY entry_id
                """
            ).fetchall() == [
                ("demo-funding", "FUNDING", 20000, 20000),
                ("top-up", "FUNDING", 123, 20123),
            ]
            assert db.execute(
                "SELECT company_id FROM history.companies"
            ).fetchall() == [("archive",)]
            with (
                pytest.raises(psycopg.errors.RaiseException, match="HISTORY_READ_ONLY"),
                db.transaction(),
            ):
                db.execute("DELETE FROM history.companies")
            for statement in (
                "DELETE FROM ledger_entries",
                "DELETE FROM bill_external_settlements",
            ):
                with (
                    pytest.raises(
                        psycopg.errors.CheckViolation, match="Immutable data"
                    ),
                    db.transaction(),
                ):
                    db.execute(statement)
    finally:
        _cluster.execute("DROP DATABASE payables_legacy WITH (FORCE)")
