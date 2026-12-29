"""Weekly approval and release. Only the committing caller gets send permission."""

from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from flask import abort, request, session
from psycopg.rows import dict_row

from . import (
    approvals,
    authorization,
    boletos,
    calendar,
    drafts,
    otp,
    policy,
    reservation,
    settlement,
    weekly,
)
from .capture import _MESSAGES, _audit, _event
from .db import lock_flags
from .decisions import (
    DecisionError,
    decision_time,
    execution_denial,
    require_boleto_request,
)

_ERRORS = {
    **_MESSAGES,
    **approvals._ERRORS,
    "BATCH_NOT_FOUND": "Batch not found.",
    "NO_RETRYABLE_ITEMS": "No confirmed unpaid items are available to retry.",
    "CANCEL_SCOPE_CHANGED": "The batch changed. Review the remaining payments before canceling.",
    "RETRY_SELECTION_CHANGED": "Your selection is no longer available. Open Weekly Payment Run and select the items to review.",
    "REVIEW_IN_PROGRESS": "You already have a review for this week. Open Weekly Payment Run to finish it.",
    "REVIEW_REQUIRED": "Review every boleto again before submitting this batch.",
    "AMOUNT_CHANGED": "Batch terms changed. Cancel any pending request and review again.",
    "SCHEDULING_DISABLED": "Scheduled payments are paused. Review for today or cancel and reschedule when available.",
    "EXECUTION_PAUSED_BY_FLAG": "Batch execution is paused. No new payments were sent.",
    "BILL_UNAVAILABLE": "A boleto is already committed or unavailable. Review the selection again.",
}


def lock_batch(conn, company, batch_id):
    """Caller has the global and company locks. Include competing individual claims."""
    key = (company, batch_id)
    if "\x00" in batch_id:
        raise DecisionError("BATCH_NOT_FOUND", 404)
    conn.execute(
        """SELECT b.bill_id FROM bills b JOIN registry_quotes q USING (company_id,bill_id)
          WHERE q.company_id=%s AND q.batch_id=%s AND NOT q.is_recheck
          ORDER BY b.bill_id FOR UPDATE OF b""",
        key,
    )
    with conn.cursor(row_factory=dict_row) as cur:
        batch = cur.execute(
            """SELECT b.*,
              CASE WHEN b.submitted_at_sp IS NULL THEN c.approval_rule ELSE b.approval_rule_snapshot END AS rule,
              CASE WHEN b.submitted_at_sp IS NULL THEN c.approver_user_id ELSE b.designated_approver_id END AS approver
            FROM payment_batches b JOIN companies c USING (company_id)
            WHERE b.company_id=%s AND b.batch_id=%s AND b.request_id IS NOT NULL FOR UPDATE OF b""",
            key,
        ).fetchone()
    if not batch:
        raise DecisionError("BATCH_NOT_FOUND", 404)
    conn.execute(
        """SELECT p.payment_id FROM payments p JOIN registry_quotes q USING (company_id,bill_id)
          WHERE q.company_id=%s AND q.batch_id=%s AND NOT q.is_recheck
          ORDER BY p.payment_id FOR UPDATE OF p""",
        key,
    )
    return batch


def _members(conn, b):
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """SELECT q.*, b.canonical_payment_code, b.type, b.source,
                 (b.fine_ppm, b.daily_interest_ppm) IS DISTINCT FROM
                 (q.fine_ppm, q.daily_interest_ppm) AS rates_changed,
                 coalesce(i.payee_name,b.payee_name) AS payee_name,
                 p.payment_id AS pid, p.status, p.rejection_code AS failure, p.settled_at_sp,
                 p.idempotency_key,p.schedule_paused
             FROM registry_quotes q JOIN bills b USING (company_id,bill_id)
             LEFT JOIN installments s ON s.company_id=b.company_id AND s.installment_id=b.installment_id
             LEFT JOIN invoices i ON i.company_id=s.company_id AND i.invoice_id=s.invoice_id
             LEFT JOIN payments p ON p.company_id=q.company_id AND p.batch_id=q.batch_id AND p.bill_id=q.bill_id
             WHERE q.company_id=%s AND q.batch_id=%s AND NOT q.is_recheck
             AND NOT EXISTS(SELECT FROM payments s WHERE s.company_id=p.company_id AND s.batch_id=p.batch_id
                 AND s.supersedes_payment_id=p.payment_id) ORDER BY q.bill_id""",
            (b["company_id"], b["batch_id"]),
        ).fetchall()


def _binding(b):
    return weekly._digest(
        [
            b["company_id"],
            b["batch_id"],
            b["batch_idempotency_key"],
            b["requester_user_id"],
            b["week_start"].isoformat(),
            b["requested_date"].isoformat(),
            b["reviewed_terms_hash"],
            b["rule"],
            *(["scheduled"] if b["is_scheduled"] else []),
        ]
    )


