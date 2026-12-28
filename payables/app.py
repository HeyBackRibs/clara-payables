import re
import secrets
from datetime import datetime, timedelta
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

from . import access, approvals, batches, demo, dispatch, reconciliation, safety, weekly
from .access import COMPANY, csrf_token
from .adapter import local_registry
from .balances import balance, entries
from .boletos import MAX_BYTES
from .calendar import SP
from .capture import capture, read_upload
from .dashboard import STATUSES, payment_filters, payments, record_view
from .db import connect, lock_flags
from .decisions import DecisionError
from .reservation import Claim
from .seed import DEMO_PASSWORD, DEMO_USERS

_SECRET = secrets.token_bytes(32)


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


def create_app(dsn: str | None = None) -> Flask:
    return _build_app(dsn, mobile=False)


def _build_app(dsn: str | None, *, mobile: bool) -> Flask:
    app = Flask(__name__)
    app.add_template_filter(_brl, "brl")
    app.add_template_filter(_document, "document")
    app.config.update(
        DEBUG=False,
        SECRET_KEY=secrets.token_bytes(32) if mobile else _SECRET,
        SESSION_COOKIE_NAME="clara_mobile_demo" if mobile else "session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=16_384,
        QUOTE_CLOCK=lambda: datetime.now(SP),
    )

    registry = local_registry(dsn, COMPANY, lambda: app.config["QUOTE_CLOCK"]())

    @app.after_request
    def prevent_caching(response: Response) -> Response:
        response.cache_control.no_store = True
        return response

    @app.before_request
    def authorize() -> None:
        api = request.blueprint == "mobile"
        upload = (
            request.endpoint in ("draft", "mobile.draft_command")
            and request.view_args["action"] == "upload"
        )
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
                if upload or api
                else request.form.get("csrf_token", "")
            )
            if not token.isascii() or not secrets.compare_digest(token, csrf_token()):
                abort(403)

        if request.endpoint == "static" or "company_id" not in session:
            return
        if (
            session["company_id"] != COMPANY
            or session.get("role") not in access.ROLES
            or "user_id" not in session
            or "email" not in session
        ):
            session.clear()
        elif request.endpoint is not None and session.get("mobile", False) != api:
            abort(403)

    @app.route("/login", methods=["GET", "POST"])
    def login() -> ResponseReturnValue:
        email = request.form.get("email", "").strip()
        role = request.form.get("role", "")
        error = None
        if request.method == "POST":
            if (
                access.sign_in(dsn, email, role, request.form.get("password", ""))
                is not None
            ):
                return redirect("/", code=303)
            error = "Invalid email, password or role."
        return render_template(
            "login.html",
            csrf_token=csrf_token(),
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
            member = access.member(conn)
            if not member:
                session.clear()
                return redirect("/login")
            name, email, role, schedule_enabled = member
            if request.endpoint == "reconciliation_csv":
                if role != "admin":
                    abort(403)
                return reconciliation.download(conn, COMPANY)
            values = balance(conn, COMPANY)
            if account:
                values["entries"] = entries(conn, COMPANY)
            else:
                filters = payment_filters(
                    request.form, request.args.get("tab", "overview")
                )
                if role == "admin":
                    values["safety"] = safety.dashboard(
                        conn, app.config["QUOTE_CLOCK"]().astimezone(SP)
                    )
                values.update(payments(conn, COMPANY, **filters))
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
                    record_view(conn, COMPANY, role, tab, values["pending_count"])
            return render_template(
                "workspace.html",
                csrf_token=csrf_token(),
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
        if session.get("company_id") != COMPANY or session.get("role") != "operator":
            abort(403)
        user = session["user_id"]
        with connect(dsn) as conn:
            if writing:
                lock_flags(conn, COMPANY)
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
                (COMPANY, user, session["email"]),
            ).fetchone()
            if not member:
                session.clear()
                abort(403)
            start = error = submitted_date = None
            if writing:
                start, error, submitted_date = weekly.review(
                    conn, COMPANY, user, member[2]
                )
                if error is None:
                    return redirect(f"/weekly?week_start={start}", code=303)
            try:
                values = weekly.page(conn, COMPANY, user, start, error, submitted_date)
            except DecisionError as exc:
                return str(exc), exc.status
            return render_template(
                "workspace.html",
                csrf_token=csrf_token(),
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
            (COMPANY, session["user_id"], session["email"]),
        ).fetchone():
            session.clear()
            abort(401 if request.blueprint == "mobile" else 403)

    @app.post("/demo/<any(ingest,fund):action>")
    def demo_action(action: str) -> ResponseReturnValue:
        if session.get("role") != "operator":
            abort(403)
        with connect(dsn) as conn:
            lock_flags(conn, COMPANY)
            require_operator(conn)
            result = demo.apply(conn, COMPANY, session["user_id"], action)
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
    def draft(draft_id: str | None, action: str, *, form=None) -> ResponseReturnValue:
        if session.get("role") != "operator":
            abort(403)
        if action == "quote" and form is None:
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
                    (COMPANY, user, draft_id),
                ).fetchone()
            # Skip extraction on denial; classify and audit it under the same locks as success.
            if can_upload:
                upload = read_upload()
        with connect(dsn) as conn:
            _, schedule_enabled = lock_flags(conn, COMPANY)
            require_operator(conn)
            return capture(
                conn,
                COMPANY,
                user,
                draft_id,
                action,
                upload,
                schedule_enabled,
                form=form,
            )

    @app.get("/batches/<batch_id>", defaults={"operation": "view"})
    @app.post(
        "/batches/<batch_id>/<any(code,confirm,invalidate,cancel,reject,reassign,reset,reconcile,retry):operation>"
    )
    def batch(batch_id: str, operation: str, *, form=None) -> ResponseReturnValue:
        if session.get("company_id") != COMPANY:
            abort(403)
        with connect(dsn) as conn:
            decision = batches.handle(conn, COMPANY, batch_id, operation, form=form)
        if not isinstance(decision, list):
            return decision
        # Only the commit that acquired every hold returns send permissions.
        if operation == "reconcile":
            for pid, key in decision:
                dispatch.reconcile(dsn, registry, COMPANY, pid, key, batch_id=batch_id)
        else:
            for claim in decision:
                dispatch.send(dsn, registry, COMPANY, claim, batch_id=batch_id)
        with connect(dsn) as conn:
            return batches.handle(conn, COMPANY, batch_id, "view")

    @app.route(
        "/approval-settings",
        methods=["GET", "POST"],
        defaults={"payment_id": None, "operation": "settings"},
    )
    @app.get("/payments/<payment_id>/approval", defaults={"operation": "approval"})
    @app.post(
        "/payments/<payment_id>/<any(code,confirm,invalidate,cancel,reject,reassign,reset,reconcile):operation>"
    )
    def approval(
        payment_id: str | None, operation: str, *, form=None
    ) -> ResponseReturnValue:
        company = session.get("company_id")
        if company != COMPANY:
            abort(403)
        with connect(dsn) as conn:
            decision = approvals.handle(conn, company, operation, payment_id, form=form)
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

    if mobile:
        from .mobile import register

        register(app, dsn, batch, draft, approval)
    return app
