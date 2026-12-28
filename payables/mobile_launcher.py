import os
from uuid import uuid4

from psycopg import sql
from psycopg.conninfo import make_conninfo

from .app import _build_app
from .db import connect, migrate
from .seed import seed


def launch(port: int, *, enable_execution: bool, enable_scheduling: bool) -> None:
    if os.getenv("MOBILE_DEMO_ENABLED") != "1":
        raise SystemExit("Set MOBILE_DEMO_ENABLED=1 to launch the local mobile demo.")
    if not 1 <= port <= 65535:
        raise SystemExit("Use a port from 1 to 65535.")

    name = f"payables_mobile_{uuid4().hex}"
    with connect("dbname=postgres") as admin:
        admin.autocommit = True
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(
                sql.Identifier(name)
            )
        )
        print(name, flush=True)
        dsn = make_conninfo(
            dbname=name,
            host=admin.info.host,
            port=admin.info.port,
            user=admin.info.user,
        )

    with connect(dsn) as conn:
        migrate(conn)
        seed(conn)
        if enable_execution or enable_scheduling:
            flags = (enable_execution, enable_scheduling)
            conn.execute(
                "UPDATE global_flags SET ap_payment_execution_enabled=%s, "
                "ap_scheduled_payments_enabled=%s",
                flags,
            )
            conn.execute(
                "UPDATE companies SET ap_payment_execution_enabled=%s, "
                "ap_scheduled_payments_enabled=%s WHERE company_id='clara-demo'",
                flags,
            )

    _build_app(dsn, mobile=True).run(
        host="127.0.0.1", port=port, debug=False, use_reloader=False
    )
