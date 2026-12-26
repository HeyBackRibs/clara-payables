from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest
from flask import request, request_started, session
from flask.testing import FlaskClient
from psycopg import Connection, errors

from payables import approvals, balances, dispatch, reservation
from payables.__main__ import main
from payables.adapter import local_registry
from payables.app import create_app
from payables.db import connect
from payables.publisher import publish
from payables.scheduler import run_due
from payables.seed import DEMO_USERS, seed

NOW = datetime(2026, 12, 24, 12, tzinfo=ZoneInfo("America/Sao_Paulo"))
CSRF = {"csrf_token": "private-execution-token"}
CODE = "00090000010000000000000000000018616670000010001"
FORM = {"payment_code": CODE, "expense_details": "private supplies"}


def test_payment_key_is_bound_to_target_and_exact_authorized_payload():
    p = {
        "company_id": "clara-demo",
        "payment_id": "p",
        "authorized_terms_hash": "review",
        "idempotency_key": "opaque",
        "canonical_payment_code": CODE,
        "payee_document": "00000000000002",
        "settlement": NOW.date(),
        "total": 9_007_199_254_740_993,
    }
    original = reservation.fingerprint(p)
    first = reservation.fingerprint({**p, "batch_id": "first"})
    assert first != original
    assert first != reservation.fingerprint({**p, "batch_id": "second"})
    assert reservation.payload(p)["amount_centavos"] == 9_007_199_254_740_993
    for change in (
        {"company_id": "other"},
        {"payment_id": "other"},
        {"authorized_terms_hash": "changed"},
        {"total": 9_007_199_254_740_992},
        {"settlement": NOW.date() + timedelta(days=1)},
        {"payee_document": "00000000000003"},
        {"canonical_payment_code": "00090000010000000000000000000026616700000009790"},
    ):
        assert reservation.fingerprint({**p, **change}) != original


def _sign_in(client: FlaskClient, role: str) -> None:
    user_id, email = DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(
            company_id="clara-demo", user_id=user_id, email=email, role=role, **CSRF
        )


def _post(client: FlaskClient, path: str, **data) -> dict:
    response = client.post(path, data={**CSRF, **data})
    assert response.status_code == 200, response.json
    return response.json


