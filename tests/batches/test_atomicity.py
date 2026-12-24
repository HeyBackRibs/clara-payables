from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pytest

from payables.balances import balance
from payables.seed import DEMO_USERS

FIRST = "00090000010000000000000000000018616670000010001"
VARIABLE = "00190000330000000000000000000000900000000000000"


def _compete(db, wait_for_blocked, first, second):
    # Queue both requests in a known order before either can reserve funds.
    db.commit()
    with ThreadPoolExecutor(max_workers=2) as pool:
        with db.transaction():
            db.execute("SELECT FROM companies WHERE company_id='clara-demo' FOR UPDATE")
            winner = pool.submit(first)
            blocker = wait_for_blocked(winner, db.info.backend_pid)
            contender = pool.submit(second)
            wait_for_blocked(contender, blocker)
        return winner.result(timeout=10), contender.result(timeout=10)


def _individual(run, code, **terms):
    draft = run.post("/drafts").json["draft_id"]
    path = f"/drafts/{draft}"
    assert run.post(f"{path}/lookup", payment_code=code).status_code == 200
    assert run.post(f"{path}/save", payment_code=code, **terms).status_code == 200
    quote = run.post(
        "/mock-registry/boletos/quote",
        draft_id=draft,
        canonical_payment_code=code,
        timing="now",
    ).json
    return quote["payment_id"], quote["quote_id"]


def _solo_confirm(run, pid, quote_id, client, action="submit"):
    otp = run.post(
        f"/payments/{pid}/code", client=client, action=action, quote_id=quote_id
    ).json
    return partial(
        run.post,
        f"/payments/{pid}/confirm",
        client=client,
        action=action,
        challenge_id=otp["challenge_id"],
        code=otp["mock_code"],
    )


@pytest.mark.parametrize("rule", ["none", "one_approver"])
@pytest.mark.parametrize(
    "error, prior",
    [("INSUFFICIENT_BALANCE", "PROCESSING"), ("DAILY_LIMIT_EXCEEDED", "PAID")],
)
def test_one_cent_short_refuses_every_member(
    run, db, wait_for_blocked, sends, rule, error, prior
):
    run.policy(rule)
    pid, quote_id = _individual(
        run,
        VARIABLE,
        amount="0,01",
        due_date="2026-12-24",
        payee_name="Paper",
        payee_document="00000000000004",
    )
    if error == "INSUFFICIENT_BALANCE":
        db.execute("UPDATE companies SET daily_limit_centavos=20001")
        db.execute("""
            INSERT INTO mock_payment_outcomes (company_id, bill_id, outcome)
            SELECT company_id, bill_id, 'PROCESSING' FROM bills WHERE amount_centavos=1
        """)
    else:
        db.execute(
            "INSERT INTO ledger_entries VALUES ('top-up','clara-demo',NULL,'FUNDING',1,20001,%s)",
            (run.now,),
        )
    db.commit()
    bid = run.review()
    solo = _solo_confirm(run, pid, quote_id, run.client)
    form = run.code(bid)
    role = "operator"
    if rule == "one_approver":
        assert solo().json["status"] == "PENDING_APPROVAL"
        assert run.confirm(bid, form).json["status"] == "PENDING_APPROVAL"
        role = "approver"
        solo = _solo_confirm(run, pid, quote_id, run.login(role), "approve")
        form = run.code(bid, "approve")
    peer = run.login(role, run.app.test_client())
    paid, denied = _compete(
        db, wait_for_blocked, solo, partial(run.confirm, bid, form, peer)
    )
    assert (paid.status_code, paid.json["status"]) == (200, prior)
    assert (denied.status_code, denied.json["error"]) == (409, error)
    assert sends == [1]
    assert balance(db, "clara-demo")["available_balance_centavos"] == (
        19999 if prior == "PROCESSING" else 20000
    )
    assert not db.execute(
        """
        SELECT 1 FROM ledger_entries WHERE payment_id <> %s
        UNION ALL SELECT 1 FROM payments WHERE payment_id <> %s AND attempt_id IS NOT NULL
        UNION ALL SELECT 1 FROM reconciliation_logs WHERE payment_id <> %s
        UNION ALL SELECT 1 FROM outbox_events WHERE event_name='ap_batch_dispatched'
        """,
        (pid, pid, pid),
    ).fetchone()


