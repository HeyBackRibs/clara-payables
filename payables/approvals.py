"""Approval HTTP commands. All evidence and OTP failures commit with the decision."""

from flask import abort, request, session

from . import authorization, otp, policy
from .capture import _MESSAGES, _audit, _event
from .db import lock_flags
from .decisions import DecisionError, decision_time, require_boleto_request

_FIELDS = {
    "settings": {"approval_rule", "approver_user_id"},
    "code": {"action", "quote_id"},
    "confirm": {"action", "challenge_id", "code"},
    "invalidate": {"challenge_id"},
    "cancel": set(),
    "reconcile": set(),
    "reset": set(),
    "reject": {"reason"},
    "reassign": {"approver_user_id"},
}
_ERRORS = {
    "INVALID_OTP": "That code is incorrect. Try the five digits shown above.",
    "OTP_LOCKED": "Three attempts failed. Wait 15 minutes or ask an admin to reset the lock.",
    "OTP_EXPIRED": "This confirmation code expired. Request a new code.",
    "STALE_OTP": "That code is no longer valid. Review the payment again.",
    "FORBIDDEN": "You cannot perform this action on this payment.",
    "INVALID_APPROVER": "Choose an active approver other than the requester.",
    "UNSUPPORTED_APPROVAL_POLICY": "Select automatic approval or one designated approver.",
    "INVALID_REJECTION_REASON": "Choose a rejection reason.",
    "TERMS_CHANGED": "The boleto terms changed. Review again or cancel and resubmit.",
    "REVIEW_REQUIRED": "Review the latest quote before confirming.",
    "REQUESTER_INACTIVE": "The original requester is no longer an active operator.",
    "SELF_APPROVAL": "Requesters cannot approve their own payments.",
    "PAYMENT_NOT_FOUND": "Payment not found.",
    "NOT_PENDING_APPROVAL": "This payment is no longer waiting for approval.",
    "NOT_CANCELABLE": "This payment cannot be canceled.",
    "PAYMENT_RESERVED": "Funds are reserved or dispatch has started. This payment cannot be changed.",
    "INSUFFICIENT_BALANCE": "Not enough available funds. Check the account balance and try again.",
    "DAILY_LIMIT_EXCEEDED": "This payment exceeds the remaining daily limit.",
    "IDEMPOTENCY_PAYLOAD_CONFLICT": "This request does not match the original payment.",
    "NO_ATTEMPT": "This payment has no execution to check.",
}


def _decide(conn, p, user, op, form, now):
    company, pid = p["company_id"], p["payment_id"]
    status = p["display_status"]
    if op == "cancel" and status == "RETRY_SCHEDULED":
        # The failed morning attempt already released its hold.
        if (
            p["dispatch_state"] != "TERMINAL"
            or p["rejection_code"] != "PROVIDER_INTERNAL_ERROR"
            or not conn.execute(
                """SELECT 1 FROM ledger_entries WHERE company_id=%s AND payment_id=%s
                   AND entry_type='RELEASE' AND amount_centavos=%s""",
                (company, pid, p["amount_centavos"]),
            ).fetchone()
        ):
            raise DecisionError("NOT_CANCELABLE")
    elif op in ("cancel", "reject", "reassign"):
        authorization.require_unreserved(
            conn, p, "NOT_CANCELABLE" if op == "cancel" else "PAYMENT_RESERVED"
        )
    if op == "reassign":
        policy.reassign(conn, company, user, p, form.get("approver_user_id"), now)
    elif op == "reset":
        otp.reset(conn, company, pid)
    elif op == "invalidate":
        otp.invalidate(conn, company, pid, user, form.get("challenge_id", ""))
    elif op == "reject":
        if (
            status != "PENDING_APPROVAL"
            or p["approved_by_user_id"]
            or p["rule"] != "one_approver"
        ):
            raise DecisionError("NOT_PENDING_APPROVAL")
        reason = form.get("reason")
        if reason not in ("INCORRECT_AMOUNT", "WRONG_PAYEE", "DUPLICATE", "OTHER"):
            raise DecisionError("INVALID_REJECTION_REASON", 400)
        conn.execute(
            "UPDATE payments SET status='REJECTED', rejection_code=%s WHERE company_id=%s AND payment_id=%s",
            (reason, company, pid),
        )
        _event(
            conn,
            company,
            "ap_payment_rejected",
            {
                "payment_id": pid,
                "approver_user_id": user,
                "rejection_reason": reason,
            },
            pid,
            at=now,
        )
        status = "REJECTED"
    elif op == "cancel":
        if status not in (
            "PENDING_APPROVAL",
            "AUTHORIZED",
            "SCHEDULED",
            "RETRY_SCHEDULED",
        ):
            raise DecisionError("NOT_CANCELABLE")
        conn.execute(
            "UPDATE payments SET status='CANCELED' WHERE company_id=%s AND payment_id=%s",
            (company, pid),
        )
        conn.execute(
            "UPDATE payment_drafts SET status='CANCELED' WHERE company_id=%s AND payment_id=%s",
            (company, pid),
        )
        status = "CANCELED"
    return {"payment_id": pid, "status": status}


