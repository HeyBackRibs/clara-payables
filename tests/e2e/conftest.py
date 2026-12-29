from datetime import datetime
from threading import Thread

import pytest
from flask import request, request_started
from werkzeug.serving import make_server

from payables.app import _build_app, create_app
from payables.calendar import SP
from payables.safety_checks import checks
from payables.seed import seed


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as driver:
        chrome = driver.chromium.launch(channel="chrome")
        try:
            yield chrome
        finally:
            chrome.close()


class Site:
    def __init__(self, page):
        self.page = page
        self.now = datetime(2026, 12, 24, 12, tzinfo=SP)

    def login(self, role):
        page = self.page
        if not page.url.endswith("/login"):
            page.get_by_role("button", name="Sign out").click()
        page.locator('select[name="role"]').select_option(role)
        page.get_by_role("button", name="Sign in").click()
        page.wait_for_url("**/")


@pytest.fixture
def site(browser, database_url, db):
    seed(db)
    db.commit()
    app = create_app(database_url)
    with make_server("127.0.0.1", 0, app) as server:
        context = browser.new_context(
            base_url=f"http://127.0.0.1:{server.server_port}", timezone_id=SP.key
        )
        site = Site(context.new_page())
        errors = []
        site.page.on("pageerror", errors.append)
        site.page.set_default_timeout(5000)
        app.config["QUOTE_CLOCK"] = lambda: site.now
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            site.page.goto("/login")
            yield site
            assert not errors
        finally:
            context.close()
            server.shutdown()
            thread.join()


@pytest.fixture
def mobile_server(request, site, database_url):
    """Share only the disposable database and provider clock with the web operator."""
    app = _build_app(database_url, mobile=True)
    app.config["QUOTE_CLOCK"] = lambda: site.now
    with make_server("127.0.0.1", getattr(request, "param", 0), app) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield app, f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def execution_enabled(site, db):
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled = true")
    db.execute("UPDATE companies SET ap_payment_execution_enabled = true")
    db.commit()


@pytest.fixture
def registry_sends():
    sends = []

    def record(sender, **kwargs):
        if request.path == "/mock-registry/boletos/pay":
            sends.append(request.method)

    with request_started.connected_to(record):
        yield sends


@pytest.fixture
def stage_zero(site, db, registry_sends):
    def assert_flags_off():
        assert db.execute("""
            SELECT c.company_id, c.ap_payment_execution_enabled,
                   c.ap_scheduled_payments_enabled, c.ap_pix_rail_enabled,
                   g.ap_payment_execution_enabled, g.ap_scheduled_payments_enabled
            FROM companies c CROSS JOIN global_flags g
        """).fetchall() == [("clara-demo", False, False, False, False, False)]

    assert_flags_off()
    yield
    assert_flags_off()
    assert registry_sends == []
    assert not db.execute("""
        SELECT FROM ledger_entries WHERE entry_type <> 'FUNDING'
        UNION ALL SELECT FROM adapter_acceptance
        UNION ALL SELECT FROM reconciliation_logs
        UNION ALL SELECT FROM payments WHERE attempt_id IS NOT NULL OR dispatch_state IS NOT NULL
    """).fetchall()
    assert checks(db, site.now) == {
        "breaches": {},
        "incomplete": False,
        "duplicate_payout_count": 0,
        "utility_bill_leakage_count": 0,
        "batch_pix_count": 0,
        "unauthorized_count": 0,
        "cutoff_error_count": 0,
        "cutoff_rollover_accuracy_pct": "100.00",
        "ledger_delta_centavos": 0,
    }
