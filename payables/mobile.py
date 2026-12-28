"""JSON transport for the isolated, synthetic mobile workspace only."""

import json
from contextlib import contextmanager
from http import HTTPStatus
from uuid import uuid4

from flask import Blueprint, abort, request, session
from psycopg.rows import dict_row
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import HTTPException

from . import access, balances, dashboard, demo
from .access import COMPANY, csrf_token
from .db import connect, lock_flags
from .seed import DEMO_PASSWORD, DEMO_USERS

_PREFIX = "/api/demo/v1"


def _fields() -> MultiDict[str, str]:
    # Keep duplicate fields visible until validation, as on the form endpoints.
    if not request.is_json:
        abort(400, "Send a JSON object.")
    try:
        data = json.loads(request.get_data(), object_pairs_hook=MultiDict)
        if not isinstance(data, MultiDict):
            abort(400)
        if "company_id" in data:
            abort(403)
        if "csrf_token" in data:
            abort(400)
        for key, values in data.lists():
            if (
                len(values) != 1
                or not isinstance(values[0], str)
                or "\x00" in values[0]
            ):
                abort(400)
            # Escaped unpaired surrogates are not encodable database text.
            key.encode()
            values[0].encode()
    except (ValueError, RecursionError):
        abort(400, "Invalid JSON fields.")
    return data


def _bootstrap(name=None):
    if name is None:
        return {
            "csrf_token": csrf_token(),
            "user": None,
            "presets": {
                role: {"email": email, "password": DEMO_PASSWORD}
                for role, (_, email) in DEMO_USERS.items()
            },
        }
    return {
        "csrf_token": csrf_token(),
        "user": {
            "user_id": session["user_id"],
            "email": session["email"],
            "role": session["role"],
            "company_name": name,
        },
    }


@contextmanager
def _workspace(dsn, *, role=None, writing=False):
    with connect(dsn) as conn:
        if writing:
            lock_flags(conn, COMPANY)
        else:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        member = access.member(conn, writing=writing)
        if not member:
            session.clear()
            abort(401)
        if role and session["role"] != role:
            abort(403)
        yield conn, member


def _format_payments(result):
    for row in result["payments"]:
        row["amount_centavos"] = str(row["amount_centavos"])
        row["due_date"] = row["due_date"].isoformat()
        if settlement := row["effective_settlement_date"]:
            row["effective_settlement_date"] = settlement.isoformat()
    for key in ("sent", "pending"):
        result[f"{key}_centavos"] = str(result.pop(key))
    return result


