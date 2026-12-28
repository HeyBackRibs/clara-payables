import re
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

SAMPLE = Path(__file__).resolve().parents[2] / "payables/static/sample-boleto.xml"


def _confirm(page: Page, effect: str, *, try_wrong_code: bool = False) -> None:
    dialog = page.get_by_role("dialog", name="Confirmation Code")
    expect(dialog).to_contain_text(effect)
    code = dialog.locator("#mock-code").inner_text()
    field = dialog.get_by_label("5-digit code")
    confirm = dialog.get_by_role("button", name="Confirm", exact=True)
    if try_wrong_code:
        field.fill("00000" if code != "00000" else "11111")
        confirm.click()
        expect(dialog.get_by_role("alert")).to_contain_text("That code is incorrect")
        expect(field).to_have_value("")
    field.fill(code)
    confirm.click()


def _assert_session(page: Page, role: str) -> None:
    expect(page.locator(".profile")).to_contain_text(f"{role}@clara.test")
    assert page.request.get("/?company_id=foreign").status == 403
    if role != "operator":
        expect(page.get_by_role("button", name="New Payment")).to_have_count(0)
        assert page.request.get("/weekly").status == 403
    if role != "approver":
        payment = page.locator("tr[data-payment]").get_attribute("data-payment")
        token = page.locator('form[action="/logout"] [name="csrf_token"]').input_value()
        response = page.request.post(
            f"/payments/{payment}/reject",
            form={"csrf_token": token, "reason": "INCORRECT_AMOUNT"},
        )
        assert response.status == 403 and response.json()["error"] == "FORBIDDEN"


@pytest.mark.usefixtures("stage_zero")
def test_typed_draft_requires_an_independent_decision(site):
    page = site.page
    page.get_by_label("Role").select_option("admin")
    page.get_by_label("Password").fill("wrong-password")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_have_text("Invalid email, password or role.")

    site.login("operator")
    expect(page.get_by_role("heading", name="Payments", exact=True)).to_be_visible()
    page.get_by_role("button", name="New Payment").click()
    editor = page.get_by_role("dialog", name="New Payment")
    expect(editor.get_by_label("Payment method").locator("option")).to_have_text(
        ["Boleto de cobrança"]
    )
    identifier = editor.get_by_label("Identifier")
    for value, error in (
        ("8" * 48, "Utility bills with 48 digits are not supported"),
        ("supplier@pix.test", "Check the 47-digit boleto code"),
    ):
        identifier.fill(value)
        editor.get_by_role("button", name="Check code").click()
        expect(editor.get_by_role("alert")).to_contain_text(error)
        expect(editor.get_by_role("button", name="Save Draft")).to_be_disabled()
        expect(editor.get_by_role("button", name="Save & review")).to_be_disabled()

    identifier.fill("00090000010000000000000000000026616700000009790")
    editor.get_by_role("button", name="Check code").click()
    expect(editor.get_by_label("Payee name")).to_have_value("Embalagens Demo")
    editor.get_by_label("Expense details").fill("December packaging")
    editor.get_by_role("button", name="Save Draft").click()
    page.get_by_role("button", name="Open draft for Embalagens Demo").click()
    draft = page.get_by_role("dialog", name="Payment draft")
    expect(draft.get_by_label("Expense details")).to_have_value("December packaging")
    expect(draft.get_by_label("Amount (R$)")).to_have_value("97,90")
    draft.get_by_role("button", name="Review", exact=True).click()
    expect(draft.locator("#draft-total")).to_have_text("R$ 97,90")
    draft.get_by_role("button", name="Continue to confirmation").click()
    _confirm(page, "Confirm to submit for approval", try_wrong_code=True)

    view = page.get_by_role("button", name="View payment for Embalagens Demo")
    view.click()
    _assert_session(page, "operator")
    details = page.get_by_role("dialog", name="Payment details")
    expect(details.get_by_role("button", name="Cancel payment")).to_be_visible()
    expect(details.get_by_role("button", name="Approve and Pay")).to_have_count(0)
    details.get_by_role("button", name="Close").click()

    site.login("admin")
    _assert_session(page, "admin")
    page.get_by_role("button", name="Approval settings").click()
    settings = page.get_by_role("dialog", name="Approval settings")
    expect(settings.get_by_label("Approval policy")).to_have_value("one_approver")
    expect(settings).to_contain_text("One approver: approver@clara.test")
    settings.get_by_role("button", name="Close").click()
    view.click()
    expect(details.get_by_label("New approver")).to_be_visible()
    expect(details.get_by_role("button", name="Approve and Pay")).to_have_count(0)
    details.get_by_role("button", name="Close").click()

    site.login("approver")
    _assert_session(page, "approver")
    page.get_by_role("button", name="Pending Approval").click()
    view.click()
    expect(details).to_contain_text("Execution is paused")
    details.get_by_label("Rejection reason").select_option(label="Incorrect amount")
    details.get_by_role("button", name="Reject", exact=True).click()
    row = page.get_by_role("row").filter(has_text="Embalagens Demo")
    expect(row).to_contain_text("Rejected")
    site.login("operator")
    view.click()
    expect(details).to_contain_text("Incorrect amount")
    details.get_by_role("button", name="Close").click()
    page.get_by_role("link", name="Overview").click()
    expect(page.get_by_role("table").locator("tbody tr")).to_have_count(1)
    expect(page.get_by_role("table")).to_contain_text("FUNDING")