def valid_binding(conn, b, *, before_send=False):
    if (
        not b["submitted_at_sp"]
        or not b["authorized_terms_hash"]
        or b["authorized_terms_hash"] != b["reviewed_terms_hash"]
        or b["payload_hash"] != _binding(b)
    ):
        return False
    # lock_batch holds every bill through the handoff. A later member's change
    # stops the first send too, but can never prevent replay or reconciliation.
    count, matching = conn.execute(
        """SELECT count(*), bool_and((
            p.review_quote_id IS NOT DISTINCT FROM q.quote_id AND q.quote_centavos = p.amount_centavos
            AND p.rail='boleto' AND p.is_scheduled=b.is_scheduled AND p.is_scheduled=q.is_scheduled
            AND p.submitted_at_sp=b.submitted_at_sp
            AND p.requester_user_id=b.requester_user_id AND p.approval_rule_snapshot=b.approval_rule_snapshot
            AND p.designated_approver_id IS NOT DISTINCT FROM b.designated_approver_id
            AND p.approved_by_user_id IS NOT DISTINCT FROM b.approved_by_user_id
            AND p.approved_at_sp IS NOT DISTINCT FROM b.approved_at_sp
            AND p.requested_date=b.requested_date AND p.effective_settlement_date=b.effective_settlement_date
            AND p.draft_id=q.draft_id
            AND (NOT %s OR p.attempted_at_sp IS NOT NULL OR p.dispatch_state='TERMINAL' OR (
                live.type=q.rail AND NOT live.is_historical_import
                AND live.payee_document=q.payee_document AND live.due_date=q.due_date
                AND live.amount_centavos=q.principal_centavos
                AND coalesce(live.late_terms_verified, live.installment_id IS NOT NULL)
                AND q.pricing_version=2
                AND live.daily_interest_centavos=q.daily_interest_centavos
                AND live.fine_centavos=q.nominal_fine_centavos
                AND live.fine_ppm IS NOT DISTINCT FROM q.fine_ppm
                AND live.daily_interest_ppm IS NOT DISTINCT FROM q.daily_interest_ppm
                AND q.charge_from=public.boleto_charge_date(q.due_date,q.settlement_date)
            ))) IS TRUE)
        FROM payments p JOIN payment_batches b USING (company_id,batch_id)
        JOIN bills live USING (company_id,bill_id)
        LEFT JOIN registry_quotes q ON q.company_id=p.company_id AND q.batch_id=p.batch_id
             AND q.bill_id=p.bill_id AND NOT q.is_recheck
        WHERE p.company_id=%s AND p.batch_id=%s AND NOT EXISTS (
            SELECT FROM payments s WHERE s.company_id=p.company_id AND s.batch_id=p.batch_id
              AND s.supersedes_payment_id=p.payment_id)""",
        (before_send, b["company_id"], b["batch_id"]),
    ).fetchone()
    return count == b["item_count"] and matching


def _cancel_scope(conn, batch, members=None):
    status = batch["status"]
    if status in ("PENDING_APPROVAL", "SCHEDULED"):
        return weekly._digest([batch["batch_id"], status, batch["reviewed_terms_hash"]])
    if status == "PROCESSING" and batch["is_scheduled"]:
        if members is None:
            members = _members(conn, batch)
        retries = [
            (row["bill_id"], row["quote_centavos"])
            for row in members
            if row["status"] == "RETRY_SCHEDULED"
        ]
        if retries:
            return weekly._digest([batch["batch_id"], status, retries])
    return None


