import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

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
def db(database_url: str) -> Iterator[psycopg.Connection]:
    with connect(database_url) as conn:
        yield conn
