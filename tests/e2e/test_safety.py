from playwright.sync_api import expect

from payables import safety
from tests.stop_cases import inject


def test_only_admin_sees_the_read_only_stop_panel(site, db):
    page = site.page
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true; UPDATE companies SET ap_payment_execution_enabled=true"
    )
    db.commit()
    for role in ["operator", "approver"]:
        site.login(role)
        expect(page.get_by_text("Payment safety", exact=False)).to_have_count(0)
    site.login("admin")
    panel = page.locator("details.safety")
    expect(panel.locator("summary")).to_contain_text("Execution enabled")
    panel.locator("summary").click()
    expect(panel).to_contain_text("HOLD / HOLD")
    panel.locator("summary").click()
    inject(db, "utility", site.now)
    safety.evaluate(clock=lambda: site.now)
    panel.locator("summary").click()
    panel.get_by_role("link", name="Refresh").click()
    expect(panel.locator("summary")).to_contain_text("Execution paused")
    panel.locator("summary").click()
    expect(panel.get_by_role("alert")).to_contain_text("Stop evidence: utility")
    expect(panel).to_contain_text("ROLLBACK / ROLLBACK")
    expect(
        panel.get_by_text("Master verified off within 5 minutes").locator(
            "xpath=following-sibling::dd[1]"
        )
    ).to_have_text("Yes")
    expect(panel.get_by_role("button")).to_have_count(0)
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchall()


def test_admin_sees_recorded_rate_failure(site, db):
    db.execute(
        "UPDATE global_flags SET ap_payment_execution_enabled=true; UPDATE companies SET ap_payment_execution_enabled=true"
    )
    inject(db, "rate", site.now)
    safety.evaluate(clock=lambda: site.now)
    site.login("admin")
    panel = site.page.locator("details.safety")
    panel.locator("summary").click()
    expect(panel.get_by_role("alert")).to_contain_text("Stop evidence: rate.")
    expect(panel).to_contain_text("17 paid of 20")
    expect(panel).to_contain_text("85.00%")
    expect(panel).to_contain_text("This sample includes a rate incident")
    expect(panel).to_contain_text("ROLLBACK / ROLLBACK")
