from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from psycopg import Connection

from payables.history import import_history


@pytest.fixture
def pilot(tmp_path: Path) -> Path:
    files = {
        "companies": (
            "company_id,company_document,segment,size_band,users,approval_rule,also_pays_by_file_at_other_bank\n"
            "a,00001,retail,small,3,two approvers,yes\n"
            "b,00002,retail,small,2,one approver,no\n"
        ),
        "invoices": (
            "invoice_id,company_id,supplier_document,nfe_key,issued_at,total_brl,installments\n"
            "i,a,001,000123,2026-03-01,100.01,1\n"
        ),
        "installments": (
            "installment_id,invoice_id,number,due_date,amount_brl\n"
            "s,i,1,2026-03-10,100.01\n"
        ),
        "bills": (
            "bill_id,company_id,installment_id,type,source,boleto_code,pix_key,due_date,"
            "face_amount_brl,fine_percent,daily_interest_percent,payee_document,received_at\n"
            "u,a,s,utility,dda,00001,,2026-03-10,100.01,2.00,0.033,001,2026-03-02\n"
            "p,b,,pix,typed,,private,2026-03-10,0.29,0,0,002,2026-03-02\n"
        ),
        "payments": (
            "payment_id,bill_id,company_id,attempted_at,amount_brl,rail,paid_from,status,"
            "rejection_code,entry,scheduled,settled_at\n"
            "1,u,a,2026-03-10 10:00,100.01,boleto,other_bank,paid,,,,2026-03-10 10:01\n"
            "2,p,b,2026-03-10T11:00:00,0.29,pix,clara,failed,FAIL,web,no,\n"
            "3,p,b,2026-03-10T11:01:00,0.29,pix,clara,unknown,,mobile,yes,\n"
        ),
        "provider_calendar": (
            "date,business_day,boleto_cutoff,pix_available,time_zone\n"
            "2026-03-10,yes,17:00,yes,America/Sao_Paulo\n"
        ),
        "requests": (
            "request_id,source,company_id,created_at,note\n"
            "r,Customer Happiness,a,2026-03-01,Olá\n"
        ),
    }
    for name, contents in files.items():
        (tmp_path / f"{name}.csv").write_text(contents, encoding="utf-8")
    return tmp_path


def test_pilot_replay_preserves_source_units_and_local_time(
    db: Connection, pilot: Path
) -> None:
    report = import_history(db, pilot)
    db.commit()
    assert import_history(db, pilot) == report
    assert report["payments"] == {
        "source_rows": 3,
        "accepted_rows": 2,
        "quarantined_rows": 1,
        "source_centavos": 10059,
        "accepted_centavos": 10030,
        "quarantined_centavos": 29,
    }
    assert db.execute(
        """SELECT company_id, approval_rule, pays_by_file_other_bank, nfe_key, payee_name,
                  total_centavos, installment_id, type, payment_code, fine_centavos,
                  fine_percent, daily_interest_percent, received_date::text
           FROM history.companies JOIN history.invoices USING (company_id)
           JOIN history.installments USING (company_id, invoice_id)
           JOIN history.bills USING (company_id, installment_id)"""
    ).fetchone() == (
        "a",
        "two_approvers",
        True,
        "000123",
        None,
        10001,
        "s",
        "utility_bill",
        "00001",
        None,
        Decimal("2.00"),
        Decimal("0.033"),
        "2026-03-02",
    )
    assert db.execute(
        "SELECT payment_code, amount_centavos FROM history.bills WHERE type='pix'"
    ).fetchone() == (None, 29)
    assert db.execute(
        """SELECT status, paid_from, entry_channel, is_scheduled,
                  (settled_at_sp AT TIME ZONE 'UTC')::text
           FROM history.payments ORDER BY payment_id"""
    ).fetchall() == [
        ("PAID", "other_bank", None, None, "2026-03-10 13:01:00"),
        ("FAILED", "clara_conta", "web", False, None),
    ]
    assert db.execute(
        "SELECT payload->>'amount_brl', payload->>'status' FROM history.quarantine"
    ).fetchall() == [("0.29", "unknown")]
    assert db.execute(
        "SELECT source_team, created_date::text, created_at_sp FROM history.requests"
    ).fetchone() == ("customer_happiness", "2026-03-01", None)
    assert db.execute(
        """SELECT pix_available, boleto_cutoff_time::text, business_close_time
           FROM history.provider_calendar"""
    ).fetchone() == (True, "17:00:00", None)


