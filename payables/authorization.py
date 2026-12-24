"""Final immediate authorization and the funds reservation share one commit."""

from datetime import timedelta
from hashlib import sha256

from psycopg.rows import dict_row

from . import boletos, calendar, drafts, otp, policy, registry, reservation
from .capture import _audit, _event, _quote_event
from .decisions import DecisionError, decision_time, execution_denial


def payment(conn, company, payment_id, *, batch_id=None):
    # The company is already locked. Take the bill before any payment row.
    if not conn.execute(
        """SELECT 1 FROM bills b JOIN payments p USING (company_id, bill_id)
           WHERE p.company_id = %s AND p.payment_id = %s AND p.batch_id IS NOT DISTINCT FROM %s
           FOR UPDATE OF b""",
        (company, payment_id, batch_id),
    ).fetchone():
        raise DecisionError("PAYMENT_NOT_FOUND", 404)
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """SELECT p.*, b.canonical_payment_code, q.rejection_code AS quote_error,
                      (SELECT attempt_number FROM reconciliation_logs r
                       WHERE r.attempt_id=p.attempt_id AND r.status='CLAIM_ACQUIRED') AS attempt_number,
                      coalesce(i.payee_name, b.payee_name) AS payee_name,
                      coalesce(d.source, b.source) AS source, d.expense_details,
                      d.canonical_payment_code AS reviewed_code,
                      coalesce(q.payee_document, b.payee_document) AS payee_document,
                      coalesce(q.due_date, b.due_date) AS due_date,
                      coalesce(q.principal_centavos, b.amount_centavos) AS principal,
                      q.fine_centavos AS fine, q.interest_centavos AS interest,
                      q.daily_interest_centavos AS daily,
                      coalesce(q.quote_centavos, p.amount_centavos) AS total,
                      coalesce(q.requested_date, p.requested_date) AS requested,
                      coalesce(q.settlement_date, p.effective_settlement_date) AS settlement,
                      coalesce(q.is_scheduled, p.is_scheduled) AS scheduled,
                      CASE WHEN p.submitted_at_sp IS NULL THEN c.approval_rule
                           ELSE p.approval_rule_snapshot END AS rule,
                      CASE WHEN p.submitted_at_sp IS NULL THEN c.approver_user_id
                           ELSE p.designated_approver_id END AS approver,
                      u.email AS requester_email, a.email AS approver_email, o.locked_until_sp
               FROM payment_overview p JOIN bills b USING (company_id, bill_id)
               JOIN companies c USING (company_id)
               JOIN users u ON u.company_id=p.company_id AND u.user_id=p.requester_user_id
               LEFT JOIN users a ON a.company_id=p.company_id AND a.user_id = CASE
                   WHEN p.submitted_at_sp IS NULL THEN c.approver_user_id ELSE p.designated_approver_id END
               LEFT JOIN installments s ON s.company_id=b.company_id AND s.installment_id=b.installment_id
               LEFT JOIN invoices i ON i.company_id=s.company_id AND i.invoice_id=s.invoice_id
               LEFT JOIN payment_drafts d ON d.company_id=p.company_id AND d.payment_id=
                   CASE WHEN p.is_noon_retry THEN p.supersedes_payment_id ELSE p.payment_id END
               LEFT JOIN registry_quotes q ON q.company_id=p.company_id AND q.quote_id=p.review_quote_id
               LEFT JOIN payment_otp o ON o.company_id=p.company_id AND o.payment_id=p.payment_id
               WHERE p.company_id=%s AND p.payment_id=%s AND p.batch_id IS NOT DISTINCT FROM %s
               FOR UPDATE OF p""",
            (company, payment_id, batch_id),
        ).fetchone()


