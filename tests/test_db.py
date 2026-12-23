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