def _view(conn, b, enabled, schedule_enabled, now):
    members = _members(conn, b)
    requester, approver, locked, submission_code_active = conn.execute(
        """SELECT u.email,a.email,o.locked_until_sp,
            o.challenge_id IS NOT NULL AND o.user_id=u.user_id
            AND o.action='submit' AND o.expires_at_sp>%s
        FROM users u LEFT JOIN users a ON a.company_id=u.company_id AND a.user_id=%s
        LEFT JOIN payment_otp o ON o.company_id=u.company_id AND o.batch_id=%s
        WHERE u.company_id=%s AND u.user_id=%s""",
        (now, b["approver"], b["batch_id"], b["company_id"], b["requester_user_id"]),
    ).fetchone()
    items = []
    paid = 0
    for q in members:
        if q["settled_at_sp"]:
            paid += q["quote_centavos"]
        items.append(
            {
                "bill_id": q["bill_id"],
                "payee_document": q["payee_document"],
                "payee_name": q["payee_name"],
                "due_date": q["due_date"].isoformat(),
                "effective_due_date": q["charge_from"].isoformat()
                if q["charge_from"]
                else None,
                "status": q["status"] or b["status"],
                "rejection_code": q["failure"] or q["rejection_code"],
                "amount_centavos": str(q["quote_centavos"])
                if q["quote_centavos"]
                else None,
                **{
                    k: str(q[k]) if q[k] is not None else None
                    for k in (
                        "principal_centavos",
                        "fine_centavos",
                        "interest_centavos",
                    )
                },
            }
        )
    owner = (
        session["role"] == "operator" and session["user_id"] == b["requester_user_id"]
    )
    view = {
        "batch_id": b["batch_id"],
        "status": b["status"],
        "approval_rule": b["rule"],
        "requester_email": requester,
        "approver_email": approver,
        "execution_enabled": enabled,
        "is_scheduled": b["is_scheduled"],
        "schedule_enabled": schedule_enabled,
        "schedule_paused": any(bool(q["schedule_paused"]) for q in members),
        "can_retry": owner and bool(weekly.retry_candidates(conn, b)),
        "locked": bool(locked and locked > decision_time()),
        "invalidated": bool(b["authorization_invalidated_at_sp"]),
        "total_centavos": str(b["total_centavos"]) if b["total_centavos"] else None,
        "paid_centavos": str(paid) if b["dispatched_at_sp"] else None,
        "items": items,
        **{
            k: b[k].isoformat()
            for k in ("week_start", "requested_date", "effective_settlement_date")
        },
    }
    if owner and request.blueprint == "mobile" and request.method == "GET":
        if b["status"] == "DRAFT":
            view["submission_code_active"] = submission_code_active
        elif scope := _cancel_scope(conn, b, members):
            view["cancel_scope"] = scope
    return view


def check_calendar(conn, b, now, audit):
    requested = b["requested_date"]
    if not b["is_scheduled"] and requested > now.date():
        raise DecisionError("SCHEDULING_DISABLED")
    if (
        b["is_scheduled"]
        and b["status"] in ("DRAFT", "PENDING_APPROVAL")
        and b["effective_settlement_date"] <= now.date()
    ):
        raise DecisionError("AMOUNT_CHANGED")
    try:
        effective, audit["version"] = calendar.resolve(conn, requested, now)
    except ValueError as exc:
        raise DecisionError("CALENDAR_UNAVAILABLE") from exc
    audit["effective"] = effective
    if effective != b["effective_settlement_date"] or (
        b["status"] == "DRAFT" and requested < now.date()
    ):
        raise DecisionError("AMOUNT_CHANGED")