def register(app, dsn, batch, draft, approval):
    api = Blueprint("mobile", __name__, url_prefix=_PREFIX)
    workspace_id = uuid4().hex

    @app.errorhandler(HTTPException)
    def http_error(exc):
        # Routing failures (404/405) have no blueprint yet.
        if not request.path.startswith(_PREFIX + "/"):
            return exc
        return {
            "error": HTTPStatus(exc.code).name,
            "message": exc.description,
        }, exc.code

    @api.before_request
    def guard():
        # These commands classify and audit rail overrides before rejecting query fields.
        command = request.method == "POST" and request.endpoint in {
            "mobile.payment_batch",
            "mobile.start_draft",
            "mobile.draft_command",
            "mobile.payment_command",
        }
        if request.args and not command:
            abort(400)
        if request.method in ("GET", "HEAD") and request.get_data():
            abort(400)
        if (
            request.endpoint not in ("mobile.bootstrap", "mobile.login")
            and "company_id" not in session
        ):
            abort(401)

    @api.get("/session")
    def bootstrap():
        if "company_id" in session:
            with connect(dsn) as conn:
                member = access.member(conn)
            if member:
                return _bootstrap(member[0])
            session.clear()
        return _bootstrap()

    @api.post("/login")
    def login():
        form = _fields()
        if set(form) != {"email", "role", "password"}:
            abort(400)
        if "company_id" in session:
            abort(409, "Sign out before switching roles.")
        name = access.sign_in(
            dsn, form["email"].strip(), form["role"], form["password"]
        )
        if name is None:
            abort(401, "Invalid email, password or role.")
        session["mobile"] = True
        return _bootstrap(name)

    @api.post("/logout")
    def logout():
        if _fields():
            abort(400)
        with _workspace(dsn):
            session.clear()
        return {"user": None}

    @api.get("/account")
    def account():
        with _workspace(dsn) as (conn, _):
            funds = balances.balance(conn, COMPANY)
            entries = balances.entries(conn, COMPANY)
        for row in entries:
            row["amount_centavos"] = str(row["amount_centavos"])
            row["created_at_sp"] = row["created_at_sp"].isoformat()
        return {
            "workspace_id": workspace_id,
            **{k: str(v) for k, v in funds.items()},
            "entries": entries,
        }

    @api.post("/dashboard")
    def snapshot():
        form = _fields()
        if form:
            abort(400)
        filters = dashboard.payment_filters(form, "overview")
        with _workspace(dsn) as (conn, _):
            funds = balances.balance(conn, COMPANY)
            result = dashboard.payments(conn, COMPANY, limit=3, **filters)
        _format_payments(result)
        fields = (
            "payment_id",
            "payee_name",
            "amount_centavos",
            "due_date",
            "status",
            "schedule_paused",
        )
        return {
            "account": {k: str(v) for k, v in funds.items()},
            "payments": {
                "counts": result["counts"],
                "sent_centavos": result["sent_centavos"],
                "pending_centavos": result["pending_centavos"],
                "payments": [{k: row[k] for k in fields} for row in result["payments"]],
            },
        }

    @api.post("/payments/search")
    def search():
        form = _fields()
        if form.keys() - {"tab", "q", "status", "rail", "due_from", "due_to"}:
            abort(400)
        filters = dashboard.payment_filters(form, form.get("tab", "overview"))
        with _workspace(dsn) as (conn, member):
            result = dashboard.payments(conn, COMPANY, **filters)
        return {
            **_format_payments(result),
            "workspace_id": workspace_id,
            "schedule_enabled": member[3],
        }

    @api.post("/drafts")
    def start_draft():
        form = _fields()
        with _workspace(dsn, role="operator", writing=True) as (conn, _):
            return demo.open_draft(conn, COMPANY, session["user_id"], form)

    @api.get("/drafts/<draft_id>", defaults={"action": "load"})
    @api.post(
        "/drafts/<draft_id>/<any(lookup,upload,save,discard,cancel,quote):action>"
    )
    def draft_command(draft_id, action):
        if action == "upload" and request.mimetype != "application/octet-stream":
            abort(400, "Send the raw file as application/octet-stream.")
        form = MultiDict() if action in ("upload", "load") else _fields()
        return draft(draft_id, action, form=form)

    @api.get("/payments/<payment_id>/approval", defaults={"operation": "approval"})
    @api.post(
        "/payments/<payment_id>/<any(code,confirm,invalidate,cancel,reconcile):operation>"
    )
    def payment_command(payment_id, operation):
        form = _fields() if request.method == "POST" else MultiDict()
        result = approval(payment_id, operation, form=form)
        if not isinstance(result, dict) or "schedule_paused" in result:
            return result
        # Dispatch and reconciliation commit separately. Read one owned snapshot.
        with (
            _workspace(dsn, role="operator") as (conn, _),
            conn.cursor(row_factory=dict_row) as cur,
        ):
            outcome = cur.execute(
                """SELECT payment_id, display_status AS status, schedule_paused, rejection_code
                   FROM payment_overview WHERE company_id=%s AND payment_id=%s
                     AND requester_user_id=%s AND batch_id IS NULL""",
                (COMPANY, payment_id, session["user_id"]),
            ).fetchone()
        if not outcome:
            abort(404)
        if not outcome["rejection_code"]:
            del outcome["rejection_code"]
        return outcome

    @api.get("/approvals")
    def approvals():
        with (
            _workspace(dsn, role="approver") as (conn, _),
            conn.cursor(row_factory=dict_row) as cur,
        ):
            rows = cur.execute(
                """SELECT 'batch' AS kind, b.batch_id, u.email AS requester_email,
                          b.item_count, b.total_centavos::text, b.effective_settlement_date
                   FROM payment_batches b JOIN users u ON u.company_id=b.company_id
                       AND u.user_id=b.requester_user_id
                   WHERE b.company_id=%s AND b.designated_approver_id=%s
                       AND b.designated_approver_id <> b.requester_user_id
                       AND b.status='PENDING_APPROVAL' AND b.request_id IS NOT NULL
                   ORDER BY b.submitted_at_sp, b.batch_id""",
                (COMPANY, session["user_id"]),
            ).fetchall()
        for row in rows:
            row["effective_settlement_date"] = row[
                "effective_settlement_date"
            ].isoformat()
        return {"approvals": rows}

    @api.get("/batches/<batch_id>", defaults={"operation": "view"})
    @api.post(
        "/batches/<batch_id>/<any(code,confirm,invalidate,reject,reconcile):operation>"
    )
    def payment_batch(batch_id, operation):
        form = _fields() if request.method == "POST" else None
        return batch(batch_id, operation, form=form)

    @api.post("/demo/<any(ingest,fund):action>")
    def demo_action(action):
        form = _fields()
        with _workspace(dsn, role="operator", writing=True) as (conn, _):
            result = demo.apply(
                conn,
                COMPANY,
                session["user_id"],
                action,
                form=form,
                entry_channel="mobile",
            )
        receipt = {"request_id": form["request_id"], "action": action, "applied": True}
        if result is None:
            receipt["already_applied"] = True
        elif action == "fund":
            receipt["amount_centavos"] = str(result)
        else:
            receipt["draft_count"] = result
        return receipt

    @api.get("/requests/<request_id>")
    def receipt_status(request_id):
        with _workspace(dsn, role="operator") as (conn, _):
            return demo.receipt(conn, COMPANY, session["user_id"], request_id)

    app.register_blueprint(api)
