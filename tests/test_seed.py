import csv
from datetime import date, time
from pathlib import Path

import pytest
from psycopg import Connection, errors
from werkzeug.security import check_password_hash

from payables.seed import seed


def test_seed_preserves_workspace_and_revoked_access(db: Connection) -> None:
    seed(db)
    db.commit()  # Exercise the deferred designated-approver constraint.
    assert db.execute(
        """
        SELECT company_id, name, approval_rule, approver_user_id, balance_centavos,
               ap_payment_execution_enabled, ap_pix_rail_enabled, ap_scheduled_payments_enabled
        FROM companies
        """
    ).fetchall() == [
        (
            "clara-demo",
            "Atlas Comércio",
            "one_approver",
            "demo-002",
            20000,
            False,
            False,
            False,
        )
    ]
    users = db.execute(
        "SELECT user_id, email, role, password_hash, active FROM users ORDER BY role"
    ).fetchall()
    assert [row[:3] for row in users] == [
        ("demo-003", "admin@clara.test", "admin"),
        ("demo-002", "approver@clara.test", "approver"),
        ("demo-001", "operator@clara.test", "operator"),
    ]
    assert len({row[3] for row in users}) == 3
    for *_, password_hash, active in users:
        assert active
        assert check_password_hash(password_hash, "clara-demo")
    assert db.execute(
        """
        SELECT u.role FROM companies c JOIN users u
          ON u.company_id = c.company_id AND u.user_id = c.approver_user_id
        WHERE u.active
        """
    ).fetchall() == [("approver",)]

    db.execute("UPDATE users SET active = false WHERE user_id = 'demo-001'")
    db.execute("DELETE FROM users WHERE user_id = 'demo-003'")
    db.execute("UPDATE companies SET daily_limit_centavos = 19999")
    seed(db)
    assert db.execute("SELECT daily_limit_centavos FROM companies").fetchall() == [
        (19999,)
    ]
    assert db.execute(
        "SELECT user_id, password_hash, active FROM users ORDER BY role"
    ).fetchall() == [
        ("demo-002", users[1][3], True),
        ("demo-001", users[2][3], False),
    ]
    assert db.execute(
        """
        SELECT company_id, entry_type, payment_id, amount_centavos, available_balance_after_centavos
        FROM ledger_entries
        """
    ).fetchall() == [("clara-demo", "FUNDING", None, 20000, 20000)]
    assert db.execute("SELECT count(*) FROM payments").fetchone() == (0,)
    assert db.execute(
        """
        SELECT (SELECT count(*) FROM invoices), (SELECT count(*) FROM installments),
               (SELECT count(*) FROM bills), (SELECT count(DISTINCT canonical_payment_code) FROM bills)
        """
    ).fetchone() == (2, 2, 2, 2)
    assert db.execute(
        """
        SELECT bill_id, source, b.due_date, b.amount_centavos, fine_centavos, daily_interest_centavos
        FROM bills b JOIN installments i USING (company_id, installment_id)
        JOIN invoices v USING (company_id, invoice_id)
        WHERE b.type = 'boleto' AND NOT b.is_historical_import
          AND b.payment_code = b.canonical_payment_code AND b.payment_code ~ '^[0-9]{47}$'
          AND b.payee_document = v.payee_document AND b.due_date = i.due_date
          AND b.amount_centavos = i.amount_centavos AND i.amount_centavos = v.total_centavos
        ORDER BY bill_id
        """
    ).fetchall() == [
        ("bill-1", "typed", date(2026, 12, 21), 10001, 200, 3),
        ("bill-2", "upload", date(2026, 12, 24), 9790, 0, 0),
    ]


def test_calendar_spans_christmas_and_weekend(db: Connection) -> None:
    seed(db)
    assert db.execute(
        """
        SELECT business_date, is_business_day, business_open_time, business_close_time,
               boleto_cutoff_time, timezone
        FROM provider_calendar
        WHERE business_date BETWEEN '2026-12-24' AND '2026-12-28' ORDER BY business_date
        """
    ).fetchall() == [
        (date(2026, 12, 24), True, time(8), time(18), time(17), "America/Sao_Paulo"),
        (date(2026, 12, 25), False, None, None, None, "America/Sao_Paulo"),
        (date(2026, 12, 26), False, None, None, None, "America/Sao_Paulo"),
        (date(2026, 12, 27), False, None, None, None, "America/Sao_Paulo"),
        (date(2026, 12, 28), True, time(8), time(18), time(17), "America/Sao_Paulo"),
    ]


