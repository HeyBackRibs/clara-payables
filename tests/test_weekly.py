import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from threading import Barrier
from uuid import uuid4

import pytest
from flask import template_rendered
from flask.testing import FlaskClient
from psycopg import Connection

from payables.app import create_app
from payables.seed import DEMO_USERS, seed
from payables.weekly import reviewed_terms

WEEK = "2026-12-21"
PAGE = f"/weekly?week_start={WEEK}"
REVIEW = "/weekly/review"
CSRF = {"csrf_token": "private-weekly-token"}
CODE = "00090000010000000000000000000018616670000010001"


def test_review_binding_requires_all_quotes_and_distinguishes_equal_totals():
    day = date(2026, 12, 24)
    first = {
        "bill_id": "a",
        "payee_document": "1",
        "principal_centavos": 10001,
        "due_date": "2026-12-21",
        "effective_due_date": "2026-12-21",
        "pricing_version": 2,
        "nominal_fine_centavos": 200,
        "fine_ppm": None,
        "daily_interest_ppm": None,
        "fine_centavos": 200,
        "daily_interest_centavos": 3,
        "interest_centavos": 9,
        "quote_centavos": 10210,
    }
    second = {**first, "bill_id": "b", "payee_document": "2"}
    total, digest = reviewed_terms([first, second], day)
    assert total == 20420 and digest
    assert reviewed_terms([second, first], day) == (total, digest)
    for change in (
        {"bill_id": "c"},
        {"payee_document": "3"},
        {"pricing_version": None},
        {"effective_due_date": "2026-12-22"},
        {"fine_ppm": 20000, "daily_interest_ppm": 330},
        {"nominal_fine_centavos": 201},
        {"fine_centavos": 197, "daily_interest_centavos": 4, "interest_centavos": 12},
    ):
        assert reviewed_terms([first, {**second, **change}], day)[1] != digest
    assert reviewed_terms([first, {"error": "REGISTRY_TIMEOUT"}], day) == (None, None)
    assert reviewed_terms([first, {**second, "quote_centavos": 2**63 - 1}], day) == (
        None,
        None,
    )


def _sign_in(client: FlaskClient, role: str = "operator") -> None:
    user_id, email = DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(
            company_id="clara-demo", user_id=user_id, email=email, role=role, **CSRF
        )


