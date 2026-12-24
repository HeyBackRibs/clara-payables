from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier

import pytest
from flask import Request
from flask.testing import FlaskClient
from psycopg import Connection

from payables.app import create_app
from payables.dashboard import payments
from payables.db import connect
from payables.seed import DEMO_USERS, seed

CSRF = {"csrf_token": "capture-test-token"}
HEADERS = {"X-CSRF-Token": CSRF["csrf_token"], "X-File-Extension": ".xml"}
SEEDED = "00090000010000000000000000000018616670000010001"
XML = f"<boleto><payment_code>{SEEDED}</payment_code></boleto>".encode()
NEW = "00190000330000000000000000000000116700000001999"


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
    client = app.test_client()
    _sign_in(client, "operator")
    return client


@pytest.fixture
def draft(client: FlaskClient, db: Connection) -> str:
    response = client.post("/drafts", data=CSRF)
    assert response.status_code == 200
    draft_id = response.json["draft_id"]
    assert response.json == {"draft_id": draft_id}
    assert db.execute("""
        SELECT company_id, payload FROM outbox_events WHERE event_name = 'ap_payment_draft_started'
    """).fetchall() == [
        (
            "clara-demo",
            {"draft_id": draft_id, "entry_channel": "web", "source": "unselected"},
        )
    ]
    return draft_id


def _assert_private(db: Connection, *sensitive: str) -> None:
    evidence = db.execute("""
        SELECT row_to_json(a)::text FROM boundary_audit_logs a
        UNION ALL SELECT row_to_json(e)::text FROM outbox_events e
    """).fetchall()
    for (row,) in evidence:
        for value in (SEEDED, NEW, CSRF["csrf_token"], *sensitive):
            assert value not in row


def test_capture_requires_live_operator_and_csrf_without_tenant_override(
    client: FlaskClient, db: Connection, draft: str
) -> None:
    upload = f"/drafts/{draft}/upload"
    assert client.post("/drafts").status_code == 403
    assert (
        client.post("/drafts", data={**CSRF, "company_id": "other"}).status_code == 403
    )
    assert (
        client.post(upload, data=XML, headers={"X-File-Extension": ".xml"}).status_code
        == 403
    )
    assert (
        client.post(
            upload, data=XML, headers={**HEADERS, "X-Company-Id": "other"}
        ).status_code
        == 403
    )
    for role in ("admin", "approver"):
        _sign_in(client, role)
        assert client.post("/drafts", data=CSRF).status_code == 403
    _sign_in(client, "operator")
    db.execute("UPDATE users SET active = false WHERE role = 'operator'")
    db.commit()
    assert client.post(upload, data=XML, headers=HEADERS).status_code == 403
    assert db.execute("SELECT event_name FROM outbox_events").fetchall() == [
        ("ap_payment_draft_started",)
    ]
    assert db.execute("SELECT count(*) FROM payment_drafts").fetchone() == (1,)


def test_typed_validation_denials_commit_evidence_not_bills(
    client: FlaskClient, db: Connection, draft: str
) -> None:
    path = f"/drafts/{draft}"
    form = {**CSRF, "rail": "boleto", "payment_code": NEW}
    lookup = client.post(f"{path}/lookup", data=form)
    assert lookup.status_code == 200
    assert lookup.json == {
        "payment_code": NEW,
        "source": "typed",
        "bill": None,
        "encoded_amount_centavos": "1999",
    }
    cases = [
        ("lookup", NEW + "0", "boleto", "utility_bill", "UNSUPPORTED_UTILITY_BILL"),
        ("lookup", "private-invalid-code", "boleto", "invalid", "INVALID_PAYMENT_CODE"),
        ("lookup", "private@pix.test", "pix", "pix", "PIX_RAIL_DISABLED"),
        ("save", NEW, "pix", "pix", "PIX_RAIL_DISABLED"),
    ]
    expected = []
    for action, code, rail, classification, error in cases:
        response = client.post(
            f"{path}/{action}", data={**CSRF, "rail": rail, "payment_code": code}
        )
        assert response.status_code == 400
        assert response.json["error"] == error
        expected.append(
            ("validation" if action == "lookup" else "capture", classification, error)
        )
    assert sorted(
        db.execute("""
        SELECT boundary, rail_classification, rejection_code FROM boundary_audit_logs WHERE NOT accepted
    """).fetchall()
    ) == sorted(expected)
    assert sorted(
        db.execute(
            """
        SELECT payload->>'boundary', payload->>'bill_type', payload->>'rejection_code'
        FROM outbox_events WHERE event_name = 'ap_bill_validation_rejected' AND payload->>'draft_id' = %s
    """,
            (draft,),
        ).fetchall()
    ) == sorted(expected)
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
    assert not db.execute("SELECT 1 FROM payments").fetchone()
    _assert_private(db, "private-invalid-code", "private@pix.test")


