from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from flask.testing import FlaskClient
from psycopg import Connection

from payables.app import create_app
from payables.balances import balance
from payables.seed import DEMO_USERS, seed

NOW = datetime(2026, 12, 24, 10, tzinfo=ZoneInfo("America/Sao_Paulo"))
CSRF = {"csrf_token": "execution-guard-token"}
FIRST = "00090000010000000000000000000018616670000010001"
SECOND = "00090000010000000000000000000026616700000009790"
VARIABLE = "00190000330000000000000000000000900000000000000"


def _login(client: FlaskClient, role: str) -> None:
    user_id, email = DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(
            company_id="clara-demo", user_id=user_id, email=email, role=role, **CSRF
        )


@pytest.fixture
def client(db: Connection, database_url: str) -> FlaskClient:
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true, ap_scheduled_payments_enabled=true;
        UPDATE companies SET approval_rule='none', approver_user_id=NULL,
            ap_payment_execution_enabled=true, ap_scheduled_payments_enabled=true;
    """)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    app.config["QUOTE_CLOCK"] = lambda: NOW
    client = app.test_client()
    _login(client, "operator")
    return client


def _post(client: FlaskClient, path: str, **fields) -> dict:
    response = client.post(path, data={**CSRF, **fields})
    assert response.status_code == 200, response.json
    return response.json


def _challenge(
    client: FlaskClient, code: str, *, enabled=True, schedule=False, **terms
):
    draft = _post(client, "/drafts")["draft_id"]
    _post(client, f"/drafts/{draft}/lookup", payment_code=code)
    _post(client, f"/drafts/{draft}/save", payment_code=code, **terms)
    timing = (
        {"timing": "schedule", "settlement_date": "2026-12-28"}
        if schedule
        else {"timing": "now"}
    )
    quote = _post(
        client,
        "/mock-registry/boletos/quote",
        draft_id=draft,
        canonical_payment_code=code,
        **timing,
    )
    pid = quote["payment_id"]
    challenge = _post(
        client, f"/payments/{pid}/code", action="submit", quote_id=quote["quote_id"]
    )
    assert challenge["is_scheduled"] is schedule
    if not schedule:
        assert challenge["execution_enabled"] is enabled
    return pid, {
        "action": "submit",
        "challenge_id": challenge["challenge_id"],
        "code": challenge["mock_code"],
    }


@pytest.mark.parametrize(
    "prior, funding, limit, error",
    [
        pytest.param(
            "PROCESSING",
            20000,
            20001,
            "INSUFFICIENT_BALANCE",
            marks=pytest.mark.preflight,
        ),
        ("PROCESSING", 20001, 20000, "DAILY_LIMIT_EXCEEDED"),
        ("PAID", 20001, 20000, "DAILY_LIMIT_EXCEEDED"),
        ("PROCESSING", 20001, 20001, None),
        ("PAID", 20001, 20001, None),
    ],
)
def test_distinct_bills_compete_for_remaining_centavos(
    client: FlaskClient,
    db: Connection,
    prior: str,
    funding: int,
    limit: int,
    error: str | None,
    wait_for_blocked,
) -> None:
    # Spend or reserve one cent first. On Dec 24 the two seeded quotes total 10210 + 9790.
    small, form = _challenge(
        client,
        VARIABLE,
        amount="0,01",
        due_date="2026-12-24",
        payee_name="Paper",
        payee_document="00000000000004",
    )
    db.execute("UPDATE companies SET daily_limit_centavos=%s", (limit,))
    if funding == 20001:
        db.execute(
            "INSERT INTO ledger_entries VALUES ('top-up','clara-demo',NULL,'FUNDING',1,20001,%s)",
            (NOW,),
        )
    db.execute(
        """
        INSERT INTO mock_payment_outcomes (company_id, bill_id, outcome)
        SELECT company_id, bill_id, CASE WHEN bill_id IN ('bill-1','bill-2') THEN 'PROCESSING' ELSE %s END
        FROM bills
    """,
        (prior,),
    )
    db.commit()
    assert _post(client, f"/payments/{small}/confirm", **form)["status"] == prior
    assert balance(db, "clara-demo")["available_balance_centavos"] == funding - 1
    db.commit()

    peer = client.application.test_client()
    _login(peer, "operator")
    first, first_form = _challenge(client, FIRST)
    second, second_form = _challenge(peer, SECOND)
    with ThreadPoolExecutor(max_workers=2) as pool:
        # Queue both requests on the company lock before allowing either reservation.
        with db.transaction():
            db.execute("SELECT FROM companies WHERE company_id='clara-demo' FOR UPDATE")
            blocker = db.info.backend_pid
            requests = []
            for browser, pid, fields in (
                (client, first, first_form),
                (peer, second, second_form),
            ):
                pending = pool.submit(
                    browser.post, f"/payments/{pid}/confirm", data={**CSRF, **fields}
                )
                requests.append(pending)
                blocker = wait_for_blocked(pending, blocker)
        winner, contender = (request.result(timeout=5) for request in requests)
    assert (winner.status_code, winner.json["status"]) == (200, "PROCESSING")
    holds = [(first, 10210)]
    if error:
        assert (contender.status_code, contender.json["error"]) == (409, error)
        assert db.execute(
            """
            SELECT status, authorized_at_sp, attempt_id, dispatch_state FROM payments WHERE payment_id=%s
        """,
            (second,),
        ).fetchone() == ("DRAFT", None, None, None)
        assert db.execute(
            """
            SELECT 1 FROM boundary_audit_logs WHERE payment_id=%s AND NOT accepted AND rejection_code=%s
        """,
            (second, error),
        ).fetchone()
    else:
        assert (contender.status_code, contender.json["status"]) == (200, "PROCESSING")
        holds.append((second, 9790))
    assert (
        db.execute(
            """
        SELECT payment_id, amount_centavos FROM ledger_entries
        WHERE payment_id <> %s AND entry_type='HOLD' ORDER BY amount_centavos DESC
    """,
            (small,),
        ).fetchall()
        == holds
    )
    assert (
        db.execute(
            """
        SELECT p.payment_id, p.amount_centavos FROM adapter_acceptance a JOIN payments p USING (idempotency_key)
        WHERE p.payment_id <> %s AND a.decision='ACCEPTED' ORDER BY p.amount_centavos DESC
    """,
            (small,),
        ).fetchall()
        == holds
    )
    assert balance(db, "clara-demo")["available_balance_centavos"] == funding - 1 - sum(
        amount for _, amount in holds
    )


@pytest.mark.parametrize("middle", ["CANCELED", "REJECTED", "FAILED"])
def test_retry_chain_counts_only_acquired_claims(
    client: FlaskClient, db: Connection, middle: str
) -> None:
    def submit(expected: str) -> str:
        pid, form = _challenge(client, FIRST)
        assert _post(client, f"/payments/{pid}/confirm", **form)["status"] == expected
        return pid

    db.execute("""
        INSERT INTO mock_payment_outcomes (company_id, bill_id, outcome)
        VALUES ('clara-demo', 'bill-1', 'PROVIDER_INTERNAL_ERROR')
    """)
    db.commit()
    first = submit("FAILED")
    failed = [first]
    if middle == "FAILED":
        second = submit("FAILED")
        failed.append(second)
    else:
        _login(client, "admin")
        _post(
            client,
            "/approval-settings",
            approval_rule="one_approver",
            approver_user_id=DEMO_USERS["approver"][0],
        )
        _login(client, "operator")
        second = submit("PENDING_APPROVAL")
        if middle == "CANCELED":
            decision = _post(client, f"/payments/{second}/cancel")
        else:
            _login(client, "approver")
            decision = _post(client, f"/payments/{second}/reject", reason="WRONG_PAYEE")
        assert decision["status"] == middle
        _login(client, "admin")
        _post(client, "/approval-settings", approval_rule="none")
        _login(client, "operator")

    db.execute("DELETE FROM mock_payment_outcomes WHERE bill_id='bill-1'")
    db.commit()
    paid = submit("PAID")
    assert dict(
        db.execute("SELECT payment_id, supersedes_payment_id FROM payments").fetchall()
    ) == {first: None, second: first, paid: second}
    assert db.execute("""
        SELECT attempt_number, payment_id FROM reconciliation_logs
        WHERE status='CLAIM_ACQUIRED' ORDER BY attempt_number
    """).fetchall() == list(enumerate([*failed, paid], start=1))
    entries = db.execute("""
        SELECT payment_id, entry_type, amount_centavos FROM ledger_entries
        WHERE entry_type <> 'FUNDING'
    """).fetchall()
    expected = [(pid, "HOLD", 10210) for pid in [*failed, paid]]
    expected.extend((pid, "RELEASE", 10210) for pid in failed)
    expected.append((paid, "DEBIT", 10210))
    assert sorted(entries) == sorted(expected)


def _assert_unsent(db: Connection) -> None:
    assert not db.execute("""
        SELECT 1 FROM payments WHERE attempt_id IS NOT NULL OR dispatch_state IS NOT NULL
        UNION ALL SELECT 1 FROM ledger_entries WHERE entry_type <> 'FUNDING'
        UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM reconciliation_logs
        UNION ALL SELECT 1 FROM outbox_events WHERE event_name='ap_payment_execution_attempted'
    """).fetchone()


@pytest.mark.parametrize("global_on,company_on", [(False, True), (True, False)])
def test_reenabling_never_dispatches_paused_or_unconfirmed_codes(
    client: FlaskClient, db: Connection, global_on: bool, company_on: bool
) -> None:
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=%s", (global_on,))
    db.execute("UPDATE companies SET ap_payment_execution_enabled=%s", (company_on,))
    db.commit()
    paused, form = _challenge(client, FIRST, enabled=False)
    path = f"/payments/{paused}/confirm"
    assert _post(client, path, **form)["status"] == "AUTHORIZED"
    assert db.execute(
        """
        SELECT 1 FROM boundary_audit_logs WHERE payment_id=%s AND NOT accepted
          AND rejection_code='EXECUTION_PAUSED_BY_FLAG'
    """,
        (paused,),
    ).fetchone()
    _assert_unsent(db)
    other, stale = _challenge(client, SECOND, enabled=False)
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.execute("UPDATE companies SET ap_payment_execution_enabled=true")
    db.commit()
    assert _post(client, path, **form)["status"] == "AUTHORIZED"
    response = client.post(f"/payments/{other}/confirm", data={**CSRF, **stale})
    assert (response.status_code, response.json["error"]) == (409, "STALE_OTP")
    _assert_unsent(db)


def test_scheduled_authorization_never_dispatches_now(
    client: FlaskClient, db: Connection
) -> None:
    pid, form = _challenge(client, FIRST, schedule=True)
    for _ in range(2):
        assert (
            _post(client, f"/payments/{pid}/confirm", **form)["status"] == "SCHEDULED"
        )
    _assert_unsent(db)


def test_reconciliation_requires_authority_and_csrf(
    client: FlaskClient, db: Connection
) -> None:
    db.execute(
        "INSERT INTO mock_payment_outcomes (company_id,bill_id,outcome) VALUES ('clara-demo','bill-1','PROCESSING')"
    )
    db.commit()
    pid, form = _challenge(client, FIRST)
    assert _post(client, f"/payments/{pid}/confirm", **form)["status"] == "PROCESSING"
    path = f"/payments/{pid}/reconcile"
    db.execute(
        """
        INSERT INTO mock_payment_updates (idempotency_key,outcome)
        SELECT idempotency_key,'PAID' FROM payments WHERE payment_id=%s
    """,
        (pid,),
    )
    db.commit()
    assert client.post(path).status_code == 403
    assert client.post(path, data={**CSRF, "outcome": "PAID"}).status_code == 400
    _login(client, "approver")  # No designated approver under automatic authorization.
    assert client.post(path, data=CSRF).status_code == 403
    with client.session_transaction() as session:
        session.clear()
        session.update(CSRF)
    assert client.post(path, data=CSRF).status_code == 403
    assert db.execute("SELECT status FROM payments").fetchall() == [("PROCESSING",)]
    assert db.execute(
        "SELECT entry_type FROM ledger_entries WHERE payment_id=%s", (pid,)
    ).fetchall() == [("HOLD",)]
    _login(client, "operator")
    assert _post(client, path)["status"] == "PAID"
