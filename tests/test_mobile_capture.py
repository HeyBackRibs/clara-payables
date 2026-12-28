from uuid import uuid4

import pytest

from payables.app import _build_app
from payables.seed import seed
from tests.mobile_helpers import API, login
from tests.test_capture import AFTER_CUTOFF, CSRF, NEW, SEEDED, XML, _sign_in
from tests.test_quotes import OTHER

DRAFTS = f"{API}/drafts"
UPLOAD = {"Content-Type": "application/octet-stream", "X-File-Extension": ".xml"}


@pytest.fixture
def client(db, database_url):
    seed(db)
    db.commit()
    app = _build_app(database_url, mobile=True)
    app.config.update(TESTING=True, QUOTE_CLOCK=lambda: AFTER_CUTOFF)
    return app.test_client()


@pytest.fixture
def draft(client):
    headers = login(client)
    start = client.post(DRAFTS, headers=headers, json={"request_id": str(uuid4())})
    assert start.status_code == 200, start.text
    return f"{DRAFTS}/{start.json['draft_id']}", headers


def test_start_recovers_only_for_owner_and_cannot_be_repurposed(client, db):
    headers = login(client)
    key = str(uuid4())
    request = {"request_id": key}
    receipt = f"{API}/requests/{key}"
    start = client.post(DRAFTS, headers=headers, json=request)
    assert start.status_code == 200
    draft_id = start.json["draft_id"]
    assert start.json == {"draft_id": draft_id}

    restarted = client.application.test_client()
    headers = login(restarted)
    recovered = request | {"action": "start", "applied": True, "draft_id": draft_id}
    assert restarted.get(receipt).json == recovered
    assert restarted.post(DRAFTS, headers=headers, json=request).json == start.json
    for action in ("fund", "ingest"):
        path = f"{API}/demo/{action}"
        assert restarted.post(path, headers=headers, json=request).status_code == 409

    db.execute("""
        INSERT INTO users (company_id, user_id, email, role, password_hash)
        SELECT company_id, 'other', 'other@clara.test', role, password_hash
        FROM users WHERE role = 'operator'
    """)
    db.commit()
    peer = client.application.test_client()
    headers = login(peer, email="other@clara.test")
    assert peer.get(receipt).status_code == 404
    assert peer.post(DRAFTS, headers=headers, json=request).status_code == 409
    discard = peer.post(f"{DRAFTS}/{draft_id}/discard", headers=headers, json={})
    assert discard.status_code == 404
    assert restarted.get(receipt).json == recovered
    assert db.execute("SELECT draft_id, status FROM payment_drafts").fetchall() == [
        (draft_id, "DRAFT")
    ]
    assert db.execute("""
        SELECT payload FROM outbox_events WHERE event_name = 'ap_payment_draft_started'
    """).fetchall() == [
        ({"draft_id": draft_id, "entry_channel": "mobile", "source": "unselected"},)
    ]
    assert db.execute("SELECT entry_id FROM ledger_entries").fetchall() == [
        ("demo-funding",)
    ]


@pytest.mark.parametrize("action", ["fund", "ingest"])
def test_start_cannot_claim_an_existing_demo_receipt(client, action):
    headers = login(client)
    request = {"request_id": str(uuid4())}
    applied = client.post(f"{API}/demo/{action}", headers=headers, json=request)
    assert applied.status_code == 200
    assert client.post(DRAFTS, headers=headers, json=request).status_code == 409
    receipt = client.get(f"{API}/requests/{request['request_id']}")
    assert receipt.json == request | {"action": action, "applied": True}


def test_start_requires_operator_csrf_and_one_canonical_uuid4(client, db):
    headers = login(client)
    request = {"request_id": str(uuid4())}
    assert client.post(DRAFTS, json=request).status_code == 403
    for body in (
        {},
        {"request_id": "not-a-uuid"},
        {"request_id": "e12a507b-3c57-17e3-95aa-9acedb2ca3ca"},
        request | {"entry_channel": "web"},
        request | {"user_id": "demo-001"},
    ):
        assert client.post(DRAFTS, headers=headers, json=body).status_code == 400
    for role in ("admin", "approver"):
        peer = client.application.test_client()
        denied = peer.post(DRAFTS, headers=login(peer, role), json=request)
        assert denied.status_code == 403
    db.execute("UPDATE users SET active=false WHERE role='operator'")
    db.commit()
    assert client.post(DRAFTS, headers=headers, json=request).status_code == 401
    assert not db.execute("SELECT 1 FROM payment_drafts").fetchone()
    assert not db.execute("SELECT 1 FROM outbox_events").fetchone()


