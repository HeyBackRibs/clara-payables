import pytest
from playwright.sync_api import expect

from payables import boletos, demo
from tests.e2e.test_payments import _confirm


@pytest.mark.usefixtures("execution_enabled")
def test_ingest_fund_and_pay_one_boleto(site, registry_sends, monkeypatch):
    monkeypatch.setattr(demo, "randbelow", lambda _: 0)  # Five drafts, R$ 200 credit.
    # Monday, 1,425 centavos, distinct free field and vendor per boleto.
    draws = (value for i in range(10) for value in (0, 925, i + 1, i))
    monkeypatch.setattr(boletos, "randbelow", lambda _: next(draws))
    site.login("operator")
    page = site.page
    drafts = page.get_by_role("button", name="Open draft for")

    def draft_ids():
        return {button.get_attribute("data-draft") for button in drafts.all()}

    previous = draft_ids()
    for _ in range(2):
        page.get_by_role("button", name="Auto-ingest", exact=True).click()
        current = draft_ids()
        added = current - previous
        assert previous <= current and 5 <= len(added) <= 10
        page.get_by_role("button", name="Drafts").click()
        assert draft_ids() == current
        page.get_by_role("button", name="Overview").click()
        previous = current

    page.get_by_role("link", name="Overview").click()
    entries = page.get_by_role("table", name="Transaction history").locator("tbody tr")
    original = entries.locator('[data-label="Entry ID"]').inner_text()
    page.get_by_role("button", name="Fund account", exact=True).click()
    expect(entries).to_have_count(2)
    expect(entries.filter(has_text="FUNDING")).to_have_count(2)
    funding = entries.filter(has_not_text=original)
    expect(funding.locator('[data-label="Payment ID"]')).to_have_text("—")
    expect(funding.locator('[data-label="Amount"]')).to_have_text("R$ 200,00")

    def check_balance(cents):
        page.get_by_role("button", name="Show amounts").click()
        balance = f"R$ {cents // 100},{cents % 100:02d}"
        expect(page.locator(".metrics .value")).to_have_text(
            [balance, balance, "R$ 0,00"]
        )

    check_balance(40_000)
    page.get_by_role("link", name="Pay", exact=True).click()
    target = page.get_by_role("button", name="Open draft for Oficina Central")
    assert target.get_attribute("data-draft") in added
    target.click()
    page.get_by_role("button", name="Review", exact=True).click()
    confirm = page.get_by_role("button", name="Continue to confirmation")
    expect(confirm).to_be_visible()
    expect(page.locator("#quote-due")).to_have_text("21/12/2026")
    expect(page.locator("#quote-date")).to_have_text("24/12/2026")
    expect(page.locator("#quote-principal")).to_have_text("R$ 14,25")
    # Half-even: 28.5 cents rounds to 28; three days at 0.033% round once to 1.
    expect(page.locator("#quote-fine")).to_have_text("R$ 0,28")
    expect(page.locator("#quote-interest")).to_have_text("R$ 0,01")
    expect(page.locator("#draft-total")).to_have_text("R$ 14,54")
    assert registry_sends == []
    confirm.click()
    _confirm(page, "Confirm to submit for approval")
    pending = page.locator("tr[data-payment]").filter(has_text="Pending approval")
    expect(pending).to_have_count(1)
    payment_id = pending.get_attribute("data-payment")

    site.login("approver")
    pending.get_by_role("button", name="View payment for").click()
    details = page.get_by_role("dialog", name="Payment details")
    details.get_by_role("button", name="Approve and Pay").click()
    assert registry_sends == []
    _confirm(page, "Confirm to pay now using simulated funds")
    expect(details).to_contain_text("The payment was debited")
    details.get_by_role("button", name="Close").click()
    page.get_by_role("link", name="View account").click()
    check_balance(40_000 - 1_454)
    debit = entries.filter(has_text="DEBIT")
    expect(debit).to_have_count(1)
    expect(debit.locator('[data-label="Payment ID"]')).to_have_text(payment_id)
    expect(debit.locator('[data-label="Amount"]')).to_have_text("R$ 14,54")
    assert registry_sends == ["POST"]
