from uuid import uuid4

from psycopg.rows import dict_row

from .capture import _event
from .decisions import DecisionError


def settings(conn, company, admin: bool, now) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT c.approval_rule, c.approver_user_id, u.email AS approver_email
            FROM public.companies c
            LEFT JOIN public.users u ON u.company_id = c.company_id AND u.user_id = c.approver_user_id
            WHERE c.company_id = %s
            """,
            (company,),
        )
        result = cur.fetchone()
        result.update(approvers=[], history=[], locked=[])
        if not admin:
            return result

        cur.execute(
            """
            SELECT user_id, email FROM public.users
            WHERE company_id = %s AND active AND role = 'approver'
            ORDER BY email
            """,
            (company,),
        )
        result["approvers"] = cur.fetchall()
        cur.execute(
            """
            SELECT a.changed_at_sp, actor.email AS changed_by, a.old_rule, a.new_rule,
                   prior.email AS old_approver, chosen.email AS new_approver,
                   a.reassigned_payment_id, a.reassigned_batch_id
            FROM public.approval_policy_audit_logs a
            JOIN public.users actor ON actor.company_id = a.company_id AND actor.user_id = a.changed_by_user_id
            LEFT JOIN public.users prior ON prior.company_id = a.company_id AND prior.user_id = a.old_approver_id
            LEFT JOIN public.users chosen ON chosen.company_id = a.company_id AND chosen.user_id = a.new_approver_id
            WHERE a.company_id = %s
            ORDER BY a.changed_at_sp DESC, a.audit_id DESC
            """,
            (company,),
        )
        result["history"] = cur.fetchall()
        for entry in result["history"]:
            entry["changed_at_sp"] = entry["changed_at_sp"].isoformat()
        cur.execute(
            """
            SELECT p.payment_id, coalesce(inv.payee_name, b.payee_name) AS payee_name
            FROM public.payment_otp otp
            JOIN public.payments p USING (company_id, payment_id)
            JOIN public.bills b USING (company_id, bill_id)
            LEFT JOIN public.installments i USING (company_id, installment_id)
            LEFT JOIN public.invoices inv USING (company_id, invoice_id)
            WHERE p.company_id = %s AND otp.locked_until_sp > %s
            ORDER BY otp.locked_until_sp, p.payment_id
            """,
            (company, now),
        )
        result["locked"] = cur.fetchall()
        result["locked_batches"] = cur.execute(
            """SELECT b.batch_id, u.email AS requester_email FROM payment_otp o
               JOIN payment_batches b USING (company_id, batch_id)
               JOIN users u ON u.company_id=b.company_id AND u.user_id=b.requester_user_id
               WHERE o.company_id=%s AND o.locked_until_sp > %s AND b.status IN ('DRAFT','PENDING_APPROVAL')
               ORDER BY o.locked_until_sp, b.batch_id""",
            (company, now),
        ).fetchall()
        return result


def require_approver(conn, company, approver_id):
    if not approver_id or "\x00" in approver_id:
        raise DecisionError("INVALID_APPROVER", 400)
    eligible = conn.execute(
        """
        SELECT 1 FROM public.users
        WHERE company_id = %s AND user_id = %s AND active AND role = 'approver'
        FOR SHARE
        """,
        (company, approver_id),
    ).fetchone()
    if not eligible:
        raise DecisionError("INVALID_APPROVER", 400)


def _audit(
    conn,
    company,
    user,
    now,
    old_rule,
    new_rule,
    old_id,
    new_id,
    payment_id=None,
    *,
    batch_id=None,
):
    audit_id = str(uuid4())
    conn.execute(
        """
        INSERT INTO public.approval_policy_audit_logs
            (audit_id, company_id, changed_by_user_id, changed_at_sp, old_rule, new_rule,
             old_approver_id, new_approver_id, reassigned_payment_id, reassigned_batch_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            audit_id,
            company,
            user,
            now,
            old_rule,
            new_rule,
            old_id,
            new_id,
            payment_id,
            batch_id,
        ),
    )
    _event(
        conn,
        company,
        "ap_approval_policy_updated",
        {
            "changed_by_user_id": user,
            "old_rule": old_rule,
            "new_rule": new_rule,
            "approver_user_id": new_id,
            "reassigned_payment_id": payment_id,
        },
        audit_id,
        at=now,
        batch_id=batch_id,
    )


def save(conn, company, user, rule, approver_id, now) -> None:
    if rule not in ("none", "one_approver"):
        raise DecisionError("UNSUPPORTED_APPROVAL_POLICY", 400)
    if rule == "one_approver":
        require_approver(conn, company, approver_id)
    elif approver_id:
        raise DecisionError("INVALID_APPROVER", 400)
    else:
        approver_id = None

    old_rule, old_id = conn.execute(
        "SELECT approval_rule, approver_user_id FROM public.companies WHERE company_id = %s",
        (company,),
    ).fetchone()
    if (rule, approver_id) == (old_rule, old_id):
        return
    conn.execute(
        "UPDATE public.companies SET approval_rule = %s, approver_user_id = %s WHERE company_id = %s",
        (rule, approver_id, company),
    )
    _audit(conn, company, user, now, old_rule, rule, old_id, approver_id)


def reassign(conn, company, user, payment, approver_id, now) -> None:
    rule = payment["approval_rule_snapshot"]
    if (
        payment["status"] != "PENDING_APPROVAL"
        or payment["batch_id"] is not None
        or rule != "one_approver"
        or payment["approved_by_user_id"] is not None
        or payment["authorized_at_sp"] is not None
    ):
        raise DecisionError("NOT_PENDING_APPROVAL")
    if approver_id == payment["requester_user_id"]:
        raise DecisionError("INVALID_APPROVER", 400)
    require_approver(conn, company, approver_id)
    old_id = payment["designated_approver_id"]
    if old_id == approver_id:
        return
    payment_id = payment["payment_id"]
    conn.execute(
        "UPDATE public.payments SET designated_approver_id = %s WHERE company_id = %s AND payment_id = %s",
        (approver_id, company, payment_id),
    )
    _audit(conn, company, user, now, rule, rule, old_id, approver_id, payment_id)