def test_typed_lookup_and_discard_reject_ambiguous_commands(client, db, draft):
    path, headers = draft
    lookup = f"{path}/lookup"
    typed = {"payment_code": NEW}
    assert client.post(lookup, json=typed).status_code == 403
    for body in (typed | {"demo": "1", "timing": "now"}, {"payment_code": 123}):
        assert client.post(lookup, headers=headers, json=body).status_code == 400
    duplicate = client.post(
        lookup,
        headers=headers,
        data=f'{{"payment_code":"{SEEDED}","payment_code":"{NEW}"}}',
        content_type="application/json",
    )
    assert duplicate.status_code == 400
    assert client.post(f"{lookup}?q=1", headers=headers, json=typed).status_code == 400
    assert db.execute(
        "SELECT canonical_payment_code FROM payment_drafts"
    ).fetchone() == (None,)
    assert client.post(lookup, headers=headers, json=typed).json == {
        "payment_code": NEW,
        "source": "typed",
        "bill": None,
        "encoded_amount_centavos": "1999",
    }
    assert client.post(f"{path}/cancel", headers=headers, json={}).status_code == 409
    discard = client.post(f"{path}/discard", headers=headers, json={})
    assert discard.json == {"draft_id": path.rsplit("/", 1)[1], "status": "CANCELED"}
    assert client.post(lookup, headers=headers, json=typed).status_code == 409
    assert not db.execute("SELECT 1 FROM payments").fetchone()


def test_rail_denials_record_attempted_rail_without_changing_draft(client, db, draft):
    path, headers = draft
    typed = {"payment_code": SEEDED}
    pix = client.post(
        f"{path}/lookup", headers=headers, json=typed | {"pix_key": "private@pix.test"}
    )
    utility = client.post(
        f"{path}/upload?rail=utility_bill", headers=headers | UPLOAD, data=XML
    )
    assert (pix.status_code, pix.json["error"]) == (400, "PIX_RAIL_DISABLED")
    assert (utility.status_code, utility.json["error"]) == (
        400,
        "UNSUPPORTED_UTILITY_BILL",
    )
    expected = [
        ("pix", "PIX_RAIL_DISABLED"),
        ("utility_bill", "UNSUPPORTED_UTILITY_BILL"),
    ]
    assert (
        db.execute("""
        SELECT rail_classification, rejection_code FROM boundary_audit_logs
        WHERE NOT accepted ORDER BY 1
    """).fetchall()
        == expected
    )
    assert (
        db.execute("""
        SELECT payload->>'bill_type', payload->>'rejection_code' FROM outbox_events
        WHERE event_name = 'ap_bill_validation_rejected' ORDER BY 1
    """).fetchall()
        == expected
    )
    assert db.execute(
        "SELECT canonical_payment_code, payment_id FROM payment_drafts"
    ).fetchall() == [(None, None)]


@pytest.mark.parametrize("action", ["lookup", "upload"])
def test_utility_digits_alone_reject_without_changing_draft(client, db, draft, action):
    path, headers = draft
    before = db.execute("SELECT * FROM payment_drafts").fetchall()
    code = NEW + "0"
    if action == "lookup":
        response = client.post(
            f"{path}/lookup", headers=headers, json={"payment_code": code}
        )
    else:
        response = client.post(
            f"{path}/upload",
            headers=headers | UPLOAD,
            data=XML.replace(SEEDED.encode(), code.encode()),
        )
    error = "UNSUPPORTED_UTILITY_BILL"
    assert (response.status_code, response.json["error"]) == (400, error)
    draft_id = path.rsplit("/", 1)[1]
    assert db.execute("""
        SELECT action, draft_id, rail_classification, rejection_code
        FROM boundary_audit_logs WHERE NOT accepted
    """).fetchall() == [(action, draft_id, "utility_bill", error)]
    assert db.execute("""
        SELECT payload->>'draft_id', payload->>'bill_type', payload->>'rejection_code'
        FROM outbox_events WHERE event_name = 'ap_bill_validation_rejected'
    """).fetchall() == [(draft_id, "utility_bill", error)]
    assert db.execute("SELECT * FROM payment_drafts").fetchall() == before


