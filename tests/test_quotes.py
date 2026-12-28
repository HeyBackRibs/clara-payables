from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Barrier

import pytest
from flask.testing import FlaskClient
from psycopg import Connection
from psycopg.errors import CheckViolation, LockNotAvailable

from payables.app import create_app
from payables.db import connect
from payables.seed import DEMO_USERS, seed

QUOTE = "/mock-registry/boletos/quote"
CSRF = {"csrf_token": "private-quote-token"}
CODE = "00090000010000000000000000000018616670000010001"
OTHER = "00090000010000000000000000000026616700000009790"
NOW = {**CSRF, "canonical_payment_code": CODE, "timing": "now"}
PIX_KEY = "private@pix.test"


def _sign_in(client: FlaskClient, role: str) -> None:
    user_id, email = DEMO_USERS[role]
    with client.session_transaction() as session:
        session.update(
            company_id="clara-demo", user_id=user_id, email=email, role=role, **CSRF
        )


@pytest.fixture
def client(db: Connection, database_url: str) -> FlaskClient:
    seed(db)
    db.commit()
    app = create_app(database_url)
    app.testing = True
    # 20:00 UTC is exactly the seeded 17:00 São Paulo cutoff.
    app.config["QUOTE_CLOCK"] = lambda: datetime(2026, 12, 21, 20, tzinfo=UTC)
    client = app.test_client()
    _sign_in(client, "operator")
    return client


@pytest.fixture
def saved(client: FlaskClient) -> dict:
    draft = client.post("/drafts", data=CSRF).json["draft_id"]
    form = {**CSRF, "payment_code": CODE, "expense_details": "private supplies"}
    assert client.post(f"/drafts/{draft}/lookup", data=form).status_code == 200
    response = client.post(f"/drafts/{draft}/save", data=form)
    assert response.status_code == 200
    return {"draft_id": draft, "payment_id": response.json["payment_id"]}


def _reject(client: FlaskClient, form: dict, status: int, error: str) -> None:
    response = client.post(QUOTE, data=form)
    assert response.status_code == status
    assert set(response.json) == {"error", "message"}
    assert response.json["error"] == error
    assert response.json["message"]


def _assert_review_only(db: Connection, status: str = "DRAFT") -> None:
    assert db.execute("""
        SELECT status, submitted_at_sp, approval_rule_snapshot, authorized_terms_hash,
               approved_at_sp, attempted_at_sp, attempt_id, dispatch_state
        FROM payments
    """).fetchall() == [(status, None, None, None, None, None, None, None)]
    assert db.execute("""
        SELECT entry_type, amount_centavos FROM ledger_entries
    """).fetchall() == [("FUNDING", 20000)]
    assert not db.execute("""
        SELECT 1 FROM adapter_acceptance UNION ALL SELECT 1 FROM reconciliation_logs
        UNION ALL SELECT 1 FROM outbox_events WHERE event_name = 'ap_payment_submitted'
    """).fetchone()
    evidence = db.execute("""
        SELECT row_to_json(a)::text FROM boundary_audit_logs a
        UNION ALL SELECT row_to_json(e)::text FROM outbox_events e
    """).fetchall()
    for (row,) in evidence:
        for private in (
            CODE,
            OTHER,
            CSRF["csrf_token"],
            "private supplies",
            "Papelaria Demo",
            "00000000000002",
            PIX_KEY,
            "private-rail",
        ):
            assert private not in row