@pytest.mark.parametrize("existing_company", [False, True])
@pytest.mark.parametrize(
    ("days", "custom"),
    [(15, None), (15, "cutoff"), (157, None), (157, "cutoff"), (157, "closed")],
)
def test_init_extends_only_stock_demo_calendars(db, days, custom, existing_company):
    if existing_company:
        seed(db)
        db.execute("UPDATE users SET active=false WHERE user_id='demo-001'")
    else:
        path = (
            Path(__file__).resolve().parents[1] / "fixtures" / "provider_calendar.csv"
        )
        with (
            db.cursor() as cur,
            cur.copy(
                "COPY provider_calendar FROM STDIN WITH (FORMAT CSV, HEADER)"
            ) as copy,
        ):
            copy.write(path.read_bytes())
    calendar = "SELECT * FROM provider_calendar ORDER BY business_date"
    expected = db.execute(calendar).fetchall()
    assert (len(expected), expected[0][0], expected[-1][0]) == (
        518,
        date(2026, 8, 1),
        date(2027, 12, 31),
    )
    assert db.execute("""
        SELECT boleto_cutoff_time FROM provider_calendar
        WHERE business_date IN ('2026-12-24', '2026-12-31')
    """).fetchall() == [(time(17),), (time(17),)]
    db.execute("DELETE FROM provider_calendar WHERE business_date > '2027-01-04'")
    if days == 15:
        db.execute("DELETE FROM provider_calendar WHERE business_date < '2026-12-21'")
    if days == 15 or custom == "closed":
        db.execute("""
            UPDATE provider_calendar SET is_business_day=false, business_open_time=NULL,
                   business_close_time=NULL, boleto_cutoff_time=NULL WHERE business_date='2026-12-31'
        """)
    if custom == "cutoff":
        db.execute("""UPDATE provider_calendar SET boleto_cutoff_time='16:00'
                      WHERE business_date='2026-12-24'""")
    if custom:
        expected = db.execute(calendar).fetchall()
    db.commit()
    for _ in range(2):
        seed(db)
        assert db.execute(calendar).fetchall() == expected
    assert db.execute(
        "SELECT active FROM users WHERE user_id='demo-001'"
    ).fetchone() == (not existing_company,)
    assert db.execute(
        "SELECT entry_type,amount_centavos FROM ledger_entries"
    ).fetchall() == [("FUNDING", 20000)]


def test_seed_preserves_preloaded_calendar_and_its_removal(db: Connection) -> None:
    db.execute("""
        INSERT INTO provider_calendar VALUES
            ('2026-12-24', true, '09:00', '17:00', '16:00', 'America/Sao_Paulo')
    """)
    before = db.execute("SELECT * FROM provider_calendar").fetchall()
    seed(db)
    assert db.execute("SELECT * FROM provider_calendar").fetchall() == before

    db.execute("DELETE FROM provider_calendar")
    seed(db)
    assert db.execute("SELECT * FROM provider_calendar").fetchall() == []


def test_rejection_fixtures_cannot_become_payables(db: Connection) -> None:
    seed(db)
    path = Path(__file__).resolve().parents[1] / "fixtures" / "rejections.csv"
    with path.open(encoding="utf-8", newline="") as file:
        utility, pix = csv.DictReader(file)
    code = utility["payment_code"]
    assert len(code) == 48 and code.isdigit()
    for rail, raw in (
        (utility["type"], code),
        ("boleto", code),
        (pix["type"], pix["payment_code"]),
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(
                """
                INSERT INTO bills (company_id, bill_id, type, source, payment_code,
                                   canonical_payment_code, due_date, amount_centavos,
                                   fine_centavos, daily_interest_centavos, payee_document)
                VALUES ('clara-demo', 'rejected', %s, 'typed', %s, %s, '2026-12-24',
                        9790, 0, 0, '00000000000003')
                """,
                (rail, raw, raw),
            )
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
