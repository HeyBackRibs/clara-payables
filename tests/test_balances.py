from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from psycopg import Connection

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


def test_only_matching_resolution_retires_hold(db: Connection) -> None:
    assert balance(db, COMPANY) == HELD
    db.execute("""
        INSERT INTO ledger_entries VALUES
            ('second', 'clara-demo', 'q', 'HOLD', 9790, 0, '2026-12-22 02:00+00'),
            ('debit', 'clara-demo', 'p', 'DEBIT', 10210, 0, '2026-12-22 03:00+00')
    """)
    assert balance(db, COMPANY) == {
        "posted_balance_centavos": 9790,
        "active_holds_centavos": 9790,
        "available_balance_centavos": 0,
    }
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