def test_pay_now_requotes_without_overwriting_prior_terms(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    form = {**NOW, "draft_id": saved["draft_id"], "rail": "boleto"}
    expected = {}
    for day, late, fine, interest, total in (
        (21, 0, 0, 0, 10001),
        (24, 3, 200, 9, 10210),
    ):
        instant = datetime(2026, 12, day, 20, tzinfo=UTC)
        client.application.config["QUOTE_CLOCK"] = lambda instant=instant: instant
        date = f"2026-12-{day}"
        response = client.post(QUOTE, data=form)
        assert response.status_code == 200
        quote_id = response.json["quote_id"]
        assert quote_id not in expected
        assert response.json == {
            "quote_id": quote_id,
            "payment_id": saved["payment_id"],
            "bill_id": "bill-1",
            "payee_name": "Papelaria Demo",
            "payee_document": "00000000000002",
            "due_date": "2026-12-21",
            "effective_due_date": "2026-12-21",
            "requested_date": date,
            "settlement_date": date,
            "cutoff_rolled": False,
            "is_scheduled": False,
            "principal_centavos": "10001",
            "fine_centavos": str(fine),
            "daily_interest_centavos": "3",
            "nominal_fine_centavos": "200",
            "fine_ppm": None,
            "daily_interest_ppm": None,
            "pricing_version": 2,
            "days_late": late,
            "interest_days": late,
            "interest_centavos": str(interest),
            "quote_centavos": str(total),
        }
        expected[quote_id] = [date, fine, interest, total]
        form["canonical_payment_code"] = f"{CODE[:5]}.{CODE[5:10]} {CODE[10:]}"

    rows = db.execute("""
        SELECT quote_id::text, settlement_date::text, fine_centavos, interest_centavos, quote_centavos
        FROM registry_quotes WHERE requested_date = settlement_date AND NOT is_scheduled
          AND principal_centavos = 10001 AND rejection_code IS NULL AND quote_cogs_centavos IS NULL
          AND fine_ppm IS NULL AND daily_interest_ppm IS NULL AND nominal_fine_centavos = 200
          AND pricing_version = 2 AND charge_from = due_date
    """).fetchall()
    assert {key: terms for key, *terms in rows} == expected
    events = db.execute("""
        SELECT business_key, payload FROM outbox_events
        WHERE event_name = 'ap_registry_quote_fetched'
    """).fetchall()
    assert len(events) == len(expected)
    for key, payload in events:
        quote_id = payload["cost_event_id"]
        date, fine, interest, _ = expected[quote_id]
        assert key == f"clara-demo:{quote_id}"
        assert payload == {
            "draft_id": saved["draft_id"],
            "bill_id": "bill-1",
            "cost_event_id": quote_id,
            "requested_date": date,
            "effective_settlement_date": date,
            "cutoff_rolled": False,
            "principal_centavos": 10001,
            "fine_centavos": fine,
            "interest_centavos": interest,
            "quote_cogs_centavos": None,
        }
    for statement in (
        "UPDATE registry_quotes SET quoted_at_sp = CURRENT_TIMESTAMP",
        "DELETE FROM registry_quotes",
    ):
        with pytest.raises(CheckViolation), db.transaction():
            db.execute(statement)
    _assert_review_only(db)


@pytest.mark.preflight
def test_quote_holds_grace_calendar_through_insert_and_rechecks_equal_total(
    client: FlaskClient, db: Connection, saved: dict, wait_for_blocked
) -> None:
    client.application.config["QUOTE_CLOCK"] = lambda: datetime(
        2026, 12, 24, 15, tzinfo=UTC
    )
    form = {**NOW, "draft_id": saved["draft_id"]}
    close_due = """
        UPDATE provider_calendar SET is_business_day=false, business_open_time=NULL,
            business_close_time=NULL, boleto_cutoff_time=NULL WHERE business_date='2026-12-21'
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        with db.transaction():
            # Allow the pricing SELECT, but stop the INSERT before its grace trigger.
            db.execute("LOCK TABLE registry_quotes IN SHARE MODE")
            pending = pool.submit(client.post, QUOTE, data=form)
            pid = wait_for_blocked(pending, db.info.backend_pid)
            assert db.execute(
                """SELECT relation::regclass::text, mode, granted FROM pg_locks
                   WHERE pid=%s AND (
                       (relation='registry_quotes'::regclass AND NOT granted)
                       OR (relation='provider_calendar'::regclass AND mode='ShareLock'))
                   ORDER BY granted""",
                (pid,),
            ).fetchall() == [
                ("registry_quotes", "RowExclusiveLock", False),
                ("provider_calendar", "ShareLock", True),
            ]
            with pytest.raises(LockNotAvailable), db.transaction():
                db.execute("SET LOCAL lock_timeout = '100ms'")
                db.execute(close_due)
        first = pending.result(timeout=5)
    assert first.status_code == 200
    path = f"/payments/{saved['payment_id']}"
    challenge = client.post(
        f"{path}/code",
        data={**CSRF, "action": "submit", "quote_id": first.json["quote_id"]},
    )
    assert challenge.status_code == 200
    with db.transaction():
        db.execute(close_due)
    denied = client.post(
        f"{path}/confirm",
        data={
            **CSRF,
            "action": "submit",
            "challenge_id": challenge.json["challenge_id"],
            "code": challenge.json["mock_code"],
        },
    )
    assert (denied.status_code, denied.json["error"]) == (409, "TERMS_CHANGED")
    second = client.post(QUOTE, data=form)
    assert second.status_code == 200

    # Grace moved, but both late quotes accrue from the same printed date.
    for response, grace, late in ((first, "2026-12-21", 3), (second, "2026-12-22", 2)):
        quote = response.json
        assert (quote["effective_due_date"], quote["days_late"]) == (grace, late)
        assert (quote["interest_days"], quote["quote_centavos"]) == (3, "10210")
    assert db.execute(
        """SELECT CASE WHEN quote_id=%s THEN 'first' WHEN quote_id=%s THEN 'second'
                       ELSE 'recheck' END, charge_from::text, interest_centavos, quote_centavos
           FROM registry_quotes ORDER BY 1""",
        (first.json["quote_id"], second.json["quote_id"]),
    ).fetchall() == [
        ("first", "2026-12-21", 9, 10210),
        ("recheck", "2026-12-22", 9, 10210),
        ("second", "2026-12-22", 9, 10210),
    ]
    _assert_review_only(db)


@pytest.fixture(
    params=[
        ("00190000330000000000000000000000116710000010001", 25),
        ("00190000330000000000000000000000716720000010001", 26),
    ],
    ids=["holiday", "saturday"],
)
def closed_due(
    client: FlaskClient, db: Connection, request: pytest.FixtureRequest
) -> tuple[dict, int]:
    code, due = request.param
    db.execute(
        """INSERT INTO bills (company_id, bill_id, type, source, payment_code,
               canonical_payment_code, due_date, amount_centavos, fine_centavos,
               daily_interest_centavos, payee_name, payee_document, late_terms_verified)
           VALUES ('clara-demo', 'closed-due', 'boleto', 'typed', %s, %s, %s,
                   10001, 200, 3, 'Loja Demo', '00000000000004', true)""",
        (code, code, f"2026-12-{due}"),
    )
    db.commit()
    draft = client.post("/drafts", data=CSRF).json["draft_id"]
    for action in ("lookup", "save"):
        assert (
            client.post(
                f"/drafts/{draft}/{action}", data={**CSRF, "payment_code": code}
            ).status_code
            == 200
        )

    return {**NOW, "draft_id": draft, "canonical_payment_code": code}, due


def test_fixed_terms_accrue_from_printed_date_only_after_grace(
    client: FlaskClient, db: Connection, closed_due: tuple[dict, int]
) -> None:
    form, due = closed_due
    # The new due day is inclusive through the provider cutoff (20:00 UTC).
    for day, second, effective, late in (
        (due, 0, 28, 0),
        (28, 0, 28, 0),
        (28, 1, 29, 1),
        (29, 0, 29, 1),
    ):
        instant = datetime(2026, 12, day, 20, 0, second, tzinfo=UTC)
        client.application.config["QUOTE_CLOCK"] = lambda instant=instant: instant
        response = client.post(QUOTE, data=form)
        assert response.status_code == 200
        quote = response.json
        assert quote["due_date"] == f"2026-12-{due}"
        assert quote["requested_date"] == f"2026-12-{day}"
        assert quote["settlement_date"] == f"2026-12-{effective}"
        days = 29 - due if late else 0
        assert quote["effective_due_date"] == "2026-12-28"
        assert quote["days_late"] == late
        assert quote["interest_days"] == days
        assert quote["fine_ppm"] is quote["daily_interest_ppm"] is None
        assert quote["fine_centavos"] == ("200" if late else "0")
        assert quote["daily_interest_centavos"] == "3"
        assert quote["interest_centavos"] == str(3 * days)
        assert quote["quote_centavos"] == str(10201 + 3 * days if late else 10001)
    assert db.execute(
        "SELECT due_date::text FROM bills WHERE bill_id = 'closed-due'"
    ).fetchone() == (f"2026-12-{due}",)
    _assert_review_only(db)


def test_missing_due_calendar_day_blocks_until_repaired(
    client: FlaskClient, db: Connection, closed_due: tuple[dict, int]
) -> None:
    form, due = closed_due
    client.application.config["QUOTE_CLOCK"] = lambda: datetime(
        2026, 12, 29, 15, tzinfo=UTC
    )
    prior = client.post(QUOTE, data=form)
    assert prior.status_code == 200
    assert db.execute("SELECT review_quote_id::text FROM payments").fetchall() == [
        (prior.json["quote_id"],)
    ]
    missing = db.execute(
        "DELETE FROM provider_calendar WHERE business_date = '2026-12-27' RETURNING *"
    ).fetchone()
    db.commit()
    _reject(client, form, 409, "DUE_CALENDAR_UNAVAILABLE")
    assert db.execute("SELECT review_quote_id FROM payments").fetchall() == [(None,)]
    _assert_review_only(db)

    db.execute("INSERT INTO provider_calendar VALUES (%s,%s,%s,%s,%s,%s)", missing)
    db.commit()
    response = client.post(QUOTE, data=form)
    assert response.status_code == 200
    quote = response.json
    assert quote["due_date"] == f"2026-12-{due}"
    assert quote["quote_id"] != prior.json["quote_id"]
    assert quote["settlement_date"] == "2026-12-29"
    assert quote["days_late"] == 1
    assert quote["fine_centavos"] == "200"
    assert quote["interest_days"] == 29 - due
    assert quote["interest_centavos"] == str(3 * (29 - due))
    assert quote["quote_centavos"] == str(10201 + 3 * (29 - due))
    assert db.execute("SELECT review_quote_id::text FROM payments").fetchall() == [
        (quote["quote_id"],)
    ]
    _assert_review_only(db)


@pytest.mark.preflight
def test_rollover_reprices_after_cutoff_and_never_rounds_large_amounts(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    form = {**NOW, "draft_id": saved["draft_id"]}
    client.application.config["QUOTE_CLOCK"] = lambda: datetime(
        2026, 12, 18, 16, tzinfo=UTC
    )
    early = client.post(QUOTE, data=form).json
    assert (
        early["fine_centavos"],
        early["interest_centavos"],
        early["quote_centavos"],
    ) == ("0", "0", "10001")
    client.application.config["QUOTE_CLOCK"] = lambda: datetime(
        2026, 12, 23, 20, 0, 1, tzinfo=UTC
    )
    rolled = client.post(QUOTE, data=form).json
    assert (
        rolled["requested_date"],
        rolled["settlement_date"],
        rolled["quote_centavos"],
    ) == ("2026-12-23", "2026-12-24", "10210")
    db.execute(
        "UPDATE bills SET fine_centavos = 9007199254740993 WHERE bill_id = 'bill-1'"
    )
    db.commit()
    assert client.post(QUOTE, data=form).json["quote_centavos"] == "9007199254751003"
    db.execute(
        "UPDATE bills SET daily_interest_centavos = 9223372036854775807 WHERE bill_id = 'bill-1'"
    )
    db.commit()
    _reject(client, form, 409, "QUOTE_OUT_OF_RANGE")
    assert db.execute("""
        SELECT quote_centavos FROM registry_quotes WHERE rejection_code = 'QUOTE_OUT_OF_RANGE'
    """).fetchall() == [(None,)]
    _assert_review_only(db)


def test_client_cannot_override_registry_terms_or_decision_clock(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    response = client.post(
        QUOTE,
        data={
            **NOW,
            "draft_id": saved["draft_id"],
            "now": "2026-12-24T09:00:00-03:00",
            "requested_date": "2026-12-24",
            "bill_id": "bill-2",
            "quote_centavos": "1",
            "payee_document": "00000000000003",
            "rejection_code": "ALREADY_PAID_ELSEWHERE",
        },
    )
    assert response.status_code == 400
    assert response.json["error"] == "INVALID_FORM"
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()
    assert not db.execute("SELECT 1 FROM bill_external_settlements").fetchone()
    _assert_review_only(db)


@pytest.mark.preflight
def test_schedule_requires_both_flags_and_a_future_local_date(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    form = {
        **NOW,
        "draft_id": saved["draft_id"],
        "timing": "schedule",
        "settlement_date": "2026-12-25",
    }
    for master, company in ((True, False), (False, True), (True, True)):
        db.execute(
            "UPDATE global_flags SET ap_scheduled_payments_enabled = %s", (master,)
        )
        db.execute(
            "UPDATE companies SET ap_scheduled_payments_enabled = %s", (company,)
        )
        db.commit()
        page = client.get("/")
        assert page.status_code == 200
        assert (b"Schedule Date" in page.data) == (master and company)
        if not (master and company):
            _reject(client, form, 409, "SCHEDULING_DISABLED")
    for invalid in ("", "20261224", "2026-12-32", "2026-12-20", "2026-12-21"):
        _reject(
            client, {**form, "settlement_date": invalid}, 400, "INVALID_SETTLEMENT_DATE"
        )
    _reject(client, {**form, "timing": "now"}, 400, "INVALID_SETTLEMENT_DATE")
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()

    response = client.post(QUOTE, data=form)
    assert response.status_code == 200
    quote = response.json
    assert quote["is_scheduled"] is True
    assert quote["requested_date"] == "2026-12-25"
    assert quote["settlement_date"] == "2026-12-28"
    assert quote["cutoff_rolled"] is True
    assert quote["days_late"] == 7
    assert quote["quote_centavos"] == "10222"
    assert db.execute("""
        SELECT requested_date::text, effective_settlement_date::text, draft_id, payment_id,
               ap_scheduled_payments_enabled, ap_payment_execution_enabled, ap_pix_rail_enabled,
               calendar_version IS NOT NULL, rail_classification, rejection_code
        FROM boundary_audit_logs WHERE action = 'quote' AND boundary = 'validation' AND accepted
    """).fetchall() == [
        (
            "2026-12-25",
            "2026-12-28",
            saved["draft_id"],
            saved["payment_id"],
            True,
            False,
            False,
            True,
            "boleto",
            None,
        )
    ]
    assert db.execute("""
        SELECT count(*) FROM boundary_audit_logs WHERE action = 'quote' AND NOT accepted
          AND rejection_code = 'SCHEDULING_DISABLED' AND NOT ap_scheduled_payments_enabled
    """).fetchone() == (2,)
    assert db.execute("""
        SELECT payload->>'requested_date', payload->>'effective_settlement_date', payload->'cutoff_rolled'
        FROM outbox_events WHERE event_name = 'ap_registry_quote_fetched'
    """).fetchall() == [("2026-12-25", "2026-12-28", True)]
    _assert_review_only(db)


@pytest.mark.preflight
def test_january_schedule_quotes_updated_boleto_without_submitting(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled = true;
        UPDATE companies SET ap_scheduled_payments_enabled = true
    """)
    db.commit()
    form = {
        **NOW,
        "draft_id": saved["draft_id"],
        "timing": "schedule",
        "settlement_date": "2027-01-05",
    }
    response = client.post(QUOTE, data=form)
    assert response.status_code == 200
    quote = response.json
    assert quote["is_scheduled"] is True
    assert quote["requested_date"] == quote["settlement_date"] == "2027-01-05"
    assert quote["cutoff_rolled"] is False
    assert quote["days_late"] == quote["interest_days"] == 15
    assert quote["quote_centavos"] == "10246"
    assert db.execute(
        """
        SELECT principal_centavos, fine_centavos, interest_centavos, quote_centavos
        FROM registry_quotes WHERE quote_id = %s AND is_scheduled
          AND requested_date = settlement_date AND settlement_date = '2027-01-05'
        """,
        (quote["quote_id"],),
    ).fetchone() == (10001, 200, 45, 10246)
    _assert_review_only(db)


