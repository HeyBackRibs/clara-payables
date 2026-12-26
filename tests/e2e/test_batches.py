from datetime import timedelta

import pytest
from playwright.sync_api import expect

from payables.recovery import sweep


def _enable_execution(db):
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.execute("UPDATE companies SET ap_payment_execution_enabled=true")


def _review_week(site):
    site.login("operator")
    page = site.page
    page.get_by_role("link", name="Weekly Payment Run").click()
    page.get_by_role("checkbox", name="Select all eligible boletos").check()
    expect(page.get_by_text("2 selected", exact=True)).to_be_visible()
    page.get_by_role("button", name="Review", exact=True).click()
    return page


def test_weekly_review_distinguishes_contract_and_applied_fines(site, db):
    db.execute("""UPDATE bills SET late_terms_verified=true, fine_ppm=20000, daily_interest_ppm=330
                  WHERE bill_id='bill-1';
                  UPDATE bills SET fine_centavos=123 WHERE bill_id='bill-2'""")
    db.commit()
    page = _review_week(site)
    paper = page.get_by_role("row").filter(has_text="Papelaria Demo")
    packaging = page.get_by_role("row").filter(has_text="Embalagens Demo")
    expect(paper.get_by_text("Contract fine: 2%", exact=True)).to_be_visible()
    expect(paper).to_contain_text("Fine R$ 2,00")
    expect(packaging).to_contain_text("Contract fine: R$ 1,23")
    expect(packaging).to_contain_text("Fine R$ 0,00")

    db.execute("""UPDATE bills SET fine_ppm=20001 WHERE bill_id='bill-1';
                  UPDATE bills SET late_terms_verified=true, fine_ppm=20000, daily_interest_ppm=330,
                    fine_centavos=196, daily_interest_centavos=3 WHERE bill_id='bill-2'""")
    db.commit()
    page.get_by_role("button", name="Review", exact=True).click()
    expect(paper.get_by_text("Contract fine: 2.0001%", exact=True)).to_be_visible()
    expect(paper).to_contain_text("Fine R$ 2,00")
    expect(packaging).to_contain_text("Contract fine: 2%")
    expect(packaging).to_contain_text("Fine R$ 0,00")


@pytest.mark.usefixtures("stage_zero")
def test_weekly_preview_with_execution_off_and_cutoff_rollover(site):
    site.now = site.now.replace(hour=17)
    page = _review_week(site)
    expect(page.get_by_text("Effective settlement date: 24/12/2026")).to_be_visible()
    paper = page.get_by_role("row").filter(has_text="Papelaria Demo")
    expect(paper).to_contain_text("R$ 102,10")
    expect(paper).to_contain_text("Fine R$ 2,00")
    expect(paper).to_contain_text("Interest R$ 0,09")
    expect(page.get_by_text("R$ 200,00", exact=True)).to_be_visible()
    submit = page.get_by_role("button", name="Submit Batch")
    expect(submit).to_be_disabled()

    site.now += timedelta(seconds=1)
    page.reload()
    expect(page.get_by_role("alert")).to_contain_text("out of date")
    expect(submit).to_be_hidden()
    page.get_by_role("button", name="Review", exact=True).click()
    expect(page.get_by_text("Effective settlement date: 28/12/2026")).to_be_visible()
    expect(paper).to_contain_text("R$ 102,22")
    expect(page.get_by_text("R$ 200,12", exact=True)).to_be_visible()
    expect(submit).to_be_disabled()


@pytest.mark.parametrize(
    "failure, message",
    [
        ("REGISTRY_TIMEOUT", "did not respond"),
        ("INVALID_PAYEE_DATA", "could not verify"),
    ],
)
def test_unavailable_quote_blocks_total_until_selection_reviewed_again(
    site, db, failure, message
):
    _enable_execution(db)
    db.execute(
        "INSERT INTO mock_quote_failures VALUES ('clara-demo', 'bill-2', %s)",
        (failure,),
    )
    db.commit()
    page = _review_week(site)
    expect(page.get_by_text("Review incomplete")).to_be_visible()
    expect(page.get_by_role("row").filter(has_text="Embalagens Demo")).to_contain_text(
        message
    )
    expect(page.get_by_text("R$ 102,10", exact=True)).to_be_visible()
    expect(page.get_by_text("Total R$")).to_have_count(0)
    expect(page.get_by_role("button", name="Submit Batch")).to_be_hidden()
    page.get_by_role("checkbox", name="Embalagens Demo").uncheck()
    expect(page.get_by_text("R$ 102,10", exact=True)).to_be_hidden()
    page.get_by_role("button", name="Review", exact=True).click()
    expect(page.get_by_text("Total R$ 102,10")).to_be_visible()
    expect(page.get_by_role("button", name="Submit Batch")).to_be_enabled()


def _confirm(dialog):
    code = dialog.get_by_label("5-digit code")
    expect(code).to_be_editable()
    code.fill(dialog.locator("#batch-mock-code").inner_text())
    dialog.get_by_role("button", name="Confirm", exact=True).click()


