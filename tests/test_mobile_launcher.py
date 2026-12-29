import os
import re
import sys
from unittest.mock import patch

import pytest
from flask import Flask

from payables.__main__ import main
from payables.db import connect
from payables.seed import seed
from tests.mobile_helpers import API, login


def _run(*args, port):
    with (
        patch.object(sys, "argv", ["payables", *args]),
        patch.object(Flask, "run", autospec=True) as run,
    ):
        main()
    (app,) = run.call_args.args
    run.assert_called_once_with(
        app, host="127.0.0.1", port=port, debug=False, use_reloader=False
    )
    return app


@pytest.fixture
def postgres_dial(monkeypatch):
    for key in ("DATABASE_URL", "PGHOSTADDR", "PGSERVICE"):
        monkeypatch.delenv(key, raising=False)
    with patch("psycopg.connect") as dial:
        yield dial


@pytest.mark.parametrize("flag", [None, "0", "true", "1 "])
def test_mobile_demo_requires_exact_opt_in_before_connecting(
    monkeypatch, flag, postgres_dial
):
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    if flag is None:
        monkeypatch.delenv("MOBILE_DEMO_ENABLED", raising=False)
    else:
        monkeypatch.setenv("MOBILE_DEMO_ENABLED", flag)
    with pytest.raises(SystemExit, match="MOBILE_DEMO_ENABLED=1"):
        _run("mobile-demo", "--enable-execution", port=8003)
    postgres_dial.assert_not_called()


def test_mobile_demo_rejects_nonlocal_postgres(monkeypatch, capsys, postgres_dial):
    monkeypatch.setenv("MOBILE_DEMO_ENABLED", "1")
    monkeypatch.setenv("PGHOST", "192.0.2.1")
    with pytest.raises(SystemExit) as exc:
        _run("mobile-demo", port=8003)
    postgres_dial.assert_not_called()
    postgres_dial.return_value.__enter__.return_value.execute.assert_not_called()
    assert exc.value.code == 2
    assert "local PostgreSQL" in capsys.readouterr().err


def _flags(conn):
    return conn.execute("""
        SELECT g.ap_payment_execution_enabled, c.ap_payment_execution_enabled,
               g.ap_scheduled_payments_enabled, c.ap_scheduled_payments_enabled
        FROM global_flags g CROSS JOIN companies c
    """).fetchall()


def test_mobile_demo_provisions_only_fresh_local_workspaces(
    _cluster, db, monkeypatch, capsys
):
    monkeypatch.setenv("MOBILE_DEMO_ENABLED", "1")
    monkeypatch.setenv("PGHOST", _cluster.info.host)
    monkeypatch.setenv("PGPORT", str(_cluster.info.port))
    monkeypatch.setenv("PGUSER", _cluster.info.user)
    seed(db)
    db.execute("UPDATE users SET active=false WHERE role='operator'")
    db.commit()
    web = _run("serve", port=8000)
    assert web.test_client().get(f"{API}/session").status_code == 404

    existing = os.environ["DATABASE_URL"]
    foreign = "postgresql://user:secret@192.0.2.1/foreign"
    names = set()
    workspace_ids = set()
    for url, enabled, scheduling, port in (
        (foreign, False, False, 8003),
        (existing, True, False, 8012),
        (existing, False, True, 8013),
        (existing, True, True, 8014),
    ):
        monkeypatch.setenv("DATABASE_URL", url)
        args = ["--port", str(port)]
        if enabled:
            args.append("--enable-execution")
        if scheduling:
            args.append("--enable-scheduling")
        app = _run("mobile-demo", *args, port=port)
        assert os.environ["DATABASE_URL"] == url
        output = capsys.readouterr()
        assert not output.err
        assert re.fullmatch(r"payables_mobile_[0-9a-f]{32}\n", output.out)
        name = output.out.strip()
        assert name not in names
        names.add(name)
        with connect(f"dbname={name}") as demo:
            assert _flags(demo) == [(enabled, enabled, scheduling, scheduling)]
            assert demo.execute("SELECT * FROM history.companies").fetchall() == []
            client = app.test_client()
            with monkeypatch.context() as env:
                env.setenv("PGHOST", "/nonexistent")
                headers = login(client)
                search = client.post(f"{API}/payments/search", headers=headers, json={})
                assert search.json["schedule_enabled"] is scheduling
                workspace_id = search.json["workspace_id"]
                assert workspace_id not in workspace_ids
                workspace_ids.add(workspace_id)
            demo.execute("UPDATE users SET active=false WHERE role='operator'")
            demo.commit()
            assert client.get(f"{API}/session").get_json()["user"] is None

    assert _flags(db) == [(False, False, False, False)]
    assert db.execute("SELECT active FROM users WHERE role='operator'").fetchall() == [
        (False,)
    ]
