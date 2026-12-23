import secrets

from flask import Flask, Response, abort, g, redirect, render_template, request, session
from flask.typing import ResponseReturnValue
from werkzeug.security import check_password_hash, generate_password_hash

from .db import connect
from .seed import DEMO_PASSWORD, DEMO_USERS

_COMPANY = "clara-demo"
_ROLES = ("operator", "approver", "admin")
_SECRET = secrets.token_bytes(32)
_DUMMY_HASH = generate_password_hash(secrets.token_urlsafe())


def _csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe()
    return session["csrf_token"]


def create_app(dsn: str | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(
        DEBUG=False,
        SECRET_KEY=_SECRET,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=16_384,
    )

    @app.after_request
    def prevent_caching(response: Response) -> Response:
        response.cache_control.no_store = True
        return response

    @app.before_request
    def authorize() -> None:
        if (
            "company_id" in request.args
            or "company_id" in request.form
            or "X-Company-Id" in request.headers
        ):
            abort(403)
        if request.method == "POST":
            token = request.form.get("csrf_token", "")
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
            return
        with connect(dsn) as conn:
            g.member = conn.execute(
                """
                SELECT c.name, u.email, u.role,
                       CASE WHEN %s THEN (
                           SELECT count(*) FROM public.bills b
                           WHERE b.company_id = c.company_id AND NOT b.is_historical_import
                       ) END
                FROM public.users u JOIN public.companies c USING (company_id)
                WHERE u.company_id = %s AND u.user_id = %s AND u.role = %s
                  AND u.email = %s AND u.active
                """,
                (
                    request.endpoint == "workspace",
                    _COMPANY,
                    session["user_id"],
                    session["role"],
                    session["email"],
                ),
            ).fetchone()
        if not g.member:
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

    @app.get("/")
    def workspace() -> ResponseReturnValue:
        if not g.get("member"):
            return redirect("/login")
        name, email, role, count = g.member
        return render_template(
            "workspace.html",
            csrf_token=_csrf_token(),
            company_name=name,
            email=email,
            role=role,
            bill_count=count,
        )

    @app.post("/logout")
    def logout() -> ResponseReturnValue:
        session.clear()
        return redirect("/login", code=303)

    return app