def test_pix_metadata_cannot_override_a_valid_typed_or_uploaded_boleto(
    client, db, draft
):
    db.execute("UPDATE companies SET ap_pix_rail_enabled=true")
    db.commit()
    path = f"/drafts/{draft}"
    for response in (
        client.post(
            f"{path}/lookup",
            data={**CSRF, "payment_code": SEEDED, "pix_key": "private@pix.test"},
        ),
        client.post(f"{path}/upload?rail=pix", data=XML, headers=HEADERS),
        client.post(f"{path}/upload?rail=utility_bill", data=XML, headers=HEADERS),
    ):
        assert response.status_code == 400
    assert (
        db.execute("""SELECT rail_classification,rejection_code FROM boundary_audit_logs
        WHERE NOT accepted AND ap_pix_rail_enabled ORDER BY rail_classification""").fetchall()
        == [
            ("pix", "PIX_RAIL_DISABLED"),
            ("pix", "PIX_RAIL_DISABLED"),
            ("utility_bill", "UNSUPPORTED_UTILITY_BILL"),
        ]
    )
    assert db.execute(
        "SELECT canonical_payment_code,payment_id FROM payment_drafts"
    ).fetchall() == [(None, None)]
    _assert_private(db, "private@pix.test")


def test_bad_check_digit_rejected_at_every_entry_point(
    client: FlaskClient, db: Connection, draft: str
) -> None:
    path = f"/drafts/{draft}"
    bad = SEEDED[:9] + "2" + SEEDED[10:]
    form = {**CSRF, "payment_code": bad}
    for response in (
        client.post(f"{path}/lookup", data=form),
        client.post(
            f"{path}/upload",
            data=XML.replace(SEEDED.encode(), bad.encode()),
            headers=HEADERS,
        ),
        client.post(f"{path}/save", data=form),
    ):
        assert response.status_code == 400
        assert response.json["error"] == "INVALID_PAYMENT_CODE"
    assert db.execute("""
        SELECT action FROM boundary_audit_logs
        WHERE NOT accepted AND rejection_code = 'INVALID_PAYMENT_CODE' ORDER BY action
    """).fetchall() == [("lookup",), ("save",), ("upload",)]
    assert not db.execute("SELECT 1 FROM payments").fetchone()
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
    _assert_private(db, bad)