@pytest.fixture
def client(db: Connection, database_url: str):
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled = true;
        UPDATE companies SET ap_payment_execution_enabled = true;
    """)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    app.config["QUOTE_CLOCK"] = lambda: NOW
    client = app.test_client()
    _sign_in(client, "operator")
    yield client
    private = [
        CODE,
        CSRF["csrf_token"],
        FORM["expense_details"],
        "Papelaria Demo",
        "00000000000002",
        "@clara.test",
    ]
    for pid, key in db.execute("SELECT payment_id, idempotency_key FROM payments"):
        private.append(key)
        drawer = client.get(f"/payments/{pid}/approval")
        assert drawer.status_code == 200 and key not in drawer.text
    for (row,) in db.execute("""
        SELECT row_to_json(a)::text FROM boundary_audit_logs a
        UNION ALL SELECT row_to_json(e)::text FROM outbox_events e
    """):
        assert all(secret not in row for secret in private)


def _disable_approval(client: FlaskClient) -> None:
    _sign_in(client, "admin")
    _post(client, "/approval-settings", approval_rule="none")
    _sign_in(client, "operator")


@pytest.fixture
def auto(client: FlaskClient) -> FlaskClient:
    _disable_approval(client)
    return client


def _review(client: FlaskClient, **timing) -> dict:
    draft = _post(client, "/drafts")["draft_id"]
    _post(client, f"/drafts/{draft}/lookup", **FORM)
    _post(client, f"/drafts/{draft}/save", **FORM)
    return _post(
        client,
        "/mock-registry/boletos/quote",
        draft_id=draft,
        canonical_payment_code=CODE,
        **(timing or {"timing": "now"}),
    )


def _challenge(
    client: FlaskClient, review: dict, action: str = "submit", *, enabled: bool = True
) -> dict:
    otp = _post(
        client,
        f"/payments/{review['payment_id']}/code",
        action=action,
        quote_id=review["quote_id"],
    )
    assert otp["execution_enabled"] is enabled
    return {
        "action": action,
        "challenge_id": otp["challenge_id"],
        "code": otp["mock_code"],
    }


def _blocked(client: FlaskClient) -> None:
    draft = _post(client, "/drafts")["draft_id"]
    result = client.post(f"/drafts/{draft}/lookup", data={**CSRF, **FORM})
    assert (result.status_code, result.json["error"]) == (409, "BILL_UNAVAILABLE")


def _outcome(db: Connection, outcome: str) -> None:
    db.execute(
        """INSERT INTO mock_payment_outcomes (company_id, bill_id, outcome)
                  VALUES ('clara-demo', 'bill-1', %s)""",
        (outcome,),
    )
    db.commit()


def _update(db: Connection, pid: str, outcome: str) -> None:
    db.execute(
        """INSERT INTO mock_payment_updates (idempotency_key, outcome)
                  SELECT idempotency_key, %s FROM payments WHERE payment_id = %s""",
        (outcome, pid),
    )
    db.commit()


def _evidence(
    db: Connection,
    pid: str,
    *,
    failure=None,
    uncertain=None,
    unknown_count=2,
    reversed_payment=False,
    number=1,
    sent_at=NOW,
) -> None:
    attempt, key, settled, decision, sent = db.execute(
        """
        SELECT attempt_id, idempotency_key, settled_at_sp, decision, dispatched_at_sp
        FROM payments JOIN adapter_acceptance USING (company_id, idempotency_key)
        WHERE payment_id = %s AND dispatch_state = 'TERMINAL' AND amount_centavos = 10210
    """,
        (pid,),
    ).fetchone()
    assert (decision, sent) == ("ACCEPTED", sent_at)
    assert (settled is None) == bool(failure)
    expected = [
        ("HOLD", 10210, 9790),
        ("RELEASE", 10210, 20000) if failure else ("DEBIT", 10210, 9790),
    ]
    if reversed_payment:
        expected.append(("REVERSAL", 10210, 20000))
    assert db.execute(
        """SELECT entry_type, amount_centavos, available_balance_after_centavos
                         FROM ledger_entries WHERE payment_id = %s ORDER BY entry_type""",
        (pid,),
    ).fetchall() == sorted(expected)

    statuses = [
        "CLAIM_ACQUIRED",
        "DISPATCH_STARTED",
        "DEFINITIVE_FAILED" if failure else "CONFIRMED_PAID",
    ]
    events = [
        "ap_payment_execution_attempted",
        "ap_payment_failed" if failure else "ap_payment_settled",
    ]
    if uncertain:
        statuses.extend(["UNKNOWN_TIMEOUT"] * unknown_count)
        if uncertain == "REGISTRY_TIMEOUT":
            events.append("ap_payment_timeout_observed")
    if reversed_payment:
        statuses.append("REVERSED")
        events.append("ap_payment_reversed")
    rows = db.execute(
        """
        SELECT log_id, status, attempt_number, principal_centavos, fine_centavos, interest_centavos,
               registry_quote_centavos, provider_outcome, rejection_code, settled_at_sp
        FROM reconciliation_logs WHERE payment_id = %s
    """,
        (pid,),
    ).fetchall()
    assert Counter(row[1] for row in rows) == Counter(statuses)
    opaque = sha256(key.encode()).hexdigest()
    logged = {}
    for row in rows:
        (
            log_id,
            status,
            n,
            principal,
            fine,
            interest,
            total,
            provider,
            error,
            paid_at,
        ) = row
        assert (n, principal, fine, interest, total) == (number, 10001, 200, 9, 10210)
        if status == "UNKNOWN_TIMEOUT":
            assert provider == (
                "PROVIDER_INTERNAL_ERROR"
                if uncertain == "AMBIGUOUS_PROVIDER_ERROR"
                else uncertain
            )
        elif status == "DEFINITIVE_FAILED":
            assert (provider, error) == ("FAILED", failure)
        elif status in ("CONFIRMED_PAID", "REVERSED"):
            assert paid_at == settled
            assert provider == ("PAID" if status == "CONFIRMED_PAID" else "REVERSED")
        logged[f"clara-demo:{log_id}"] = status
    emitted = db.execute(
        """
        SELECT event_name, business_key, payload FROM outbox_events
        WHERE payload->>'payment_id' = %s AND event_name IN ('ap_payment_execution_attempted',
            'ap_payment_timeout_observed', 'ap_payment_settled', 'ap_payment_failed',
            'ap_payment_reversed', 'ap_reconciliation_logged')
    """,
        (pid,),
    ).fetchall()
    assert Counter(row[0] for row in emitted) == Counter(
        events + ["ap_reconciliation_logged"] * len(rows)
    )
    for name, business_key, payload in emitted:
        if name == "ap_reconciliation_logged":
            assert payload == {
                "payment_id": pid,
                "attempt_id": attempt,
                "idempotency_key": opaque,
                "status": logged[business_key],
                "registry_quote_centavos": 10210,
                "ledger_delta_centavos": 0,
            }
            continue
        assert payload["bill_id"] == "bill-1"
        if name == "ap_payment_reversed":
            (reversal,) = db.execute(
                "SELECT entry_id FROM ledger_entries WHERE payment_id = %s AND entry_type = 'REVERSAL'",
                (pid,),
            ).fetchone()
            assert payload["reversal_entry_id"] == reversal
            assert business_key == f"clara-demo:{reversal}"
            assert payload["amount_centavos"] == 10210
            continue
        assert business_key == f"clara-demo:{attempt}"
        assert (payload["attempt_id"], payload["attempt_number"]) == (attempt, number)
        if name == "ap_payment_settled":
            assert (payload["principal_centavos"], payload["amount_centavos"]) == (
                10001,
                10210,
            )
            assert datetime.fromisoformat(payload["settled_at_sp"]) == settled
        elif name == "ap_payment_failed":
            assert payload["rejection_code"] == failure
            assert payload["external_paid_from"] == (
                "other_bank" if failure == "ALREADY_PAID_ELSEWHERE" else None
            )
        else:
            assert payload["idempotency_key"] == opaque
            if name == "ap_payment_execution_attempted":
                assert (
                    payload["requested_date"]
                    == payload["effective_settlement_date"]
                    == "2026-12-24"
                )
                assert (
                    payload["rail"] == "boleto"
                    and payload["pix_entitlement_verified_at_dispatch"] is False
                )
                assert (
                    payload["cost_event_id"]
                    and payload["clearing_cogs_centavos"] is None
                )


MORNING = NOW.replace(hour=8)


def _scheduled_review(client, db):
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled=true;
        UPDATE companies SET ap_scheduled_payments_enabled=true;
    """)
    db.commit()
    client.application.config["QUOTE_CLOCK"] = lambda: NOW.replace(day=23)
    return _review(client, timing="schedule", settlement_date="2026-12-24")


def _schedule(client, db, *, approval=False):
    review = _scheduled_review(client, db)
    pid = review["payment_id"]
    path = f"/payments/{pid}/confirm"
    result = _post(client, path, **_challenge(client, review))
    if approval:
        assert result["status"] == "PENDING_APPROVAL"
        _sign_in(client, "approver")
        result = _post(client, path, **_challenge(client, review, "approve"))
        _sign_in(client, "operator")
    assert result["status"] == "SCHEDULED"
    return pid


