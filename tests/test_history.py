import csv
from pathlib import Path

import pytest
from psycopg import Connection, errors

from payables.history import import_history

DAY = "2026-04-09"
STAMP = "2026-04-09T12:30:00-03:00"
NOTE = "Não debitou, conferir amanhã.\nObrigada!"


def _csv(directory: Path, source: str, header: str, rows: list[tuple]) -> None:
    with (directory / f"{source}.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.writer(file)
        writer.writerow(header.split())
        writer.writerows(rows)


@pytest.fixture
def cohort(tmp_path: Path) -> Path:
    _csv(
        tmp_path,
        "companies",
        "size company_id document_cnpj segment user_count approval_rule pays_by_file_other_bank",
        [
            ("small", i, f"{i:014d}", "retail", 3, "two_approvers", True)
            for i in range(40)
        ],
    )
    _csv(
        tmp_path,
        "invoices",
        "invoice_id company_id payee_document payee_name invoice_number issue_date total_centavos",
        [("i", i, "0001", "São José", "01", DAY, 10001) for i in range(2)],
    )
    _csv(
        tmp_path,
        "installments",
        "company_id installment_id invoice_id installment_number due_date amount_centavos",
        [(0, "s", "i", 1, DAY, 10001), (2, "s", "i", 1, DAY, 91)],
    )
    _csv(
        tmp_path,
        "bills",
        "company_id bill_id installment_id type source payment_code due_date amount_centavos "
        "fine_centavos daily_interest_centavos payee_document",
        [
            (0, "b", "s", "utility_bill", "dda", "0" * 48, DAY, 10001, 200, 3, "0001"),
            (1, "b", None, "pix", "typed", None, DAY, 500, 0, 0, "0001"),
            (1, "bad", "s", "boleto", "upload", "1" * 47, DAY, 17, 0, 0, "0001"),
            (0, "unknown", None, "cash", "typed", None, DAY, 29, 0, 0, "0001"),
            (1, "b", None, "pix", "typed", None, DAY, 31, 0, 0, "0001"),
        ],
    )
    _csv(
        tmp_path,
        "payments",
        "company_id payment_id bill_id attempted_at_sp amount_centavos rail paid_from "
        "entry_channel is_scheduled status rejection_code settled_at_sp",
        [
            (
                0,
                "p",
                "b",
                STAMP,
                10001,
                "boleto",
                "other_bank",
                "mobile",
                True,
                "PAID",
                None,
                STAMP,
            ),
            (
                1,
                "p",
                "b",
                STAMP,
                500,
                "pix",
                None,
                "web",
                False,
                "FAILED",
                "INVALID_PAYEE_DATA",
                None,
            ),
            (
                2,
                "p",
                "b",
                STAMP,
                75,
                "boleto",
                None,
                "web",
                False,
                "FAILED",
                None,
                None,
            ),
            (
                0,
                "q",
                "b",
                STAMP,
                80,
                "boleto",
                None,
                "web",
                False,
                "NEW_STATUS",
                None,
                None,
            ),
            (
                0,
                "r",
                "b",
                DAY + "T09:00:00",
                1,
                "pix",
                None,
                "web",
                False,
                "FAILED",
                None,
                None,
            ),
        ],
    )
    _csv(
        tmp_path,
        "provider_calendar",
        "business_date is_business_day boleto_cutoff_time timezone",
        [(DAY, True, "17:00:00", "America/Sao_Paulo")],
    )
    _csv(
        tmp_path,
        "requests",
        "request_id company_id source_team created_at_sp note_pt_br",
        [("r", 0, "customer_happiness", STAMP, NOTE)],
    )
    return tmp_path


def reconcile_snapshot(db: Connection, cohort: Path) -> None:
    # Rows (source, accepted, quarantined), then centavos in the same order.
    expected = {
        "companies": (40, 40, 0, 0, 0, 0),
        "invoices": (2, 2, 0, 20002, 20002, 0),
        "installments": (2, 1, 1, 10092, 10001, 91),
        "bills": (5, 2, 3, 10578, 10501, 77),
        "payments": (5, 1, 4, 10657, 10001, 656),
        "provider_calendar": (1, 1, 0, 0, 0, 0),
        "requests": (1, 1, 0, 0, 0, 0),
    }
    fields = (
        "source_rows",
        "accepted_rows",
        "quarantined_rows",
        "source_centavos",
        "accepted_centavos",
        "quarantined_centavos",
    )
    for _ in range(2):
        report = import_history(db, cohort)
        db.commit()
        assert report == {
            source: dict(zip(fields, totals, strict=True))
            for source, totals in expected.items()
        }
        stored = db.execute(
            """SELECT 'companies', count(*), 0 FROM history.companies
               UNION ALL SELECT 'invoices', count(*), sum(total_centavos) FROM history.invoices
               UNION ALL SELECT 'installments', count(*), sum(amount_centavos) FROM history.installments
               UNION ALL SELECT 'bills', count(*), sum(amount_centavos) FROM history.bills
               UNION ALL SELECT 'payments', count(*), sum(amount_centavos) FROM history.payments
               UNION ALL SELECT 'provider_calendar', count(*), 0 FROM history.provider_calendar
               UNION ALL SELECT 'requests', count(*), 0 FROM history.requests"""
        ).fetchall()
        assert {source: (rows, cents) for source, rows, cents in stored} == {
            source: (totals[1], totals[4]) for source, totals in expected.items()
        }
        quarantined = db.execute(
            """SELECT source, count(*), sum(amount_centavos)
               FROM history.quarantine GROUP BY source"""
        ).fetchall()
        assert {source: (rows, cents) for source, rows, cents in quarantined} == {
            source: (totals[2], totals[5])
            for source, totals in expected.items()
            if totals[2]
        }
        assert db.execute(
            "SELECT company_id, document_cnpj FROM history.companies ORDER BY company_id::int"
        ).fetchall() == [(str(i), f"{i:014d}") for i in range(40)]
        assert db.execute(
            """SELECT company_id, invoice_id, payee_name, invoice_number, total_centavos
               FROM history.invoices ORDER BY company_id"""
        ).fetchall() == [
            ("0", "i", "São José", "01", 10001),
            ("1", "i", "São José", "01", 10001),
        ]
        assert db.execute(
            "SELECT company_id, installment_id, invoice_id FROM history.installments"
        ).fetchall() == [("0", "s", "i")]
        assert db.execute(
            """SELECT company_id, bill_id, installment_id, type, source, payment_code,
                      amount_centavos, fine_centavos, daily_interest_centavos
               FROM history.bills ORDER BY company_id"""
        ).fetchall() == [
            ("0", "b", "s", "utility_bill", "dda", "0" * 48, 10001, 200, 3),
            ("1", "b", None, "pix", "typed", None, 500, 0, 0),
        ]
        assert db.execute(
            """SELECT company_id, payment_id, bill_id, paid_from, entry_channel, is_scheduled,
                      rejection_code, settled_at_sp IS NOT NULL FROM history.payments"""
        ).fetchall() == [("0", "p", "b", "other_bank", "mobile", True, None, True)]
        assert db.execute(
            """SELECT payload->>'company_id', payload->>'payment_id', reason, amount_centavos
               FROM history.quarantine WHERE source = 'payments' AND payload->>'payment_id' = 'p'
               ORDER BY row_number"""
        ).fetchall() == [
            ("1", "p", "parent_not_accepted", 500),
            ("2", "p", "parent_not_accepted", 75),
        ]
        assert db.execute(
            "SELECT company_id, request_id, note_pt_br FROM history.requests"
        ).fetchall() == [("0", "r", NOTE)]
        assert db.execute(
            """SELECT business_date::text, timezone, business_open_time
               FROM history.provider_calendar"""
        ).fetchall() == [(DAY, "America/Sao_Paulo", None)]


def test_snapshot_reconciles_without_operational_access(
    db: Connection, cohort: Path
) -> None:
    reconcile_snapshot(db, cohort)
    assert db.execute(
        """SELECT (SELECT count(*) FROM public.companies), (SELECT count(*) FROM public.users),
                  (SELECT count(*) FROM public.bills), (SELECT count(*) FROM public.payments)"""
    ).fetchone() == (0, 0, 0, 0)


@pytest.mark.parametrize("origin", ["clara", "Clara", "clara_conta"])
def test_clara_settlement_and_unknown_origin(
    db: Connection, cohort: Path, origin: str
) -> None:
    _csv(
        cohort,
        "bills",
        "company_id bill_id installment_id type source payment_code due_date amount_centavos "
        "fine_centavos daily_interest_centavos payee_document",
        [
            (0, "B", "s", "boleto", "DDA", "0" * 47, DAY, 10001, 0, 0, "0001"),
            (1, "P", None, "Pix", "typed", None, DAY, 501, 0, 0, "0001"),
        ],
    )
    _csv(
        cohort,
        "payments",
        "company_id payment_id bill_id attempted_at_sp amount_centavos rail paid_from "
        "entry_channel is_scheduled status rejection_code settled_at_sp",
        [
            (
                1,
                "Pix",
                "P",
                STAMP,
                501,
                "PIX",
                origin,
                "web",
                False,
                "PAID",
                None,
                STAMP,
            ),
            (
                0,
                "DDA",
                "B",
                STAMP,
                10001,
                "boleto",
                "unknown",
                "web",
                False,
                "PAID",
                None,
                STAMP,
            ),
        ],
    )
    report = import_history(db, cohort)
    db.commit()
    assert import_history(db, cohort) == report
    assert report["payments"] == {
        "source_rows": 2,
        "accepted_rows": 1,
        "quarantined_rows": 1,
        "source_centavos": 10502,
        "accepted_centavos": 501,
        "quarantined_centavos": 10001,
    }
    assert db.execute(
        "SELECT bill_id, type, source FROM history.bills ORDER BY bill_id"
    ).fetchall() == [("B", "boleto", "dda"), ("P", "pix", "typed")]
    assert db.execute(
        """SELECT payment_id, rail, paid_from, status, settled_at_sp IS NOT NULL
           FROM history.payments"""
    ).fetchall() == [("Pix", "pix", "clara_conta", "PAID", True)]
    assert db.execute(
        """SELECT payload->>'paid_from', amount_centavos FROM history.quarantine
           WHERE source = 'payments'"""
    ).fetchall() == [("unknown", 10001)]


def test_children_require_unambiguous_parents_in_this_import(
    db: Connection, cohort: Path
) -> None:
    def replace_rows(source: str, rows: list[tuple]) -> None:
        with (cohort / f"{source}.csv").open(encoding="utf-8-sig", newline="") as file:
            header = next(csv.reader(file))
        _csv(cohort, source, " ".join(header), rows)

    def bill(
        company: int, key: str = "b", installment: str | None = "s", amount: int = 103
    ) -> tuple:
        return (
            company,
            key,
            installment,
            "pix",
            "typed",
            None,
            DAY,
            amount,
            0,
            0,
            "0001",
        )

    tenants = range(7)
    companies = [
        ("small", i, f"{i:014d}", "retail", 3, "two_approvers", True) for i in tenants
    ]
    invoices = [("i", i, "0001", "São José", "01", DAY, 101) for i in tenants]
    installments = [(i, "s", "i", 1, DAY, 102) for i in tenants]
    replace_rows("companies", companies)
    replace_rows("invoices", invoices)
    replace_rows("installments", installments)
    replace_rows("bills", [bill(i) for i in tenants])
    replace_rows("payments", [])
    replace_rows("requests", [])
    import_history(db, cohort)
    db.commit()

    # Same keys across tenants: changed company, missing company, then one conflict per level.
    replace_rows("companies", [("large", *companies[0][1:]), *companies[2:]])
    replace_rows(
        "invoices",
        [
            ("new", 0, *invoices[0][2:]),
            invoices[1],
            (*invoices[2][:-1], 201),
            *invoices[3:],
        ],
    )
    replace_rows(
        "installments",
        [
            (0, "new", "new", 1, DAY, 102),
            installments[1],
            (2, "new", "i", 1, DAY, 102),
            (*installments[3][:-1], 202),
            *installments[4:],
        ],
    )
    # An exact duplicate (5) is harmless; a conflict before a matching replay (6) is not.
    replace_rows(
        "bills",
        [
            bill(0, "new", "new"),
            bill(1),
            bill(2, "new", "new"),
            bill(3, "new"),
            bill(4, amount=203),
            bill(5),
            bill(5),
            bill(6, amount=203),
            bill(6),
            *(bill(i, "standalone", None) for i in (0, 1, 5)),
        ],
    )
    replace_rows(
        "payments",
        [
            (
                i,
                "p",
                "new" if i in (0, 2, 3) else "b",
                STAMP,
                104,
                "pix",
                None,
                "web",
                False,
                "FAILED",
                "INVALID_PAYEE_DATA",
                None,
            )
            for i in tenants
        ],
    )
    replace_rows("requests", [("r", i, "sales", STAMP, NOTE) for i in (0, 1, 5)])
    report = import_history(db, cohort)
    db.commit()

    assert report["bills"] == {
        "source_rows": 12,
        "accepted_rows": 3,
        "quarantined_rows": 9,
        "source_centavos": 1436,
        "accepted_centavos": 309,
        "quarantined_centavos": 1127,
    }
    assert db.execute(
        """SELECT source, array_agg(payload->>'company_id' ORDER BY row_number), sum(amount_centavos)
           FROM history.quarantine WHERE reason = 'parent_not_accepted'
           GROUP BY source ORDER BY source"""
    ).fetchall() == [
        ("bills", ["0", "1", "2", "3", "0", "1"], 618),
        ("installments", ["0", "1", "2"], 306),
        ("invoices", ["0", "1"], 202),
        ("payments", ["0", "1", "2", "3", "4", "6"], 624),
        ("requests", ["0", "1"], 0),
    ]
    assert db.execute(
        """SELECT source, payload->>'company_id', amount_centavos FROM history.quarantine
           WHERE reason = 'conflicting_snapshot' ORDER BY source, row_number"""
    ).fetchall() == [
        ("bills", "4", 203),
        ("bills", "6", 203),
        ("companies", "0", 0),
        ("installments", "3", 202),
        ("invoices", "2", 201),
    ]
    assert db.execute(
        """SELECT source, payload->>'company_id', amount_centavos FROM history.quarantine
           WHERE reason = 'duplicate_key'"""
    ).fetchall() == [("bills", "5", 103)]
    assert db.execute(
        """SELECT company_id, size, invoice_id, total_centavos, installment_id,
                  s.amount_centavos, bill_id, b.amount_centavos
           FROM history.companies JOIN history.invoices USING (company_id)
           JOIN history.installments s USING (company_id, invoice_id)
           JOIN history.bills b USING (company_id, installment_id) ORDER BY company_id"""
    ).fetchall() == [(str(i), "small", "i", 101, "s", 102, "b", 103) for i in tenants]
    assert db.execute(
        "SELECT company_id, bill_id, amount_centavos FROM history.bills WHERE installment_id IS NULL"
    ).fetchall() == [("5", "standalone", 103)]
    assert db.execute(
        """SELECT company_id, payment_id, bill_id, amount_centavos, rail, paid_from, entry_channel,
                  is_scheduled, status, rejection_code, settled_at_sp FROM history.payments"""
    ).fetchall() == [
        (
            "5",
            "p",
            "b",
            104,
            "pix",
            None,
            "web",
            False,
            "FAILED",
            "INVALID_PAYEE_DATA",
            None,
        )
    ]
    assert db.execute(
        "SELECT company_id, request_id FROM history.requests"
    ).fetchall() == [("5", "r")]


def test_rejected_bill_blocks_payments_in_either_order(
    db: Connection, cohort: Path
) -> None:
    bills = []
    for company in range(6):
        valid = (company, "b", None, "pix", "typed", None, DAY, 100, 0, 0, "0001")
        if company < 2:
            rejected = (company, "b", "missing", *valid[3:])
        elif company < 4:
            rejected = (*valid[:6], "invalid-date", *valid[7:])
        else:
            rejected = (*valid[:3], "cash", *valid[4:])
        bills.extend((valid, rejected) if company % 2 else (rejected, valid))
    _csv(
        cohort,
        "bills",
        "company_id bill_id installment_id type source payment_code due_date amount_centavos "
        "fine_centavos daily_interest_centavos payee_document",
        bills,
    )
    _csv(
        cohort,
        "payments",
        "company_id payment_id bill_id attempted_at_sp amount_centavos rail paid_from "
        "entry_channel is_scheduled status rejection_code settled_at_sp",
        [
            (i, "p", "b", STAMP, 100, "pix", None, "web", False, "FAILED", None, None)
            for i in range(6)
        ],
    )
    # First insert, then matching replay against the same stored bills.
    for _ in range(2):
        report = import_history(db, cohort)
        db.commit()
        assert report["bills"]["accepted_rows"] == 6
        assert report["bills"]["quarantined_rows"] == 6
        assert report["payments"]["quarantined_centavos"] == 600
        assert db.execute(
            """SELECT company_id, installment_id, type, due_date::text, amount_centavos
               FROM history.bills ORDER BY company_id"""
        ).fetchall() == [(str(i), None, "pix", DAY, 100) for i in range(6)]
        assert db.execute("SELECT count(*) FROM history.payments").fetchone() == (0,)
        assert db.execute(
            """SELECT payload->>'company_id', reason, amount_centavos
               FROM history.quarantine WHERE source = 'payments' ORDER BY row_number"""
        ).fetchall() == [(str(i), "parent_not_accepted", 100) for i in range(6)]


def test_conflict_does_not_mask_matching_replay(db: Connection, cohort: Path) -> None:
    import_history(db, cohort)
    _csv(
        cohort,
        "requests",
        "request_id company_id source_team created_at_sp note_pt_br",
        [
            ("r", 0, "customer_happiness", STAMP, "Alterado"),
            ("r", 0, "customer_happiness", STAMP, NOTE),
        ],
    )
    assert import_history(db, cohort)["requests"]["accepted_rows"] == 1
    assert db.execute(
        "SELECT row_number, reason FROM history.quarantine WHERE source = 'requests'"
    ).fetchall() == [(2, "conflicting_snapshot")]


def test_history_rejects_mutation_and_conflicting_reimport(
    db: Connection, cohort: Path
) -> None:
    import_history(db, cohort)
    with (
        pytest.raises(errors.RaiseException, match="UNSUPPORTED_APPROVAL_POLICY"),
        db.transaction(),
    ):
        db.execute(
            "UPDATE history.companies SET approval_rule = 'none' WHERE company_id = '0'"
        )
    for statement in (
        "DELETE FROM history.payments",
        "TRUNCATE history.requests",
        "INSERT INTO history.requests SELECT * FROM history.requests",
    ):
        with (
            pytest.raises(errors.RaiseException, match="HISTORY_READ_ONLY"),
            db.transaction(),
        ):
            db.execute(statement)
    _csv(
        cohort,
        "requests",
        "request_id company_id source_team created_at_sp note_pt_br",
        [("r", 0, "sales", STAMP, "Alterado")],
    )
    assert import_history(db, cohort)["requests"]["quarantined_rows"] == 1
    assert db.execute("SELECT note_pt_br FROM history.requests").fetchone() == (NOTE,)


@pytest.mark.parametrize(
    ("extra_header", "name", "date", "extras"),
    [
        ("", "São\x00José", DAY, ()),
        ("", "São\x00José", "invalid-date", ()),
        (" ignored\x00", "São José", DAY, ("value",)),
        (" ignored", "São José", DAY, ("\x00",)),
        ("", "São José", DAY, ("\x00",)),
    ],
)
def test_nul_aborts_entire_snapshot(
    db: Connection, cohort: Path, extra_header: str, name: str, date: str, extras: tuple
) -> None:
    _csv(
        cohort,
        "invoices",
        "invoice_id company_id payee_document payee_name invoice_number issue_date total_centavos"
        + extra_header,
        [
            ("i", 0, "0001", "First", "01", DAY, 100),
            ("i", 1, "0001", name, "02", date, 200, *extras),
        ],
    )
    with pytest.raises(ValueError, match="invoices.csv"):
        import_history(db, cohort)
    db.commit()
    assert db.execute(
        """SELECT (SELECT count(*) FROM history.companies),
                  (SELECT count(*) FROM history.invoices),
                  (SELECT count(*) FROM history.quarantine)"""
    ).fetchone() == (0, 0, 0)


@pytest.mark.parametrize(
    "problem", ["missing", "headers", "10.01", "-1", "9223372036854775808", ""]
)
def test_invalid_input_aborts_snapshot(
    db: Connection, cohort: Path, problem: str
) -> None:
    if problem == "missing":
        (cohort / "requests.csv").unlink()
    elif problem == "headers":
        _csv(cohort, "requests", "company_id request_id", [])
    else:
        _csv(
            cohort,
            "installments",
            "company_id installment_id invoice_id installment_number due_date amount_centavos",
            [(0, "s", "i", 1, DAY, problem)],
        )
    with pytest.raises(ValueError):
        import_history(db, cohort)
    assert db.execute("SELECT count(*) FROM history.companies").fetchone() == (0,)