def test_unavailable_drafts_reject_upload_before_extraction(
    client: FlaskClient, db: Connection, draft: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.post(f"/drafts/{draft}/discard", data=CSRF).status_code == 200
    saved = client.post("/drafts", data=CSRF).json["draft_id"]
    form = {**CSRF, "payment_code": SEEDED}
    assert client.post(f"/drafts/{saved}/lookup", data=form).status_code == 200
    assert client.post(f"/drafts/{saved}/save", data=form).status_code == 200
    db.execute("""
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        SELECT company_id, 'other', 'other@clara.test', role, password_hash
        FROM users WHERE role = 'operator'
    """)
    db.execute("""
        INSERT INTO payment_drafts (company_id, draft_id, requester_user_id)
        VALUES ('clara-demo', 'theirs', 'other')
    """)
    db.commit()

    def unexpected_extraction(data, ext):
        pytest.fail("An unavailable draft must not trigger extraction")

    monkeypatch.setattr("payables.boletos.extract", unexpected_extraction)
    drafts = "SELECT * FROM payment_drafts ORDER BY draft_id"
    before = db.execute(drafts).fetchall()
    for target, status, error in (
        ("missing", 404, "DRAFT_NOT_FOUND"),
        ("theirs", 404, "DRAFT_NOT_FOUND"),
        (draft, 409, "DRAFT_CLOSED"),
        (saved, 409, "DRAFT_CLOSED"),
    ):
        response = client.post(f"/drafts/{target}/upload", data=XML, headers=HEADERS)
        assert response.status_code == status
        assert response.json["error"] == error
    assert db.execute(drafts).fetchall() == before
    assert not db.execute(
        "SELECT 1 FROM outbox_events WHERE event_name = 'ap_bill_uploaded'"
    ).fetchone()
    assert db.execute("SELECT draft_id, status FROM payments").fetchall() == [
        (saved, "DRAFT")
    ]


@pytest.mark.preflight
def test_revocation_during_upload_prevents_capture(
    client: FlaskClient, db: Connection, draft: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    get_data = Request.get_data

    def revoke(request, **kwargs):
        db.execute("SET LOCAL lock_timeout = '2s'")
        db.execute("UPDATE users SET active = false WHERE role = 'operator'")
        db.commit()
        return get_data(request, **kwargs)

    monkeypatch.setattr(Request, "get_data", revoke)
    response = client.post(f"/drafts/{draft}/upload", data=XML, headers=HEADERS)
    assert response.status_code == 403
    assert db.execute(
        "SELECT active FROM users WHERE role = 'operator'"
    ).fetchone() == (False,)
    assert db.execute("SELECT event_name FROM outbox_events").fetchall() == [
        ("ap_payment_draft_started",)
    ]
    assert db.execute(
        "SELECT canonical_payment_code FROM payment_drafts"
    ).fetchone() == (None,)


def test_concurrent_uploads_record_one_success_per_draft(
    client: FlaskClient, db: Connection, draft: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = client.post("/drafts", data=CSRF).json["draft_id"]
    ready = Barrier(2, timeout=5)
    get_data = Request.get_data

    def bounded_connect(dsn):
        conn = connect(dsn)
        conn.execute("SET LOCAL statement_timeout = '5s'")
        return conn

    def transfer(request, **kwargs):
        data = get_data(request, **kwargs)
        ready.wait()
        return data

    def upload(draft_id: str) -> None:
        operator = client.application.test_client()
        _sign_in(operator, "operator")
        response = operator.post(
            f"/drafts/{draft_id}/upload", data=XML, headers=HEADERS
        )
        assert response.status_code == 200
        assert response.json["payment_code"] == SEEDED

    monkeypatch.setattr("payables.app.connect", bounded_connect)
    monkeypatch.setattr(Request, "get_data", transfer)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(upload, (draft, other), timeout=15))
    assert db.execute("""
        SELECT payload->>'draft_id', payload->>'extraction_status'
        FROM outbox_events WHERE event_name = 'ap_bill_uploaded' ORDER BY 1
    """).fetchall() == sorted([(draft, "success"), (other, "success")])


def test_failed_uploads_commit_cost_and_boundary_evidence(
    client: FlaskClient, db: Connection, draft: str
) -> None:
    for ext, body, status, error in (
        (".private", XML, 400, "UNSUPPORTED_FILE_TYPE"),
        (".xml", b"private-file-content", 400, "EXTRACTION_FAILED"),
        (".xml", XML.ljust(10_000_001), 413, "FILE_TOO_LARGE"),
    ):
        response = client.post(
            f"/drafts/{draft}/upload",
            data=body,
            headers={**HEADERS, "X-File-Extension": ext},
        )
        assert response.status_code == status
        assert response.json["error"] == error
    assert db.execute("""
        SELECT rejection_code FROM boundary_audit_logs
        WHERE action = 'upload' AND boundary = 'validation' AND NOT accepted ORDER BY rejection_code
    """).fetchall() == [
        ("EXTRACTION_FAILED",),
        ("FILE_TOO_LARGE",),
        ("UNSUPPORTED_FILE_TYPE",),
    ]
    assert db.execute(
        """
        SELECT payload->>'file_ext', (payload->>'file_size_bytes')::int, payload->>'extraction_status'
        FROM outbox_events WHERE event_name = 'ap_bill_uploaded' AND payload->>'draft_id' = %s
        ORDER BY 2
    """,
        (draft,),
    ).fetchall() == [
        (".xml", len(b"private-file-content"), "failed"),
        ("unsupported", len(XML), "failed"),
        (".xml", 10_000_001, "failed"),
    ]
    assert db.execute("SELECT count(*) FROM bills").fetchone() == (2,)
    assert not db.execute("SELECT 1 FROM payments").fetchone()
    _assert_private(db, "private-file-content", ".private")


@pytest.mark.parametrize("known_size", [False, True])
def test_oversized_upload_bounds_reads_and_reports_size(
    client: FlaskClient, db: Connection, draft: str, known_size: bool
) -> None:
    size = 10_000_002
    stream = BytesIO(XML.ljust(size))
    environ = {"wsgi.input": stream, "wsgi.input_terminated": True}
    if known_size:
        environ["CONTENT_LENGTH"] = str(size)
    response = client.post(
        f"/drafts/{draft}/upload", headers=HEADERS, environ_overrides=environ
    )
    assert response.status_code == 413
    assert response.json["error"] == "FILE_TOO_LARGE"
    assert stream.tell() <= 10_000_001
    [(payload,)] = db.execute("""
        SELECT payload FROM outbox_events WHERE event_name = 'ap_bill_uploaded'
    """).fetchall()
    assert payload["file_size_bytes"] == (size if known_size else 10_000_001)
    assert payload["file_size_is_lower_bound"] is (not known_size)
    assert payload["extraction_status"] == "failed"


def test_unsaved_draft_requires_discard(
    client: FlaskClient, db: Connection, draft: str
) -> None:
    path = f"/drafts/{draft}"
    cancel = client.post(f"{path}/cancel", data=CSRF)
    assert cancel.status_code == 409
    assert cancel.json["error"] == "DRAFT_NOT_SAVED"
    discard = client.post(f"{path}/discard", data=CSRF)
    assert discard.status_code == 200
    assert discard.json == {"draft_id": draft, "status": "CANCELED"}
    # The browser retries dismissal if the first acknowledgment never arrived.
    retry = client.post(f"{path}/discard", data=CSRF)
    assert retry.status_code == 200
    assert retry.json == discard.json
    assert db.execute("""
        SELECT draft_id, payment_id FROM boundary_audit_logs WHERE action = 'discard' AND accepted
    """).fetchall() == [(draft, None), (draft, None)]
    assert not db.execute("SELECT 1 FROM payments").fetchone()


@pytest.mark.preflight
def test_upload_at_limit_save_and_cancel_without_dispatch(
    client: FlaskClient, db: Connection, draft: str
) -> None:
    path = f"/drafts/{draft}"
    upload = client.post(f"{path}/upload", data=XML.ljust(10_000_000), headers=HEADERS)
    assert upload.status_code == 200
    assert upload.json["payment_code"] == SEEDED
    assert upload.json["bill"]["amount_centavos"] == "10001"
    assert db.execute("""
        SELECT payload->>'file_size_bytes', payload->>'extraction_status'
        FROM outbox_events WHERE event_name = 'ap_bill_uploaded'
    """).fetchall() == [("10000000", "success")]
    details = "Private office supplies"
    form = {**CSRF, "payment_code": SEEDED, "expense_details": details}
    saved = client.post(f"{path}/save", data=form)
    assert saved.status_code == 200
    assert saved.json["draft_id"] == draft
    payment_id = saved.json["payment_id"]
    assert saved.json["bill_id"] == "bill-1"
    assert saved.json["status"] == "DRAFT"
    # A client that missed the save response still thinks it can discard.
    discard = client.post(f"{path}/discard", data=CSRF)
    assert discard.status_code == 409
    assert discard.json["error"] == "DRAFT_SAVED"
    assert db.execute("SELECT payment_id, status FROM payments").fetchall() == [
        (payment_id, "DRAFT")
    ]
    retry = client.post(f"{path}/save", data=form)
    assert retry.status_code == 200
    assert retry.json == saved.json
    conflict = client.post(f"{path}/save", data={**form, "expense_details": "changed"})
    assert conflict.status_code == 409
    assert conflict.json["error"] == "DRAFT_CONFLICT"
    assert db.execute("""
        SELECT action, draft_id, rejection_code FROM boundary_audit_logs
        WHERE NOT accepted ORDER BY action
    """).fetchall() == [
        ("discard", draft, "DRAFT_SAVED"),
        ("save", draft, "DRAFT_CONFLICT"),
    ]

    class StalledBody:
        def read(self, size=-1):
            pytest.fail("Loading a draft must not wait for a request body")

    loaded = client.get(
        path,
        content_type="application/x-www-form-urlencoded",
        environ_overrides={"wsgi.input": StalledBody(), "CONTENT_LENGTH": "10"},
    )
    assert loaded.status_code == 200
    assert loaded.json["expense_details"] == details
    dashboard = payments(
        db,
        "clara-demo",
        tab="drafts",
        q="",
        status="",
        rail="",
        due_from=None,
        due_to=None,
    )
    (row,) = dashboard["payments"]
    assert (row["payment_id"], row["source"]) == (payment_id, "upload")
    assert db.execute(
        "SELECT bill_id, source, amount_centavos FROM bills WHERE canonical_payment_code = %s",
        (SEEDED,),
    ).fetchall() == [("bill-1", "typed", 10001)]
    canceled = client.post(f"{path}/cancel", data=CSRF)
    assert canceled.status_code == 200
    assert canceled.json == {"draft_id": draft, "status": "CANCELED"}
    assert db.execute("SELECT status FROM payments").fetchall() == [("CANCELED",)]
    retry = client.post(f"{path}/cancel", data=CSRF)
    assert retry.status_code == 200
    assert retry.json == canceled.json
    assert (
        db.execute("""
        SELECT draft_id, payment_id, rail_classification FROM boundary_audit_logs
        WHERE action = 'cancel' AND accepted
    """).fetchall()
        == [(draft, payment_id, "boleto")] * 2
    )
    assert db.execute("""
        SELECT draft_id, payment_id, bill_id, p.amount_centavos, d.expense_details,
               d.status, p.status, p.submitted_at_sp, p.attempt_id, p.dispatch_state
        FROM payments p LEFT JOIN payment_drafts d USING (company_id, draft_id, payment_id)
    """).fetchall() == [
        (
            draft,
            payment_id,
            "bill-1",
            10001,
            details,
            "CANCELED",
            "CANCELED",
            None,
            None,
            None,
        )
    ]
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()
    assert not db.execute(
        "SELECT 1 FROM ledger_entries WHERE payment_id IS NOT NULL"
    ).fetchone()
    _assert_private(db, details, "Papelaria Demo", "00000000000002")