def _eligible(conn, b, rows, action):
    company = b["company_id"]
    requester = b["requester_user_id"]
    if (
        not b["reviewed_terms_hash"]
        or len(rows) != b["item_count"]
        or weekly.reviewed_terms(rows, b["effective_settlement_date"])
        != (b["total_centavos"], b["reviewed_terms_hash"])
    ):
        raise DecisionError("REVIEW_REQUIRED")
    if b["rule"] not in ("one_approver", "none"):
        raise DecisionError("UNSUPPORTED_APPROVAL_POLICY")
    if b["rule"] == "one_approver":
        if b["approver"] == requester:
            raise DecisionError("SELF_APPROVAL", 403)
        policy.require_approver(conn, company, b["approver"])
    if not conn.execute(
        "SELECT 1 FROM users WHERE company_id=%s AND user_id=%s AND active AND role='operator' FOR SHARE",
        (company, requester),
    ).fetchone():
        raise DecisionError("REQUESTER_INACTIVE")
    if action == "approve" and not valid_binding(conn, b):
        raise DecisionError("IDEMPOTENCY_PAYLOAD_CONFLICT")
    with conn.cursor(row_factory=dict_row) as cur:
        for q in rows:
            if action == "submit":
                draft = cur.execute(
                    """SELECT p.payment_id, p.idempotency_key, p.draft_id, p.requester_user_id,
                        p.submitted_at_sp,p.batch_id,d.canonical_payment_code AS draft_code
                    FROM payments p LEFT JOIN payment_drafts d USING(company_id,payment_id)
                    WHERE p.company_id=%s AND p.bill_id=%s AND p.status='DRAFT'""",
                    (company, q["bill_id"]),
                ).fetchone()
                if q["pid"]:
                    raise DecisionError("BILL_UNAVAILABLE")
                if draft:
                    if (
                        draft["submitted_at_sp"]
                        or draft["batch_id"]
                        or draft["draft_id"] != q["draft_id"]
                        or draft["requester_user_id"] != requester
                        or draft["draft_code"]
                        not in (None, q["canonical_payment_code"])
                    ):
                        raise DecisionError("BILL_UNAVAILABLE")
                    q.update(
                        pid=draft["payment_id"],
                        idempotency_key=draft["idempotency_key"],
                    )
                elif cur.execute(
                    "SELECT 1 FROM payment_drafts WHERE company_id=%s AND draft_id=%s",
                    (company, q["draft_id"]),
                ).fetchone():
                    raise DecisionError("BILL_UNAVAILABLE")
            elif q["status"] != "PENDING_APPROVAL":
                raise DecisionError("NOT_PENDING_APPROVAL")
            try:
                code = boletos.canonical(q["canonical_payment_code"], q["type"])
                bill = drafts.available_bill(cur, company, code, reviewing=q["pid"])
            except ValueError as exc:
                raise DecisionError(str(exc)) from exc
            if not bill or bill["bill_id"] != q["bill_id"]:
                raise DecisionError("BILL_UNAVAILABLE")
            if (
                b["retry_of_batch_id"]
                and not cur.execute(
                    """SELECT 1 FROM payments WHERE company_id=%s AND batch_id=%s AND bill_id=%s
                   AND payment_id=%s AND status='FAILED'
                   AND rejection_code NOT IN ('ALREADY_PAID_ELSEWHERE','EXPIRED_OR_CANCELED_BOLETO')""",
                    (
                        company,
                        b["retry_of_batch_id"],
                        q["bill_id"],
                        bill["supersedes_payment_id"],
                    ),
                ).fetchone()
            ):
                raise DecisionError("BILL_UNAVAILABLE")
            if not 0 <= (bill["due_date"] - b["week_start"]).days < 7:
                raise DecisionError("AMOUNT_CHANGED")
            if (
                q["pid"]
                and cur.execute(
                    """SELECT 1 FROM payments p WHERE company_id=%s AND payment_id=%s AND
                   (dispatch_state IS NOT NULL OR attempt_id IS NOT NULL OR authorized_at_sp IS NOT NULL OR EXISTS
                    (SELECT FROM ledger_entries l WHERE l.company_id=p.company_id AND l.payment_id=p.payment_id))""",
                    (company, q["pid"]),
                ).fetchone()
            ):
                raise DecisionError("PAYMENT_RESERVED")
            q["live"] = bill


def _recheck(conn, b, rows, user, now, version):
    fresh = []
    failures = []
    for q in rows:
        member = {
            "company_id": b["company_id"],
            "batch_id": b["batch_id"],
            "payment_id": q["pid"],
            "draft_id": q["draft_id"],
            "review_quote_id": q["quote_id"],
            "requested": b["requested_date"],
            "settlement": b["effective_settlement_date"],
            "scheduled": b["is_scheduled"],
        }
        try:
            quote = authorization.requote(conn, member, q["live"], user, now, version)
            if quote["terms_changed"]:
                failures.append("AMOUNT_CHANGED")
            fresh.append(quote)
        except DecisionError as exc:
            failures.append(str(exc))
    if failures:
        raise DecisionError(
            "AMOUNT_CHANGED" if "AMOUNT_CHANGED" in failures else failures[0]
        )
    if weekly.reviewed_terms(fresh, b["effective_settlement_date"]) != (
        b["total_centavos"],
        b["reviewed_terms_hash"],
    ):
        raise DecisionError("AMOUNT_CHANGED")