def test_scheduled_quote_rejects_pix_key_even_with_pix_flag_enabled(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    db.execute("""
        UPDATE global_flags SET ap_scheduled_payments_enabled = true;
        UPDATE companies SET ap_scheduled_payments_enabled = true, ap_pix_rail_enabled = true
    """)
    db.commit()
    form = {
        **NOW,
        "draft_id": saved["draft_id"],
        "timing": "schedule",
        "settlement_date": "2026-12-24",
    }
    rejected = client.post(QUOTE, data={**form, "pix_key": PIX_KEY})
    assert rejected.status_code == 400
    assert rejected.json["error"] == "PIX_RAIL_DISABLED"
    assert PIX_KEY not in rejected.get_data(as_text=True)
    assert db.execute("""
        SELECT draft_id, rail_classification, rejection_code, ap_pix_rail_enabled,
               ap_scheduled_payments_enabled
        FROM boundary_audit_logs
        WHERE action = 'quote' AND boundary = 'validation' AND NOT accepted
    """).fetchall() == [(saved["draft_id"], "pix", "PIX_RAIL_DISABLED", True, True)]
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()
    _assert_review_only(db)

    review = client.post(QUOTE, data=form)
    assert review.status_code == 200
    assert review.json["payment_id"] == saved["payment_id"]
    assert review.json["is_scheduled"] is True
    assert review.json["settlement_date"] == form["settlement_date"]
    assert PIX_KEY not in review.get_data(as_text=True)
    _assert_review_only(db)


def test_missing_intervening_calendar_day_blocks_before_registry(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    client.application.config["QUOTE_CLOCK"] = lambda: datetime(
        2026, 12, 25, 1, tzinfo=UTC
    )
    db.execute("DELETE FROM provider_calendar WHERE business_date = '2026-12-26'")
    db.commit()
    _reject(client, {**NOW, "draft_id": saved["draft_id"]}, 409, "CALENDAR_UNAVAILABLE")
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()
    assert db.execute("""
        SELECT requested_date::text, rejection_code FROM boundary_audit_logs
        WHERE action = 'quote' AND NOT accepted
    """).fetchall() == [("2026-12-24", "CALENDAR_UNAVAILABLE")]
    _assert_review_only(db)


def test_registry_failures_record_each_call_but_only_one_external_settlement(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    form = {**NOW, "draft_id": saved["draft_id"]}
    failures = {
        "REGISTRY_TIMEOUT": 504,
        "PROVIDER_INTERNAL_ERROR": 502,
        "EXPIRED_OR_CANCELED_BOLETO": 409,
        "INVALID_PAYEE_DATA": 409,
        "AMOUNT_CHANGED": 409,
        "ALREADY_PAID_ELSEWHERE": 409,
    }
    for error, status in failures.items():
        db.execute(
            """INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
               VALUES ('clara-demo', 'bill-1', %s) ON CONFLICT (company_id, bill_id)
               DO UPDATE SET rejection_code = excluded.rejection_code""",
            (error,),
        )
        db.commit()
        _reject(client, form, status, error)
    assert sorted(
        db.execute("""
        SELECT rejection_code FROM registry_quotes WHERE quote_cogs_centavos IS NULL
          AND quote_centavos IS NULL AND payment_id IS NOT NULL
    """).fetchall()
    ) == sorted((error,) for error in failures)
    assert sorted(
        db.execute("""
        SELECT rejection_code FROM boundary_audit_logs WHERE action = 'quote'
          AND boundary = 'validation' AND NOT accepted AND calendar_version IS NOT NULL
          AND requested_date = '2026-12-21' AND effective_settlement_date = requested_date
    """).fetchall()
    ) == sorted((error,) for error in failures)
    _reject(client, form, 409, "BILL_UNAVAILABLE")
    assert db.execute("""
        SELECT count(*) FROM registry_quotes q JOIN boundary_audit_logs a
          ON a.audit_id = q.quote_id::text AND a.company_id = q.company_id
         AND a.payment_id = q.payment_id AND a.decided_at_sp = q.quoted_at_sp
         AND a.rejection_code = q.rejection_code
    """).fetchone() == (6,)
    assert db.execute("""
        SELECT company_id, bill_id, paid_from, detected_source FROM bill_external_settlements
    """).fetchall() == [("clara-demo", "bill-1", "other_bank", "registry_quote")]
    assert not db.execute("""
        SELECT 1 FROM outbox_events WHERE event_name = 'ap_registry_quote_fetched'
    """).fetchone()
    _assert_review_only(db)


@pytest.mark.preflight
def test_concurrent_reviews_record_external_payment_once(
    client: FlaskClient, db: Connection, saved: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    db.execute("""
        INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
        VALUES ('clara-demo', 'bill-1', 'ALREADY_PAID_ELSEWHERE')
    """)
    db.commit()
    ready = Barrier(2, timeout=5)

    @contextmanager
    def synchronized_connect(dsn):
        with connect(dsn) as conn:
            conn.execute("SET LOCAL statement_timeout = '5s'")
            ready.wait()
            yield conn

    def review(operator: FlaskClient) -> str:
        _sign_in(operator, "operator")
        response = operator.post(QUOTE, data={**NOW, "draft_id": saved["draft_id"]})
        assert response.status_code == 409
        return response.json["error"]

    monkeypatch.setattr("payables.app.connect", synchronized_connect)
    operators = [client.application.test_client() for _ in range(2)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        errors = sorted(pool.map(review, operators, timeout=15))
    assert errors == ["ALREADY_PAID_ELSEWHERE", "BILL_UNAVAILABLE"]
    assert db.execute("""
        SELECT payment_id, rejection_code FROM registry_quotes
    """).fetchall() == [(saved["payment_id"], "ALREADY_PAID_ELSEWHERE")]
    assert db.execute("""
        SELECT company_id, bill_id, paid_from, detected_source FROM bill_external_settlements
    """).fetchall() == [("clara-demo", "bill-1", "other_bank", "registry_quote")]
    assert db.execute("""
        SELECT draft_id, accepted, rejection_code FROM boundary_audit_logs
        WHERE action = 'quote' AND boundary = 'validation' ORDER BY rejection_code
    """).fetchall() == [(saved["draft_id"], False, error) for error in errors]
    _assert_review_only(db)


def test_only_owner_can_review_and_link_legacy_payment_draft(
    client: FlaskClient, db: Connection
) -> None:
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, draft_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('clara-demo', 'legacy', 'bill-2', 'draft-legacy', 'demo-001',
                'legacy', 'terms', 9790, 'boleto', 'web', 'DRAFT');
        UPDATE users SET role = 'operator' WHERE role = 'admin'
    """)
    db.commit()
    form = {**NOW, "draft_id": "draft-legacy", "canonical_payment_code": OTHER}
    other = client.application.test_client()
    _sign_in(other, "admin")
    with other.session_transaction() as session:
        session["role"] = "operator"
    _reject(other, form, 404, "DRAFT_NOT_FOUND")
    assert not db.execute("SELECT 1 FROM payment_drafts").fetchone()
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()

    ids = set()
    for _ in range(2):
        response = client.post(QUOTE, data=form)
        assert response.status_code == 200
        assert response.json["payment_id"] == "legacy"
        assert response.json["bill_id"] == "bill-2"
        ids.add(response.json["quote_id"])
    assert len(ids) == 2
    assert db.execute("""
        SELECT company_id, requester_user_id, draft_id, payment_id, source, canonical_payment_code
        FROM payment_drafts
    """).fetchall() == [
        ("clara-demo", "demo-001", "draft-legacy", "legacy", "upload", OTHER)
    ]
    assert db.execute("""
        SELECT a.audit_id FROM boundary_audit_logs a JOIN registry_quotes q
          ON a.audit_id = q.quote_id::text AND a.company_id = q.company_id
         AND a.payment_id = q.payment_id
        WHERE a.action = 'quote' AND a.accepted AND a.draft_id = 'draft-legacy'
          AND a.payment_id = 'legacy' AND q.bill_id = 'bill-2' ORDER BY a.audit_id
    """).fetchall() == sorted((key,) for key in ids)
    _assert_review_only(db)


@pytest.mark.preflight
@pytest.mark.parametrize(
    "principal,due,grace,day,second,settled,late,days,nominal,daily,interest,total",
    [
        (1999, "12-24", "12-24", 24, 0, 24, 0, 0, 40, 1, 0, 1999),
        (1999, "12-24", "12-24", 28, 0, 28, 4, 4, 40, 1, 3, 2042),
        (1999, "12-10", "12-10", 24, 0, 24, 14, 14, 40, 1, 9, 2048),
        (10001, "12-26", "12-28", 28, 0, 28, 0, 0, 200, 3, 0, 10001),
        (10001, "12-26", "12-28", 28, 1, 29, 1, 3, 200, 3, 10, 10211),
        (10001, "12-25", "12-28", 28, 1, 29, 1, 4, 200, 3, 13, 10214),
        (157425, "10-14", "10-14", 20, 0, 20, 6, 6, 3148, 52, 312, 160885),
        (244975, "09-06", "09-08", 21, 0, 21, 13, 15, 4900, 81, 1213, 251088),
    ],
)
def test_manual_bill_gets_registry_terms_on_first_successful_review(
    client: FlaskClient,
    db: Connection,
    principal: int,
    due: str,
    grace: str,
    day: int,
    second: int,
    settled: int,
    late: int,
    days: int,
    nominal: int,
    daily: int,
    interest: int,
    total: int,
) -> None:
    code = "00190000330000000000000000000000900000000000000"
    month = int(due[:2])
    settlement = f"2026-{month:02}-{settled:02}"
    fine = nominal if late else 0
    client.application.config["QUOTE_CLOCK"] = lambda: datetime(
        2026, month, day, 20, 0, second, tzinfo=UTC
    )
    draft = client.post("/drafts", data=CSRF).json["draft_id"]
    form = {**CSRF, "payment_code": code}
    lookup = client.post(f"/drafts/{draft}/lookup", data=form)
    assert lookup.status_code == 200
    assert lookup.json["bill"] is None
    fields = {
        "payee_name": "Gráfica Ipê",
        "payee_document": "00000000000004",
        "amount": f"{principal // 100},{principal % 100:02}",
        "due_date": f"2026-{due}",
    }
    saved = client.post(f"/drafts/{draft}/save", data={**form, **fields})
    assert saved.status_code == 200
    review = {**NOW, "draft_id": draft, "canonical_payment_code": code}
    bill = (saved.json["bill_id"],)
    db.execute(
        """INSERT INTO mock_quote_failures (company_id, bill_id, rejection_code)
           VALUES ('clara-demo', %s, 'REGISTRY_TIMEOUT')""",
        bill,
    )
    db.commit()
    _reject(client, review, 504, "REGISTRY_TIMEOUT")
    assert db.execute(
        "SELECT late_terms_verified, fine_ppm, daily_interest_ppm FROM bills WHERE bill_id = %s",
        bill,
    ).fetchone() == (False, None, None)
    assert db.execute("SELECT review_quote_id FROM payments").fetchall() == [(None,)]
    _assert_review_only(db)

    db.execute("DELETE FROM mock_quote_failures WHERE bill_id = %s", bill)
    db.commit()
    response = client.post(QUOTE, data=review)
    assert response.status_code == 200
    quote = response.json
    assert quote["bill_id"] == saved.json["bill_id"]
    assert quote["due_date"] == fields["due_date"]
    assert quote["effective_due_date"] == f"2026-{grace}"
    assert quote["settlement_date"] == settlement
    assert quote["cutoff_rolled"] is bool(second)
    assert quote["days_late"] == late
    assert quote["interest_days"] == days
    assert quote["pricing_version"] == 2
    assert (quote["fine_ppm"], quote["daily_interest_ppm"]) == (20000, 330)
    assert quote["principal_centavos"] == str(principal)
    assert quote["nominal_fine_centavos"] == str(nominal)
    assert quote["fine_centavos"] == str(fine)
    assert quote["daily_interest_centavos"] == str(daily)
    assert quote["interest_centavos"] == str(interest)
    assert quote["quote_centavos"] == str(total)
    assert db.execute(
        """SELECT late_terms_verified, fine_centavos, daily_interest_centavos,
                  fine_ppm, daily_interest_ppm FROM bills WHERE bill_id = %s""",
        bill,
    ).fetchone() == (True, nominal, daily, 20000, 330)
    assert db.execute("""
        SELECT due_date::text, charge_from::text, settlement_date::text,
               nominal_fine_centavos, daily_interest_centavos, fine_centavos,
               interest_centavos, quote_centavos
        FROM registry_quotes WHERE rejection_code IS NULL AND pricing_version = 2
          AND fine_ppm = 20000 AND daily_interest_ppm = 330
    """).fetchall() == [
        (
            f"2026-{due}",
            f"2026-{grace}",
            settlement,
            nominal,
            daily,
            fine,
            interest,
            total,
        )
    ]
    _assert_review_only(db)


def test_quote_revalidates_identifier_and_rail_before_calling_registry(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    form = {**NOW, "draft_id": saved["draft_id"]}
    cases = (
        (CODE[:-1] + "2", "boleto", "invalid", "INVALID_PAYMENT_CODE"),
        (CODE + "1", "boleto", "utility_bill", "UNSUPPORTED_UTILITY_BILL"),
        (CODE, "utility_bill", "utility_bill", "UNSUPPORTED_UTILITY_BILL"),
        (CODE, "pix", "pix", "PIX_RAIL_DISABLED"),
        (PIX_KEY, "pix", "pix", "PIX_RAIL_DISABLED"),
        (CODE, "private-rail", "invalid", "INVALID_PAYMENT_CODE"),
    )
    for code, rail, _, error in cases:
        _reject(
            client, {**form, "canonical_payment_code": code, "rail": rail}, 400, error
        )
    expected = sorted((kind, error) for _, _, kind, error in cases)
    assert (
        sorted(
            db.execute("""
        SELECT rail_classification, rejection_code FROM boundary_audit_logs
        WHERE action = 'quote' AND boundary = 'validation' AND NOT accepted
    """).fetchall()
        )
        == expected
    )
    assert (
        sorted(
            db.execute(
                """SELECT payload->>'bill_type', payload->>'rejection_code' FROM outbox_events
           WHERE event_name = 'ap_bill_validation_rejected' AND payload->>'boundary' = 'validation'
             AND payload->>'draft_id' = %s""",
                (saved["draft_id"],),
            ).fetchall()
        )
        == expected
    )
    _reject(client, {**form, "canonical_payment_code": OTHER}, 409, "DRAFT_CONFLICT")
    _reject(client, {**form, "rail": ["boleto", "pix"]}, 400, "INVALID_FORM")
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()
    _assert_review_only(db)


def test_quote_requires_csrf_and_live_operator_owning_an_open_saved_draft(
    client: FlaskClient, db: Connection, saved: dict
) -> None:
    form = {**NOW, "draft_id": saved["draft_id"]}
    for override in ({"csrf_token": "wrong"}, {"company_id": "other"}):
        assert client.post(QUOTE, data={**form, **override}).status_code == 403
    for role in ("admin", "approver"):
        _sign_in(client, role)
        assert client.post(QUOTE, data=form).status_code == 403
    db.execute("UPDATE users SET role = 'operator' WHERE role = 'admin'")
    db.commit()
    _sign_in(client, "admin")
    with client.session_transaction() as session:
        session["role"] = "operator"
    _reject(client, form, 404, "DRAFT_NOT_FOUND")
    db.execute(
        "UPDATE users SET active = false WHERE user_id = %s", (DEMO_USERS["admin"][0],)
    )
    db.commit()
    assert client.post(QUOTE, data=form).status_code == 403
    _sign_in(client, "operator")
    unsaved = client.post("/drafts", data=CSRF).json["draft_id"]
    _reject(client, {**form, "draft_id": unsaved}, 409, "DRAFT_NOT_SAVED")
    assert (
        client.post(f"/drafts/{saved['draft_id']}/cancel", data=CSRF).status_code == 200
    )
    _reject(client, form, 409, "DRAFT_CLOSED")
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()
    _assert_review_only(db, "CANCELED")
