import argparse
import json
from datetime import date, datetime
from getpass import getpass
from pathlib import Path
from time import sleep
from zoneinfo import ZoneInfo

import psycopg

from . import safety
from .app import create_app
from .balances import snapshot
from .db import LegacyWorkspaceError, connect, migrate
from .decisions import DecisionError
from .history import import_history
from .mobile_launcher import launch
from .pilot import html_report, read_evidence, report
from .publisher import publish
from .recovery import RecoveryError, sweep
from .scheduler import run_due
from .seed import seed


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m payables")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser(
        "schedule", help="Run due São Paulo schedules and eligible noon retries once"
    )
    commands.add_parser(
        "recover", help="Reconcile interrupted payments once, without resending"
    )
    commands.add_parser("snapshot", help="Record the 23:59 São Paulo balance if due")
    history = commands.add_parser("import-history")
    history.add_argument("directory", type=Path)
    history.add_argument(
        "--through",
        type=date.fromisoformat,
        help="Declare a verified 90-day snapshot ending on this date",
    )
    commands.add_parser("publish", help="Deliver one page of local outbox events")
    pilot = commands.add_parser("pilot-report", help="Read-only 90-day internal report")
    pilot.add_argument("--through", type=date.fromisoformat, required=True)
    pilot.add_argument("--html", action="store_true")
    source = pilot.add_mutually_exclusive_group()
    source.add_argument("--workspace", action="store_true")
    source.add_argument("--evidence", type=Path)
    controls = commands.add_parser(
        "safety", help="Monitor payment safety or operate the emergency switch"
    )
    actions = controls.add_subparsers(dest="action", required=True)
    actions.add_parser("status").add_argument("--sla-seconds", type=int)
    for op in ("evaluate", "watch"):
        actions.add_parser(op).add_argument(
            "--continuous",
            action="store_true",
            help="Repeat every 15 seconds in a separate process",
        )
    for op in ("stop", "restart"):
        operator = actions.add_parser(op)
        operator.add_argument("--email", required=True)
        if op == "restart":
            operator.add_argument("--product", required=True)
            operator.add_argument("--engineering", required=True)
            operator.add_argument(
                "--remediation",
                help="Reviewed remediation reference for a safety breach",
            )
            operator.add_argument(
                "--clearance", help="Incident evidence digest from safety status"
            )
            operator.add_argument(
                "--regressions-passed", action="store_true", required=True
            )
    commands.add_parser("serve").add_argument("--port", type=int, default=8000)
    mobile = commands.add_parser(
        "mobile-demo", help="Create a fresh local demo workspace", allow_abbrev=False
    )
    mobile.add_argument("--port", type=int, default=8003)
    mobile.add_argument(
        "--enable-execution", action="store_true", help="Allow simulated payments"
    )
    mobile.add_argument(
        "--enable-scheduling", action="store_true", help="Allow simulated schedules"
    )
    args = parser.parse_args()

    if args.command == "mobile-demo":
        try:
            launch(
                args.port,
                enable_execution=args.enable_execution,
                enable_scheduling=args.enable_scheduling,
            )
        except (psycopg.Error, ValueError, OSError):
            parser.error("Check local PostgreSQL settings, CREATEDB access and port.")
        return

    try:
        if args.command == "safety":
            if args.action == "status":
                result = safety.status(sla_seconds=args.sla_seconds)
            elif args.action in ("evaluate", "watch"):
                worker = safety.evaluate if args.action == "evaluate" else safety.watch
                while True:
                    result = worker()
                    if not args.continuous:
                        break
                    print(
                        json.dumps(result, default=datetime.isoformat, sort_keys=True),
                        flush=True,
                    )
                    sleep(15)
            else:
                credentials = {
                    "email": args.email,
                    "password": getpass("Demo admin password: "),
                }
                if args.action == "stop":
                    result = safety.stop(**credentials)
                else:
                    result = safety.restart(
                        **credentials,
                        product=args.product,
                        engineering=args.engineering,
                        regressions=args.regressions_passed,
                        remediation=args.remediation,
                        clearance=args.clearance,
                    )
            print(json.dumps(result, default=datetime.isoformat, sort_keys=True))
            if result.get("paged") or result.get("master_within_deadline") is False:
                raise SystemExit(1)
            return
        if args.command == "publish":
            print(f"Acknowledged {publish()} events.")
            return
        if args.command == "pilot-report":
            try:
                evidence = read_evidence(args.evidence) if args.evidence else None
                with connect() as conn:
                    result = report(
                        conn, args.through, workspace=args.workspace, evidence=evidence
                    )
            except (TypeError, ValueError, KeyError, OverflowError, OSError):
                parser.error(
                    "Check the reporting window, local database and evidence inputs."
                )
            print(
                html_report(result) if args.html else json.dumps(result, sort_keys=True)
            )
            return
        if args.command == "schedule":
            run_due()
            return
        if args.command == "recover":
            sweep()
            return
        with connect() as conn:
            if args.command == "init":
                migrate(conn)
                seed(conn)
            elif args.command == "import-history":
                counts = import_history(conn, args.directory, through=args.through)
            elif args.command == "snapshot":
                recorded = snapshot(
                    conn, "clara-demo", datetime.now(ZoneInfo("America/Sao_Paulo"))
                )
    except (LegacyWorkspaceError, RecoveryError, DecisionError) as exc:
        parser.error(str(exc))
    except psycopg.Error:
        parser.error(
            "Database operation failed. Check the local DATABASE_URL and schema."
        )
    except (ValueError, OSError):
        parser.error("Check the local DATABASE_URL and input files.")

    if args.command == "import-history":
        print(json.dumps(counts, sort_keys=True))
    elif args.command == "snapshot":
        print("Snapshot recorded." if recorded else "Snapshot skipped.")
    elif args.command == "serve":
        create_app().run(
            host="127.0.0.1", port=args.port, debug=False, use_reloader=False
        )


if __name__ == "__main__":
    main()
