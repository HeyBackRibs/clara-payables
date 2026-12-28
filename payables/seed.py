from functools import cache
from pathlib import Path

from psycopg import Connection
from werkzeug.security import generate_password_hash

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DEMO_USERS: dict[str, tuple[str, str]] = {
    "operator": ("demo-001", "operator@clara.test"),
    "approver": ("demo-002", "approver@clara.test"),
    "admin": ("demo-003", "admin@clara.test"),
}
DEMO_PASSWORD = "clara-demo"


@cache
def _demo_users() -> tuple[tuple[str, str, str, str], ...]:
    return tuple(
        (user_id, email, role, generate_password_hash(DEMO_PASSWORD))
        for role, (user_id, email) in DEMO_USERS.items()
    )


def _seed_calendar(conn: Connection, *, new_company: bool) -> None:
    source = _FIXTURES / "provider_calendar.csv"
    with conn.cursor() as cur:
        cur.execute("LOCK TABLE provider_calendar IN SHARE ROW EXCLUSIVE MODE")
        (count,) = cur.execute("SELECT count(*) FROM provider_calendar").fetchone()
        if not count and new_company:
            with cur.copy(
                "COPY provider_calendar FROM STDIN WITH (FORMAT CSV, HEADER)"
            ) as copy:
                copy.write(source.read_bytes())
            return
        if count not in (15, 157):
            return

        # Match either shipped calendar exactly. Only the 15-day one closed Dec 31.
        cur.execute(
            "CREATE TEMP TABLE demo_days (LIKE provider_calendar) ON COMMIT DROP"
        )
        with cur.copy(
            "COPY pg_temp.demo_days FROM STDIN WITH (FORMAT CSV, HEADER)"
        ) as copy:
            copy.write(source.read_bytes())
        cur.execute(
            """
            INSERT INTO provider_calendar SELECT * FROM pg_temp.demo_days
            WHERE NOT EXISTS (
                SELECT * FROM provider_calendar
                EXCEPT (
                    SELECT * FROM pg_temp.demo_days
                    WHERE business_date <= '2027-01-04'
                      AND (NOT %(legacy)s OR
                           (business_date >= '2026-12-21' AND business_date <> '2026-12-31'))
                    UNION ALL SELECT DATE '2026-12-31', false, NULL, NULL, NULL, 'America/Sao_Paulo'
                    WHERE %(legacy)s
                )
            )
            ON CONFLICT (business_date) DO UPDATE SET
                is_business_day=excluded.is_business_day, business_open_time=excluded.business_open_time,
                business_close_time=excluded.business_close_time, boleto_cutoff_time=excluded.boleto_cutoff_time
            WHERE %(legacy)s AND excluded.business_date='2026-12-31'
        """,
            {"legacy": count == 15},
        )
        cur.execute("DROP TABLE pg_temp.demo_days")


def seed(conn: Connection) -> None:
    # Claim the whole seed transaction once. Never restore removed users on init.
    company = conn.execute(
        """
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
                               approval_rule, approver_user_id, pays_by_file_other_bank,
                               daily_limit_centavos, balance_centavos)
        VALUES ('clara-demo', 'Atlas Comércio', '00000000000001', 'retail', 'small', 3,
                'one_approver', %s, false, 20000, 20000)
        ON CONFLICT (company_id) DO NOTHING RETURNING balance_centavos
        """,
        (DEMO_USERS["approver"][0],),
    ).fetchone()
    _seed_calendar(conn, new_company=company is not None)
    if company is None:
        return

    for user in _demo_users():
        conn.execute(
            """
            INSERT INTO users (company_id, user_id, email, role, password_hash)
            VALUES ('clara-demo', %s, %s, %s, %s)
            """,
            user,
        )

    conn.execute(
        """
        INSERT INTO ledger_entries (entry_id, company_id, payment_id, entry_type,
                                    amount_centavos, available_balance_after_centavos, created_at_sp)
        VALUES ('demo-funding', 'clara-demo', NULL, 'FUNDING', %s, %s,
                TIMESTAMPTZ '2026-12-21 08:00:00 America/Sao_Paulo')
        """,
        (company[0], company[0]),
    )

    for number, payee, due, amount, fine, interest, source, code in (
        (
            1,
            "Papelaria Demo",
            "2026-12-21",
            10001,
            200,
            3,
            "typed",
            "00090000010000000000000000000018616670000010001",
        ),
        (
            2,
            "Embalagens Demo",
            "2026-12-24",
            9790,
            0,
            0,
            "upload",
            "00090000010000000000000000000026616700000009790",
        ),
    ):
        document = f"{number + 1:014d}"
        invoice = f"invoice-{number}"
        installment = f"installment-{number}"
        conn.execute(
            """
            INSERT INTO invoices (company_id, invoice_id, payee_document, payee_name,
                                  invoice_number, issue_date, total_centavos)
            VALUES ('clara-demo', %s, %s, %s, %s, DATE '2026-12-14', %s)
            """,
            (invoice, document, payee, f"DEMO-{number}", amount),
        )
        conn.execute(
            """
            INSERT INTO installments (company_id, installment_id, invoice_id, installment_number,
                                      due_date, amount_centavos)
            VALUES ('clara-demo', %s, %s, 1, %s, %s)
            """,
            (installment, invoice, due, amount),
        )
        conn.execute(
            """
            INSERT INTO bills (company_id, bill_id, installment_id, type, source, payment_code,
                               canonical_payment_code, due_date, amount_centavos, fine_centavos,
                               daily_interest_centavos, payee_document)
            VALUES ('clara-demo', %s, %s, 'boleto', %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                f"bill-{number}",
                installment,
                source,
                code,
                code,
                due,
                amount,
                fine,
                interest,
                document,
            ),
        )
