from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from psycopg import Connection, errors

from payables.__main__ import main
from payables.balances import balance, entries, snapshot
from payables.seed import seed

COMPANY = "clara-demo"
HELD = {
    "posted_balance_centavos": 20000,
    "active_holds_centavos": 10210,
    "available_balance_centavos": 9790,
}


@pytest.fixture(autouse=True)
def ledger(db: Connection) -> None:
    seed(db)
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('clara-demo', 'p', 'bill-1', 'demo-001', 'k', 'terms', 10210,
                'boleto', 'web', 'PROCESSING'),
               ('clara-demo', 'q', 'bill-2', 'demo-001', 'k2', 'terms', 9790,
                'boleto', 'web', 'PROCESSING');
        INSERT INTO ledger_entries VALUES
            ('hold', 'clara-demo', 'p', 'HOLD', 10210, 9790, '2026-12-22 01:00+00');
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        VALUES ('other', 'Other', '00000000000000', 'retail', 'small', 1,
                'none', false, 10000, 0);
    """)


def _resolve(db: Connection, payment_id: str, at: datetime, *, paid: bool) -> None:
    status = "PAID" if paid else "FAILED"
    decision = "CONFIRMED_PAID" if paid else "DEFINITIVE_FAILED"
    code = None if paid else "INVALID_PAYEE_DATA"
    settled = at if paid else None
    db.execute(
        """
        UPDATE payments SET dispatch_state = 'DISPATCHING',
            attempt_id = 'attempt-' || payment_id, attempted_at_sp = %s
        WHERE payment_id = %s
        """,
        (at, payment_id),
    )
    db.execute(
        """
        INSERT INTO adapter_acceptance
        SELECT idempotency_key, company_id, 'ACCEPTED', attempted_at_sp, attempted_at_sp, '{}'
        FROM payments WHERE payment_id = %s
        """,
        (payment_id,),
    )
    db.execute(
        """
        INSERT INTO reconciliation_logs (log_id, company_id, bill_id, payment_id,
            attempt_id, idempotency_key, attempt_number, registry_quote_centavos,
            principal_centavos, fine_centavos, interest_centavos, status,
            provider_outcome, rejection_code, created_at_sp, settled_at_sp)
        SELECT 'proof-' || payment_id, company_id, bill_id, payment_id,
            attempt_id, idempotency_key, 1, amount_centavos, amount_centavos,
            0, 0, %s, %s, %s, attempted_at_sp, %s
        FROM payments WHERE payment_id = %s
        """,
        (decision, status, code, settled, payment_id),
    )
    db.execute(
        """
        UPDATE payments SET dispatch_state = 'TERMINAL', status = %s,
            rejection_code = %s, settled_at_sp = %s WHERE payment_id = %s
        """,
        (status, code, settled, payment_id),
    )


def test_only_matching_resolution_retires_hold(db: Connection) -> None:
    assert balance(db, COMPANY) == HELD
    db.execute("""
        INSERT INTO ledger_entries VALUES
            ('second', 'clara-demo', 'q', 'HOLD', 9790, 0, '2026-12-22 02:00+00')
    """)
    _resolve(db, "p", datetime(2026, 12, 22, 3, tzinfo=UTC), paid=True)
    db.execute("""
        INSERT INTO ledger_entries VALUES
            ('debit', 'clara-demo', 'p', 'DEBIT', 10210, 0, '2026-12-22 03:00+00')
    """)
    assert balance(db, COMPANY) == {
        "posted_balance_centavos": 9790,
        "active_holds_centavos": 9790,
        "available_balance_centavos": 0,
    }
    _resolve(db, "q", datetime(2026, 12, 22, 4, tzinfo=UTC), paid=False)
    db.execute("""
        INSERT INTO ledger_entries VALUES
            ('release', 'clara-demo', 'q', 'RELEASE', 9790, 9790, '2026-12-22 04:00+00')
    """)
    assert balance(db, COMPANY)["available_balance_centavos"] == 9790
    db.execute("""
        INSERT INTO ledger_entries VALUES
            ('reverse', 'clara-demo', 'p', 'REVERSAL', 10210, 20000, '2026-12-22 05:00+00')
    """)
    assert balance(db, COMPANY) == {
        "posted_balance_centavos": 20000,
        "active_holds_centavos": 0,
        "available_balance_centavos": 20000,
    }
    assert [row["entry_type"] for row in entries(db, COMPANY)] == [
        "REVERSAL",
        "RELEASE",
        "DEBIT",
        "HOLD",
        "HOLD",
        "FUNDING",
    ]


def test_released_payment_cannot_be_held_again(db: Connection) -> None:
    _resolve(db, "p", datetime(2026, 12, 22, 3, tzinfo=UTC), paid=False)
    db.execute("""
        INSERT INTO ledger_entries VALUES
            ('release', 'clara-demo', 'p', 'RELEASE', 10210, 20000, '2026-12-22 03:00+00')
    """)
    with pytest.raises(errors.UniqueViolation), db.transaction():
        db.execute("""
            INSERT INTO ledger_entries VALUES
                ('retry', 'clara-demo', 'p', 'HOLD', 10210, 9790, '2026-12-22 04:00+00')
        """)


def test_exact_tenant_balances_and_local_entries(db: Connection) -> None:
    db.execute("""
        SET LOCAL TIME ZONE 'UTC';
        INSERT INTO ledger_entries VALUES
            ('foreign', 'other', NULL, 'FUNDING', 123, 123, '2026-12-23 10:00+00'),
            ('extra', 'clara-demo', NULL, 'FUNDING', 9007199254740993, 0, '2026-12-22 01:00+00')
    """)
    amounts = balance(db, COMPANY)
    assert all(type(value) is int for value in amounts.values())
    assert amounts["available_balance_centavos"] == 9_007_199_254_740_993 + 9790
    assert balance(db, "other")["available_balance_centavos"] == 123
    rows = entries(db, COMPANY)
    assert [row["entry_id"] for row in rows] == ["hold", "extra", "demo-funding"]
    assert rows[0] == {
        "entry_id": "hold",
        "payment_id": "p",
        "entry_type": "HOLD",
        "amount_centavos": 10210,
        "created_at_sp": datetime(
            2026, 12, 21, 22, tzinfo=ZoneInfo("America/Sao_Paulo")
        ),
    }
    assert rows[0]["created_at_sp"].isoformat() == "2026-12-21T22:00:00-03:00"
    assert rows[-1]["payment_id"] is None


def test_snapshot_once_per_company_and_local_day(db: Connection) -> None:
    now = datetime(2026, 12, 22, 2, 59, tzinfo=UTC)
    with pytest.raises(ValueError):
        snapshot(db, COMPANY, now.replace(tzinfo=None))
    assert not snapshot(db, COMPANY, now - timedelta(seconds=1))
    assert not snapshot(db, COMPANY, now + timedelta(minutes=1))
    assert snapshot(db, COMPANY, now)
    assert not snapshot(db, COMPANY, now + timedelta(seconds=59))
    assert db.execute("""
        SELECT company_id, event_name, business_key, occurred_at_sp, payload FROM outbox_events
    """).fetchall() == [
        (
            COMPANY,
            "ap_account_balance_snapshot",
            "clara-demo:2026-12-21",
            now,
            {"snapshot_date_sp": "2026-12-21", **HELD},
        )
    ]
    assert snapshot(db, "other", now + timedelta(seconds=59))
    assert snapshot(db, COMPANY, now + timedelta(days=1))


@pytest.mark.preflight
def test_snapshot_includes_entries_through_its_timestamp(db: Connection) -> None:
    now = datetime(2026, 12, 22, 2, 59, tzinfo=UTC)
    tomorrow = now + timedelta(days=1)
    _resolve(db, "p", tomorrow, paid=False)
    db.execute(
        """
        INSERT INTO ledger_entries VALUES
            ('extra', 'clara-demo', NULL, 'FUNDING', 500, 10290, %s),
            ('release', 'clara-demo', 'p', 'RELEASE', 10210, 20500, %s)
        """,
        (tomorrow, tomorrow),
    )
    current = {
        "posted_balance_centavos": 20500,
        "active_holds_centavos": 0,
        "available_balance_centavos": 20500,
    }
    assert snapshot(db, COMPANY, now)
    assert balance(db, COMPANY) == current
    assert snapshot(db, COMPANY, tomorrow)
    assert db.execute(
        "SELECT payload FROM outbox_events ORDER BY occurred_at_sp"
    ).fetchall() == [
        ({"snapshot_date_sp": "2026-12-21", **HELD},),
        ({"snapshot_date_sp": "2026-12-22", **current},),
    ]


def test_snapshot_cli_commits_once(
    db: Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    db.commit()
    zone = ZoneInfo("America/Sao_Paulo")
    due = datetime(2026, 12, 21, 23, 59, tzinfo=zone)
    recorded = [({"snapshot_date_sp": "2026-12-21", **HELD},)]
    for now, message, rows in (
        (due - timedelta(minutes=1), "Snapshot skipped.", []),
        (due, "Snapshot recorded.", recorded),
        (due, "Snapshot skipped.", recorded),
    ):
        with (
            patch("sys.argv", ["payables", "snapshot"]),
            patch("payables.__main__.datetime") as clock,
        ):
            clock.now.return_value = now
            main()
            clock.now.assert_called_once_with(zone)
        assert capsys.readouterr().out.strip() == message
        assert db.execute("SELECT payload FROM outbox_events").fetchall() == rows
