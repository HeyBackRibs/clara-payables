from collections import Counter
from datetime import timedelta

import pytest

from payables.seed import DEMO_USERS


def _pending(run):
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    return bid


def _unreserved(db):
    assert not db.execute(
        "SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL"
    ).fetchone()
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()


@pytest.mark.parametrize("rule", ["none", "one_approver"])
def test_one_decision_per_action_pays_both_bills_once(run, db, rule):
    run.policy(rule)
    bid = run.review()
    form = run.code(bid)
    receipts = [(bid, None, "submit", DEMO_USERS["operator"][0], form["challenge_id"])]
    result = run.confirm(bid, form)
    if rule == "one_approver":
        assert result.json["status"] == "PENDING_APPROVAL"
        assert run.confirm(bid, form).json["status"] == "PENDING_APPROVAL"
        _unreserved(db)
        run.login("approver")
        form = run.code(bid, "approve")
        receipts.append(
            (bid, None, "approve", DEMO_USERS["approver"][0], form["challenge_id"])
        )
        result = run.confirm(bid, form)

    responses = (result, run.confirm(bid, form), run.client.get(f"/batches/{bid}"))
    for response in responses:
        data = response.json
        assert (data["status"], data["total_centavos"], data["paid_centavos"]) == (
            "SETTLED",
            "20000",
            "20000",
        )
        assert [
            (i["bill_id"], i["amount_centavos"], i["status"]) for i in data["items"]
        ] == [("bill-1", "10210", "PAID"), ("bill-2", "9790", "PAID")]
    assert (
        db.execute("""
        SELECT batch_id, payment_id, action, user_id, challenge_id::text
        FROM authorization_receipts ORDER BY action DESC
    """).fetchall()
        == receipts
    )
    assert db.execute(
        """SELECT bill_id, entry_type, l.amount_centavos FROM payments p
           JOIN ledger_entries l USING (company_id, payment_id)
           WHERE batch_id = %s ORDER BY bill_id, entry_type""",
        (bid,),
    ).fetchall() == [
        ("bill-1", "DEBIT", 10210),
        ("bill-1", "HOLD", 10210),
        ("bill-2", "DEBIT", 9790),
        ("bill-2", "HOLD", 9790),
    ]
    events = Counter(
        db.execute(
            "SELECT event_name, payload->>'payment_id' FROM outbox_events WHERE batch_id = %s",
            (bid,),
        )
    )
    for name in ("ap_batch_approved", "ap_batch_dispatched", "ap_batch_completed"):
        assert events[name, None] == 1
    keys = [
        db.execute(
            "SELECT batch_idempotency_key FROM payment_batches WHERE batch_id = %s",
            (bid,),
        ).fetchone()[0]
    ]
    for pid, key in db.execute(
        "SELECT payment_id, idempotency_key FROM payments WHERE batch_id = %s", (bid,)
    ):
        keys.append(key)
        for name in (
            "ap_payment_submitted",
            "ap_payment_execution_attempted",
            "ap_payment_settled",
        ):
            assert events[name, pid] == 1
        assert events["ap_reconciliation_logged", pid] == 3
    for (row,) in db.execute("""
        SELECT row_to_json(a)::text FROM boundary_audit_logs a
        UNION ALL SELECT row_to_json(e)::text FROM outbox_events e
    """):
        assert all(key not in row for key in keys)
    for response in responses:
        assert all(key not in response.text for key in keys)


@pytest.mark.parametrize("rule", ["none", "one_approver"])
def test_other_operator_cannot_access_or_change_batch(run, db, other_operator, rule):
    run.policy(rule)
    bid = run.review()
    path = f"/batches/{bid}"

    def state():
        return [
            db.execute(query).fetchall()
            for query in (
                "SELECT status FROM payment_batches ORDER BY batch_id",
                "SELECT status FROM payments ORDER BY payment_id",
                "SELECT * FROM payment_otp ORDER BY batch_id",
                "SELECT * FROM authorization_receipts ORDER BY action",
                "SELECT * FROM ledger_entries ORDER BY payment_id, entry_type",
            )
        ]

    def denied(form):
        before = state()
        assert other_operator.get(path).status_code == 403
        code = run.post(f"{path}/code", other_operator, action=form["action"])
        assert code.status_code == 403
        assert run.confirm(bid, form, other_operator).status_code == 403
        for op in ("cancel", "reconcile"):
            assert run.post(f"{path}/{op}", other_operator).status_code == 403
        assert state() == before

    submit = run.code(bid)
    denied(submit)
    result = run.confirm(bid, submit)
    if rule == "one_approver":
        assert result.json["status"] == "PENDING_APPROVAL"
        run.login("approver")
        approval = run.code(bid, "approve")
        denied(approval)
        result = run.confirm(bid, approval)
    assert result.json["status"] == "SETTLED"
    denied(submit)