@pytest.fixture
def client(db: Connection, database_url: str):
    seed(db)
    db.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled = true;
        UPDATE companies SET ap_payment_execution_enabled = true, ap_pix_rail_enabled = true;
    """)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    app.config["QUOTE_CLOCK"] = lambda: datetime(2026, 12, 24, 20, tzinfo=UTC)
    client = app.test_client()
    _sign_in(client)
    yield client
    assert db.execute(
        "SELECT entry_type, amount_centavos FROM ledger_entries"
    ).fetchall() == [("FUNDING", 20000)]
    assert not db.execute("""
        SELECT 1 FROM payment_batches WHERE status NOT IN ('DRAFT', 'CANCELED')
          OR submitted_at_sp IS NOT NULL OR approved_at_sp IS NOT NULL
          OR authorized_terms_hash IS NOT NULL OR dispatched_at_sp IS NOT NULL
        UNION ALL SELECT 1 FROM payments WHERE status <> 'DRAFT' OR batch_id IS NOT NULL
          OR submitted_at_sp IS NOT NULL OR attempted_at_sp IS NOT NULL
          OR attempt_id IS NOT NULL OR dispatch_state IS NOT NULL
        UNION ALL SELECT 1 FROM payment_otp UNION ALL SELECT 1 FROM adapter_acceptance
        UNION ALL SELECT 1 FROM reconciliation_logs
        UNION ALL SELECT 1 FROM outbox_events WHERE event_name IN
          ('ap_payment_submitted', 'ap_batch_approved', 'ap_batch_dispatched')
    """).fetchone()
    for (row,) in db.execute("""
        SELECT row_to_json(a)::text FROM boundary_audit_logs a
        UNION ALL SELECT row_to_json(e)::text FROM outbox_events e
    """):
        for private in (CODE, CSRF["csrf_token"], "private supplies", "Papelaria Demo"):
            assert private not in row


def _form(**fields) -> dict:
    return {
        **CSRF,
        "week_start": WEEK,
        "requested_date": "2026-12-24",
        "request_id": str(uuid4()),
        "bill_id": ["bill-1", "bill-2"],
        **fields,
    }


def _field(html: str, name: str) -> str:
    match = re.search(
        rf"""<input\b(?=[^>]*name=["']{name}["'])[^>]*value=["']([^"']+)["']""", html
    )
    assert match, name
    return match[1]


def _review(client: FlaskClient, form: dict) -> str:
    response = client.post(REVIEW, data=form)
    assert (response.status_code, response.location) == (303, PAGE)
    page = client.get(response.location)
    assert page.status_code == 200
    return page.text


def _rejected_review(
    client: FlaskClient, form: dict, error: str, selected: set[str]
) -> str:
    rendered = {}

    def capture(sender, context, **extra):
        rendered.update(context)

    with template_rendered.connected_to(capture, client.application):
        response = client.post(REVIEW, data=form)
    assert response.status_code == 409 and error in response.text
    assert set(rendered["selected"]) == selected
    return response.text


@pytest.mark.preflight
@pytest.mark.parametrize("rule", ["one_approver", "none"])
def test_review_only_preserves_individual_draft_and_records_each_quote(
    client: FlaskClient, db: Connection, rule: str
) -> None:
    if rule == "none":
        _sign_in(client, "admin")
        assert (
            client.post(
                "/approval-settings", data={**CSRF, "approval_rule": rule}
            ).status_code
            == 200
        )
        _sign_in(client)
    draft = client.post("/drafts", data=CSRF).json["draft_id"]
    form = {**CSRF, "payment_code": CODE, "expense_details": "private supplies"}
    assert client.post(f"/drafts/{draft}/lookup", data=form).status_code == 200
    payment = client.post(f"/drafts/{draft}/save", data=form).json["payment_id"]

    page = client.get("/weekly?week_start=2026-12-27")
    assert page.status_code == 200 and "Weekly Payment Run" in page.text
    assert "Papelaria Demo" in page.text and "Embalagens Demo" in page.text
    assert "Papelaria Demo" not in client.get("/weekly?week_start=2026-12-28").text
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()
    html = _review(client, _form(request_id=_field(page.text, "request_id")))
    assert "R$ 102,10" in html and "R$ 97,90" in html and "R$ 200,00" in html
    batch = _field(html, "prior_batch_id")
    assert db.execute("""
        SELECT batch_id, status, requester_user_id, item_count, total_centavos,
               reviewed_terms_hash IS NOT NULL FROM payment_batches
    """).fetchall() == [(batch, "DRAFT", "demo-001", 2, 20000, True)]
    assert db.execute("""
        SELECT draft_id, payment_id, status, expense_details FROM payment_drafts
    """).fetchall() == [(draft, payment, "DRAFT", "private supplies")]
    assert db.execute(
        "SELECT payment_id, amount_centavos FROM payments"
    ).fetchall() == [(payment, 10001)]
    assert db.execute(
        """
        SELECT q.bill_id, q.quote_centavos, q.payment_id, e.payload->>'bill_id'
        FROM registry_quotes q JOIN boundary_audit_logs a USING (company_id, batch_id)
        JOIN outbox_events e USING (company_id, batch_id)
        WHERE a.audit_id = q.quote_id::text AND a.action = 'quote' AND a.accepted
          AND a.calendar_version IS NOT NULL AND a.ap_payment_execution_enabled
          AND e.event_name = 'ap_registry_quote_fetched'
          AND e.payload->>'cost_event_id' = q.quote_id::text AND q.batch_id = %s
        ORDER BY q.bill_id
    """,
        (batch,),
    ).fetchall() == [
        ("bill-1", 10210, None, "bill-1"),
        ("bill-2", 9790, None, "bill-2"),
    ]
    assert db.execute("""
        SELECT batch_id, business_key, payload FROM outbox_events WHERE event_name = 'ap_batch_created'
    """).fetchall() == [
        (
            batch,
            f"clara-demo:{batch}",
            {
                "batch_id": batch,
                "week_start": WEEK,
                "item_count": 2,
                "requested_date": "2026-12-24",
            },
        )
    ]


@pytest.mark.parametrize(
    ("error", "message"),
    [
        ("ALREADY_PAID_ELSEWHERE", "paid at another bank"),
        ("REGISTRY_TIMEOUT", "did not respond"),
    ],
)
def test_partial_review_requires_fresh_quotes_after_removal_or_recovery(
    client: FlaskClient, db: Connection, error: str, message: str
) -> None:
    db.execute(
        """INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
                  VALUES ('clara-demo', 'bill-2', %s)""",
        (error,),
    )
    db.commit()
    original = _form()
    html = _review(client, original)
    prior = _field(html, "prior_batch_id")
    for page in (html, _review(client, original)):
        assert _field(page, "prior_batch_id") == prior
        assert "Review incomplete" in page and "Total" not in page
        assert "R$ 102,10" in page
        assert "Fine R$ 2,00" in page and "Interest R$ 0,09" in page
        assert message in page
    assert db.execute("""
        SELECT status, total_centavos, reviewed_terms_hash FROM payment_batches
    """).fetchall() == [("DRAFT", None, None)]
    assert db.execute("""
        SELECT q.bill_id, q.quote_centavos, a.accepted, a.rejection_code
        FROM registry_quotes q JOIN boundary_audit_logs a ON a.audit_id = q.quote_id::text
        WHERE q.batch_id = a.batch_id ORDER BY q.bill_id
    """).fetchall() == [("bill-1", 10210, True, None), ("bill-2", None, False, error)]
    assert db.execute("""
        SELECT payload->>'bill_id' FROM outbox_events WHERE event_name = 'ap_registry_quote_fetched'
    """).fetchall() == [("bill-1",)]
    db.execute("DELETE FROM mock_quote_failures")
    db.commit()
    form = _form(prior_batch_id=prior, request_id=_field(html, "request_id"))
    if error == "ALREADY_PAID_ELSEWHERE":
        _rejected_review(client, form, "BILL_UNAVAILABLE", {"bill-1"})
        form = _form(prior_batch_id=prior, bill_id=["bill-1"])
    assert not db.execute(
        "SELECT 1 FROM payment_batches WHERE total_centavos IS NOT NULL"
    ).fetchone()
    current = _field(_review(client, form), "prior_batch_id")
    assert current != prior
    assert db.execute("""
        SELECT b.batch_id, b.status, b.total_centavos, b.reviewed_terms_hash IS NOT NULL,
               array_agg(q.bill_id ORDER BY q.bill_id)
        FROM payment_batches b JOIN registry_quotes q USING (company_id, batch_id)
        GROUP BY b.company_id, b.batch_id ORDER BY b.status
    """).fetchall() == [
        (prior, "CANCELED", None, False, ["bill-1", "bill-2"]),
        (
            current,
            "DRAFT",
            10210 if error == "ALREADY_PAID_ELSEWHERE" else 20000,
            True,
            form["bill_id"],
        ),
    ]


def test_external_settlement_invalidates_successful_review_and_replay(
    client: FlaskClient, db: Connection
) -> None:
    form = _form()
    assert "R$ 200,00" in _review(client, form)
    db.execute("""INSERT INTO bill_external_settlements
        VALUES ('s', 'clara-demo', 'bill-2', 'other_bank', 'registry_quote', now(), now())""")
    db.commit()
    denied = _rejected_review(client, form, "STALE_REVIEW", {"bill-1"})
    stale = client.get(PAGE)
    assert stale.status_code == 200 and "out of date" in stale.text
    for page in (denied, stale.text):
        assert "R$ 200,00" not in page and "Review saved" not in page
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (2,)
    assert db.execute("""
        SELECT accepted, rejection_code FROM boundary_audit_logs
        WHERE action = 'batch_review' ORDER BY accepted
    """).fetchall() == [(False, "STALE_REVIEW"), (True, None)]


def test_concurrent_replay_conflicting_reuse_and_stale_page(
    client: FlaskClient, db: Connection
) -> None:
    form = _form()
    start = Barrier(2, timeout=5)

    def review(reverse: bool):
        browser = client.application.test_client()
        _sign_in(browser)
        bills = form["bill_id"]
        start.wait()
        return browser.post(
            REVIEW, data={**form, "bill_id": bills[::-1] if reverse else bills}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(review, [False, True])) == [303, 303]
    for change, error in (
        ({"bill_id": ["bill-1"]}, "IDEMPOTENCY_PAYLOAD_CONFLICT"),
        ({"requested_date": "2026-12-25"}, "IDEMPOTENCY_PAYLOAD_CONFLICT"),
    ):
        response = client.post(REVIEW, data={**form, **change})
        assert response.status_code == 409 and error in response.text
    _rejected_review(
        client, _form(bill_id=["bill-1"]), "STALE_REVIEW", {"bill-1", "bill-2"}
    )
    assert db.execute("SELECT status FROM payment_batches").fetchall() == [("DRAFT",)]
    assert db.execute(
        "SELECT bill_id FROM registry_quotes ORDER BY bill_id"
    ).fetchall() == [("bill-1",), ("bill-2",)]
    assert not db.execute("SELECT 1 FROM payments").fetchone()


@pytest.mark.parametrize("saved", [False, True])
def test_review_errors_preserve_only_eligible_edits(
    client: FlaskClient, db: Connection, saved: bool
) -> None:
    prior = _field(_review(client, _form()), "prior_batch_id") if saved else ""
    db.execute("DELETE FROM provider_calendar WHERE business_date = '2026-12-26'")
    db.commit()
    form = _form(prior_batch_id=prior, requested_date="2026-12-26", bill_id=["bill-2"])
    html = _rejected_review(client, form, "CALENDAR_UNAVAILABLE", {"bill-2"})
    assert _field(html, "requested_date") == form["requested_date"]
    assert "R$ 200,00" not in html
    unavailable = _form(prior_batch_id=prior, bill_id=["bill-2", "missing"])
    _rejected_review(client, unavailable, "BILL_UNAVAILABLE", {"bill-2"})
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (
        2 if saved else 0,
    )


def test_calendar_gap_preserves_review_then_reprices_after_cutoff(
    client: FlaskClient, db: Connection
) -> None:
    prior = _field(_review(client, _form()), "prior_batch_id")
    client.application.config["QUOTE_CLOCK"] = lambda: datetime(
        2026, 12, 24, 20, 0, 1, tzinfo=UTC
    )
    db.execute("""CREATE TEMP TABLE missing AS SELECT * FROM provider_calendar WHERE business_date = '2026-12-26';
                  DELETE FROM provider_calendar WHERE business_date = '2026-12-26'""")
    db.commit()
    response = client.post(REVIEW, data=_form(prior_batch_id=prior))
    assert response.status_code == 409 and "CALENDAR_UNAVAILABLE" in response.text
    assert db.execute("SELECT batch_id, status FROM payment_batches").fetchall() == [
        (prior, "DRAFT")
    ]
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (2,)
    db.execute("INSERT INTO provider_calendar SELECT * FROM missing")
    db.commit()
    html = _review(client, _form(prior_batch_id=prior))
    assert "R$ 102,22" in html
    assert db.execute("""
        SELECT status, effective_settlement_date::text, total_centavos FROM payment_batches ORDER BY status
    """).fetchall() == [
        ("CANCELED", "2026-12-24", 20000),
        ("DRAFT", "2026-12-28", 20012),
    ]
    assert db.execute(
        "SELECT count(DISTINCT reviewed_terms_hash) FROM payment_batches"
    ).fetchone() == (2,)


def test_changed_live_terms_require_review_even_at_the_same_total(client, db):
    original = _review(client, _form())
    batch = _field(original, "prior_batch_id")
    db.execute(
        "UPDATE bills SET fine_centavos=197, daily_interest_centavos=4 WHERE bill_id='bill-1'"
    )
    db.commit()
    stale = client.get(PAGE)
    assert "out of date" in stale.text and "R$ 200,00" not in stale.text
    assert db.execute("SELECT count(*) FROM registry_quotes").fetchone() == (2,)
    refreshed = _review(client, _form(prior_batch_id=batch))
    assert (
        "R$ 200,00" in refreshed and "R$ 1,97" in refreshed and "R$ 0,12" in refreshed
    )
    assert db.execute(
        "SELECT count(DISTINCT reviewed_terms_hash) FROM payment_batches"
    ).fetchone() == (2,)


def test_live_operator_and_csrf_required(client: FlaskClient, db: Connection) -> None:
    anonymous = client.application.test_client()
    assert anonymous.post(REVIEW, data=_form()).status_code == 403
    for role in ("admin", "approver"):
        _sign_in(client, role)
        assert client.get(PAGE).status_code == 403
        assert client.post(REVIEW, data=_form()).status_code == 403
    with client.session_transaction() as session:
        session["role"] = "operator"
    assert client.post(REVIEW, data=_form()).status_code == 403
    _sign_in(client)
    for override in ({"csrf_token": "wrong"}, {"company_id": "other"}):
        assert client.post(REVIEW, data=_form(**override)).status_code == 403
    db.execute("UPDATE users SET active = false WHERE role = 'operator'")
    db.commit()
    assert client.post(REVIEW, data=_form()).status_code == 403
    assert not db.execute(
        "SELECT 1 FROM payment_batches UNION ALL SELECT 1 FROM registry_quotes"
    ).fetchone()


def test_rejects_invalid_selection_and_foreign_bills_before_quoting(
    client: FlaskClient, db: Connection
) -> None:
    db.execute("""
        INSERT INTO companies (company_id, name, document_cnpj, segment, size, user_count,
            approval_rule, pays_by_file_other_bank, daily_limit_centavos, balance_centavos)
        SELECT 'foreign', 'Other company', '12345678000195', segment, size, 1,
            'none', false, daily_limit_centavos, 0 FROM companies WHERE company_id = 'clara-demo';
        INSERT INTO bills (company_id, bill_id, type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document, payee_name)
        SELECT 'foreign', 'foreign-bill', type, source, payment_code, canonical_payment_code,
            due_date, amount_centavos, fine_centavos, daily_interest_centavos, payee_document, 'Private Payee'
        FROM bills WHERE bill_id = 'bill-1'
    """)
    db.commit()
    for fields, status, error in (
        ({"bill_id": []}, 400, "NO_BILLS_SELECTED"),
        ({"bill_id": ["bill-1", "bill-1"]}, 400, "DUPLICATE_BILL"),
        ({"week_start": "2026-12-22"}, 400, "INVALID_WEEK"),
        ({"requested_date": "2026-12-23"}, 400, "INVALID_SETTLEMENT_DATE"),
        ({"request_id": "bad"}, 400, "INVALID_FORM"),
        ({"total_centavos": "1"}, 400, "INVALID_FORM"),
        ({"rail": "pix"}, 400, "PIX_RAIL_DISABLED"),
        ({"rail": "utility_bill"}, 400, "UNSUPPORTED_UTILITY_BILL"),
        ({"canonical_payment_code": "8" * 48}, 400, "UNSUPPORTED_UTILITY_BILL"),
        ({"week_start": "2026-12-28"}, 409, "BILL_UNAVAILABLE"),
        ({"bill_id": ["bill-1", "foreign-bill"]}, 409, "BILL_UNAVAILABLE"),
    ):
        response = client.post(REVIEW, data=_form(**fields))
        assert response.status_code == status and error in response.text
        assert "Private Payee" not in response.text
    assert not db.execute(
        "SELECT 1 FROM payment_batches UNION ALL SELECT 1 FROM registry_quotes"
    ).fetchone()
