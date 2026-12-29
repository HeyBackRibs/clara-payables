"""JSON transport for the isolated, synthetic mobile workspace only."""

import json
from contextlib import contextmanager
from http import HTTPStatus
from uuid import NAMESPACE_URL, uuid5

from flask import Blueprint, abort, g, request, session
from psycopg.rows import dict_row
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import HTTPException

from . import access, balances, dashboard, demo, weekly
from .access import COMPANY, csrf_token
from .db import connect, lock_flags
from .decisions import DecisionError
from .seed import DEMO_PASSWORD, DEMO_USERS

_PREFIX = "/api/demo/v1"


def _fields(*, weekly_review=False) -> MultiDict[str, str]:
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
            if len(values) != 1:
                abort(400)
            if weekly_review and key == "bill_id":
                if not isinstance(values[0], list):
                    abort(400)
                values = values[0]
                data.setlist(key, values)
            # Escaped unpaired surrogates are not encodable database text.
            key.encode()
            for value in values:
                if not isinstance(value, str) or "\x00" in value:
                    abort(400)
                value.encode()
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


def _with_viewer(result):
    # The designated signer is not necessarily the person reading a batch.
    if isinstance(result, dict):
        result.update(
            viewer_user_id=session["user_id"],
            viewer_role=session["role"],
            viewer_email=session["email"],
        )
    return result


def _weekly_error(exc):
    code = str(exc)
    message = weekly._ERRORS.get(code) or weekly._MESSAGES[code]
    return {"error": code, "message": message}, exc.status


def _weekly_data(page):
    def bill(row):
        return {
            "bill_id": row["bill_id"],
            "payee_name": row["payee_name"],
            "payee_document": row["payee_document"],
            "due_date": row["due_date"].isoformat(),
            "amount_centavos": str(row["amount_centavos"]),
            "reason": row["reason"],
        }

    def cents(value):
        return str(value) if value is not None else None

    review = None
    if saved := page["review"]:
        review = {
            "batch_id": saved["batch_id"],
            "stale": saved["stale"],
            "is_scheduled": saved["is_scheduled"],
            "requested_date": saved["requested_date"].isoformat(),
            "effective_settlement_date": saved["effective_settlement_date"].isoformat(),
            "total_centavos": cents(saved["total_centavos"]),
            "retry_of_batch_id": saved["retry_of_batch_id"],
            "quotes": [
                {
                    "bill_id": q["bill_id"],
                    "quote_centavos": cents(q["quote_centavos"]),
                    "fine_centavos": cents(q["fine_centavos"]),
                    "interest_centavos": cents(q["interest_centavos"]),
                    "rejection_code": q["rejection_code"],
                    "message": q["message"],
                }
                for q in saved["quotes"].values()
            ],
        }
        if saved["retry_of_batch_id"]:
            review["retry_eligible_ids"] = saved["retry_eligible_ids"]
    dates = (
        "today",
        "week_start",
        "week_end",
        "previous_week",
        "next_week",
        "requested_date",
    )
    return {
        **{key: page[key].isoformat() if page[key] else None for key in dates},
        "eligible": [bill(row) for row in page["eligible"]],
        "excluded": [bill(row) for row in page["excluded"]],
        "selected": sorted(page["selected"]),
        "review": review,
    }


