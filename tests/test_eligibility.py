from datetime import date, timedelta

import pytest
from psycopg import Connection

from payables import drafts
from payables.eligibility import _exclusion, week_bills
from payables.seed import seed

COMPANY = "clara-demo"
USER = "demo-001"
MONDAY = date(2026, 12, 21)
FIRST = "00090000010000000000000000000018616670000010001"
VARIABLE = "00190000330000000000000000000000900000000000000"


@pytest.fixture
def workspace(db: Connection) -> Connection:
    seed(db)
    return db


@pytest.mark.parametrize(
    "rail,code,error",
    [
        ("pix", FIRST, "PIX_RAIL_DISABLED"),
        ("utility_bill", FIRST, "UNSUPPORTED_UTILITY_BILL"),
        ("boleto", "8" * 48, "UNSUPPORTED_UTILITY_BILL"),
        ("boleto", "8" * 47, "UNSUPPORTED_UTILITY_BILL"),
        ("boleto", "0" * 47, "BILL_RECONCILIATION_REQUIRED"),
        ("boleto", FIRST, "BILL_RECONCILIATION_REQUIRED"),
    ],
)
def test_excluded_rail_invalid_code_or_wrong_principal(rail, code, error):
    bill = {
        "type": rail,
        "canonical_payment_code": code,
        "duplicate": False,
        "amount_centavos": 10000,
        "due_date": MONDAY,
        "external": False,
    }
    result, reason = _exclusion(bill, [])
    assert result == error
    assert reason and code not in reason


def test_reversal_and_ambiguous_replacements_stay_excluded():
    bill = {
        "type": "boleto",
        "canonical_payment_code": FIRST,
        "duplicate": False,
        "amount_centavos": 10001,
        "due_date": MONDAY,
        "external": False,
    }
    assert (
        _exclusion(bill, [{"status": "REVERSED", "blocked": "ACTIVE"}])[0]
        == "BILL_UNAVAILABLE"
    )
    failures = [
        {
            "status": "FAILED",
            "blocked": None,
            "payment_id": payment,
            "supersedes_payment_id": None,
        }
        for payment in ("a", "b")
    ]
    assert _exclusion(bill, failures)[0] == "BILL_UNAVAILABLE"
    failures[1]["supersedes_payment_id"] = "a"
    assert _exclusion(bill, failures) == (None, None)


def test_monday_to_sunday_in_due_date_and_id_order(workspace):
    workspace.execute(
        """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
               canonical_payment_code, due_date, amount_centavos, fine_centavos,
               daily_interest_centavos, payee_document, payee_name)
           VALUES ('clara-demo', 'a', 'boleto', 'upload', %s, %s, %s, 100, 0, 0,
                   '00000000000009', 'Supplier')""",
        (VARIABLE, VARIABLE, MONDAY),
    )
    for offset, expected in [
        (-1, ["bill-1", "bill-2"]),
        (0, ["a", "bill-1", "bill-2"]),
        (6, ["bill-1", "bill-2", "a"]),
        (7, ["bill-1", "bill-2"]),
    ]:
        workspace.execute(
            "UPDATE bills SET due_date = %s WHERE bill_id = 'a'",
            (MONDAY + timedelta(days=offset),),
        )
        rows = week_bills(workspace, COMPANY, USER, MONDAY)
        assert [b["bill_id"] for b in rows] == expected
        assert all(b["reason"] is None and b["error"] is None for b in rows)
        assert [b["late_terms_verified"] for b in rows] == [i != "a" for i in expected]
    assert rows[0]["payee_name"] == "Papelaria Demo"
    assert (
        rows[0]["amount_centavos"],
        rows[0]["fine_centavos"],
        rows[0]["daily_interest_centavos"],
    ) == (10001, 200, 3)


def test_legacy_duplicate_outside_week_and_encoded_due_date(workspace):
    workspace.execute("""
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
                           due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document)
        SELECT company_id, 'legacy', type, source, overlay(payment_code placing '0' from 10 for 1),
               overlay(canonical_payment_code placing '0' from 10 for 1), due_date - 1,
               amount_centavos, 0, 0, payee_document FROM bills WHERE bill_id = 'bill-1';
        UPDATE bills SET due_date = due_date + 1 WHERE bill_id = 'bill-2';
    """)
    first, second = week_bills(workspace, COMPANY, USER, MONDAY)
    assert first["error"] == second["error"] == "BILL_RECONCILIATION_REQUIRED"
    assert "duplicate" in first["reason"] and "due date" in second["reason"]