def _submit(site, db, outcome):
    _enable_execution(db)
    db.execute(
        "INSERT INTO mock_payment_outcomes VALUES ('clara-demo', 'bill-1', %s)",
        (outcome,),
    )
    db.commit()
    page = _review_week(site)
    page.get_by_role("button", name="Submit Batch").click()
    dialog = page.get_by_role("dialog", name="Payment batch")
    expect(dialog.get_by_text("Batch total", exact=True)).to_be_visible()
    expect(dialog.get_by_text("R$ 200,00", exact=True)).to_be_visible()
    _confirm(dialog)
    return dialog


def _balance(page, amount):
    page.get_by_role("button", name="Show amounts").click()
    balance = page.locator("dl > div").filter(has_text="Balance")
    expect(balance.get_by_text(amount, exact=True)).to_be_visible()


def _results(dialog, status, paper, paid):
    expect(dialog.get_by_role("heading", name=status, exact=True)).to_be_visible()
    for label, amount in [
        ("Approved total", "R$ 200,00"),
        ("Paid before reversals", paid),
    ]:
        term = dialog.get_by_text(label, exact=True)
        expect(term.locator("xpath=following-sibling::dd[1]")).to_have_text(amount)
    for payee, result in [("Papelaria Demo", paper), ("Embalagens Demo", "Paid")]:
        item = dialog.get_by_role("listitem").filter(has_text=payee)
        expect(item.get_by_text(result, exact=True)).to_be_visible()


def test_approver_release_then_late_settlement_with_execution_off(site, db):
    dialog = _submit(site, db, "REGISTRY_TIMEOUT")
    page = site.page
    expect(dialog.get_by_role("heading", name="Pending approval")).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    _balance(page, "R$ 200,00")

    site.login("approver")
    page.get_by_role("button", name="Pending Approval").click()
    member = page.get_by_role("button", name="View batch for Papelaria Demo")
    member.click()
    dialog.get_by_role("button", name="Approve batch").click()
    _confirm(dialog)
    _results(dialog, "Processing", "Processing", "R$ 97,90")
    dialog.get_by_role("button", name="Close").click()
    page.wait_for_url("**/?tab=overview")
    _balance(page, "R$ 0,00")

    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    db.execute("UPDATE companies SET ap_payment_execution_enabled=false")
    db.execute("""INSERT INTO mock_payment_updates (idempotency_key, outcome)
                  SELECT idempotency_key, 'PAID' FROM payments WHERE bill_id='bill-1'""")
    db.commit()
    site.now += timedelta(minutes=10)
    for _ in range(2):
        sweep(db.info.dsn, clock=lambda: site.now)
    page.reload()
    _balance(page, "R$ 0,00")
    member.click()
    _results(dialog, "Settled", "Paid", "R$ 200,00")
    _assert_single_debits(db)


def _assert_single_debits(db):
    debits = db.execute("""
        SELECT p.bill_id, l.amount_centavos FROM ledger_entries l
        JOIN payments p USING (company_id, payment_id)
        WHERE l.entry_type='DEBIT' ORDER BY p.bill_id
    """).fetchall()
    assert debits == [("bill-1", 10210), ("bill-2", 9790)]


def test_automatic_approval_releases_only_refused_members_funds(site, db):
    db.execute("UPDATE companies SET approval_rule='none', approver_user_id=NULL")
    db.commit()
    dialog = _submit(site, db, "INVALID_PAYEE_DATA")
    expect(dialog.get_by_role("heading", name="Partially settled")).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    page = site.page
    _balance(page, "R$ 102,10")
    page.get_by_role("button", name="View batch for Embalagens Demo").click()
    _results(dialog, "Partially settled", "Failed · Invalid payee data", "R$ 97,90")

    db.execute("DELETE FROM mock_payment_outcomes WHERE bill_id='bill-1'")
    db.execute(
        "UPDATE companies SET approval_rule='one_approver', approver_user_id='demo-002'"
    )
    db.commit()
    site.now += timedelta(minutes=1)
    dialog.get_by_role("button", name="Retry Failed Items").click()
    page.wait_for_url("**/weekly?week_start=2026-12-21")
    expect(page.get_by_text("1 selected", exact=True)).to_be_visible()
    expect(page.get_by_role("checkbox", name="Papelaria Demo")).to_be_checked()
    expect(page.get_by_text("Total R$ 102,10")).to_be_visible()
    assert db.execute(
        "SELECT bill_id, quote_centavos FROM registry_quotes WHERE quoted_at_sp >= %s",
        (site.now,),
    ).fetchall() == [("bill-1", 10210)]

    page.get_by_role("button", name="Submit Batch").click()
    expect(dialog.get_by_text("approver@clara.test", exact=True)).to_be_visible()
    _confirm(dialog)
    expect(dialog.get_by_role("heading", name="Pending approval")).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    page.wait_for_url("**/?tab=pending")
    _balance(page, "R$ 102,10")

    site.login("approver")
    page.get_by_role("button", name="Pending Approval").click()
    page.get_by_role("button", name="View batch for Papelaria Demo").click()
    dialog.get_by_role("button", name="Approve batch").click()
    _confirm(dialog)
    expect(dialog.get_by_role("heading", name="Settled", exact=True)).to_be_visible()
    expect(dialog.get_by_role("listitem")).to_have_count(1)
    expect(dialog.get_by_role("listitem")).to_contain_text("Papelaria Demo")
    dialog.get_by_role("button", name="Close").click()
    page.wait_for_url("**/?tab=overview")
    _balance(page, "R$ 0,00")
    _assert_single_debits(db)