def register(app, dsn, batch, draft, approval):
    api = Blueprint("mobile", __name__, url_prefix=_PREFIX)
    # Receipts belong to the provisioned database, not the Flask process.
    with connect(dsn) as conn:
        name, oid = conn.execute(
            "SELECT datname, oid FROM pg_database WHERE datname = current_database()"
        ).fetchone()
    workspace_id = uuid5(NAMESPACE_URL, f"payables:mobile:{name}:{oid}").hex

    @app.errorhandler(HTTPException)
    def http_error(exc):
        # Routing failures (404/405) have no blueprint yet.
        if not request.path.startswith(_PREFIX + "/"):
            return exc
        error = HTTPStatus(exc.code).name
        if (
            exc.code in (401, 403)
            and request.endpoint in ("mobile.payment_batch", "mobile.payment_command")
            and request.view_args["operation"] in ("confirm", "reject", "cancel")
            and not g.get("decision_started")
        ):
            # A denial on the post-dispatch read is not evidence of non-payment.
            error = "DECISION_NOT_STARTED"
        return {"error": error, "message": exc.description}, exc.code

    @api.before_request
    def guard():
        # These commands classify and audit rail overrides before rejecting query fields.
        command = request.method == "POST" and request.endpoint in {
            "mobile.payment_batch",
            "mobile.start_draft",
            "mobile.draft_command",
            "mobile.payment_command",
            "mobile.weekly_review",
        }
        weekly_query = (
            request.method in ("GET", "HEAD")
            and request.endpoint == "mobile.weekly_page"
        )
        if request.args and not command and not weekly_query:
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
        "/payments/<payment_id>/<any(code,confirm,invalidate,cancel,reject,reconcile):operation>"
    )
    def payment_command(payment_id, operation):
        form = _fields() if request.method == "POST" else MultiDict()
        g.decision_started = True
        result = approval(payment_id, operation, form=form)
        if operation in ("approval", "code") and session.get("role") == "approver":
            return _with_viewer(result)
        if not isinstance(result, dict) or "schedule_paused" in result:
            return result
        # Dispatch commits separately. Recheck the actor before returning its outcome.
        with (
            _workspace(dsn) as (conn, _),
            conn.cursor(row_factory=dict_row) as cur,
        ):
            outcome = cur.execute(
                """SELECT payment_id, display_status AS status, schedule_paused, rejection_code
                   FROM payment_overview WHERE company_id=%s AND payment_id=%s AND batch_id IS NULL
                     AND ((%s='operator' AND requester_user_id=%s)
                       OR (%s='approver' AND designated_approver_id=%s
                           AND designated_approver_id <> requester_user_id))""",
                (
                    COMPANY,
                    payment_id,
                    session["role"],
                    session["user_id"],
                    session["role"],
                    session["user_id"],
                ),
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
                """SELECT t.kind, t.id, u.email AS requester_email, t.item_count,
                          t.total_centavos::text, t.effective_settlement_date
                   FROM (
                       SELECT 'batch' AS kind, batch_id AS id, item_count, total_centavos,
                              effective_settlement_date, company_id, requester_user_id,
                              designated_approver_id, submitted_at_sp
                       FROM payment_batches WHERE status='PENDING_APPROVAL' AND request_id IS NOT NULL
                       UNION ALL
                       SELECT 'payment', payment_id, 1, amount_centavos, effective_settlement_date,
                              company_id, requester_user_id, designated_approver_id, submitted_at_sp
                       FROM payment_overview WHERE display_status='PENDING_APPROVAL'
                           AND batch_id IS NULL AND rail='boleto' AND approval_rule_snapshot='one_approver'
                   ) t JOIN users u ON u.company_id=t.company_id AND u.user_id=t.requester_user_id
                   WHERE t.company_id=%s AND t.designated_approver_id=%s
                       AND t.designated_approver_id <> t.requester_user_id AND t.submitted_at_sp IS NOT NULL
                   ORDER BY t.submitted_at_sp, t.kind, t.id""",
                (COMPANY, session["user_id"]),
            ).fetchall()
        for row in rows:
            row[f"{row['kind']}_id"] = row.pop("id")
            row["effective_settlement_date"] = row[
                "effective_settlement_date"
            ].isoformat()
        return {
            "workspace_id": workspace_id,
            "signer_user_id": session["user_id"],
            "signer_email": session["email"],
            "approvals": rows,
        }

    @api.get("/weekly")
    def weekly_page():
        with _workspace(dsn, role="operator") as (conn, member):
            try:
                page = weekly.page(
                    conn,
                    COMPANY,
                    session["user_id"],
                    None,
                    None,
                    None,
                    include_retry_ids=True,
                )
            except DecisionError as exc:
                return _weekly_error(exc)
            enabled = conn.execute(
                """SELECT ap_payment_execution_enabled AND EXISTS (
                       SELECT FROM global_flags WHERE ap_payment_execution_enabled
                   ) FROM companies WHERE company_id=%s""",
                (COMPANY,),
            ).fetchone()[0]
        return _with_viewer(
            {
                "workspace_id": workspace_id,
                "execution_enabled": enabled,
                "schedule_enabled": member[3],
                **_weekly_data(page),
            }
        )

    @api.post("/weekly/review")
    def weekly_review():
        form = _fields(weekly_review=True)
        with _workspace(dsn, role="operator", writing=True) as (conn, member):
            user = session["user_id"]
            _, error, _ = weekly.review(conn, COMPANY, user, member[3], form=form)
            if error:
                return _weekly_error(error)
            return demo.receipt(conn, COMPANY, user, form["request_id"])

    @api.get("/batches/<batch_id>", defaults={"operation": "view"})
    @api.post(
        "/batches/<batch_id>/<any(code,confirm,invalidate,reject,reconcile,cancel,retry):operation>"
    )
    def payment_batch(batch_id, operation):
        form = _fields() if request.method == "POST" else None
        g.decision_started = True
        result = batch(batch_id, operation, form=form)
        return result if operation == "retry" else _with_viewer(result)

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