def test_invalid_raw_uploads_record_failure_but_missing_csrf_does_not(
    client, db, draft
):
    path, headers = draft
    upload = f"{path}/upload"
    assert client.post(upload, headers=UPLOAD, data=XML).status_code == 403
    for ext, body, status, error in (
        (".txt", XML, 400, "UNSUPPORTED_FILE_TYPE"),
        (".xml", b"invalid", 400, "EXTRACTION_FAILED"),
        (".xml", XML.ljust(10_000_001), 413, "FILE_TOO_LARGE"),
    ):
        response = client.post(
            upload, headers=headers | UPLOAD | {"X-File-Extension": ext}, data=body
        )
        assert (response.status_code, response.json["error"]) == (status, error)
    assert db.execute("""
        SELECT rejection_code FROM boundary_audit_logs
        WHERE action = 'upload' AND NOT accepted ORDER BY 1
    """).fetchall() == [
        ("EXTRACTION_FAILED",),
        ("FILE_TOO_LARGE",),
        ("UNSUPPORTED_FILE_TYPE",),
    ]
    assert db.execute("""
        SELECT (payload->>'file_size_bytes')::int, payload->>'extraction_status'
        FROM outbox_events WHERE event_name = 'ap_bill_uploaded' ORDER BY 1
    """).fetchall() == [(7, "failed"), (len(XML), "failed"), (10_000_001, "failed")]
    assert db.execute(
        "SELECT canonical_payment_code FROM payment_drafts"
    ).fetchone() == (None,)


@pytest.mark.preflight
def test_upload_exact_save_replay_resume_and_cancel(client, db, draft):
    path, headers = draft
    upload = client.post(
        f"{path}/upload", headers=headers | UPLOAD, data=XML.ljust(10_000_000)
    )
    assert upload.status_code == 200
    assert upload.json["source"] == "upload" and upload.json["payment_code"] == SEEDED
    bill = upload.json["bill"]
    assert bill["amount_centavos"] == "10001"
    fields = bill | {"payment_code": SEEDED, "expense_details": "Office supplies"}
    save = f"{path}/save"
    for altered in (
        {"amount_centavos": 10001},
        {"amount_centavos": "100.01"},
        {"amount": "100.01"},
        {"entry_channel": "web"},
    ):
        denied = client.post(save, headers=headers, json=fields | altered)
        assert denied.status_code == 400
    saved = client.post(save, headers=headers, json=fields)
    assert saved.status_code == 200
    payment_id = saved.json["payment_id"]
    assert client.post(save, headers=headers, json=fields).json == saved.json
    changed = fields | {"expense_details": "Another expense"}
    conflict = client.post(save, headers=headers, json=changed)
    assert (conflict.status_code, conflict.json["error"]) == (409, "DRAFT_CONFLICT")
    assert client.post(f"{path}/discard", headers=headers, json={}).status_code == 409
    loaded = client.get(path).json
    assert loaded["payment_id"] == payment_id and loaded["bill"] == bill
    assert loaded["expense_details"] == fields["expense_details"]
    assert db.execute("""
        SELECT payment_id, d.source, d.entry_channel, p.entry_channel, p.amount_centavos
        FROM payment_drafts d JOIN payments p USING (company_id, draft_id, payment_id)
    """).fetchall() == [(payment_id, "upload", "mobile", "mobile", 10001)]
    canceled = client.post(f"{path}/cancel", headers=headers, json={})
    assert canceled.json == {"draft_id": loaded["draft_id"], "status": "CANCELED"}
    assert client.get(path).status_code == 409
    assert db.execute("SELECT status, attempt_id FROM payments").fetchall() == [
        ("CANCELED", None)
    ]
    assert not db.execute("SELECT 1 FROM adapter_acceptance").fetchone()


