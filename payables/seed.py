import csv
from functools import cache
from pathlib import Path

from psycopg import Connection
from werkzeug.security import generate_password_hash

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@cache
def _demo_users() -> tuple[tuple[str, str], ...]:
    return tuple(
        (role, generate_password_hash("clara-demo"))
        for role in ("operator", "approver", "admin")
    )


def seed(conn: Connection) -> None:
    # Claim the whole seed transaction once. Never restore removed users on init.
    company = conn.execute(
        """
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
                               approval_rule, approver_user_id, pays_by_file_other_bank,
                               daily_limit_centavos, balance_centavos)
        VALUES ('clara-demo', 'Atlas Comércio', '00000000000001', 'retail', 'small', 3,
                'one_approver', 'approver', false, 20000, 20000)
        ON CONFLICT (company_id) DO NOTHING RETURNING balance_centavos
        """
    ).fetchone()
    if company is None:
        return

    for role, password_hash in _demo_users():
        conn.execute(
            """
            INSERT INTO users (company_id, user_id, email, role, password_hash)
            VALUES ('clara-demo', %s, %s, %s, %s)
            """,
            (role, f"{role}@clara.test", role, password_hash),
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

    with (_FIXTURES / "provider_calendar.csv").open(
        encoding="utf-8", newline=""
    ) as file:
        rows = csv.reader(file)
        next(rows)
        with conn.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO provider_calendar (business_date, is_business_day, business_open_time,
                                               business_close_time, boleto_cutoff_time, timezone)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (business_date) DO NOTHING
                """,
                (tuple(value or None for value in row) for row in rows),
            )