def test_scheduled_submission_while_disabled_stays_paused_after_restore(
    client, db, database_url
):
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    review = _scheduled_review(client, db)
    pid = review["payment_id"]
    submit = _challenge(client, review, enabled=False)
    result = _post(client, f"/payments/{pid}/confirm", **submit)
    assert result["status"] == "PENDING_APPROVAL"
    assert db.execute("SELECT status, schedule_paused FROM payments").fetchall() == [
        ("PENDING_APPROVAL", True)
    ]

    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.commit()
    _sign_in(client, "approver")
    denied = client.post(
        f"/payments/{pid}/code",
        data={**CSRF, "action": "approve", "quote_id": review["quote_id"]},
    )
    assert (denied.status_code, denied.json["error"]) == (409, "REVIEW_REQUIRED")
    run_due(database_url, clock=lambda: MORNING)
    assert db.execute("""
        SELECT status, schedule_paused, approved_by_user_id, attempt_id FROM payments
    """).fetchall() == [("PENDING_APPROVAL", True, None, None)]
    assert not db.execute("""
        SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL
        UNION ALL SELECT 1 FROM adapter_acceptance
    """).fetchone()


def test_scheduled_approval_transfers_once_at_noon(client, db, database_url):
    pid = _schedule(client, db, approval=True)
    _outcome(db, "PROVIDER_INTERNAL_ERROR")
    run_due(database_url, clock=lambda: MORNING - timedelta(seconds=1))
    assert db.execute("SELECT status, attempt_id FROM payments").fetchall() == [
        ("SCHEDULED", None)
    ]
    assert not db.execute(
        "SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL"
    ).fetchone()

    run_due(database_url, clock=lambda: MORNING)
    assert db.execute("SELECT status, rejection_code FROM payments").fetchall() == [
        ("RETRY_SCHEDULED", "PROVIDER_INTERNAL_ERROR")
    ]
    _evidence(db, pid, failure="PROVIDER_INTERNAL_ERROR", sent_at=MORNING)
    db.execute("DELETE FROM mock_payment_outcomes")
    db.commit()
    run_due(database_url, clock=lambda: NOW - timedelta(seconds=1))
    assert db.execute("SELECT status FROM payments").fetchall() == [
        ("RETRY_SCHEDULED",)
    ]
    for _ in range(2):
        run_due(database_url, clock=lambda: NOW)

    [(replacement,)] = db.execute(
        """
        SELECT r.payment_id FROM payments r JOIN payments p
          ON r.supersedes_payment_id=p.payment_id AND r.company_id=p.company_id
        WHERE p.payment_id=%s AND p.status='FAILED' AND r.status='PAID'
          AND r.is_noon_retry AND r.is_scheduled AND r.batch_id IS NULL
          AND r.attempt_id<>p.attempt_id AND r.idempotency_key<>p.idempotency_key
          AND r.review_quote_id<>p.review_quote_id AND r.draft_id=p.draft_id
          AND r.authorized_terms_hash=p.authorized_terms_hash
          AND r.authorized_at_sp=p.authorized_at_sp AND r.approved_by_user_id='demo-002'
        """,
        (pid,),
    ).fetchall()
    _evidence(db, pid, failure="PROVIDER_INTERNAL_ERROR", sent_at=MORNING)
    _evidence(db, replacement, number=2)
    assert db.execute("""
        SELECT event_name, payload->>'payment_id' FROM outbox_events
        WHERE event_name IN ('ap_payment_approved','ap_payment_submitted') ORDER BY event_name
    """).fetchall() == [("ap_payment_approved", pid), ("ap_payment_submitted", pid)]
    client.application.config["QUOTE_CLOCK"] = lambda: NOW
    details = client.get(f"/payments/{replacement}/approval").json
    assert details["expense_details"] == FORM["expense_details"]


def test_cancel_scheduled_retry_before_noon(auto, db, database_url):
    pid = _schedule(auto, db)
    _outcome(db, "PROVIDER_INTERNAL_ERROR")
    run_due(database_url, clock=lambda: MORNING)
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW - timedelta(seconds=1)
    assert _post(auto, f"/payments/{pid}/cancel")["status"] == "CANCELED"
    run_due(database_url, clock=lambda: NOW)
    assert db.execute("SELECT payment_id, status FROM payments").fetchall() == [
        (pid, "CANCELED")
    ]
    _evidence(db, pid, failure="PROVIDER_INTERNAL_ERROR", sent_at=MORNING)

    db.execute("DELETE FROM mock_payment_outcomes")
    db.commit()
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW
    review = _review(auto)
    other = review["payment_id"]
    fresh = _challenge(auto, review)
    assert _post(auto, f"/payments/{other}/confirm", **fresh)["status"] == "PAID"
    assert db.execute(
        """
        SELECT r.payment_id FROM payments r JOIN payments p
          ON r.supersedes_payment_id=p.payment_id AND r.company_id=p.company_id
        JOIN authorization_receipts old ON old.company_id=p.company_id AND old.payment_id=p.payment_id
        JOIN authorization_receipts fresh ON fresh.company_id=r.company_id AND fresh.payment_id=r.payment_id
        WHERE p.payment_id=%s AND p.status='CANCELED' AND r.status='PAID'
          AND NOT r.is_noon_retry AND NOT r.is_scheduled AND r.batch_id IS NULL
          AND r.attempt_id<>p.attempt_id AND r.idempotency_key<>p.idempotency_key
          AND r.review_quote_id<>p.review_quote_id AND fresh.challenge_id<>old.challenge_id
          AND fresh.challenge_id=%s AND old.action='submit' AND fresh.action='submit'
        """,
        (pid, fresh["challenge_id"]),
    ).fetchall() == [(other,)]
    _evidence(db, pid, failure="PROVIDER_INTERNAL_ERROR", sent_at=MORNING)
    _evidence(db, other, number=2)