def details(p, now):
    if not p["settlement"]:
        raise DecisionError("REVIEW_REQUIRED")
    return {
        "payment_id": p["payment_id"],
        "status": p["display_status"],
        "quote_id": str(p["review_quote_id"])
        if p["review_quote_id"] and not p["quote_error"]
        else None,
        "requester_email": p["requester_email"],
        "approver_email": p["approver_email"],
        "payee_name": p["payee_name"],
        "payee_document": p["payee_document"],
        "rail": p["rail"],
        "principal_centavos": str(p["principal"]),
        "fine_centavos": str(p["fine"]) if p["fine"] is not None else None,
        "interest_centavos": str(p["interest"]) if p["interest"] is not None else None,
        "amount_centavos": str(p["total"]),
        "settlement_date": p["settlement"].isoformat(),
        "due_date": p["due_date"].isoformat(),
        "expense_details": p["expense_details"] or "",
        "source": p["source"],
        "approval_rule": p["rule"],
        "rejection_code": p["rejection_code"],
        "is_scheduled": p["scheduled"],
        "schedule_enabled": p["schedule_enabled"],
        "schedule_paused": p["schedule_paused"],
        "execution_enabled": p["execution_enabled"],
        "locked": bool(p["locked_until_sp"] and p["locked_until_sp"] > now),
    }


def permitted(p, user, role, operation):
    owner = role == "operator" and user == p["requester_user_id"]
    approver = (
        role == "approver"
        and user == p["designated_approver_id"]
        and user != p["requester_user_id"]
    )
    if operation in ("approve", "reject"):
        return approver
    if operation in ("submit", "cancel"):
        return owner
    if operation in ("reassign", "reset"):
        return role == "admin"
    if operation in ("approval", "reconcile"):
        return (owner or approver or role == "admin") and p[
            "submitted_at_sp"
        ] is not None
    return operation == "invalidate" and (owner or approver)


def require_unreserved(conn, p, error="PAYMENT_RESERVED"):
    if (
        p["dispatch_state"]
        or conn.execute(
            """SELECT 1 FROM ledger_entries WHERE company_id=%s AND payment_id=%s
           AND entry_type IN ('HOLD','DEBIT')""",
            (p["company_id"], p["payment_id"]),
        ).fetchone()
    ):
        raise DecisionError(error)


def _lock_review(conn, p, action):
    if p["rule"] not in ("none", "one_approver"):
        raise DecisionError("UNSUPPORTED_APPROVAL_POLICY")
    if action == "submit":
        if p["display_status"] != "DRAFT" or p["submitted_at_sp"]:
            raise DecisionError("REVIEW_REQUIRED")
    elif (
        p["display_status"] != "PENDING_APPROVAL"
        or p["rule"] != "one_approver"
        or not p["submitted_at_sp"]
        or p["approved_by_user_id"]
    ):
        raise DecisionError("NOT_PENDING_APPROVAL")
    if (
        not p["review_quote_id"]
        or p["quote_error"]
        or not p["settlement"]
        or not p["requested"]
    ):
        raise DecisionError("REVIEW_REQUIRED")
    if p["reviewed_code"] != p["canonical_payment_code"]:
        raise DecisionError("TERMS_CHANGED")
    require_unreserved(conn, p)
    if p["scheduled"] and not p["schedule_enabled"]:
        raise DecisionError("SCHEDULING_DISABLED")
    if p["schedule_paused"] and p["execution_enabled"]:
        raise DecisionError("REVIEW_REQUIRED")
    return eligible_bill(conn, p)


def eligible_bill(conn, p):
    if p["approver"] == p["requester_user_id"]:
        raise DecisionError("SELF_APPROVAL", 403)
    if p["rule"] == "one_approver":
        policy.require_approver(conn, p["company_id"], p["approver"])
    if not conn.execute(
        """SELECT 1 FROM users WHERE company_id=%s AND user_id=%s AND role='operator'
           AND active FOR SHARE""",
        (p["company_id"], p["requester_user_id"]),
    ).fetchone():
        raise DecisionError("REQUESTER_INACTIVE")
    try:
        code = boletos.canonical(p["canonical_payment_code"], p["rail"])
        with conn.cursor(row_factory=dict_row) as cur:
            bill = drafts.available_bill(
                cur, p["company_id"], code, reviewing=p["payment_id"]
            )
    except ValueError as exc:
        raise DecisionError(str(exc)) from exc
    if not bill or bill["bill_id"] != p["bill_id"]:
        raise DecisionError("BILL_UNAVAILABLE")
    return bill


