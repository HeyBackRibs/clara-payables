from datetime import datetime

import pytest
from playwright.sync_api import expect

from payables.calendar import SP
from payables.scheduler import run_due


@pytest.fixture
def scheduled_page(site, db):
    site.now = datetime(2026, 12, 23, 12, tzinfo=SP)
    db.execute("""UPDATE global_flags SET ap_payment_execution_enabled=true,
                  ap_scheduled_payments_enabled=true""")
    db.execute("""UPDATE companies SET ap_payment_execution_enabled=true,
                  ap_scheduled_payments_enabled=true, approval_rule='none',
                  approver_user_id=NULL""")
    db.commit()
    site.login("operator")
    return site.page


def _confirm_schedule(dialog, code_selector):
    expect(dialog).to_contain_text("24/12/2026")
    expect(dialog).to_contain_text("08:00")
    code = dialog.get_by_label("5-digit code")
    expect(code).to_be_editable()
    code.fill(dialog.locator(code_selector).inner_text())
    dialog.get_by_role("button", name="Confirm", exact=True).click()


def _postings(db):
    return db.execute("""
        SELECT p.bill_id, p.is_noon_retry, l.entry_type, l.amount_centavos
        FROM ledger_entries l JOIN payments p USING (company_id, payment_id)
        ORDER BY p.is_noon_retry, p.bill_id, l.entry_type
    """).fetchall()


def test_weekly_schedule_releases_failure_then_retries_only_that_boleto(
    site, db, scheduled_page
):
    page = scheduled_page
    db.execute("""INSERT INTO mock_payment_outcomes
                  VALUES ('clara-demo', 'bill-1', 'PROVIDER_INTERNAL_ERROR')""")
    db.commit()
    page.get_by_role("link", name="Weekly Payment Run").click()
    page.get_by_role("checkbox", name="Select all eligible boletos").check()
    page.locator('input[name="requested_date"]').fill("2026-12-24")
    page.get_by_role("button", name="Review", exact=True).click()
    expect(page.get_by_text("Total R$ 200,00")).to_be_visible()
    page.locator("#submit-batch").click()
    dialog = page.get_by_role("dialog", name="Payment batch")
    _confirm_schedule(dialog, "#batch-mock-code")
    expect(dialog.get_by_role("heading", name="Scheduled", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    page.wait_for_url("**/?tab=overview")
    expect(page.get_by_role("row").filter(has_text="Scheduled")).to_have_count(2)
    assert _postings(db) == []

    site.now = site.now.replace(day=24, hour=8)
    run_due(db.info.dsn, clock=lambda: site.now)
    page.reload()
    member = page.get_by_role("button", name="View batch for Embalagens Demo")
    member.click()
    expect(dialog.get_by_role("heading", name="Processing", exact=True)).to_be_visible()
    items = dialog.get_by_role("listitem")
    paper = items.filter(has_text="Papelaria Demo")
    expect(paper).to_contain_text("Retry scheduled")
    expect(items.filter(has_text="Embalagens Demo")).to_contain_text("Paid")
    morning = [
        ("bill-1", False, "HOLD", 10210),
        ("bill-1", False, "RELEASE", 10210),
        ("bill-2", False, "DEBIT", 9790),
        ("bill-2", False, "HOLD", 9790),
    ]
    assert _postings(db) == morning
    dialog.get_by_role("button", name="Close").click()

    db.execute("DELETE FROM mock_payment_outcomes WHERE bill_id='bill-1'")
    db.commit()
    site.now = site.now.replace(hour=12)
    run_due(db.info.dsn, clock=lambda: site.now)
    page.reload()
    member.click()
    expect(dialog.get_by_role("heading", name="Settled", exact=True)).to_be_visible()
    expect(items).to_have_count(2)
    expect(paper).to_contain_text("Paid")
    expect(items.filter(has_text="Embalagens Demo")).to_contain_text("Paid")
    expect(dialog.get_by_text("R$ 200,00", exact=True)).to_have_count(2)
    assert _postings(db) == morning + [
        ("bill-1", True, "DEBIT", 10210),
        ("bill-1", True, "HOLD", 10210),
    ]


def test_cancel_single_schedule_before_release(site, db, scheduled_page):
    page = scheduled_page
    page.get_by_role("button", name="New Payment").click()
    editor = page.get_by_role("dialog", name="New Payment")
    editor.get_by_label("Identifier").fill(
        "00090000010000000000000000000026616700000009790"
    )
    editor.get_by_role("button", name="Check code").click()
    expect(editor.get_by_label("Payee name")).to_have_value("Embalagens Demo")
    editor.locator("#timing").select_option(label="Schedule Date")
    editor.locator("#settlement-date").fill("2026-12-24")
    editor.get_by_role("button", name="Save & review").click()
    draft = page.get_by_role("dialog", name="Payment draft")
    expect(draft.locator("#quote-date")).to_have_text("24/12/2026")
    draft.get_by_role("button", name="Continue to confirmation").click()
    _confirm_schedule(
        page.get_by_role("dialog", name="Confirmation Code"), "#mock-code"
    )
    row = page.get_by_role("row").filter(has_text="Embalagens Demo")
    expect(row).to_contain_text("Scheduled")
    row.get_by_role("button", name="View payment for Embalagens Demo").click()
    page.once("dialog", lambda prompt: prompt.accept())
    page.get_by_role("button", name="Cancel payment", exact=True).click()
    expect(row).to_contain_text("Canceled")

    site.now = site.now.replace(day=24, hour=8)
    run_due(db.info.dsn, clock=lambda: site.now)
    page.reload()
    expect(row).to_contain_text("Canceled")
    assert _postings(db) == []