@pytest.mark.parametrize("declare_again", [False, True])
def test_snapshot_cannot_be_extended_or_replaced(db, pilot, declare_again):
    through = date(2026, 3, 31)
    payments = pilot / "payments.csv"
    payments.write_text(
        payments.read_text().replace("unknown,,mobile", "failed,,mobile")
    )
    with (pilot / "companies.csv").open("a") as file:
        for i in range(38):
            file.write(f"co-{i},{i},tech,small,1,none,no\n")
    expected = import_history(db, pilot, through=through)
    db.commit()
    declared = through if declare_again else None
    assert import_history(db, pilot, through=declared) == expected
    db.commit()
    requests = pilot / "requests.csv"
    original = requests.read_text()
    for replacement in ("new,Customer Happiness", "r,Sales"):
        requests.write_text(original.replace("r,Customer Happiness", replacement))
        with pytest.raises(ValueError, match="new database"):
            import_history(db, pilot, through=declared)
        db.commit()
        assert db.execute(
            "SELECT request_id,source_team FROM history.requests"
        ).fetchall() == [("r", "customer_happiness")]
        assert not db.execute("SELECT 1 FROM history.quarantine").fetchall()
        assert db.execute(
            "SELECT through_date FROM history.snapshot_coverage"
        ).fetchall() == [(through,)]


@pytest.mark.parametrize("owner", ["b", "missing"])
def test_installment_cannot_guess_between_invoice_owners(
    db: Connection, pilot: Path, owner: str
) -> None:
    import_history(db, pilot)
    db.commit()
    with (pilot / "invoices.csv").open("a") as file:
        file.write(f"i,{owner},003,000999,2026-03-01,100.01,1\n")
    report = import_history(db, pilot)
    assert report["installments"]["quarantined_centavos"] == 10001
    assert report["bills"]["quarantined_centavos"] == 10001
    assert report["payments"]["quarantined_centavos"] == 10030
    assert db.execute(
        """SELECT reason, payload->>'invoice_id', payload ? 'company_id'
           FROM history.quarantine WHERE source='installments'"""
    ).fetchone() == ("parent_not_accepted", "i", False)


@pytest.mark.parametrize("value", ["0.001", "1e2", "92233720368547758.08"])
def test_unreconcilable_brl_aborts_snapshot(
    db: Connection, pilot: Path, value: str
) -> None:
    path = pilot / "payments.csv"
    path.write_text(path.read_text().replace("100.01", value))
    with pytest.raises(ValueError, match="payments.csv row 2: invalid amount_brl"):
        import_history(db, pilot)
    assert db.execute("SELECT count(*) FROM history.companies").fetchone() == (0,)


def test_external_blanks_remain_invalid_for_provisional_payments(
    db: Connection, pilot: Path
) -> None:
    path = pilot / "payments.csv"
    path.write_text(
        "company_id,payment_id,bill_id,attempted_at_sp,amount_centavos,rail,paid_from,"
        "entry_channel,is_scheduled,status,rejection_code,settled_at_sp\n"
        "a,1,u,2026-03-10T10:00:00-03:00,10001,boleto,other_bank,,,PAID,,"
        "2026-03-10T10:01:00-03:00\n"
    )
    assert import_history(db, pilot)["payments"]["quarantined_centavos"] == 10001
    path.write_text(path.read_text().replace("entry_channel,", ""))
    with pytest.raises(ValueError, match="payments.csv: missing or ambiguous headers"):
        import_history(db, pilot)
