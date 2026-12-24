import argparse
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from .app import create_app
from .balances import snapshot
from .db import LegacyWorkspaceError, connect, migrate
from .history import import_history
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
    commands.add_parser("serve").add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    try:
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
    except (LegacyWorkspaceError, RecoveryError) as exc:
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
