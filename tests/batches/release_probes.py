"""Live release attempts for the timed rollback drill."""

from payables import dispatch
from payables.adapter import local_registry
from tests.stop_cases import COMPANY, _code

PAUSED = "EXECUTION_PAUSED_BY_FLAG"


def prepare_release(run, db, database_url, reserved):
    def accepted():
        return db.execute(
            "SELECT count(*) FROM adapter_acceptance WHERE decision='ACCEPTED'"
        ).fetchone()

    baseline = accepted()
    individual_code = _code(103)
    for bill, code in (
        ("release-member", _code(101)),
        ("release-batch", _code(102)),
        ("release-individual", individual_code),
    ):
        db.execute(
            """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
                   canonical_payment_code, due_date, amount_centavos, fine_centavos,
                   daily_interest_centavos, payee_document, payee_name, late_terms_verified)
               VALUES ('clara-demo',%s,'boleto','typed',%s,%s,'2026-12-24',1,0,0,
                       '00000000000002','Demo',true)""",
            (bill, code, code),
        )
        db.execute(
            "INSERT INTO safety_faults (company_id, bill_id) VALUES (%s,%s)",
            (COMPANY, bill),
        )
    db.commit()

    member = run.review(ids=("release-member",))
    (claim,) = reserved(member, run.code(member))
    run.policy("one_approver")
    pending = run.review(ids=("release-batch",))
    assert run.confirm(pending, run.code(pending)).json["status"] == "PENDING_APPROVAL"
    approver = run.login("approver", run.app.test_client())
    approval = run.code(pending, "approve", approver)
    run.policy("none")

    draft = run.post("/drafts").json["draft_id"]
    for action in ("lookup", "save"):
        response = run.post(f"/drafts/{draft}/{action}", payment_code=individual_code)
        assert response.status_code == 200, response.text
    quote = run.post(
        "/mock-registry/boletos/quote",
        draft_id=draft,
        canonical_payment_code=individual_code,
        timing="now",
    ).json
    individual = quote["payment_id"]

    def denied(action, *, bid=None, pid=None):
        rows = db.execute(
            """SELECT decided_at_sp, accepted, rejection_code, ap_payment_execution_enabled
               FROM boundary_audit_logs WHERE company_id=%s AND action=%s
                 AND batch_id IS NOT DISTINCT FROM %s AND payment_id IS NOT DISTINCT FROM %s""",
            (COMPANY, action, bid, pid),
        ).fetchall()
        assert rows == [(run.now, False, PAUSED, False)]
        assert accepted() == baseline
        return rows[0][0]

    def probe_member():
        # A swept claim would replay the failure without testing this live owner's handoff.
        assert db.execute(
            """SELECT dispatch_state, dispatch_lease_expires_at_sp > %s FROM payments
               WHERE payment_id=%s AND dispatch_owner_id=%s""",
            (run.now, claim.payment_id, claim.owner),
        ).fetchone() == ("RESERVED_UNSENT", True)
        registry = local_registry(database_url, COMPANY, lambda: run.now)
        with run.app.app_context():
            result = dispatch.send(
                database_url, registry, COMPANY, claim, batch_id=member
            )
        assert (result["status"], result["rejection_code"]) == ("FAILED", PAUSED)
        assert db.execute(
            """SELECT entry_type, amount_centavos FROM ledger_entries
               WHERE payment_id=%s ORDER BY entry_type""",
            (claim.payment_id,),
        ).fetchall() == [("HOLD", 1), ("RELEASE", 1)]
        return denied("dispatch", bid=member, pid=claim.payment_id)

    def probe_batch():
        response = run.confirm(pending, approval, approver)
        assert (response.status_code, response.json["error"]) == (409, PAUSED)
        assert not db.execute(
            """SELECT 1 FROM ledger_entries JOIN payments USING (company_id, payment_id)
               WHERE batch_id=%s""",
            (pending,),
        ).fetchone()
        return denied("batch_approve_confirm", bid=pending)

    def probe_individual():
        # Individual OTPs bind the execution flag; a pre-stop code would be stale.
        challenge = run.post(
            f"/payments/{individual}/code", action="submit", quote_id=quote["quote_id"]
        ).json
        response = run.post(
            f"/payments/{individual}/confirm",
            action="submit",
            challenge_id=challenge["challenge_id"],
            code=challenge["mock_code"],
        )
        assert response.json["status"] == "AUTHORIZED"
        assert not db.execute(
            "SELECT 1 FROM ledger_entries WHERE payment_id=%s", (individual,)
        ).fetchone()
        return denied("reserve", pid=individual)

    return probe_member, probe_batch, probe_individual