def test_scheduled_timeout_reconciles_original_while_disabled(auto, db, database_url):
    pid = _schedule(auto, db)
    _outcome(db, "REGISTRY_TIMEOUT")
    run_due(database_url, clock=lambda: MORNING)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=false;
        UPDATE companies SET ap_scheduled_payments_enabled=false;
    """)
    db.commit()
    run_due(database_url, clock=lambda: NOW)
    assert db.execute(
        "SELECT payment_id, status, dispatch_state FROM payments"
    ).fetchall() == [(pid, "PROCESSING", "DISPATCH_SENT_UNKNOWN")]
    assert db.execute(
        "SELECT entry_type FROM ledger_entries WHERE payment_id IS NOT NULL"
    ).fetchall() == [("HOLD",)]
    _update(db, pid, "PAID")
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW
    assert _post(auto, f"/payments/{pid}/reconcile")["status"] == "PAID"
    _evidence(db, pid, uncertain="REGISTRY_TIMEOUT", unknown_count=1, sent_at=MORNING)


@pytest.fixture
def pix_flag(auto, db):
    db.execute("UPDATE companies SET ap_pix_rail_enabled = true")
    db.commit()
    return auto


@pytest.mark.parametrize(
    "injection,rail,error",
    [
        ({"rail": "pix"}, "pix", "PIX_RAIL_DISABLED"),
        ({"pix_key": "private@clara.test"}, "pix", "PIX_RAIL_DISABLED"),
        ({"rail": "utility_bill"}, "utility_bill", "UNSUPPORTED_UTILITY_BILL"),
    ],
)
def test_boleto_commands_reject_other_rails(pix_flag, db, injection, rail, error):
    review = _review(pix_flag)
    pid = review["payment_id"]
    otp = _challenge(pix_flag, review)
    original = db.execute("SELECT * FROM payment_otp").fetchall()
    issue = {"action": "submit", "quote_id": review["quote_id"]}
    for command, form in (("code", issue), ("confirm", otp)):
        response = pix_flag.post(
            f"/payments/{pid}/{command}", data={**CSRF, **form, **injection}
        )
        assert (response.status_code, response.json["error"]) == (400, error)
        assert all(
            secret not in response.text
            for secret in (CODE, CSRF["csrf_token"], otp["code"], "@clara.test")
        )
    assert db.execute("""
        SELECT action, rail_classification, rejection_code FROM boundary_audit_logs
        WHERE NOT accepted AND ap_pix_rail_enabled ORDER BY action
    """).fetchall() == [("submit_code", rail, error), ("submit_confirm", rail, error)]
    assert db.execute("SELECT * FROM payment_otp").fetchall() == original
    assert db.execute("SELECT status, attempt_id FROM payments").fetchall() == [
        ("DRAFT", None)
    ]
    assert not db.execute("""
        SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL
        UNION ALL SELECT 1 FROM authorization_receipts
        UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM reconciliation_logs
    """).fetchone()
    assert _post(pix_flag, f"/payments/{pid}/confirm", **otp)["status"] == "PAID"
    _evidence(db, pid)


@pytest.mark.preflight
def test_auto_pay_overdue_once_and_reverse_once(
    auto: FlaskClient, db: Connection
) -> None:
    review = _review(auto)
    pid = review["payment_id"]
    otp = _challenge(auto, review)
    for _ in range(2):
        assert _post(auto, f"/payments/{pid}/confirm", **otp) == {
            "payment_id": pid,
            "status": "PAID",
        }
    assert _post(auto, f"/payments/{pid}/reconcile")["status"] == "PAID"
    _evidence(db, pid)
    _blocked(auto)
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(hours=1)
    _update(db, pid, "REVERSED")
    for _ in range(2):
        assert _post(auto, f"/payments/{pid}/reconcile") == {
            "payment_id": pid,
            "status": "REVERSED",
        }
    _evidence(db, pid, reversed_payment=True)
    assert db.execute("SELECT status, settled_at_sp FROM payments").fetchall() == [
        ("REVERSED", NOW)
    ]
    _blocked(auto)


@pytest.mark.preflight
def test_designated_approval_concurrent_replay(
    client: FlaskClient, db: Connection
) -> None:
    review = _review(client)
    pid = review["payment_id"]
    path = f"/payments/{pid}/confirm"
    submit = _challenge(client, review)
    assert _post(client, path, **submit)["status"] == "PENDING_APPROVAL"
    assert db.execute(
        "SELECT attempt_id, authorized_at_sp FROM payments"
    ).fetchall() == [(None, None)]
    assert not db.execute("""SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL
        UNION ALL SELECT 1 FROM adapter_acceptance UNION ALL SELECT 1 FROM reconciliation_logs""").fetchone()
    _sign_in(client, "approver")
    approve = _challenge(client, review, "approve")
    barrier = Barrier(2, timeout=5)

    def confirm():
        peer = client.application.test_client()
        _sign_in(peer, "approver")
        barrier.wait()
        return _post(peer, path, **approve)["status"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(confirm) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]
    assert "PAID" in results and set(results) <= {"PROCESSING", "PAID"}
    assert _post(client, path, **approve)["status"] == "PAID"
    assert db.execute(
        "SELECT requester_user_id, approved_by_user_id FROM payments"
    ).fetchall() == [("demo-001", "demo-002")]
    for (row,) in db.execute("""SELECT row_to_json(a)::text FROM boundary_audit_logs a
                                UNION ALL SELECT row_to_json(e)::text FROM outbox_events e"""):
        assert all(f'"{otp["code"]}"' not in row for otp in (submit, approve))
    _evidence(db, pid)


@pytest.mark.parametrize(
    "failure",
    [
        "EXPIRED_OR_CANCELED_BOLETO",
        "INVALID_PAYEE_DATA",
        "AMOUNT_CHANGED",
        "ALREADY_PAID_ELSEWHERE",
        "PROVIDER_INTERNAL_ERROR",
    ],
)
def test_pay_refusal_releases_once(
    auto: FlaskClient, db: Connection, failure: str
) -> None:
    _outcome(db, failure)
    review = _review(auto)
    pid = review["payment_id"]
    otp = _challenge(auto, review)
    expected = {"payment_id": pid, "status": "FAILED", "rejection_code": failure}
    assert _post(auto, f"/payments/{pid}/confirm", **otp) == expected
    assert _post(auto, f"/payments/{pid}/reconcile") == expected
    _evidence(db, pid, failure=failure)
    external = failure == "ALREADY_PAID_ELSEWHERE"
    assert db.execute(
        "SELECT bill_id, paid_from, detected_source FROM bill_external_settlements"
    ).fetchall() == ([("bill-1", "other_bank", "registry_pay")] if external else [])
    if external or failure == "EXPIRED_OR_CANCELED_BOLETO":
        _blocked(auto)
    elif failure == "PROVIDER_INTERNAL_ERROR":
        db.execute("DELETE FROM mock_payment_outcomes")
        db.commit()
        replacement = _review(auto)
        other = replacement["payment_id"]
        stale = auto.post(f"/payments/{other}/confirm", data={**CSRF, **otp})
        assert stale.status_code == 409
        fresh = _challenge(auto, replacement)
        assert (
            replacement["quote_id"] != review["quote_id"]
            and fresh["challenge_id"] != otp["challenge_id"]
        )
        assert _post(auto, f"/payments/{other}/confirm", **fresh)["status"] == "PAID"
        assert db.execute(
            "SELECT payment_id, supersedes_payment_id FROM payments WHERE status = 'PAID'"
        ).fetchall() == [(other, pid)]
        assert _post(auto, f"/payments/{pid}/confirm", **otp) == expected
        _evidence(db, pid, failure=failure)
        _evidence(db, other, number=2)


@pytest.mark.parametrize(
    "uncertain,final",
    [
        ("PROCESSING", "PAID"),
        ("REGISTRY_TIMEOUT", "PAID"),
        ("AMBIGUOUS_PROVIDER_ERROR", "INVALID_PAYEE_DATA"),
    ],
)
def test_reconcile_original_key_while_disabled(
    auto: FlaskClient, db: Connection, uncertain: str, final: str
) -> None:
    _outcome(db, uncertain)
    review = _review(auto)
    pid = review["payment_id"]
    otp = _challenge(auto, review)
    for _ in range(2):
        assert _post(auto, f"/payments/{pid}/confirm", **otp)["status"] == "PROCESSING"
    db.execute("""UPDATE global_flags SET ap_payment_execution_enabled = false;
                  UPDATE companies SET ap_payment_execution_enabled = false;""")
    db.commit()
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(minutes=10)
    path = f"/payments/{pid}/reconcile"
    assert _post(auto, path)["status"] == "PROCESSING"
    assert db.execute("SELECT status, dispatch_state FROM payments").fetchall() == [
        ("PROCESSING", "DISPATCH_SENT_UNKNOWN")
    ]
    assert db.execute(
        "SELECT entry_type, amount_centavos FROM ledger_entries WHERE payment_id IS NOT NULL"
    ).fetchall() == [("HOLD", 10210)]
    _blocked(auto)
    _update(db, pid, final)
    failure = None if final == "PAID" else final
    for _ in range(2):
        assert _post(auto, path)["status"] == ("FAILED" if failure else "PAID")
    _evidence(db, pid, uncertain=uncertain, failure=failure)


@pytest.fixture
def recover_cli(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (NOW + timedelta(hours=1)).astimezone(tz)

    monkeypatch.setattr("payables.recovery.datetime", Clock)
    monkeypatch.setattr("sys.argv", ["payables", "recover"])

    def run():
        calls = []

        def observe(sender, **kwargs):
            calls.append((request.method, request.path))

        with request_started.connected_to(observe):
            main()
        return calls

    return run


def test_recover_cli_settles_timeout_and_late_reversal_once(auto, db, recover_cli):
    _outcome(db, "REGISTRY_TIMEOUT")
    review = _review(auto)
    pid = review["payment_id"]
    assert (
        _post(auto, f"/payments/{pid}/confirm", **_challenge(auto, review))["status"]
        == "PROCESSING"
    )
    (key,) = db.execute(
        "SELECT idempotency_key FROM payments WHERE payment_id = %s", (pid,)
    ).fetchone()
    db.execute("""UPDATE global_flags SET ap_payment_execution_enabled = false;
                  UPDATE companies SET ap_payment_execution_enabled = false;""")
    _update(db, pid, "PAID")
    status = [("GET", f"/mock-registry/boletos/status/{key}")]
    assert recover_cli() == status
    _evidence(db, pid, uncertain="REGISTRY_TIMEOUT", unknown_count=1)
    _update(db, pid, "REVERSED")
    assert recover_cli() == status
    assert recover_cli() == []
    _evidence(
        db, pid, uncertain="REGISTRY_TIMEOUT", unknown_count=1, reversed_payment=True
    )
    assert db.execute("""
        SELECT idempotency_key, mock_request->'payload'->>'idempotency_key',
               mock_request->>'outcome', status, settled_at_sp
        FROM adapter_acceptance JOIN payments USING (company_id, idempotency_key)
    """).fetchall() == [(key, key, "REGISTRY_TIMEOUT", "REVERSED", NOW)]


def test_recover_cli_skips_legacy_and_foreign_claims(db, recover_cli):
    seed(db)
    sample = Path(__file__).resolve().parents[1] / "fixtures/dashboard.sql"
    db.execute(sample.read_text(encoding="utf-8"))
    # Unlike dashboard-3, the foreign claim has a review and an expired lease.
    db.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        VALUES ('foreign', 'Other', '12345678000195', 'retail', 'small', 1, 'none', false, 20000, 20000);
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        VALUES ('foreign', 'operator', 'operator@other.test', 'operator', 'disabled');
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document, late_terms_verified)
        SELECT 'foreign', bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, 0, 0, payee_document, true FROM bills WHERE bill_id='dashboard-3';
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id, idempotency_key,
            payload_hash, amount_centavos, rail, entry_channel, status, attempt_id, dispatch_state,
            dispatch_owner_id, dispatch_lease_expires_at_sp, approval_rule_snapshot, submitted_at_sp,
            authorized_at_sp, authorized_terms_hash, requested_date, effective_settlement_date)
        SELECT 'foreign', 'other', bill_id, 'operator', 'other-key', payload_hash, amount_centavos,
            rail, entry_channel, status, 'other-attempt', 'DISPATCHING', 'other-owner', approved_at_sp,
            'none', submitted_at_sp, submitted_at_sp, authorized_terms_hash, requested_date,
            effective_settlement_date FROM payments WHERE payment_id='dashboard-3';
        INSERT INTO registry_quotes (quote_id, company_id, payment_id, bill_id, quoted_at_sp,
            requested_date, settlement_date, is_scheduled, rail, payee_document, due_date,
            principal_centavos, fine_centavos, daily_interest_centavos, interest_centavos, quote_centavos)
        SELECT gen_random_uuid(), company_id, payment_id, bill_id, submitted_at_sp, requested_date,
            effective_settlement_date, false, rail, payee_document, due_date, p.amount_centavos,
            0, 0, 0, p.amount_centavos FROM payments p JOIN bills USING (company_id, bill_id)
            WHERE payment_id='other';
        UPDATE payments SET review_quote_id=(SELECT quote_id FROM registry_quotes)
            WHERE payment_id='other';
        INSERT INTO ledger_entries
        SELECT 'other-hold', 'foreign', 'other', entry_type, amount_centavos,
            available_balance_after_centavos, created_at_sp FROM ledger_entries WHERE entry_id='dashboard-hold';
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id, attempt_id,
            idempotency_key, attempt_number, registry_quote_centavos, principal_centavos,
            fine_centavos, interest_centavos, status, created_at_sp)
        SELECT 'other-claim', 'foreign', bill_id, 'other', 'other-attempt', 'other-key', 1,
            registry_quote_centavos, principal_centavos, 0, 0, status, created_at_sp
            FROM reconciliation_logs WHERE log_id='dashboard-claim';
    """)
    db.commit()
    assert recover_cli() == []
    assert db.execute("""
        SELECT payment_id, dispatch_state, entry_type FROM payments
        JOIN ledger_entries USING (company_id, payment_id) ORDER BY payment_id
    """).fetchall() == [
        ("dashboard-3", "RESERVED_UNSENT", "HOLD"),
        ("other", "DISPATCHING", "HOLD"),
    ]
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()


