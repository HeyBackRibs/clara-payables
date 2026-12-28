import re
import secrets
from datetime import date, datetime, timedelta
from uuid import uuid4

from flask import (
    Flask,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
)
from flask.typing import ResponseReturnValue
from werkzeug.security import check_password_hash, generate_password_hash

from . import approvals, batches, demo, dispatch, reconciliation, safety, weekly
from .adapter import local_registry
from .balances import balance, entries
from .boletos import MAX_BYTES
from .calendar import SP
from .capture import capture, read_upload
from .dashboard import STATUSES, payments, record_view
from .db import connect, lock_flags
from .decisions import DecisionError
from .reservation import Claim
from .seed import DEMO_PASSWORD, DEMO_USERS

_COMPANY = "clara-demo"
_ROLES = ("operator", "approver", "admin")
_SECRET = secrets.token_bytes(32)
_DUMMY_HASH = generate_password_hash(secrets.token_urlsafe())


def _csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe()
    return session["csrf_token"]


def _brl(centavos: int) -> str:
    reais, cents = divmod(abs(centavos), 100)
    whole = f"{reais:,}".replace(",", ".")
    return f"{'-' if centavos < 0 else ''}R$ {whole},{cents:02d}"


def _document(value: str) -> str:
    if re.fullmatch(r"[A-Z0-9]{12}[0-9]{2}", value):
        return f"{value[:2]}.{value[2:5]}.{value[5:8]}/{value[8:12]}-{value[12:]}"
    if re.fullmatch(r"[0-9]{11}", value):
        return f"{value[:3]}.{value[3:6]}.{value[6:9]}-{value[9:]}"
    return value


def _payment_filters() -> dict:
    # Payee names and documents stay out of browser history and server access URLs.
    args = request.form
    tab = request.args.get("tab", "overview")
    q = args.get("q", "").strip()
    status = args.get("status", "")
    rail = args.get("rail", "")
    if (
        tab not in ("overview", "pending", "drafts")
        or len(q) > 150
        or "\x00" in q
        or (status and status not in STATUSES)
        or rail not in ("", "boleto")
    ):
        abort(400, "Invalid payment search or filter.")

    def parse_date(key: str) -> date | None:
        value = args.get(key)
        if not value:
            return None
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            abort(400, "Use a valid due date.")
        if value != parsed.isoformat():
            abort(400, "Use YYYY-MM-DD for the due date.")
        return parsed

    start, end = parse_date("due_from"), parse_date("due_to")
    if start and end and start > end:
        abort(400, "The first due date must be on or before the last.")
    return {
        "tab": tab,
        "q": q,
        "status": status,
        "rail": rail,
        "due_from": start,
        "due_to": end,
    }