@pytest.mark.preflight
def test_concurrent_final_approval_replays_once_and_rejects_new_terms(
    run, db, wait_for_blocked, sends
):
    bid = run.review()
    assert run.confirm(bid, run.code(bid)).json["status"] == "PENDING_APPROVAL"
    run.login("approver")
    peer = run.login("approver", run.app.test_client())
    form = run.code(bid, "approve")
    results = _compete(
        db,
        wait_for_blocked,
        partial(run.confirm, bid, form),
        partial(run.confirm, bid, form, peer),
    )
    assert all(response.status_code == 200 for response in results)
    statuses = {response.json["status"] for response in results}
    assert "SETTLED" in statuses and statuses <= {"PROCESSING", "SETTLED"}
    for change in ({"total_centavos": "19999"}, {"bill_id": "bill-1"}):
        denied = run.confirm(bid, {**form, **change})
        assert (denied.status_code, denied.json["error"]) == (
            409,
            "IDEMPOTENCY_PAYLOAD_CONFLICT",
        )
    assert run.confirm(bid, form).json["paid_centavos"] == "20000"
    assert sends == [10210, 9790]
    assert db.execute(
        "SELECT count(*) FROM outbox_events WHERE batch_id=%s AND event_name='ap_batch_dispatched'",
        (bid,),
    ).fetchone() == (1,)
    assert db.execute("""
        SELECT bill_id, entry_type, l.amount_centavos FROM ledger_entries l
        JOIN payments USING (company_id, payment_id) ORDER BY bill_id, entry_type
    """).fetchall() == [
        ("bill-1", "DEBIT", 10210),
        ("bill-1", "HOLD", 10210),
        ("bill-2", "DEBIT", 9790),
        ("bill-2", "HOLD", 9790),
    ]


@pytest.mark.parametrize("other_first", [False, True])
def test_overlapping_batches_reserve_only_the_first_operators_bills(
    run, db, other_operator, wait_for_blocked, sends, other_first
):
    # Both batches fit together, with the shared bill last in each review.
    db.execute("UPDATE companies SET daily_limit_centavos=50000")
    db.execute(
        "INSERT INTO ledger_entries VALUES ('top-up','clara-demo',NULL,'FUNDING',30000,50000,%s)",
        (run.now,),
    )
    db.execute(
        """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
               canonical_payment_code, due_date, amount_centavos, fine_centavos,
               daily_interest_centavos, payee_document, payee_name)
           VALUES ('clara-demo', 'bill-0', 'boleto', 'typed', %s, %s, '2026-12-24',
                   100, 0, 0, '00000000000004', 'Paper')""",
        (VARIABLE, VARIABLE),
    )
    run.policy("none")
    operator = run.client
    bid = run.review()
    form = run.code(bid)
    run.client = other_operator
    other_bid = run.review(("bill-0", "bill-2"))
    other_form = run.code(other_bid)
    run.client = operator

    first = partial(run.confirm, bid, form, operator)
    second = partial(run.confirm, other_bid, other_form, other_operator)
    if other_first:
        first, second = second, first
        expected, user, proof = other_bid, "operator-2", other_form
        private, amount = "bill-0", 100
    else:
        expected, user, proof = bid, DEMO_USERS["operator"][0], form
        private, amount = "bill-1", 10210

    winner, denied = _compete(db, wait_for_blocked, first, second)
    assert (winner.status_code, winner.json["status"]) == (200, "SETTLED")
    assert (denied.status_code, denied.json["error"]) == (409, "BILL_UNAVAILABLE")
    assert sends == [amount, 9790]
    assert db.execute("""
        SELECT batch_id, bill_id, status, decision FROM payments
        LEFT JOIN adapter_acceptance USING (company_id, idempotency_key)
        ORDER BY bill_id
    """).fetchall() == [
        (expected, private, "PAID", "ACCEPTED"),
        (expected, "bill-2", "PAID", "ACCEPTED"),
    ]
    assert db.execute("""
        SELECT bill_id, entry_type, l.amount_centavos FROM ledger_entries l
        JOIN payments USING (company_id, payment_id) ORDER BY bill_id, entry_type
    """).fetchall() == [
        (private, "DEBIT", amount),
        (private, "HOLD", amount),
        ("bill-2", "DEBIT", 9790),
        ("bill-2", "HOLD", 9790),
    ]
    assert db.execute("""
        SELECT batch_id, user_id, action, challenge_id::text FROM authorization_receipts
    """).fetchall() == [(expected, user, "submit", proof["challenge_id"])]
    assert db.execute("""
        SELECT batch_id, event_name FROM outbox_events
        WHERE event_name IN ('ap_batch_approved', 'ap_batch_dispatched', 'ap_batch_completed')
        ORDER BY event_name
    """).fetchall() == [
        (expected, "ap_batch_approved"),
        (expected, "ap_batch_completed"),
        (expected, "ap_batch_dispatched"),
    ]