@pytest.mark.usefixtures("execution_enabled")
def test_demo_fill_requires_both_confirmations_before_debit(site, registry_sends):
    page = site.page

    def confirm_with_mock_code():
        dialog = page.get_by_role("dialog", name="Confirmation Code")
        dialog.get_by_role("button", name="Use mock code").click()
        expect(dialog.get_by_label("5-digit code")).to_have_value(
            dialog.locator("#mock-code").inner_text()
        )
        assert registry_sends == []
        dialog.get_by_role("button", name="Confirm", exact=True).click()

    site.login("operator")
    page.get_by_role("button", name="New Payment").click()
    fill = page.get_by_role("button", name="Auto-fill", exact=True)
    review = page.get_by_role("button", name="Save & review")
    fill.click()
    expect(review).to_be_enabled()
    with page.expect_response("**/drafts/*/lookup") as lookup:
        fill.click()
    expect(review).to_be_enabled()
    code = re.sub(r"\D", "", page.get_by_label("Identifier").input_value())
    assert code == lookup.value.json()["payment_code"]
    cents = int(code[-10:])
    assert 0 < cents < 4000
    amount = f"{cents // 100},{cents % 100:02d}"
    expect(page.get_by_label("Amount (R$)")).to_have_value(amount)
    payee = page.get_by_label("Payee name").input_value()
    assert payee and page.get_by_label("CNPJ or CPF", exact=True).input_value()
    assert page.get_by_label("Due date", exact=True).input_value() >= "2026-12-24"
    assert page.get_by_label("Expense details").input_value()
    review.click()
    expect(page.locator("#quote-date")).to_have_text("24/12/2026")
    expect(page.locator("#draft-total")).to_have_text(f"R$ {amount}")
    page.get_by_role("button", name="Back to details").click()
    expect(fill).to_be_hidden()
    page.get_by_role("button", name="Review", exact=True).click()
    page.get_by_role("button", name="Continue to confirmation").click()
    confirm_with_mock_code()
    row = page.get_by_role("row").filter(has_text=payee)
    expect(row).to_contain_text("Pending approval")

    site.login("approver")
    row.get_by_role("button", name=f"View payment for {payee}", exact=True).click()
    details = page.get_by_role("dialog", name="Payment details")
    expect(details).to_contain_text(f"R$ {amount}")
    details.get_by_role("button", name="Approve and Pay").click()
    confirm_with_mock_code()
    expect(details).to_contain_text("The payment was debited")
    assert registry_sends == ["POST"]