@pytest.mark.parametrize("timing", ["now", "schedule"])
def test_autofill_and_quote_use_provider_calendar(client, db, draft, timing):
    path, headers = draft
    form = {"demo": "1", "timing": timing}
    if timing == "schedule":
        db.execute("UPDATE global_flags SET ap_scheduled_payments_enabled=true")
        db.commit()
        disabled = client.post(f"{path}/lookup", headers=headers, json=form)
        assert disabled.status_code == 409
        assert disabled.json["error"] == "SCHEDULING_DISABLED"
        db.execute("UPDATE companies SET ap_scheduled_payments_enabled=true")
        db.commit()
    lookup = client.post(f"{path}/lookup", headers=headers, json=form).json
    assert lookup["bill"] is None
    code = lookup["payment_code"]
    fields = lookup["demo"]
    settlement = fields.pop("settlement_date")
    assert settlement == "2026-12-28"
    amount = str(int(code[-10:]))
    assert fields["amount_centavos"] == lookup["encoded_amount_centavos"] == amount
    assert not db.execute("SELECT 1 FROM payments").fetchone()
    saved = client.post(
        f"{path}/save", headers=headers, json=fields | {"payment_code": code}
    )
    assert saved.status_code == 200
    request = {"canonical_payment_code": code, "timing": timing}
    if timing == "schedule":
        request["settlement_date"] = settlement
    review = client.post(f"{path}/quote", headers=headers, json=request)
    assert review.status_code == 200, review.text
    quote = review.json
    assert quote["payment_id"] == saved.json["payment_id"]
    requested = settlement if timing == "schedule" else "2026-12-24"
    assert quote["requested_date"] == requested
    assert quote["settlement_date"] == settlement
    assert quote["cutoff_rolled"] is (timing == "now")
    assert quote["is_scheduled"] is (timing == "schedule")
    assert quote["principal_centavos"] == quote["quote_centavos"] == amount
    assert db.execute("SELECT status, submitted_at_sp FROM payments").fetchall() == [
        ("DRAFT", None)
    ]


def test_conflicting_legacy_review_only_records_denial(client, db):
    headers = login(client)
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, draft_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status)
        VALUES ('clara-demo', 'legacy', 'bill-2', 'draft-legacy', 'demo-001',
                'legacy', 'terms', 9790, 'boleto', 'web', 'DRAFT')
    """)
    db.commit()
    before = db.execute("SELECT * FROM payments").fetchall()
    path = f"{DRAFTS}/draft-legacy/quote"
    form = {"canonical_payment_code": SEEDED, "timing": "now"}
    denied = client.post(path, headers=headers, json=form)
    assert (denied.status_code, denied.json["error"]) == (409, "DRAFT_CONFLICT")
    assert db.execute("""
        SELECT action, accepted, rejection_code FROM boundary_audit_logs
    """).fetchall() == [("quote", False, "DRAFT_CONFLICT")]
    assert not db.execute("SELECT 1 FROM payment_drafts").fetchone()
    assert not db.execute("SELECT 1 FROM registry_quotes").fetchone()
    assert not db.execute("SELECT 1 FROM outbox_events").fetchone()
    assert db.execute("SELECT * FROM payments").fetchall() == before

    review = client.post(
        path, headers=headers, json=form | {"canonical_payment_code": OTHER}
    )
    assert review.status_code == 200, review.text
    assert review.json["payment_id"] == "legacy"
    assert db.execute("""
        SELECT d.draft_id, d.payment_id, q.quote_id::text FROM payment_drafts d
        JOIN registry_quotes q USING (company_id, payment_id)
    """).fetchall() == [("draft-legacy", "legacy", review.json["quote_id"])]


def test_mobile_save_keeps_web_draft_origin(client, db):
    web = client.application.test_client()
    _sign_in(web, "operator")
    draft_id = web.post("/drafts", data=CSRF).json["draft_id"]
    path = f"{DRAFTS}/{draft_id}"
    headers = login(client)
    typed = {"payment_code": SEEDED}
    bill = client.post(f"{path}/lookup", headers=headers, json=typed).json["bill"]
    fields = typed | bill | {"expense_details": ""}
    assert client.post(f"{path}/save", headers=headers, json=fields).status_code == 200
    assert db.execute("""
        SELECT d.entry_channel, p.entry_channel FROM payment_drafts d
        JOIN payments p USING (company_id, draft_id, payment_id)
    """).fetchall() == [("web", "web")]