@pytest.mark.parametrize("batch_first", [True, False])
@pytest.mark.parametrize(
    "outcome, status",
    [
        ("PAID", "PAID"),
        ("REGISTRY_TIMEOUT", "PROCESSING"),
        ("ALREADY_PAID_ELSEWHERE", "FAILED"),
    ],
)
def test_individual_and_batch_compete_for_same_captured_boleto(
    run, db, wait_for_blocked, sends, batch_first, outcome, status
):
    run.policy("none")
    if outcome != "PAID":
        run.fault("bill-1", outcome)
    pid, quote_id = _individual(run, FIRST)
    solo = _solo_confirm(run, pid, quote_id, run.client)
    bid = run.review()
    peer = run.login("operator", run.app.test_client())
    batch = partial(run.confirm, bid, run.code(bid, client=peer), peer)
    first, second = (batch, solo) if batch_first else (solo, batch)
    winner, denied = _compete(db, wait_for_blocked, first, second)
    assert winner.status_code == 200
    if batch_first:
        assert (denied.status_code, denied.json["error"]) == (404, "PAYMENT_NOT_FOUND")
    else:
        assert (denied.status_code, denied.json["error"]) == (409, "BILL_UNAVAILABLE")
    assert first().json == winner.json
    assert second().status_code in (404, 409)
    draft = run.post("/drafts").json["draft_id"]
    blocked = run.post(f"/drafts/{draft}/lookup", payment_code=FIRST)
    assert (blocked.status_code, blocked.json["error"]) == (409, "BILL_UNAVAILABLE")
    assert sends == ([10210, 9790] if batch_first else [10210])
    assert db.execute("""
        SELECT payment_id, batch_id, status FROM payments WHERE bill_id='bill-1'
    """).fetchall() == [(pid, bid if batch_first else None, status)]
    assert (
        db.execute(
            "SELECT entry_type FROM ledger_entries WHERE payment_id=%s ORDER BY entry_type",
            (pid,),
        ).fetchall()
        == {
            "PAID": [("DEBIT",), ("HOLD",)],
            "PROCESSING": [("HOLD",)],
            "FAILED": [("HOLD",), ("RELEASE",)],
        }[status]
    )
    if outcome == "ALREADY_PAID_ELSEWHERE":
        assert db.execute(
            "SELECT bill_id, paid_from FROM bill_external_settlements"
        ).fetchall() == [("bill-1", "other_bank")]