def _submit(conn, b, rows, now, *, entry_channel="web"):
    company, bid = b["company_id"], b["batch_id"]
    for q in rows:
        bill = q["live"]
        pid = q["pid"] or str(uuid4())
        terms = authorization.terms_hash(
            q["bill_id"], q["payee_document"], q["quote_centavos"], q["settlement_date"]
        )
        args = {
            **q,
            "payment_id": pid,
            "requester": b["requester_user_id"],
            "now": now,
            "rule": b["rule"],
            "approver": b["approver"],
            "authorized_terms_hash": terms,
            "total": q["quote_centavos"],
            "settlement": q["settlement_date"],
            "idempotency_key": q["idempotency_key"] or str(uuid4()),
            "supersedes": bill["supersedes_payment_id"],
            "entry_channel": entry_channel,
        }
        args["payload_hash"] = reservation.fingerprint(args)
        if q["pid"]:
            conn.execute(
                """UPDATE payments SET batch_id=%(batch_id)s, review_quote_id=%(quote_id)s,
                amount_centavos=%(total)s, requested_date=%(requested_date)s,effective_settlement_date=%(settlement)s,
                approval_rule_snapshot=%(rule)s, designated_approver_id=%(approver)s,submitted_at_sp=%(now)s,
                authorized_terms_hash=%(authorized_terms_hash)s, payload_hash=%(payload_hash)s, status='PENDING_APPROVAL',
                is_scheduled=%(is_scheduled)s
                WHERE company_id=%(company_id)s AND payment_id=%(payment_id)s""",
                args,
            )
        else:
            conn.execute(
                """INSERT INTO payments(company_id,bill_id,payment_id,draft_id,batch_id,review_quote_id,
                requester_user_id,approval_rule_snapshot,designated_approver_id,submitted_at_sp,authorized_terms_hash,
                requested_date,effective_settlement_date,amount_centavos,idempotency_key,payload_hash,supersedes_payment_id,
                status,rail,entry_channel,is_scheduled) VALUES (%(company_id)s,%(bill_id)s,%(payment_id)s,%(draft_id)s,%(batch_id)s,
                %(quote_id)s,%(requester)s,%(rule)s,%(approver)s,%(now)s,%(authorized_terms_hash)s,%(requested_date)s,
                %(settlement)s,%(total)s,%(idempotency_key)s,%(payload_hash)s,%(supersedes)s,
                'PENDING_APPROVAL','boleto',%(entry_channel)s,%(is_scheduled)s)""",
                args,
            )
        conn.execute(
            """INSERT INTO payment_drafts (company_id,draft_id,requester_user_id,payment_id,source,canonical_payment_code,status)
              VALUES (%(company_id)s,%(draft_id)s,%(requester)s,%(payment_id)s,%(source)s,%(canonical_payment_code)s,'SUBMITTED')
              ON CONFLICT (company_id,draft_id) DO UPDATE SET status='SUBMITTED'""",
            args,
        )
        q["pid"] = pid
        _event(
            conn,
            company,
            "ap_payment_submitted",
            {
                "payment_id": pid,
                "draft_id": q["draft_id"],
                "bill_id": q["bill_id"],
                "rail": "boleto",
                "principal_centavos": q["principal_centavos"],
                "amount_centavos": q["quote_centavos"],
                "requested_date": b["requested_date"].isoformat(),
                "effective_settlement_date": b["effective_settlement_date"].isoformat(),
                "is_scheduled": b["is_scheduled"],
                "approval_rule": b["rule"],
            },
            pid,
            at=now,
            batch_id=bid,
        )
    conn.execute(
        """UPDATE payment_batches SET status='PENDING_APPROVAL',submitted_at_sp=%s,
         approval_rule_snapshot=%s,designated_approver_id=%s,authorized_terms_hash=reviewed_terms_hash,payload_hash=%s
         WHERE company_id=%s AND batch_id=%s""",
        (now, b["rule"], b["approver"], _binding(b), company, bid),
    )


def _approve(conn, b, rows, now):
    company, bid = b["company_id"], b["batch_id"]
    approved = now if b["approver"] else None
    status = "SCHEDULED" if b["is_scheduled"] else "PENDING_APPROVAL"
    conn.execute(
        """UPDATE payment_batches SET status=%s, approved_by_user_id=%s, approved_at_sp=%s
           WHERE company_id=%s AND batch_id=%s""",
        (status, b["approver"], approved, company, bid),
    )
    conn.execute(
        """UPDATE payments SET status=%s,approved_by_user_id=%s,approved_at_sp=%s,authorized_at_sp=%s
        WHERE company_id=%s AND batch_id=%s""",
        (status, b["approver"], approved, now, company, bid),
    )
    if approved:
        for q in rows:
            pid = q["pid"]
            _event(
                conn,
                company,
                "ap_payment_approved",
                {
                    "payment_id": pid,
                    "approver_user_id": b["approver"],
                    "approval_latency_ms": (now - b["submitted_at_sp"])
                    // timedelta(milliseconds=1),
                },
                pid,
                at=now,
                batch_id=bid,
            )
    digest = b["reviewed_terms_hash"]
    _event(
        conn,
        company,
        "ap_batch_approved",
        {
            "batch_id": bid,
            "approval_rule": b["rule"],
            "approver_user_id": b["approver"],
            "total_centavos": b["total_centavos"],
            "authorized_terms_hash": digest,
        },
        f"{bid}:{digest}",
        at=now,
        batch_id=bid,
    )


def release(conn, b, rows, now, available):
    """Caller holds the complete authorization and has checked aggregate funds."""
    company, bid = b["company_id"], b["batch_id"]
    conn.execute(
        """UPDATE payment_batches SET status='PROCESSING',dispatched_at_sp=%s
        WHERE company_id=%s AND batch_id=%s""",
        (now, company, bid),
    )
    claims = []
    for member in rows:
        claims.append(reservation.claim(conn, member, now, available))
        available -= member["amount_centavos"]
    ref = sha256(b["batch_idempotency_key"].encode()).hexdigest()
    _event(
        conn,
        company,
        "ap_batch_dispatched",
        {
            "batch_id": bid,
            "batch_idempotency_key": ref,
            "item_count": len(rows),
            "total_centavos": b["total_centavos"],
            "effective_settlement_date": b["effective_settlement_date"].isoformat(),
        },
        ref,
        at=now,
        batch_id=bid,
    )
    return claims