def test_confirmation_requires_active_session_correct_actor_and_csrf(run, db):
    bid = run.review()
    path = f"/batches/{bid}"
    assert run.app.test_client().get(path).status_code == 403
    submit = run.code(bid)
    for extra in ({}, {"csrf_token": "wrong"}):
        assert (
            run.client.post(f"{path}/confirm", data={**submit, **extra}).status_code
            == 403
        )
    run.login("approver")
    assert run.confirm(bid, submit).status_code == 403
    assert run.post(f"{path}/code", action="approve").status_code in (403, 409)
    run.login("operator")
    assert run.confirm(bid, submit).json["status"] == "PENDING_APPROVAL"
    run.login("approver")
    approval = run.code(bid, "approve")
    for role in ("operator", "backup", "admin"):
        run.login(role)
        assert run.post(f"{path}/code", action="approve").status_code == 403
        assert run.confirm(bid, approval).status_code == 403
    run.login("approver")
    # The live company policy must retain an active approver. The pending batch keeps its snapshot.
    db.execute("UPDATE companies SET approver_user_id='backup'")
    db.execute(
        "UPDATE users SET active=false WHERE user_id=%s", (DEMO_USERS["approver"][0],)
    )
    db.commit()
    assert run.confirm(bid, approval).status_code == 403
    _unreserved(db)


def test_approval_replacement_expiry_and_lock_survive_new_codes_until_admin_reset(
    run, db
):
    bid = _pending(run)
    path = f"/batches/{bid}"
    run.login("approver")
    first = run.code(bid, "approve")
    second = run.code(bid, "approve")
    assert run.confirm(bid, first).json["error"] == "STALE_OTP"
    run.now += timedelta(seconds=120)
    assert run.confirm(bid, second).json["error"] == "OTP_EXPIRED"
    for error in ("INVALID_OTP", "INVALID_OTP", "OTP_LOCKED"):
        form = run.code(bid, "approve")
        wrong = "00000" if form["code"] != "00000" else "00001"
        assert run.confirm(bid, {**form, "code": wrong}).json["error"] == error
    assert run.confirm(bid, form).status_code == 423
    assert run.post(f"{path}/reset").status_code == 403
    assert run.post(f"{path}/code", action="approve").status_code == 423
    _unreserved(db)
    run.login("admin")
    assert run.post(f"{path}/reset").status_code == 200
    run.login("approver")
    assert run.confirm(bid, form).json["error"] == "STALE_OTP"
    assert run.confirm(bid, run.code(bid, "approve")).json["status"] == "SETTLED"


def test_reassignment_revokes_live_code_and_preserves_submission(run, db):
    bid = _pending(run)
    path = f"/batches/{bid}/reassign"
    submitted = run.now
    run.now += timedelta(seconds=10)
    run.login("approver")
    old = run.code(bid, "approve")
    run.login("backup")
    with run.client.session_transaction() as session:
        backup = session["user_id"]
    assert run.post(path, approver_user_id=backup).status_code == 403
    run.login("admin")
    assert run.post(path, approver_user_id=DEMO_USERS["operator"][0]).status_code == 400
    assert run.post(path, approver_user_id=backup).status_code == 200
    run.login("approver")
    assert run.confirm(bid, old).status_code == 403
    assert db.execute(
        """SELECT old_approver_id, new_approver_id FROM approval_policy_audit_logs
           WHERE changed_at_sp=%s""",
        (run.now,),
    ).fetchall() == [(DEMO_USERS["approver"][0], backup)]
    run.login("backup")
    assert run.confirm(bid, old).json["error"] == "STALE_OTP"
    assert (
        db.execute(
            "SELECT designated_approver_id, submitted_at_sp FROM payments WHERE batch_id=%s",
            (bid,),
        ).fetchall()
        == [(backup, submitted)] * 2
    )
    assert run.confirm(bid, run.code(bid, "approve")).json["status"] == "SETTLED"


@pytest.mark.parametrize(
    "action,status", [("cancel", "CANCELED"), ("reject", "REJECTED")]
)
def test_close_pending_batch_as_a_unit(run, db, action, status):
    bid = _pending(run)
    path = f"/batches/{bid}/{action}"
    run.login("approver")
    code = run.code(bid, "approve")
    if action == "cancel":
        assert run.post(path).status_code == 403
        run.login("operator")
        result = run.post(path)
    else:
        assert run.post(path).status_code == 400
        result = run.post(path, reason="WRONG_PAYEE")
    assert result.json["status"] == status
    run.login("approver")
    assert run.confirm(bid, code).status_code == 409
    assert db.execute(
        "SELECT bill_id, status, amount_centavos FROM payments WHERE batch_id=%s ORDER BY bill_id",
        (bid,),
    ).fetchall() == [("bill-1", status, 10210), ("bill-2", status, 9790)]
    if action == "reject":
        assert (
            db.execute(
                """SELECT payload->>'rejection_reason' FROM outbox_events
               WHERE batch_id=%s AND event_name='ap_payment_rejected'""",
                (bid,),
            ).fetchall()
            == [("WRONG_PAYEE",)] * 2
        )
    _unreserved(db)


def test_member_cannot_be_acted_on_individually(run, db):
    bid = _pending(run)
    pid, quote = db.execute(
        "SELECT payment_id, review_quote_id::text FROM payments WHERE batch_id=%s AND bill_id='bill-1'",
        (bid,),
    ).fetchone()
    path = f"/payments/{pid}"
    assert run.client.get(f"{path}/approval").status_code == 404
    assert run.post(f"{path}/cancel").status_code == 404
    run.login("approver")
    code = run.code(bid, "approve")
    assert run.post(f"{path}/code", action="approve", quote_id=quote).status_code == 404
    assert run.post(f"{path}/confirm", **code).status_code == 404
    assert run.post(f"{path}/reject", reason="WRONG_PAYEE").status_code == 404
    assert run.confirm(bid, code).json["status"] == "SETTLED"
    assert run.post(f"{path}/reconcile").status_code == 404
