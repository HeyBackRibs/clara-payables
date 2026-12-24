from datetime import datetime
from threading import Thread

import pytest
from werkzeug.serving import make_server

from payables.app import create_app
from payables.calendar import SP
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