def test_concurrent_reconcile_late_reversal_after_payee_change(auto, db):
    _outcome(db, "REGISTRY_TIMEOUT")
    review = _review(auto)
    pid = review["payment_id"]
    assert (
        _post(auto, f"/payments/{pid}/confirm", **_challenge(auto, review))["status"]
        == "PROCESSING"
    )
    (key,) = db.execute(
        """SELECT idempotency_key FROM payments JOIN adapter_acceptance
           USING (company_id, idempotency_key)
           WHERE payment_id = %s AND dispatch_state = 'DISPATCH_SENT_UNKNOWN'
             AND decision = 'ACCEPTED'""",
        (pid,),
    ).fetchone()
    db.execute(
        "UPDATE bills SET payee_document='00000000000003' WHERE bill_id='bill-1'"
    )
    _update(db, pid, "PAID")
    _update(db, pid, "REVERSED")
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(hours=1)
    path = f"/payments/{pid}/reconcile"
    barrier = Barrier(2, timeout=5)

    def reconcile():
        peer = auto.application.test_client()
        _sign_in(peer, "operator")
        barrier.wait()
        return _post(peer, path)

    expected = {"payment_id": pid, "status": "REVERSED"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(reconcile) for _ in range(2)]
        assert [future.result(timeout=10) for future in futures] == [expected, expected]
    assert _post(auto, path) == expected
    _evidence(
        db, pid, uncertain="REGISTRY_TIMEOUT", unknown_count=1, reversed_payment=True
    )
    assert balances.balance(db, "clara-demo") == {
        "posted_balance_centavos": 20000,
        "active_holds_centavos": 0,
        "available_balance_centavos": 20000,
    }
    assert db.execute(
        """SELECT p.status, p.settled_at_sp, b.payee_document, q.payee_document,
                  a.mock_request->'payload'
           FROM payments p JOIN adapter_acceptance a USING (company_id, idempotency_key)
           JOIN bills b USING (company_id, bill_id)
           JOIN registry_quotes q ON q.company_id=p.company_id AND q.quote_id=p.review_quote_id
           WHERE p.payment_id=%s AND p.idempotency_key=%s""",
        (pid, key),
    ).fetchall() == [
        (
            "REVERSED",
            NOW,
            "00000000000003",
            "00000000000002",
            {
                "idempotency_key": key,
                "canonical_payment_code": CODE,
                "payee_document": "00000000000002",
                "settlement_date": "2026-12-24",
                "amount_centavos": 10210,
            },
        )
    ]