@pytest.mark.usefixtures("execution_enabled")
def test_demo_fill_quotes_january_schedule(site, db, registry_sends, monkeypatch):
    db.execute("UPDATE global_flags SET ap_scheduled_payments_enabled = true")
    db.execute("UPDATE companies SET ap_scheduled_payments_enabled = true")
    db.commit()
    receipts = iter((1, 2, 3, 4))
    monkeypatch.setattr(
        "payables.boletos.randbelow", lambda n: next(receipts) if n == 10**25 else 0
    )

    page = site.page
    site.login("operator")
    page.get_by_role("button", name="New Payment").click()
    fill = page.get_by_role("button", name="Auto-fill", exact=True)
    identifier = page.get_by_label("Identifier")
    due = page.get_by_label("Due date", exact=True)
    timing = page.locator("#timing")
    settlement = page.locator("#settlement-date")
    fill.click()
    expect(due).to_have_value("2026-12-24")
    timing.select_option(label="Schedule Date")
    initial = identifier.input_value()
    fill.click()
    expect(identifier).not_to_have_value(initial)
    expect(due).to_have_value("2026-12-28")
    expect(settlement).to_be_visible()
    expect(settlement).to_have_value("2026-12-28")

    settlement.fill("2027-01-05")
    first = identifier.input_value()
    fill.click()
    expect(identifier).not_to_have_value(first)
    expect(due).to_have_value("2026-12-28")
    expect(settlement).to_have_value("2027-01-05")

    second = identifier.input_value()
    timing.select_option(label="Pay Now")
    fill.click()
    expect(identifier).not_to_have_value(second)
    expect(due).to_have_value("2026-12-24")
    timing.select_option(label="Schedule Date")
    expect(settlement).to_have_value("2027-01-05")
    page.get_by_role("button", name="Save & review").click()

    expect(page.locator("#quote-date")).to_have_text("05/01/2027")
    expect(page.locator("#quote-principal")).to_have_text("R$ 5,00")
    expect(page.locator("#quote-fine")).to_have_text("R$ 0,10")
    expect(page.locator("#quote-interest")).to_have_text("R$ 0,02")
    expect(page.locator("#draft-total")).to_have_text("R$ 5,12")
    assert registry_sends == []


@pytest.mark.usefixtures("execution_enabled")
def test_sample_xml_approval_debits_the_updated_amount_once(site, registry_sends):
    page = site.page
    site.login("operator")
    page.get_by_role("link", name="Overview").click()
    expect(page.get_by_role("heading", name="Digital Account")).to_be_visible()
    amounts = page.locator(".metrics .value")
    expect(amounts.first).to_be_hidden()
    page.get_by_role("button", name="Show amounts").click()
    expect(amounts).to_have_text(["R$ 200,00", "R$ 200,00", "R$ 0,00"])
    page.get_by_role("link", name="Pay", exact=True).click()
    page.get_by_role("button", name="New Payment").click()
    with page.expect_file_chooser() as chooser:
        page.get_by_role("button", name="Choose file").click()
    chooser.value.set_files(SAMPLE)
    expect(page.get_by_label("Payee name")).to_have_value("Papelaria Demo")
    page.get_by_role("button", name="Save & review").click()
    expect(page.locator("#quote-date")).to_have_text("24/12/2026")
    expect(page.locator("#quote-principal")).to_have_text("R$ 100,01")
    expect(page.locator("#quote-fine")).to_have_text("R$ 2,00")
    expect(page.locator("#quote-interest")).to_have_text("R$ 0,09")
    expect(page.locator("#draft-total")).to_have_text("R$ 102,10")
    page.get_by_role("button", name="Continue to confirmation").click()
    _confirm(page, "Confirm to submit for approval")
    row = page.get_by_role("row").filter(has_text="Papelaria Demo")
    expect(row).to_contain_text("Pending approval")
    expect(row).to_contain_text("Upload")

    site.login("approver")
    page.get_by_role("searchbox").fill("Papelaria")
    page.get_by_role("button", name="Search", exact=True).click()
    expect(page.get_by_text("1 result for “Papelaria”")).to_be_visible()
    page.get_by_role("button", name="Filters").click()
    page.get_by_role("combobox", name="Status").select_option("PAID")
    page.get_by_role("button", name="Apply filters").click()
    expect(page.get_by_text("No matching payments")).to_be_visible()
    page.get_by_role("link", name="Clear all").click()
    row.get_by_role("button", name="View payment for Papelaria Demo").click()
    details = page.get_by_role("dialog", name="Payment details")
    expect(details).to_contain_text("R$ 102,10")
    details.get_by_role("button", name="Approve and Pay").click()
    _confirm(page, "Confirm to pay now using simulated funds")
    expect(details).to_contain_text("The payment was debited")
    details.get_by_role("button", name="Check status").click()
    expect(details.get_by_role("status")).to_have_text("Status checked.")
    details.get_by_role("button", name="Close").click()
    expect(row).to_contain_text("Paid")
    page.get_by_role("link", name="View account").click()
    page.get_by_role("button", name="Show amounts").click()
    expect(amounts).to_have_text(["R$ 97,90", "R$ 97,90", "R$ 0,00"])
    entries = page.get_by_role("table", name="Transaction history").locator("tbody tr")
    expect(entries).to_have_count(3)
    assert registry_sends == ["POST"]
    for kind in ("HOLD", "DEBIT"):
        entry = entries.filter(has_text=kind)
        expect(entry).to_have_count(1)
        expect(entry).to_contain_text("R$ 102,10")