def _authorize(conn, b, user, action, form, enabled, schedule_enabled, audit):
    company, bid = b["company_id"], b["batch_id"]
    challenge = form.get("challenge_id", "")
    code = form.get("code", "")
    confirming = "challenge_id" in form
    if confirming:
        prior = conn.execute(
            """SELECT challenge_id,code_digest FROM authorization_receipts
              WHERE company_id=%s AND batch_id=%s AND action=%s AND user_id=%s""",
            (company, bid, action, user),
        ).fetchone()
        if prior:
            if str(prior[0]) != challenge or not otp.matches(prior[0], code, prior[1]):
                raise DecisionError("STALE_OTP")
            if not valid_binding(conn, b):
                raise DecisionError("IDEMPOTENCY_PAYLOAD_CONFLICT")
            return None
    expected = "DRAFT" if action == "submit" else "PENDING_APPROVAL"
    if b["status"] != expected:
        raise DecisionError(
            "REVIEW_REQUIRED" if action == "submit" else "NOT_PENDING_APPROVAL"
        )
    if b["authorization_invalidated_at_sp"]:
        raise DecisionError("REVIEW_REQUIRED")
    if denied := execution_denial("batch", enabled):
        raise DecisionError(denied)
    rows = _members(conn, b)
    if b["is_scheduled"] and (
        not schedule_enabled or any(q["schedule_paused"] for q in rows)
    ):
        raise DecisionError("SCHEDULING_DISABLED")
    _eligible(conn, b, rows, action)
    audit["at"] = now = decision_time()
    check_calendar(conn, b, now, audit)
    intent = weekly._digest([_binding(b), b["approver"], action])
    # Bill edits invalidate old codes. Record a changed price instead of quoting
    # stale terms to the user or silently treating an edit as a bad code.
    changed = any(
        q["live"]["payee_document"] != q["payee_document"]
        or q["live"]["daily_interest_centavos"] != q["daily_interest_centavos"]
        or q["live"]["due_date"] != q["due_date"]
        or q["pricing_version"] != 2
        or not q["live"]["late_terms_verified"]
        or q["rates_changed"]
        or q["live"]["fine_centavos"] != q["nominal_fine_centavos"]
        for q in rows
    )
    if changed or (not confirming and action == "submit"):
        _recheck(conn, b, rows, user, now, audit["version"])
        if changed:
            raise DecisionError("AMOUNT_CHANGED")
        audit["at"] = now = decision_time()
        check_calendar(conn, b, now, audit)
    if not confirming:
        return otp.issue(
            conn, company, bid, user, action, None, intent, now, batch=True
        )
    expiry = conn.execute(
        "SELECT expires_at_sp FROM payment_otp WHERE company_id=%s AND batch_id=%s",
        (company, bid),
    ).fetchone()
    proof = otp.verify(
        conn, company, bid, user, action, challenge, code, None, intent, now, batch=True
    )
    _recheck(conn, b, rows, user, now, audit["version"])
    final = action == "approve" or b["rule"] == "none"
    if final and not b["is_scheduled"]:
        try:
            available = reservation.funds(
                conn, company, b["total_centavos"], b["effective_settlement_date"]
            )
        except DecisionError as exc:
            _audit(
                conn, company, user, None, "reserve", "boleto", None, str(exc), **audit
            )
            raise
    audit["at"] = now = decision_time()
    check_calendar(conn, b, now, audit)
    if now >= expiry[0]:
        raise DecisionError("OTP_EXPIRED")
    if b["submitted_at_sp"] and now < b["submitted_at_sp"]:
        raise DecisionError("STALE_OTP")
    # Retain OTP consumption and quote evidence if a later domain denial is
    # caught by handle(), but never commit a partial reservation or receipt.
    with conn.transaction():
        if action == "submit":
            channel = "mobile" if request.blueprint == "mobile" else "web"
            _submit(conn, b, rows, now, entry_channel=channel)
        conn.execute(
            """INSERT INTO authorization_receipts
                (challenge_id,code_digest,company_id,batch_id,user_id,action,decided_at_sp)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (challenge, proof, company, bid, user, action, now),
        )
        if final:
            _approve(conn, b, rows, now)
            if not b["is_scheduled"]:
                _audit(
                    conn, company, user, None, "reserve", "boleto", None, None, **audit
                )
                members = [
                    authorization.payment(conn, company, q["pid"], batch_id=bid)
                    for q in rows
                ]
                return release(conn, b, members, now, available)
    return None


def _pending_decision(conn, b, user, op, form, now):
    company, bid = b["company_id"], b["batch_id"]
    if op == "cancel" and b["is_scheduled"] and b["status"] == "PROCESSING":
        changed = conn.execute(
            """UPDATE payments SET status='CANCELED' WHERE company_id=%s AND batch_id=%s
            AND status='RETRY_SCHEDULED' AND dispatch_state='TERMINAL'""",
            (company, bid),
        )
        if not changed.rowcount:
            raise DecisionError("NOT_CANCELABLE")
        settlement.complete_batch(conn, b, now)
        return
    cancel_schedule = op == "cancel" and b["status"] == "SCHEDULED"
    if not cancel_schedule and (
        b["status"] != "PENDING_APPROVAL" or b["rule"] != "one_approver"
    ):
        raise DecisionError("NOT_PENDING_APPROVAL")
    if not valid_binding(conn, b):
        raise DecisionError("IDEMPOTENCY_PAYLOAD_CONFLICT")
    if conn.execute(
        """SELECT 1 FROM payments p WHERE company_id=%s AND batch_id=%s
         AND (status<>%s OR attempt_id IS NOT NULL OR dispatch_state IS NOT NULL
              OR (authorized_at_sp IS NOT NULL AND NOT %s)
              OR EXISTS (SELECT FROM ledger_entries l WHERE l.company_id=p.company_id AND l.payment_id=p.payment_id))""",
        (company, bid, b["status"], cancel_schedule),
    ).fetchone():
        raise DecisionError("PAYMENT_RESERVED")
    if op == "reassign":
        approver = form.get("approver_user_id")
        if approver == b["requester_user_id"]:
            raise DecisionError("INVALID_APPROVER", 400)
        policy.require_approver(conn, company, approver)
        if approver != b["approver"]:
            conn.execute(
                "UPDATE payment_batches SET designated_approver_id=%s WHERE company_id=%s AND batch_id=%s",
                (approver, company, bid),
            )
            conn.execute(
                "UPDATE payments SET designated_approver_id=%s WHERE company_id=%s AND batch_id=%s",
                (approver, company, bid),
            )
            policy._audit(
                conn,
                company,
                user,
                now,
                b["rule"],
                b["rule"],
                b["approver"],
                approver,
                batch_id=bid,
            )
        return
    reason = form.get("reason")
    if op == "reject" and reason not in (
        "INCORRECT_AMOUNT",
        "WRONG_PAYEE",
        "DUPLICATE",
        "OTHER",
    ):
        raise DecisionError("INVALID_REJECTION_REASON", 400)
    status = "REJECTED" if op == "reject" else "CANCELED"
    conn.execute(
        "UPDATE payment_batches SET status=%s WHERE company_id=%s AND batch_id=%s",
        (status, company, bid),
    )
    members = conn.execute(
        """UPDATE payments SET status=%s,rejection_code=%s
                       WHERE company_id=%s AND batch_id=%s RETURNING payment_id""",
        (status, reason, company, bid),
    )
    if op == "reject":
        for (pid,) in members:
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
                batch_id=bid,
            )
    else:
        conn.execute(
            """UPDATE payment_drafts d SET status='CANCELED' FROM payments p
              WHERE p.company_id=%s AND p.batch_id=%s AND d.company_id=p.company_id AND d.payment_id=p.payment_id""",
            (company, bid),
        )


def _command(conn, b, user, op, form, enabled, schedule_enabled, audit):
    company, bid = b["company_id"], b["batch_id"]
    role = session["role"]
    owner = role == "operator" and user == b["requester_user_id"]
    designated = (
        role == "approver"
        and user == b["designated_approver_id"]
        and user != b["requester_user_id"]
    )
    if not (owner or designated or role == "admin"):
        raise DecisionError("FORBIDDEN", 403)
    if op == "view":
        return None
    require_boleto_request(form)
    action = form.get("action") if op in ("code", "confirm") else op
    mobile_cancel = request.blueprint == "mobile" and op == "cancel"
    if mobile_cancel:
        fields = {"cancel_scope"}
    elif op == "code":
        fields = {"action"}
    else:
        fields = set() if op == "retry" else approvals._FIELDS[op]
    if form.keys() & {
        "amount_centavos",
        "total_centavos",
        "bill_id",
        "batch_idempotency_key",
        "idempotency_key",
        "settlement_date",
    }:
        raise DecisionError("IDEMPOTENCY_PAYLOAD_CONFLICT")
    if (
        request.args
        or request.files
        or form.keys() - {"csrf_token"} != fields
        or any(len(v) != 1 or "\x00" in v[0] for _, v in form.lists())
        or (op in ("code", "confirm") and action not in ("submit", "approve"))
    ):
        raise DecisionError("INVALID_FORM", 400)
    if request.blueprint == "mobile" and (
        role == "admin" or (op == "invalidate" and owner and b["status"] != "DRAFT")
    ):
        raise DecisionError("FORBIDDEN", 403)
    if (action in ("submit", "cancel", "retry") and not owner) or (
        action in ("approve", "reject") and not designated
    ):
        raise DecisionError("FORBIDDEN", 403)
    if op in ("reassign", "reset") and role != "admin":
        raise DecisionError("FORBIDDEN", 403)
    if mobile_cancel:
        # Morning release can turn a whole-batch cancellation into a subset of retries.
        scope = _cancel_scope(conn, b)
        if not scope:
            raise DecisionError("NOT_CANCELABLE")
        if form["cancel_scope"] != scope:
            raise DecisionError("CANCEL_SCOPE_CHANGED")
    if op == "retry":
        return weekly.retry(conn, b, audit)
    if op in ("code", "confirm"):
        return _authorize(conn, b, user, action, form, enabled, schedule_enabled, audit)
    if op == "reset":
        otp.reset(conn, company, bid, batch=True)
    elif op == "invalidate":
        otp.invalidate(conn, company, bid, user, form["challenge_id"], batch=True)
    elif op == "reconcile":
        if not b["dispatched_at_sp"]:
            raise DecisionError("NO_ATTEMPT")
        return conn.execute(
            """SELECT payment_id,idempotency_key FROM payments
            WHERE company_id=%s AND batch_id=%s AND status IN ('PROCESSING','PAID') ORDER BY bill_id""",
            (company, bid),
        ).fetchall()
    else:
        _pending_decision(conn, b, user, op, form, audit["at"])


def handle(conn, company, bid, op, *, form=None):
    enabled, schedule_enabled = lock_flags(conn, company)
    user = session["user_id"]
    if not conn.execute(
        """SELECT 1 FROM users WHERE company_id=%s AND user_id=%s
              AND email=%s AND role=%s AND active FOR SHARE""",
        (company, user, session["email"], session["role"]),
    ).fetchone():
        session.clear()
        abort(401 if request.blueprint == "mobile" else 403)
    if form is None:
        form = request.form if op != "view" else {}
    audit = {}
    error = None
    try:
        b = lock_batch(conn, company, bid)
        audit.update(
            batch_id=bid,
            requested=b["requested_date"],
            effective=b["effective_settlement_date"],
            at=decision_time(),
        )
        result = _command(conn, b, user, op, form, enabled, schedule_enabled, audit)
    except DecisionError as exc:
        error = str(exc)
        # Only observed registry responses can invalidate a saved quote.
        stale = op in ("code", "confirm") and (
            error == "AMOUNT_CHANGED"
            or (
                form.get("action") == "submit"
                and error
                in (
                    "ALREADY_PAID_ELSEWHERE",
                    "EXPIRED_OR_CANCELED_BOLETO",
                    "INVALID_PAYEE_DATA",
                    "REGISTRY_TIMEOUT",
                    "PROVIDER_INTERNAL_ERROR",
                    "DUE_CALENDAR_UNAVAILABLE",
                    "QUOTE_OUT_OF_RANGE",
                )
            )
        )
        if stale:
            conn.execute(
                """UPDATE payment_batches SET authorization_invalidated_at_sp=%s
                         WHERE company_id=%s AND batch_id=%s AND authorization_invalidated_at_sp IS NULL""",
                (audit["at"], company, bid),
            )
        if op == "confirm" and error in (
            "EXECUTION_PAUSED_BY_FLAG",
            "SCHEDULING_DISABLED",
            "CALENDAR_UNAVAILABLE",
            "DUE_CALENDAR_UNAVAILABLE",
            "BILL_UNAVAILABLE",
            "AMOUNT_CHANGED",
        ):
            otp.invalidate(conn, company, bid, user, form["challenge_id"], batch=True)
        denial = {"error": error, "message": _ERRORS[error]}
        if stale and form.get("action") == "submit":
            denial["review_required"] = True
        result = (denial, exc.status)
    if op != "view":
        action = form.get("action")
        label = (
            f"batch_{action}_{op}" if action in ("submit", "approve") else f"batch_{op}"
        )
        _audit(
            conn,
            company,
            user,
            None,
            "reconcile" if op == "reconcile" else label,
            "boleto",
            None,
            error,
            **audit,
        )
    if error or op == "retry" or isinstance(result, list):
        return result
    if op not in ("view", "code"):
        b = lock_batch(conn, company, bid)
    return {**_view(conn, b, enabled, schedule_enabled, audit["at"]), **(result or {})}
