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


def test_snapshot_reconciles_without_operational_access(
    db: Connection, cohort: Path
) -> None:
    report = import_history(db, cohort)
    db.commit()
    assert import_history(db, cohort) == report
    assert report["companies"]["accepted_rows"] == 40
    assert report["bills"] == {
        "source_rows": 5,
        "accepted_rows": 2,
        "quarantined_rows": 3,
        "source_centavos": 10578,
        "accepted_centavos": 10501,
        "quarantined_centavos": 77,
    }
    assert report["payments"]["quarantined_centavos"] == 156
    assert report["installments"]["quarantined_centavos"] == 91
    for stats in report.values():
        for unit in ("rows", "centavos"):
            assert (
                stats[f"source_{unit}"]
                == stats[f"accepted_{unit}"] + stats[f"quarantined_{unit}"]
            )
    assert db.execute(
        "SELECT count(*), sum(amount_centavos) FROM history.quarantine"
    ).fetchone() == (7, 324)
    assert db.execute(
        """SELECT company_id, type, source, payment_code, paid_from, entry_channel, is_scheduled,
                  rejection_code, settled_at_sp IS NULL
           FROM history.bills JOIN history.payments USING (company_id, bill_id) ORDER BY company_id"""
    ).fetchall() == [
        (
            "0",
            "utility_bill",
            "dda",
            "0" * 48,
            "other_bank",
            "mobile",
            True,
            None,
            False,
        ),
        ("1", "pix", "typed", None, None, "web", False, "INVALID_PAYEE_DATA", True),
    ]
    assert db.execute("SELECT note_pt_br FROM history.requests").fetchone() == (NOTE,)
    assert db.execute(
        "SELECT business_open_time FROM history.provider_calendar"
    ).fetchone() == (None,)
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