def test_live_draft_only_visible_to_owner_and_no_cross_company_conflict(workspace):
    workspace.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        VALUES ('other', 'Other', '00000000000009', 'retail', 'small', 1, 'none', false, 0, 0);
        INSERT INTO users (company_id, user_id, email, role, password_hash) VALUES
            ('other', 'demo-001', 'other@example.test', 'operator', '!'),
            ('clara-demo', 'second', 'second@example.test', 'operator', '!');
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
                           due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document)
        SELECT 'other', bill_id, type, source, payment_code, canonical_payment_code,
               due_date, amount_centavos, 0, 0, payee_document FROM bills WHERE bill_id = 'bill-1';
    """)
    draft = drafts.start(workspace, COMPANY, USER)
    drafts.lookup(workspace, COMPANY, USER, draft, FIRST, "typed")
    drafts.save(
        workspace, COMPANY, USER, draft, FIRST, {"expense_details": "Private notes"}
    )
    mine = week_bills(workspace, COMPANY, USER, MONDAY)[0]
    assert mine["draft_id"] == draft and mine["reason"] is None
    theirs = week_bills(workspace, COMPANY, "second", MONDAY)[0]
    assert theirs["draft_id"] is None and theirs["error"] == "BILL_UNAVAILABLE"
    assert (
        theirs["reason"]
        and draft not in str(theirs)
        and "Private notes" not in str(theirs)
    )
    (other,) = week_bills(workspace, "other", USER, MONDAY)
    assert other["draft_id"] is None and other["reason"] is None


@pytest.mark.parametrize(
    "state",
    [
        "PENDING_APPROVAL",
        "SCHEDULED",
        "PROCESSING",
        "RETRY_SCHEDULED",
        "PAID",
        "FAILED",
        "DRAFT",
    ],
)
def test_active_settled_and_unconfirmed_payments_are_explained(workspace, state):
    workspace.execute(
        """INSERT INTO payments (company_id, payment_id, draft_id, bill_id, idempotency_key,
                   payload_hash, requester_user_id, amount_centavos, rail, entry_channel,
                   status, submitted_at_sp, settled_at_sp)
           VALUES ('clara-demo', 'p', 'private', 'bill-1', 'key', 'hash', 'demo-001', 10001,
                   'boleto', 'web', %s, now(), CASE WHEN %s THEN now() END)""",
        (state, state == "PAID"),
    )
    workspace.execute("""INSERT INTO bill_external_settlements
        VALUES ('s', 'clara-demo', 'bill-2', 'other_bank', 'registry_quote', now(), now())""")
    first, second = week_bills(workspace, COMPANY, USER, MONDAY)
    assert (
        first["error"] == "BILL_UNAVAILABLE"
        and first["reason"]
        and first["draft_id"] is None
    )
    if state in ("PROCESSING", "PENDING_APPROVAL", "SCHEDULED"):
        assert {
            "PROCESSING": "in progress",
            "PENDING_APPROVAL": "approval",
            "SCHEDULED": "scheduled",
        }[state] in first["reason"]
    assert second["error"] == "ALREADY_PAID_ELSEWHERE" and second["reason"]


def test_definitive_failure_needs_release_before_reuse(workspace):
    workspace.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, idempotency_key, payload_hash,
                   requester_user_id, amount_centavos, rail, entry_channel, status, attempt_id, dispatch_state)
        VALUES ('clara-demo', 'p', 'bill-1', 'key', 'hash', 'demo-001', 10001, 'boleto', 'web',
                'PROCESSING', 'attempt', 'RESERVED_UNSENT');
        INSERT INTO ledger_entries VALUES ('hold', 'clara-demo', 'p', 'HOLD', 10001, 9999, now());
        INSERT INTO adapter_acceptance VALUES ('key', 'clara-demo', 'FENCED_UNSENT', now(), NULL, NULL);
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id, attempt_id, idempotency_key,
                   attempt_number, registry_quote_centavos, principal_centavos, fine_centavos,
                   interest_centavos, status, rejection_code, created_at_sp)
        VALUES ('log', 'clara-demo', 'bill-1', 'p', 'attempt', 'key', 1, 10001, 10001, 0, 0,
                'DEFINITIVE_FAILED', 'AMOUNT_CHANGED', now());
        UPDATE payments SET status = 'FAILED', dispatch_state = 'TERMINAL', rejection_code = 'AMOUNT_CHANGED'
        WHERE payment_id = 'p';
    """)
    assert (
        week_bills(workspace, COMPANY, USER, MONDAY)[0]["error"] == "BILL_UNAVAILABLE"
    )
    workspace.execute("""INSERT INTO ledger_entries
        VALUES ('release', 'clara-demo', 'p', 'RELEASE', 10001, 20000, now())""")
    assert week_bills(workspace, COMPANY, USER, MONDAY)[0]["reason"] is None
