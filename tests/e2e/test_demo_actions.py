import pytest
from playwright.sync_api import expect

from tests.e2e.test_payments import _confirm


def _centavos(amount):
    return int(amount.inner_text().removeprefix("R$ ").replace(",", ""))


@pytest.mark.usefixtures("execution_enabled")
def test_ingest_fund_and_pay_one_boleto(site, registry_sends):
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
    credit = _centavos(funding.locator('[data-label="Amount"]'))
    assert 20_000 <= credit <= 50_000

    def check_balance(cents):
        page.get_by_role("button", name="Show amounts").click()
        balance = f"R$ {cents // 100},{cents % 100:02d}"
        expect(page.locator(".metrics .value")).to_have_text(
            [balance, balance, "R$ 0,00"]
        )

    check_balance(20_000 + credit)
    page.get_by_role("link", name="Pay", exact=True).click()
    page.locator(f'button[data-draft="{min(added)}"]').click()
    page.get_by_role("button", name="Review", exact=True).click()
    confirm = page.get_by_role("button", name="Continue to confirmation")
    expect(confirm).to_be_visible()
    total = _centavos(page.locator("#draft-total"))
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
    check_balance(20_000 + credit - total)
    debit = entries.filter(has_text="DEBIT")
    expect(debit).to_have_count(1)
    expect(debit.locator('[data-label="Payment ID"]')).to_have_text(payment_id)
    assert _centavos(debit.locator('[data-label="Amount"]')) == total
    assert registry_sends == ["POST"]