def _reserve(auto, dsn, *, designated=False):
    # Stop at the commit boundary, before the Flask route would call send().
    review = _review(auto)
    pid = review["payment_id"]
    challenge = _challenge(auto, review)
    role = "operator"
    if designated:
        submitted = _post(auto, f"/payments/{pid}/confirm", **challenge)
        assert submitted["status"] == "PENDING_APPROVAL"
        role = "approver"
        approver = auto.application.test_client()
        _sign_in(approver, role)
        challenge = _challenge(approver, review, "approve")
    with auto.application.test_request_context(
        method="POST", data={**CSRF, **challenge}
    ):
        user, email = DEMO_USERS[role]
        session.update(company_id="clara-demo", user_id=user, email=email, role=role)
        with connect(dsn) as conn:
            claim = approvals.handle(conn, "clara-demo", "confirm", pid)
        assert isinstance(claim, reservation.Claim)
    return claim


def _start(auto, dsn, claim):
    with auto.application.app_context(), connect(dsn) as conn:
        payload, stopped = dispatch.start(conn, "clara-demo", claim)
        assert not stopped
        return payload


def test_dispatch_publishes_attempt_only_after_acceptance(auto, db, database_url):
    claim = _reserve(auto, database_url)
    payload = _start(auto, database_url, claim)
    publish(database_url)
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()
    attempts = "SELECT payload->>'payment_id' FROM report_events WHERE event_name='ap_payment_execution_attempted'"
    assert db.execute(attempts).fetchall() == []
    assert not db.execute("SELECT 1 FROM event_quarantine").fetchone()

    registry = local_registry(database_url, "clara-demo", lambda: NOW)
    paid = registry.post(
        "/mock-registry/boletos/pay",
        json=payload,
        headers={"X-Dispatch-Owner": claim.owner},
    )
    assert paid.json["status"] == "PAID"
    publish(database_url)
    assert db.execute(attempts).fetchall() == [(claim.payment_id,)]
    assert not db.execute("SELECT 1 FROM event_quarantine").fetchone()