def terms_hash(bill_id, payee_document, amount, settlement):
    terms = "|".join(
        (bill_id, payee_document, "boleto", str(amount), settlement.isoformat())
    )
    return sha256(terms.encode()).hexdigest()


def check_terms(conn, p, action, bill, now, audit):
    if p["submitted_at_sp"] and p["submitted_at_sp"] > now:
        raise DecisionError("TERMS_CHANGED")
    try:
        effective, audit["version"] = calendar.resolve(conn, p["requested"], now)
    except ValueError as exc:
        raise DecisionError("CALENDAR_UNAVAILABLE") from exc
    audit["effective"] = effective
    if effective != p["settlement"] or (
        action in ("submit", "approve") and p["scheduled"] and effective <= now.date()
    ):
        raise DecisionError("TERMS_CHANGED")
    if (
        bill["payee_document"] != p["payee_document"]
        or bill["due_date"] != p["due_date"]
        or bill["amount_centavos"] != p["principal"]
    ):
        raise DecisionError("TERMS_CHANGED")
    digest = terms_hash(p["bill_id"], p["payee_document"], p["total"], effective)
    if action != "submit" and (
        digest != p["authorized_terms_hash"] or p["total"] != p["amount_centavos"]
    ):
        raise DecisionError("TERMS_CHANGED")
    return digest


def requote(conn, p, bill, user, now, version):
    company = p["company_id"]
    draft = {
        "bill": bill,
        "payment_id": p["payment_id"],
        "review_quote_id": p["review_quote_id"],
    }
    batch_id = p.get("batch_id")
    if batch_id is not None:
        draft.update(
            batch_id=batch_id, draft_id=p["draft_id"], payment_id=None, is_recheck=True
        )
    result = registry.quote(
        conn, company, draft, p["requested"], p["settlement"], p["scheduled"], now
    )
    error = result.get("error")
    _audit(
        conn,
        company,
        user,
        p["draft_id"],
        "quote",
        "boleto",
        p["payment_id"],
        error,
        quote_id=result["quote_id"],
        at=now,
        requested=p["requested"],
        effective=p["settlement"],
        version=version,
        batch_id=batch_id,
    )
    if error:
        raise DecisionError(error)
    _quote_event(conn, company, p["draft_id"], result, now, batch_id=batch_id)
    return result


def matching_quote(p, result):
    return not result["terms_changed"] and (
        result["quote_centavos"],
        result["fine_centavos"],
        result["interest_centavos"],
        result["daily_interest_centavos"],
    ) == (p["total"], p["fine"], p["interest"], p["daily"])


def _record(conn, p, action, digest, now):
    company, pid = p["company_id"], p["payment_id"]
    final = action == "approve" or p["rule"] == "none"
    # An enabled Pay Now advances to PROCESSING with its hold before commit.
    if final:
        status = "SCHEDULED" if p["scheduled"] else p["status"]
    else:
        status = "PENDING_APPROVAL"
    if action == "submit":
        conn.execute(
            """UPDATE payments SET submitted_at_sp=%s, approval_rule_snapshot=%s,
               designated_approver_id=%s, authorized_terms_hash=%s, amount_centavos=%s,
               requested_date=%s, effective_settlement_date=%s, is_scheduled=%s,
               authorized_at_sp=%s, status=%s WHERE company_id=%s AND payment_id=%s""",
            (
                now,
                p["rule"],
                p["approver"],
                digest,
                p["total"],
                p["requested"],
                p["settlement"],
                p["scheduled"],
                now if final else None,
                status,
                company,
                pid,
            ),
        )
        conn.execute(
            "UPDATE payment_drafts SET status='SUBMITTED' WHERE company_id=%s AND payment_id=%s",
            (company, pid),
        )
        _event(
            conn,
            company,
            "ap_payment_submitted",
            {
                "payment_id": pid,
                "draft_id": p["draft_id"],
                "bill_id": p["bill_id"],
                "rail": "boleto",
                "principal_centavos": p["principal"],
                "amount_centavos": p["total"],
                "requested_date": p["requested"].isoformat(),
                "effective_settlement_date": p["settlement"].isoformat(),
                "is_scheduled": p["scheduled"],
                "approval_rule": p["rule"],
            },
            pid,
            at=now,
        )
    else:
        conn.execute(
            """UPDATE payments SET approved_by_user_id=%s, approved_at_sp=%s,
               authorized_at_sp=%s, status=%s WHERE company_id=%s AND payment_id=%s""",
            (p["approver"], now, now, status, company, pid),
        )
        _event(
            conn,
            company,
            "ap_payment_approved",
            {
                "payment_id": pid,
                "approver_user_id": p["approver"],
                "approval_latency_ms": (now - p["submitted_at_sp"])
                // timedelta(milliseconds=1),
            },
            pid,
            at=now,
        )
    return "AUTHORIZED" if final and not p["scheduled"] else status