def create_app(dsn: str | None = None) -> Flask:
    app = Flask(__name__)
    app.add_template_filter(_brl, "brl")
    app.add_template_filter(_document, "document")
    app.config.update(
        DEBUG=False,
        SECRET_KEY=_SECRET,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=16_384,
        QUOTE_CLOCK=lambda: datetime.now(SP),
    )

    registry = local_registry(dsn, _COMPANY, lambda: app.config["QUOTE_CLOCK"]())

    @app.after_request
    def prevent_caching(response: Response) -> Response:
        response.cache_control.no_store = True
        return response

    @app.before_request
    def authorize() -> None:
        upload = request.endpoint == "draft" and request.view_args["action"] == "upload"
        if upload:
            # Raw upload: bound the file itself, not a multipart envelope.
            # Read one sentinel byte to detect oversize streams without Content-Length.
            request.max_content_length = MAX_BYTES + 1
        if (
            "company_id" in request.args
            or (
                request.method == "POST" and not upload and "company_id" in request.form
            )
            or "X-Company-Id" in request.headers
        ):
            abort(403)
        if request.method == "POST":
            token = (
                request.headers.get("X-CSRF-Token", "")
                if upload
                else request.form.get("csrf_token", "")
            )
            if not token.isascii() or not secrets.compare_digest(token, _csrf_token()):
                abort(403)

        if request.endpoint == "static" or "company_id" not in session:
            return
        if (
            session["company_id"] != _COMPANY
            or session.get("role") not in _ROLES
            or "user_id" not in session
            or "email" not in session
        ):
            session.clear()

    @app.route("/login", methods=["GET", "POST"])
    def login() -> ResponseReturnValue:
        email = request.form.get("email", "").strip()
        role = request.form.get("role", "")
        error = None
        if request.method == "POST":
            if "\x00" in email or "\x00" in role:
                abort(400)
            with connect(dsn) as conn:
                row = conn.execute(
                    """
                    SELECT password_hash, user_id, email, role FROM public.users
                    WHERE company_id = %s AND email = %s AND role = %s AND active
                    """,
                    (_COMPANY, email, role),
                ).fetchone()
            valid = check_password_hash(
                row[0] if row else _DUMMY_HASH, request.form.get("password", "")
            )
            if valid and row and role in _ROLES:
                _, user_id, account_email, account_role = row
                session.clear()
                session.update(
                    company_id=_COMPANY,
                    user_id=user_id,
                    email=account_email,
                    role=account_role,
                )
                return redirect("/", code=303)
            error = "Invalid email, password or role."
        return render_template(
            "login.html",
            csrf_token=_csrf_token(),
            error=error,
            email=email,
            role=role,
            demo_users=DEMO_USERS,
            demo_password=DEMO_PASSWORD,
        ), 401 if error else 200

    @app.route("/", methods=["GET", "POST"])
    @app.get("/account", endpoint="account")
    @app.get("/account/reconciliation.csv", endpoint="reconciliation_csv")
    def workspace() -> ResponseReturnValue:
        if "company_id" not in session:
            return redirect("/login")
        account = request.endpoint == "account"
        with connect(dsn) as conn:
            # Membership, KPIs, rows and the view event must describe the same snapshot.
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            if request.endpoint == "reconciliation_csv":
                conn.execute("SET TRANSACTION READ ONLY")
            member = conn.execute(
                """
                SELECT c.name, u.email, u.role,
                       c.ap_scheduled_payments_enabled AND EXISTS (
                           SELECT FROM public.global_flags WHERE ap_scheduled_payments_enabled
                       )
                FROM public.users u JOIN public.companies c USING (company_id)
                WHERE u.company_id = %s AND u.user_id = %s AND u.role = %s
                  AND u.email = %s AND u.active
                """,
                (_COMPANY, session["user_id"], session["role"], session["email"]),
            ).fetchone()
            if not member:
                session.clear()
                return redirect("/login")
            name, email, role, schedule_enabled = member
            if request.endpoint == "reconciliation_csv":
                if role != "admin":
                    abort(403)
                return reconciliation.download(conn, _COMPANY)
            values = balance(conn, _COMPANY)
            if account:
                values["entries"] = entries(conn, _COMPANY)
            else:
                filters = _payment_filters()
                if role == "admin":
                    values["safety"] = safety.dashboard(
                        conn, app.config["QUOTE_CLOCK"]().astimezone(SP)
                    )
                values.update(payments(conn, _COMPANY, **filters))
                tab = filters.pop("tab")
                applied = {k: v for k, v in filters.items() if v}
                values.update(
                    tab=tab,
                    filters=filters,
                    statuses=STATUSES,
                    applied=applied,
                    filter_count=len(applied) - ("q" in applied),
                )
                if request.method != "HEAD":
                    record_view(conn, _COMPANY, role, tab, values["pending_count"])
            return render_template(
                "workspace.html",
                csrf_token=_csrf_token(),
                company_name=name,
                email=email,
                role=role,
                demo_request_id=str(uuid4()) if role == "operator" else None,
                schedule_enabled=schedule_enabled,
                earliest_schedule=(
                    app.config["QUOTE_CLOCK"]().astimezone(SP).date()
                    + timedelta(days=1)
                    if schedule_enabled
                    else None
                ),
                account=account,
                **values,
            )

    @app.get("/weekly")
    @app.post("/weekly/review")
    def weekly_run() -> ResponseReturnValue:
        writing = request.method == "POST"
        if not writing and "company_id" not in session:
            return redirect("/login")
        if session.get("company_id") != _COMPANY or session.get("role") != "operator":
            abort(403)
        user = session["user_id"]
        with connect(dsn) as conn:
            if writing:
                lock_flags(conn, _COMPANY)
            else:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            member = conn.execute(
                """SELECT c.name, c.ap_payment_execution_enabled AND EXISTS (
                       SELECT FROM global_flags WHERE ap_payment_execution_enabled
                   ), c.ap_scheduled_payments_enabled AND EXISTS (
                       SELECT FROM global_flags WHERE ap_scheduled_payments_enabled
                   ) FROM users u JOIN companies c USING (company_id)
                   WHERE u.company_id=%s AND u.user_id=%s AND u.email=%s
                     AND u.active AND u.role='operator'"""
                + (" FOR SHARE OF u" if writing else ""),
                (_COMPANY, user, session["email"]),
            ).fetchone()
            if not member:
                session.clear()
                abort(403)
            start = error = submitted_date = None
            if writing:
                start, error, submitted_date = weekly.review(
                    conn, _COMPANY, user, member[2]
                )
                if error is None:
                    return redirect(f"/weekly?week_start={start}", code=303)
            try:
                values = weekly.page(conn, _COMPANY, user, start, error, submitted_date)
            except DecisionError as exc:
                return str(exc), exc.status
            return render_template(
                "workspace.html",
                csrf_token=_csrf_token(),
                company_name=member[0],
                execution_enabled=member[1],
                schedule_enabled=member[2],
                email=session["email"],
                role="operator",
                account=False,
                **values,
            ), error.status if error else 200

    def require_operator(conn):
        if not conn.execute(
            """SELECT 1 FROM public.users
               WHERE company_id = %s AND user_id = %s AND email = %s
                 AND role = 'operator' AND active FOR SHARE""",
            (_COMPANY, session["user_id"], session["email"]),
        ).fetchone():
            session.clear()
            abort(403)

    @app.post("/demo/<any(ingest,fund):action>")
    def demo_action(action: str) -> ResponseReturnValue:
        if session.get("role") != "operator":
            abort(403)
        with connect(dsn) as conn:
            lock_flags(conn, _COMPANY)
            require_operator(conn)
            result = demo.apply(conn, _COMPANY, session["user_id"], action)
        if result is None:
            flash("Already applied. No additional changes were made.")
        elif action == "ingest":
            flash(f"Added {result} demo boletos to Drafts. No payments were sent.")
        else:
            flash(f"Added {_brl(result)} in simulated funds.")
        return redirect("/account" if action == "fund" else "/", code=303)

    @app.post(
        "/mock-registry/boletos/quote", defaults={"draft_id": None, "action": "quote"}
    )
    @app.post("/drafts", defaults={"draft_id": None, "action": "start"})
    @app.get("/drafts/<draft_id>", defaults={"action": "load"})
    @app.post("/drafts/<draft_id>/<any(lookup,upload,save,discard,cancel):action>")
    def draft(draft_id: str | None, action: str) -> ResponseReturnValue:
        if session.get("role") != "operator":
            abort(403)
        if action == "quote":
            draft_id = request.form.get("draft_id", "")
        if draft_id is not None and ("\x00" in draft_id or len(draft_id) > 100):
            abort(404)
        user = session["user_id"]

        upload = None
        if action == "upload":
            with connect(dsn) as conn:
                require_operator(conn)
                can_upload = conn.execute(
                    """SELECT 1 FROM public.payment_drafts
                       WHERE company_id = %s AND requester_user_id = %s AND draft_id = %s
                         AND status = 'DRAFT' AND payment_id IS NULL""",
                    (_COMPANY, user, draft_id),
                ).fetchone()
            # Skip extraction on denial; classify and audit it under the same locks as success.
            if can_upload:
                upload = read_upload()
        with connect(dsn) as conn:
            _, schedule_enabled = lock_flags(conn, _COMPANY)
            require_operator(conn)
            return capture(
                conn, _COMPANY, user, draft_id, action, upload, schedule_enabled
            )

    @app.get("/batches/<batch_id>", defaults={"operation": "view"})
    @app.post(
        "/batches/<batch_id>/<any(code,confirm,invalidate,cancel,reject,reassign,reset,reconcile,retry):operation>"
    )
    def batch(batch_id: str, operation: str) -> ResponseReturnValue:
        if session.get("company_id") != _COMPANY:
            abort(403)
        with connect(dsn) as conn:
            decision = batches.handle(conn, _COMPANY, batch_id, operation)
        if not isinstance(decision, list):
            return decision
        # Only the commit that acquired every hold returns send permissions.
        if operation == "reconcile":
            for pid, key in decision:
                dispatch.reconcile(dsn, registry, _COMPANY, pid, key, batch_id=batch_id)
        else:
            for claim in decision:
                dispatch.send(dsn, registry, _COMPANY, claim, batch_id=batch_id)
        with connect(dsn) as conn:
            return batches.handle(conn, _COMPANY, batch_id, "view")

    @app.route(
        "/approval-settings",
        methods=["GET", "POST"],
        defaults={"payment_id": None, "operation": "settings"},
    )
    @app.get("/payments/<payment_id>/approval", defaults={"operation": "approval"})
    @app.post(
        "/payments/<payment_id>/<any(code,confirm,invalidate,cancel,reject,reassign,reset,reconcile):operation>"
    )
    def approval(payment_id: str | None, operation: str) -> ResponseReturnValue:
        company = session.get("company_id")
        if company != _COMPANY:
            abort(403)
        with connect(dsn) as conn:
            decision = approvals.handle(conn, company, operation, payment_id)
        # Only the transaction that acquired the hold receives a Claim.
        if isinstance(decision, Claim):
            return dispatch.send(dsn, registry, company, decision)
        if operation == "reconcile" and isinstance(decision, str):
            return dispatch.reconcile(dsn, registry, company, payment_id, decision)
        return decision

    @app.post("/logout")
    def logout() -> ResponseReturnValue:
        session.clear()
        return redirect("/login", code=303)

    return app
