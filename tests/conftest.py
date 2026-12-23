import os
import shutil
import subprocess
from collections.abc import Iterator
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from payables.db import connect, migrate


@pytest.fixture(scope="session")
def _cluster() -> Iterator[psycopg.Connection]:
    postgres = shutil.which("postgres")
    if not postgres:
        pytest.fail("PostgreSQL 16 server binaries must be on PATH")
    binaries = Path(postgres).resolve().parent
    with TemporaryDirectory(dir="/tmp") as root, pytest.MonkeyPatch.context() as env:
        for key in list(os.environ):
            if key.startswith("PG") or key == "DATABASE_URL":
                env.delenv(key)
        data = Path(root) / "data"
        subprocess.run(
            [
                binaries / "initdb",
                "-D",
                data,
                "-U",
                "payables_test",
                "--locale=C",
                "--encoding=UTF8",
                "--no-sync",
                "--auth-local=trust",
                "--auth-host=reject",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        ctl = [binaries / "pg_ctl", "-D", data, "-w"]
        options = f"-F -c listen_addresses= -k {root} -p 5432"
        try:
            subprocess.run(
                [*ctl, "-l", Path(root) / "postgres.log", "-o", options, "start"],
                check=True,
            )
            dsn = make_conninfo(
                host=root, port=5432, user="payables_test", dbname="postgres"
            )
            with psycopg.connect(dsn, autocommit=True) as admin:
                if admin.info.server_version // 10000 != 16:
                    pytest.fail("PostgreSQL 16 is required")
                admin.execute("CREATE DATABASE payables_template")
                with connect(
                    make_conninfo(dsn, dbname="payables_template")
                ) as template:
                    migrate(template)
                yield admin
        finally:
            if (data / "postmaster.pid").exists():
                subprocess.run([*ctl, "-m", "immediate", "stop"], check=True)


@pytest.fixture
def database_url(
    _cluster: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> Iterator[str]:
    dsn = make_conninfo(_cluster.info.dsn, dbname="payables_test")
    _cluster.execute("CREATE DATABASE payables_test TEMPLATE payables_template")
    try:
        monkeypatch.setenv("DATABASE_URL", dsn)
        yield dsn
    finally:
        _cluster.execute("DROP DATABASE payables_test WITH (FORCE)")


@pytest.fixture
def wait_for_blocked(db: psycopg.Connection):
    def wait(future: Future, blocker: int) -> int:
        deadline = monotonic() + 5
        while True:
            row = db.execute(
                """SELECT pid FROM pg_locks
                   WHERE NOT granted AND %s = ANY(pg_blocking_pids(pid))""",
                (blocker,),
            ).fetchone()
            if row:
                return row[0]
            assert not future.done() and monotonic() < deadline

    return wait


@pytest.fixture
def premature_resolutions() -> str:
    return """
        SELECT company_id, payment_id, p.dispatch_state, l.entry_type, l.amount_centavos
        FROM payments p JOIN ledger_entries l USING (company_id, payment_id)
        WHERE l.entry_type IN ('DEBIT', 'RELEASE') AND p.dispatch_state IS NOT NULL
          AND (p.dispatch_state <> 'TERMINAL' OR NOT EXISTS (
              SELECT 1 FROM reconciliation_logs r
              WHERE r.company_id = p.company_id AND r.payment_id = p.payment_id
                AND r.attempt_id = p.attempt_id AND r.idempotency_key = p.idempotency_key
                AND r.created_at_sp <= l.created_at_sp
                AND r.status = CASE l.entry_type WHEN 'DEBIT' THEN 'CONFIRMED_PAID'
                                    ELSE 'DEFINITIVE_FAILED' END
          ))
    """


@pytest.fixture
def db(database_url: str, premature_resolutions: str) -> Iterator[psycopg.Connection]:
    with connect(database_url) as conn:
        yield conn
        assert conn.execute(premature_resolutions).fetchall() == []