def test_adapter_replay_after_lost_acknowledgment(pix_flag, db, database_url):
    claim = _reserve(pix_flag, database_url)
    request = _start(pix_flag, database_url, claim)
    key = request["idempotency_key"]
    registry = local_registry(database_url, "clara-demo", lambda: NOW)
    headers = {"X-Dispatch-Owner": claim.owner}
    pay = "/mock-registry/boletos/pay"
    assert registry.post(pay, json=request).json == {"error": "DISPATCH_NOT_OWNED"}
    for change, error in (
        ({"canonical_payment_code": "1" * 48}, "UNSUPPORTED_UTILITY_BILL"),
        ({"rail": "utility_bill"}, "UNSUPPORTED_UTILITY_BILL"),
        ({"canonical_payment_code": CODE[:-1]}, "INVALID_PAYMENT_CODE"),
        ({"rail": "pix"}, "PIX_RAIL_DISABLED"),
        ({"pix_key": "private@clara.test"}, "PIX_RAIL_DISABLED"),
        ({"payee_document": "00000000000001"}, "IDEMPOTENCY_PAYLOAD_CONFLICT"),
        ({"settlement_date": "2026-12-28"}, "IDEMPOTENCY_PAYLOAD_CONFLICT"),
        ({"amount_centavos": 10209}, "IDEMPOTENCY_PAYLOAD_CONFLICT"),
    ):
        denial = registry.post(pay, json={**request, **change}, headers=headers)
        assert (denial.status_code, denial.json) == (409, {"error": error})
    assert db.execute("""
        SELECT rail_classification, rejection_code FROM boundary_audit_logs
        WHERE action = 'pay' AND NOT accepted AND ap_pix_rail_enabled
          AND rejection_code IN ('PIX_RAIL_DISABLED', 'UNSUPPORTED_UTILITY_BILL')
        ORDER BY rail_classification
    """).fetchall() == [
        ("pix", "PIX_RAIL_DISABLED"),
        ("pix", "PIX_RAIL_DISABLED"),
        ("utility_bill", "UNSUPPORTED_UTILITY_BILL"),
        ("utility_bill", "UNSUPPORTED_UTILITY_BILL"),
    ]
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()
    accepted = registry.post(pay, json=request, headers=headers)
    assert accepted.json["status"] == "PAID" and accepted.json["idempotency_key"] == key
    _outcome(db, "INVALID_PAYEE_DATA")
    assert registry.post(pay, json=request, headers=headers).json == accepted.json
    conflict = registry.post(
        pay, json={**request, "amount_centavos": 10211}, headers=headers
    )
    assert conflict.json == {"error": "IDEMPOTENCY_PAYLOAD_CONFLICT"}
    assert db.execute("SELECT status,dispatch_state FROM payments").fetchall() == [
        ("PROCESSING", "DISPATCHING")
    ]
    assert db.execute(
        "SELECT entry_type FROM ledger_entries WHERE payment_id IS NOT NULL"
    ).fetchall() == [("HOLD",)]
    with pytest.raises(errors.CheckViolation), db.transaction():
        db.execute(
            "INSERT INTO mock_payment_updates (idempotency_key,outcome) VALUES (%s,'INVALID_PAYEE_DATA')",
            (key,),
        )
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    db.commit()
    pix_flag.application.config["QUOTE_CLOCK"] = lambda: NOW + timedelta(minutes=2)
    assert (
        _post(pix_flag, f"/payments/{claim.payment_id}/reconcile")["status"] == "PAID"
    )
    _evidence(db, claim.payment_id)
    for (row,) in db.execute("""
        SELECT row_to_json(r)::text FROM reconciliation_logs r
        UNION ALL SELECT mock_request::text FROM adapter_acceptance
    """):
        assert "private@clara.test" not in row


