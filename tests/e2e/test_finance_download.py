import csv

import pytest
from playwright.sync_api import expect

from tests.e2e.test_payments import _confirm


@pytest.mark.parametrize("day,applied", [(21, "R$ 0,00"), (24, "R$ 2,00")])
def test_refresh_shows_new_fine_terms_for_same_applied_amount(site, db, day, applied):
    site.now = site.now.replace(day=day)
    site.login("operator")
    page = site.page
    page.get_by_role("button", name="New Payment").click()
    page.get_by_label("Identifier").fill(
        "00090000010000000000000000000018616670000010001"
    )
    page.get_by_role("button", name="Check code").click()
    expect(page.get_by_label("Payee name")).to_have_value("Papelaria Demo")
    page.get_by_role("button", name="Save & review").click()
    contract = page.locator("#quote-contract-fine")
    expect(contract).to_be_visible()
    expect(contract).to_have_text("R$ 2,00")
    expect(page.locator("#quote-fine")).to_have_text(applied)
    for ppm, rate in [(20000, "2%"), (20001, "2.0001%")]:
        db.execute(
            """UPDATE bills SET late_terms_verified=true, fine_ppm=%s, daily_interest_ppm=330
               WHERE bill_id='bill-1'""",
            (ppm,),
        )
        db.commit()
        page.get_by_role("button", name="Refresh quote").click()
        expect(contract).to_have_text(rate)
        expect(page.locator("#quote-fine")).to_have_text(applied)


@pytest.mark.parametrize(
    "code,due,grace,pay,late,interest_days,fine,interest,total,centavos",
    [
        (
            "00190000330000000000000000000000116700000001999",
            24,
            24,
            28,
            4,
            4,
            "0,40",
            "0,03",
            "20,42",
            "2042",
        ),
        (
            "00190000330000000000000000000000716720000010001",
            26,
            26,
            24,
            0,
            0,
            "0,00",
            "0,00",
            "100,01",
            "10001",
        ),
        (
            "00190000330000000000000000000000716720000010001",
            26,
            28,
            28,
            0,
            0,
            "0,00",
            "0,00",
            "100,01",
            "10001",
        ),
        (
            "00190000330000000000000000000000716720000010001",
            26,
            28,
            29,
            1,
            3,
            "2,00",
            "0,10",
            "102,11",
            "10211",
        ),
    ],
)
def test_new_boleto_to_finance_csv(
    site,
    db,
    registry_sends,
    code,
    due,
    grace,
    pay,
    late,
    interest_days,
    fine,
    interest,
    total,
    centavos,
):
    site.now = site.now.replace(day=pay)
    db.execute("""UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true,approval_rule='none',approver_user_id=NULL""")
    if pay < due:
        db.execute("DELETE FROM provider_calendar WHERE business_date > '2026-12-24'")
    db.commit()
    site.login("operator")
    page = site.page
    page.get_by_role("button", name="New Payment").click()
    editor = page.get_by_role("dialog", name="New Payment")
    editor.get_by_label("Identifier").fill(code)
    editor.get_by_role("button", name="Check code").click()
    editor.get_by_label("Payee name").fill("Gráfica Ipê")
    editor.get_by_label("CNPJ or CPF").fill("00000000000004")
    editor.get_by_label("Due date").fill(f"2026-12-{due}")
    editor.get_by_role("button", name="Save & review").click()
    expect(page.locator("#quote-date")).to_have_text(f"{pay}/12/2026")
    expect(page.locator("#quote-due")).to_have_text(f"{due}/12/2026")
    expect(page.locator("#quote-grace")).to_have_text(
        "Not needed for early payment" if pay < due else f"{grace}/12/2026"
    )
    expect(page.locator("#quote-contract-fine")).to_have_text("2%")
    lateness = "1 day late" if late == 1 else f"{late} days late"
    expect(page.locator("#quote-rate")).to_have_text(
        f"{lateness} · {interest_days} days of interest at 0.033% per day"
    )
    for field, amount in [
        ("quote-fine", fine),
        ("quote-interest", interest),
        ("draft-total", total),
    ]:
        expect(page.locator(f"#{field}")).to_have_text(f"R$ {amount}")
    page.get_by_role("button", name="Continue to confirmation").click()
    _confirm(page, "Confirm to pay now using simulated funds")
    details = page.get_by_role("dialog", name="Payment details")
    expect(details).to_contain_text("The payment was debited")
    details.get_by_role("button", name="Close").click()
    expect(page.get_by_role("row").filter(has_text="Gráfica Ipê")).to_contain_text(
        "Paid"
    )
    site.login("admin")
    page.get_by_role("link", name="View account").click()
    with page.expect_download() as pending:
        page.get_by_role("link", name="Download reconciliation CSV").click()
    download = pending.value
    assert download.suggested_filename == "reconciliation.csv"
    with download.path().open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert [row["status"] for row in rows] == [
        "CLAIM_ACQUIRED",
        "DISPATCH_STARTED",
        "CONFIRMED_PAID",
    ]
    assert {row["registry_quote_centavos"] for row in rows} == {centavos}
    for row in rows:
        assert row["pricing_version"] == "2"
        assert row["due_date"] == f"2026-12-{due}"
        assert row["effective_due_date"] == f"2026-12-{grace}"
        assert row["settlement_date"] == f"2026-12-{pay}"
        assert row["days_late"] == str(late)
        assert row["interest_days"] == str(interest_days)
        assert row["fine_ppm"] == "20000"
        assert row["daily_interest_ppm"] == "330"
        assert row["nominal_fine_centavos"] == row["daily_interest_centavos"] == ""
        assert row["interest_centavos"] == str(int(interest.replace(",", "")))
        assert row["fine_centavos"] == str(int(fine.replace(",", "")))
    assert len({row["attempt_id"] for row in rows}) == 1
    assert registry_sends == ["POST"]
