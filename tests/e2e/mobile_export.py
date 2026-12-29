import os
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

from playwright.sync_api import expect

from payables.calendar import SP
from tests.e2e.test_batches import _assert_single_debits, _submit


@contextmanager
def _phone(browser, mobile_server, width, role):
    _, origin = mobile_server
    root = Path(os.environ["MOBILE_WEB_EXPORT"]).resolve(strict=True)

    def serve(route):
        url = route.request.url
        if not url.startswith(origin + "/"):
            return route.abort()
        path = urlsplit(url).path
        if path.startswith("/api/demo/v1/"):
            return route.continue_()
        asset = (root / unquote(path[1:] or "index.html")).resolve()
        if not asset.is_relative_to(root) or not asset.is_file():
            return route.fulfill(status=404)
        route.fulfill(path=asset)

    with browser.new_context(
        base_url=origin,
        viewport={"width": width, "height": 740},
        timezone_id=SP.key,
        service_workers="block",
    ) as context:
        context.route("**/*", serve)
        page = context.new_page()
        errors = []
        page.on("pageerror", errors.append)
        page.set_default_timeout(5000)
        page.goto("/")
        page.get_by_role("button", name=role, exact=True).click()
        page.get_by_test_id("submit-sign-in").click()
        expect(page.get_by_text("Atlas Comércio", exact=True)).to_be_visible()
        yield page
        assert not errors


def _fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_web_submission_mobile_approval_recovery(
    site, mobile_server, browser, db, registry_sends
):
    dialog = _submit(site, db, "PAID")
    expect(dialog.get_by_role("heading", name="Pending approval")).to_be_visible()
    (batch_id,) = db.execute("SELECT batch_id FROM payment_batches").fetchone()
    reference = f"Batch ID: {batch_id}"
    detail = f"/api/demo/v1/batches/{batch_id}"
    confirmations = []
    lost_read = []

    def interrupt(route):
        request = route.request
        if request.method == "POST" and request.url.endswith("/confirm"):
            confirmations.append(request.post_data_json["action"])
            # Let the real server commit before dropping the response.
            assert route.fetch(max_redirects=0).ok
            return route.abort()
        if request.method == "GET" and confirmations and not lost_read:
            lost_read.append(request.url)
            return route.abort()
        route.continue_()

    with _phone(browser, mobile_server, 320, "Approver") as page:
        page.route(
            re.compile(re.escape(mobile_server[1] + detail) + r"(?:/confirm)?$"),
            interrupt,
        )
        expect(page.get_by_test_id("nav-Weekly")).to_have_count(0)
        page.get_by_test_id("nav-Tasks").click()
        task = page.get_by_test_id(f"task-batch-{batch_id}")
        expect(task).to_have_accessible_name(
            re.compile(r"Batch · 2 boletos, .*Amount hidden$")
        )
        expect(task).not_to_contain_text("R$")
        expect(task).to_contain_text(reference)
        _fits(page)
        page.get_by_role("button", name="Show amounts").click()
        expect(task).to_contain_text("R$ 200,00")
        task.click()
        expect(page.get_by_text("Batch review", exact=True)).to_be_visible()
        expect(page.get_by_text(reference, exact=True)).to_be_visible()
        for amount in ["100,01", "2,00", "0,09", "102,10", "97,90", "200,00"]:
            expect(page.get_by_text(f"R$ {amount}", exact=True).first).to_be_visible()
        expect(page.get_by_role("button", name="Cancel batch")).to_have_count(0)
        _fits(page)
        approve = page.get_by_role("button", name="Approve batch")
        reject = page.get_by_role("button", name="Reject")
        expect(reject).to_be_enabled()
        approve.click()
        confirm = page.get_by_role("button", name="Confirm", exact=True)
        expect(confirm).to_be_disabled()
        page.get_by_role("button", name="Use mock code").click()
        expect(confirm).to_be_enabled()
        assert not confirmations and not registry_sends
        _fits(page)
        confirm.click()
        expect(page.get_by_text("Status unknown", exact=True)).to_be_visible()
        assert lost_read == [mobile_server[1] + detail]
        for control in (
            approve,
            reject,
            confirm,
            page.get_by_text("Settled", exact=True),
        ):
            expect(control).to_have_count(0)

        page.reload()
        page.get_by_test_id("nav-Tasks").click()
        page.get_by_role("button", name="Recover decision").click()
        expect(page.get_by_text("Settled", exact=True)).to_be_visible()
        expect(page.get_by_text(reference, exact=True)).to_be_visible()
        expect(page.get_by_text("Paid before reversals: R$ 200,00")).to_be_visible()
        expect(page.get_by_text("Paid", exact=True)).to_have_count(2)
        expect(approve).to_have_count(0)
        expect(reject).to_have_count(0)
        _fits(page)
        page.get_by_role("button", name="Done").click()
        expect(page.get_by_text("No pending tasks.")).to_be_visible()
        expect(page.get_by_role("button", name="Recover decision")).to_have_count(0)
    assert confirmations == ["approve"]
    assert registry_sends == ["POST", "POST"]
    _assert_single_debits(db)


def test_mobile_manual_barcode_lookup(browser, mobile_server, registry_sends):
    with _phone(browser, mobile_server, 414, "Operator") as page:
        expect(page.get_by_test_id("nav-Tasks")).to_have_count(0)
        page.get_by_test_id("nav-Payments").click()
        page.get_by_role("button", name="New payment").click()
        code = page.get_by_test_id("boleto-code")
        check = page.get_by_role("button", name="Check code")
        lookups = []

        def record(request):
            if request.url.endswith("/lookup"):
                lookups.append(request.post_data_json)

        page.on("request", record)
        code.fill("80191000000000000000000300000000000000000000")
        check.click()
        expect(page.get_by_role("alert")).to_contain_text("Invalid boleto barcode")
        expect(page.get_by_role("button", name="Save & review")).to_have_count(0)
        assert not lookups
        code.fill("00096166700000100010000000000000000000000001")
        check.click()
        line = "00090000010000000000000000000018616670000010001"
        expect(code).to_have_value(line)
        assert lookups == [{"payment_code": line}]
        expect(page.get_by_text("Papelaria Demo", exact=True)).to_be_visible()
        expect(page.get_by_text("Principal · R$ 100,01")).to_be_visible()
        _fits(page)
        page.get_by_role("button", name="Discard draft").click()
        expect(page.get_by_test_id("payment-search")).to_be_visible()
    assert not registry_sends