@pytest.mark.parametrize("started", [False, True])
@pytest.mark.parametrize(
    "stop,reason",
    [
        ("expiry", "DISPATCH_FENCED_UNSENT"),
        ("cutoff", "AMOUNT_CHANGED"),
        ("drift", "AMOUNT_CHANGED"),
        ("pause", "EXECUTION_PAUSED_BY_FLAG"),
        ("missing", "CALENDAR_UNAVAILABLE"),
        ("approver", "INVALID_APPROVER"),
    ],
)
def test_owner_cannot_send_after_stop(client, db, database_url, started, stop, reason):
    cutoff = NOW.replace(hour=17)
    client.application.config["QUOTE_CLOCK"] = lambda: cutoff
    if stop != "approver":
        _disable_approval(client)
    claim = _reserve(client, database_url, designated=stop == "approver")
    payload = _start(client, database_url, claim) if started else None
    path = f"/payments/{claim.payment_id}/reconcile"
    if stop == "approver":
        if not started:
            reserved = dispatch.lock(db, "clara-demo", claim.payment_id)
            assert reserved["dispatch_state"] == "RESERVED_UNSENT"
            payload = reservation.payload(reserved)
        db.execute(
            "UPDATE users SET role='operator' WHERE company_id='clara-demo' AND user_id=%s",
            (DEMO_USERS["approver"][0],),
        )
    elif stop == "pause":
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    elif stop == "drift":
        db.execute("UPDATE bills SET fine_centavos=201 WHERE bill_id='bill-1'")
    elif stop == "missing":
        db.execute("DELETE FROM provider_calendar WHERE business_date='2026-12-24'")
    db.commit()
    if stop == "expiry":
        assert _post(client, path)["status"] == "PROCESSING"
        assert db.execute(
            "SELECT entry_type FROM ledger_entries WHERE payment_id IS NOT NULL"
        ).fetchall() == [("HOLD",)]
        client.application.config["QUOTE_CLOCK"] = lambda: (
            cutoff + timedelta(seconds=30)
        )
        assert _post(client, path)["status"] == "FAILED"
    elif stop == "cutoff":
        client.application.config["QUOTE_CLOCK"] = lambda: cutoff + timedelta(seconds=1)
    registry = local_registry(
        database_url, "clara-demo", client.application.config["QUOTE_CLOCK"]
    )
    if not started:
        with client.application.app_context():
            assert (
                dispatch.send(database_url, registry, "clara-demo", claim)["status"]
                == "FAILED"
            )
    if payload:
        rejected = registry.post(
            "/mock-registry/boletos/pay",
            json=payload,
            headers={"X-Dispatch-Owner": claim.owner},
        )
        assert rejected.status_code == 409
        assert rejected.json == {"error": "DISPATCH_FENCED_UNSENT"}
    assert _post(client, path) == {
        "payment_id": claim.payment_id,
        "status": "FAILED",
        "rejection_code": reason,
    }
    assert db.execute("SELECT decision FROM adapter_acceptance").fetchall() == [
        ("FENCED_UNSENT",)
    ]
    assert db.execute("""
        SELECT entry_type, amount_centavos, available_balance_after_centavos FROM ledger_entries
        WHERE payment_id IS NOT NULL ORDER BY entry_type
    """).fetchall() == [("HOLD", 10210, 9790), ("RELEASE", 10210, 20000)]
    assert db.execute("""
        SELECT registry_quote_centavos FROM reconciliation_logs WHERE status='DEFINITIVE_FAILED'
    """).fetchall() == [(10211 if stop == "drift" else 10210,)]
    assert not db.execute(
        "SELECT FROM outbox_events WHERE event_name='ap_payment_execution_attempted'"
    ).fetchone()


@pytest.mark.parametrize(
    "wait_on,seconds,reason",
    [
        ("outcome", 31, "DISPATCH_FENCED_UNSENT"),
        ("outcome", 1, "AMOUNT_CHANGED"),
        ("quote", 1, "AMOUNT_CHANGED"),
        ("acceptance", 31, "DISPATCH_FENCED_UNSENT"),
        ("shutdown", 0, "EXECUTION_PAUSED_BY_FLAG"),
    ],
)
def test_adapter_rechecks_after_wait(
    auto, db, database_url, wait_for_blocked, wait_on, seconds, reason
):
    now = NOW.replace(hour=17)
    auto.application.config["QUOTE_CLOCK"] = lambda: now
    claim = _reserve(auto, database_url)
    payload = _start(auto, database_url, claim)
    registry = local_registry(database_url, "clara-demo", lambda: now)
    block = {
        "outcome": "LOCK TABLE mock_payment_outcomes IN ACCESS EXCLUSIVE MODE",
        "quote": "LOCK TABLE mock_quote_failures IN ACCESS EXCLUSIVE MODE",
        "acceptance": "LOCK TABLE adapter_acceptance IN ACCESS EXCLUSIVE MODE",
        "shutdown": "UPDATE global_flags SET ap_payment_execution_enabled=false",
    }
    with ThreadPoolExecutor(max_workers=1) as pool:
        with db.transaction():
            db.execute("SET LOCAL lock_timeout='2s'")
            db.execute(block[wait_on])
            pending = pool.submit(
                registry.post,
                "/mock-registry/boletos/pay",
                json=payload,
                headers={"X-Dispatch-Owner": claim.owner},
            )
            wait_for_blocked(pending, db.info.backend_pid)
            if wait_on == "shutdown":
                db.execute("UPDATE companies SET ap_payment_execution_enabled=false")
            now += timedelta(seconds=seconds)
        response = pending.result(timeout=5)
    assert (response.status_code, response.json) == (
        409,
        {"error": "DISPATCH_FENCED_UNSENT"},
    )
    assert db.execute(
        "SELECT decision, decided_at_sp FROM adapter_acceptance"
    ).fetchall() == [("FENCED_UNSENT", now)]
    assert db.execute(
        "SELECT status, rejection_code, attempted_at_sp FROM payments"
    ).fetchall() == [("FAILED", reason, None)]
    assert db.execute("""
        SELECT entry_type, amount_centavos, available_balance_after_centavos FROM ledger_entries
        WHERE payment_id IS NOT NULL ORDER BY entry_type
    """).fetchall() == [("HOLD", 10210, 9790), ("RELEASE", 10210, 20000)]
    assert not db.execute(
        "SELECT 1 FROM outbox_events WHERE event_name='ap_payment_execution_attempted'"
    ).fetchone()


def test_rolled_pay_now_waits_for_authorized_business_date(auto, db):
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW.replace(hour=17, second=1)
    review = _review(auto)
    assert (review["settlement_date"], review["quote_centavos"]) == (
        "2026-12-28",
        "10222",
    )
    path = f"/payments/{review['payment_id']}"
    assert (
        _post(auto, f"{path}/confirm", **_challenge(auto, review))["status"]
        == "PROCESSING"
    )
    assert db.execute(
        "SELECT entry_type, amount_centavos FROM ledger_entries WHERE payment_id IS NOT NULL"
    ).fetchall() == [("HOLD", 10222)]
    auto.application.config["QUOTE_CLOCK"] = lambda: NOW.replace(day=28)
    assert _post(auto, f"{path}/reconcile")["status"] == "PAID"
    assert db.execute("SELECT settled_at_sp::date::text FROM payments").fetchall() == [
        ("2026-12-28",)
    ]
    assert db.execute(
        "SELECT amount_centavos FROM ledger_entries WHERE entry_type='DEBIT'"
    ).fetchall() == [(10222,)]