def authorize(conn, p, user, operation, form, audit):
    action = form.get("action")
    company, pid = p["company_id"], p["payment_id"]
    challenge = form.get("challenge_id", "")
    code = form.get("code", "")
    if operation == "confirm":
        prior = conn.execute(
            """SELECT challenge_id, code_digest FROM authorization_receipts
               WHERE company_id=%s AND payment_id=%s AND user_id=%s AND action=%s""",
            (company, pid, user, action),
        ).fetchone()
        if prior:
            if str(prior[0]) != challenge or not otp.matches(prior[0], code, prior[1]):
                raise DecisionError("STALE_OTP")
            result = {"payment_id": pid, "status": p["display_status"]}
            if p["attempt_id"]:
                if p["payload_hash"] != reservation.fingerprint(p):
                    raise DecisionError("IDEMPOTENCY_PAYLOAD_CONFLICT")
                if p["rejection_code"]:
                    result["rejection_code"] = p["rejection_code"]
            return result
    if operation == "code" and (form.get("quote_id") or None) != (
        str(p["review_quote_id"]) if p["review_quote_id"] else None
    ):
        raise DecisionError("REVIEW_REQUIRED")
    try:
        bill = _lock_review(conn, p, action)
        # Waiting for a membership or payment lock can cross expiry or cutoff.
        audit["at"] = now = decision_time()
        if p["locked_until_sp"] and p["locked_until_sp"] > now:
            raise DecisionError("OTP_LOCKED", 423)
        digest = check_terms(conn, p, action, bill, now, audit)
    except DecisionError:
        if operation == "confirm":
            otp.invalidate(conn, company, pid, user, challenge)
        raise
    immediate = not p["scheduled"] and (action == "approve" or p["rule"] == "none")
    # A code shown for rehearsal must never authorize a send after a flag change.
    denied = execution_denial("individual", p["execution_enabled"])
    execute = immediate and denied is None
    intent = f"pay:{digest}" if execute else digest
    if p["scheduled"]:
        intent = f"schedule:{p['execution_enabled']}:{p['schedule_paused']}:{digest}"
    if operation == "code":
        issued = otp.issue(
            conn, company, pid, user, action, p["review_quote_id"], intent, now
        )
        return {**details(p, now), **issued}
    proof = otp.verify(
        conn,
        company,
        pid,
        user,
        action,
        challenge,
        code,
        p["review_quote_id"],
        intent,
        now,
    )
    quote = requote(conn, p, bill, user, now, audit["version"])
    if not matching_quote(p, quote):
        raise DecisionError("TERMS_CHANGED")
    if immediate:
        error = denied
        try:
            if execute:
                available = reservation.funds(
                    conn, company, p["total"], p["settlement"]
                )
        except DecisionError as exc:
            error = str(exc)
            raise
        finally:
            _audit(
                conn,
                company,
                user,
                p["draft_id"],
                "reserve",
                "boleto",
                pid,
                error,
                **audit,
            )
    status = _record(conn, p, action, digest, now)
    conn.execute(
        """INSERT INTO authorization_receipts (challenge_id, code_digest, company_id, payment_id, user_id, action, decided_at_sp)
           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
        (challenge, proof, company, pid, user, action, now),
    )
    if execute:
        p.update(authorized_terms_hash=digest, amount_centavos=p["total"])
        return reservation.claim(conn, p, now, available)
    return {"payment_id": pid, "status": status}
