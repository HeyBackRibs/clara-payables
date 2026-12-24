import json
from datetime import datetime
from unittest.mock import patch

from payables.calendar import SP
from payables.seed import seed
from tests import test_pilot_headers
from tests.test_pilot import _cli

pilot_export = test_pilot_headers.pilot

# Factor 1381: 2026-03-10, R$ 100.01. Same cobrança in barcode and linha order.
BARCODE = "00195138100000100010000300000000000000000000"
LINHA = "00190000330000000000000000000000513810000010001"


def _workspace(db):
    return db.execute("""SELECT
        (SELECT jsonb_agg(c ORDER BY company_id) FROM public.companies c),
        (SELECT jsonb_agg(b ORDER BY company_id, bill_id) FROM public.bills b),
        (SELECT jsonb_agg(p ORDER BY company_id, payment_id) FROM public.payments p),
        (SELECT jsonb_agg(l ORDER BY entry_id) FROM public.ledger_entries l)
    """).fetchone()


def test_pilot_reports_duplicate_payments_without_rewriting_principal(
    db, pilot_export, capsys
):
    seed(db)
    db.commit()
    before = _workspace(db)
    with (pilot_export / "companies.csv").open("a") as file:
        for i in range(38):
            file.write(f"private-company-{i},{i},retail,small,2,none,no\n")
    bills = pilot_export / "bills.csv"
    payments = pilot_export / "payments.csv"
    for path in (bills, payments):
        path.write_text(path.read_text().splitlines()[0] + "\n")
    with bills.open("a") as bill_rows, payments.open("a") as payment_rows:
        for source, code, hour in (("dda", BARCODE, 10), ("typed", LINHA, 11)):
            bill_rows.write(
                f"private-bill-{source},private-company-0,,boleto,{source},{code},,"
                "2026-03-10,100.01,2.00,0.033,00098765432100,2026-03-02\n"
            )
            payment_rows.write(
                f"private-payment-{source},private-bill-{source},private-company-0,"
                f"2026-03-10 {hour}:00,100.01,boleto,clara,paid,,web,no,"
                f"2026-03-10 {hour}:01\n"
            )
    through = ("--through", "2026-03-31")
    with patch("payables.history.datetime", wraps=datetime) as clock:
        clock.now.return_value = datetime(2026, 4, 1, 10, tzinfo=SP)
        _cli(capsys, "import-history", str(pilot_export), *through)
    result = json.loads(_cli(capsys, "pilot-report", *through))
    assert result["companies"] == 40
    assert result["bills"] == result["attempts"] == 2
    assert result["adoption"]["observed"] == {
        "due_centavos": 20002,
        "paid_centavos": 20002,
        "share_pct": "100.00",
    }
    assert result["adoption"]["eligible"]["due_centavos"] == 10001
    safety = result["historical_safety"]
    assert safety["duplicate_bill_rows"] == safety["duplicate_paid_records"] == 1
    assert safety["affected_companies"] == 1
    assert safety["unique_due_centavos"] == safety["unique_paid_centavos"] == 10001
    assert safety["unique_share_pct"] == "100.00"

    html = _cli(capsys, "pilot-report", *through, "--html")
    assert "Historical payment safety" in html
    assert "R$ 200,02" in html and "R$ 100,01" in html
    for text in (html, json.dumps(result, ensure_ascii=False)):
        for private in (
            BARCODE,
            LINHA,
            "private-company-",
            "private-bill-",
            "private-payment-",
            "00098765432100",
            "000123",
            "Olá",
            "clara-demo",
        ):
            assert private not in text
    assert _workspace(db) == before