def handle(conn, company, operation, payment_id, *, form=None):
    mobile = form is not None
    user, role = session["user_id"], session["role"]
    execution_enabled, schedule_enabled = lock_flags(conn, company)
    if not conn.execute(
        """SELECT 1 FROM users WHERE company_id=%s AND user_id=%s AND role=%s AND email=%s
           AND active FOR SHARE""",
        (company, user, role, session["email"]),
    ).fetchone():
        session.clear()
        abort(401 if mobile else 403)
    writing = request.method == "POST"
    if form is None:
        form = request.form if writing else {}
    p = None
    audit = {}
    error = None
    mode = form.get("action") if operation in ("code", "confirm") else operation
    label = f"{mode}_{operation}" if mode in ("submit", "approve") else operation
    try:
        if writing and operation != "settings":
            require_boleto_request(form)
        if mobile:
            allowed = (
                ("code", "confirm", "invalidate", "cancel", "reject", "reconcile")
                if writing
                else ("approval",)
            )
            if operation not in allowed:
                raise DecisionError("FORBIDDEN", 403)
            if request.args or form.keys() != _FIELDS.get(operation, set()):
                raise DecisionError("INVALID_FORM", 400)
        elif writing and form.keys() - _FIELDS[operation] - {"csrf_token"}:
            raise DecisionError("INVALID_FORM", 400)
        if writing and any(
            len(values) != 1 or "\x00" in values[0] for _, values in form.lists()
        ):
            raise DecisionError("INVALID_FORM", 400)
        if operation in ("code", "confirm") and mode not in ("submit", "approve"):
            raise DecisionError("INVALID_FORM", 400)
        if operation != "settings":
            if "\x00" in payment_id:
                raise DecisionError("PAYMENT_NOT_FOUND", 404)
            p = authorization.payment(conn, company, payment_id)
            if not p:
                raise DecisionError("PAYMENT_NOT_FOUND", 404)
            if mobile and role == "operator" and not writing:
                # Recovery includes saved and canceled drafts without a quote.
                if p["requester_user_id"] != user:
                    raise DecisionError("FORBIDDEN", 403)
                return {
                    "payment_id": p["payment_id"],
                    "status": p["display_status"],
                    "rejection_code": p["rejection_code"],
                    "schedule_paused": p["schedule_paused"],
                }
            if (
                mobile
                and role != "operator"
                and (
                    role != "approver"
                    or not p["submitted_at_sp"]
                    or p["rule"] != "one_approver"
                )
            ):
                raise DecisionError("FORBIDDEN", 403)
            if not authorization.permitted(p, user, role, mode):
                raise DecisionError("FORBIDDEN", 403)
            audit.update(requested=p["requested"], effective=p["settlement"])
            p["execution_enabled"] = execution_enabled
            p["schedule_enabled"] = schedule_enabled
        if operation == "reconcile":
            if not p["attempt_number"] or not p["review_quote_id"]:
                raise DecisionError("NO_ATTEMPT")
            result = p["idempotency_key"]
        elif operation in ("code", "confirm"):
            result = authorization.authorize(conn, p, user, operation, form, audit)
        elif not writing:
            now = decision_time()
            result = (
                policy.settings(conn, company, role == "admin", now)
                if operation == "settings"
                else authorization.details(p, now)
            )
        elif operation == "settings":
            if role != "admin":
                raise DecisionError("FORBIDDEN", 403)
            audit["at"] = decision_time()
            policy.save(
                conn,
                company,
                user,
                form.get("approval_rule"),
                form.get("approver_user_id"),
                audit["at"],
            )
            result = {"status": "SAVED"}
        else:
            audit["at"] = decision_time()
            result = _decide(conn, p, user, operation, form, audit["at"])
        if mobile and role == "approver" and operation in ("approval", "code"):
            if not p["requested"]:
                raise DecisionError("REVIEW_REQUIRED")
            result["requested_date"] = p["requested"].isoformat()
        elif mobile and isinstance(result, dict) and operation != "code":
            paused = p["schedule_paused"]
            if operation == "confirm" and p["scheduled"] and not p["submitted_at_sp"]:
                # The submission trigger can pause a newly scheduled payment.
                (paused,) = conn.execute(
                    "SELECT schedule_paused FROM payments WHERE company_id=%s AND payment_id=%s",
                    (company, payment_id),
                ).fetchone()
            result["schedule_paused"] = paused
    except DecisionError as exc:
        error = str(exc)
        result = (
            {"error": error, "message": _ERRORS.get(error) or _MESSAGES[error]},
            exc.status,
        )
    if writing:
        _audit(
            conn,
            company,
            user,
            p["draft_id"] if p else None,
            "payment_cancel" if operation == "cancel" else label,
            p["rail"] if p else "unselected",
            p["payment_id"] if p else None,
            error,
            **audit,
        )
    return result
