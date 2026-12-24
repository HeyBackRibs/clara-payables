import csv

import pytest
from playwright.sync_api import expect

from tests.e2e.test_payments import _confirm


@pytest.mark.parametrize(
    "code,due,late,fine,interest,total,centavos",
    [
        (
            "00190000330000000000000000000000116700000001999",
            24,
            4,
            "0,40",
            "0,04",
            "20,43",
            "2043",
        ),
        (
            "00190000330000000000000000000000716720000010001",
            26,
            0,
            "0,00",
            "0,00",
            "100,01",
            "10001",
        ),
    ],
)
def test_new_boleto_to_finance_csv(
    site, db, registry_sends, code, due, late, fine, interest, total, centavos
):
    site.now = site.now.replace(day=28)
    db.execute("""UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true,approval_rule='none',approver_user_id=NULL""")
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
    expect(page.locator("#quote-date")).to_have_text("28/12/2026")
    expect(page.locator("#quote-due")).to_have_text(f"{due}/12/2026")
    expect(page.locator("#quote-rate")).to_contain_text(f"{late} days late")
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
    assert len({row["attempt_id"] for row in rows}) == 1
    assert registry_sends == ["POST"]
