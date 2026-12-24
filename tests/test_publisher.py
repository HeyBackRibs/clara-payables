from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import uuid4

import pytest
from psycopg import errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from payables import balances, dashboard, policy, publisher
from payables.app import create_app
from payables.calendar import SP
from payables.publisher import _valid, publish
from payables.seed import DEMO_USERS, seed

COMPANY = "clara-demo"
NOW = datetime(2026, 12, 24, 12, tzinfo=SP)


def test_consumer_survives_ack_failure_without_changing_evidence(db):
    seed(db)
    dashboard.record_view(db, COMPANY, "operator", "overview", 2)
    assert publish() == 0  # Source transaction not committed yet.
    db.execute("""CREATE TRIGGER crash BEFORE UPDATE ON outbox_events
                  FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation()""")
    db.commit()
    with pytest.raises(errors.CheckViolation):
        publish()
    original = db.execute("SELECT * FROM outbox_events").fetchone()
    assert original[-1] is None
    assert db.execute("SELECT * FROM report_events").fetchall() == [original[:-1]]
    db.execute("DROP TRIGGER crash ON outbox_events")
    db.commit()
    assert publish() == 1
    assert publish() == 0
    assert db.execute("SELECT * FROM report_events").fetchall() == [original[:-1]]
    assert db.execute("SELECT * FROM event_quarantine").fetchall() == []
    for query in (
        "UPDATE outbox_events SET payload='{}'",
        "UPDATE outbox_events SET delivered_at_sp=NULL",
        "DELETE FROM outbox_events",
        "UPDATE report_events SET business_key='fork'",
        "TRUNCATE report_events",
    ):
        with pytest.raises(errors.CheckViolation), db.transaction():
            db.execute(query)


def test_conflicts_on_either_identity_and_harmless_business_replay(db):
    seed(db)
    for day in range(21, 24):
        balances.snapshot(db, COMPANY, NOW.replace(day=day, hour=23, minute=59))
    # Previous delivery by business key, conflicting content, then reused ID.
    db.execute("""INSERT INTO report_events
        SELECT CASE WHEN business_key LIKE '%23' THEN event_id ELSE gen_random_uuid() END,
               company_id, batch_id, event_name,
               CASE WHEN business_key LIKE '%23' THEN 'clara-demo:2026-12-20' ELSE business_key END,
               occurred_at_sp,
               CASE WHEN business_key LIKE '%22' THEN payload || '{"posted_balance_centavos":1}'
                    WHEN business_key LIKE '%23' THEN payload || '{"snapshot_date_sp":"2026-12-20"}'
                    ELSE payload END FROM outbox_events""")
    db.commit()
    assert publish() == 3
    assert db.execute("""SELECT business_key,reason FROM event_quarantine
        JOIN outbox_events USING(event_id) ORDER BY business_key""").fetchall() == [
        ("clara-demo:2026-12-22", "CONFLICT"),
        ("clara-demo:2026-12-23", "CONFLICT"),
    ]
    assert db.execute("SELECT count(*) FROM report_events").fetchone() == (3,)


def test_disallowed_fields_values_and_keys_stay_in_restricted_outbox(db):
    seed(db)
    base = {"user_role": "admin", "active_tab": "drafts", "pending_count": 0}
    for name, key, payload in (
        ("ap_dashboard_viewed", None, {**base, "otp": "123456"}),
        ("ap_dashboard_viewed", None, {**base, "user_role": "private@test.invalid"}),
        ("ap_dashboard_viewed", None, {**base, "pending_count": True}),
        ("ap_dashboard_viewed", None, {**base, "pending_count": int("1" * 47)}),
        ("ap_dashboard_viewed", None, {**base, "active_tab": ["private note"]}),
        ("ap_dashboard_viewed", "private note", base),
        ("ap_dashboard_viewed", None, {"active_tab": "drafts"}),
        ("ap_unknown", None, base),
        (
            "ap_payment_draft_started",
            "1" * 47,
            {
                "draft_id": "1" * 47,
                "entry_channel": "web",
                "source": "unselected",
            },
        ),
    ):
        eid = uuid4()
        db.execute(
            """INSERT INTO outbox_events VALUES (%s,%s,NULL,%s,%s,%s,%s,NULL)""",
            (eid, COMPANY, name, f"{COMPANY}:{key or eid}", NOW, Jsonb(payload)),
        )
    dashboard.record_view(db, COMPANY, "admin", "drafts", 0)
    db.commit()
    assert publish() == 10
    assert db.execute("SELECT payload FROM report_events").fetchall() == [(base,)]
    assert (
        db.execute("SELECT to_jsonb(q) - 'event_id' FROM event_quarantine q").fetchall()
        == [({"reason": "INVALID_EVENT"},)] * 9
    )


def test_oversized_json_integer_does_not_block_neighbor_or_replay(db):
    seed(db)
    dashboard.record_view(db, COMPANY, "admin", "drafts", 0)
    good = db.execute("SELECT event_id FROM outbox_events").fetchone()[0]
    bad = uuid4()
    db.execute(
        """INSERT INTO outbox_events
           SELECT %s,company_id,NULL,event_name,%s,occurred_at_sp - interval '1 second',
                  jsonb_set(payload,'{pending_count}',repeat('9',5000)::jsonb),NULL
           FROM outbox_events""",
        (bad, f"{COMPANY}:{bad}"),
    )
    db.execute("""CREATE TRIGGER crash BEFORE UPDATE ON outbox_events
                  FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation()""")
    db.commit()
    with pytest.raises(errors.CheckViolation):
        publish()
    db.execute("DROP TRIGGER crash ON outbox_events")
    db.commit()
    assert publish() == 2
    assert publish() == 0
    assert db.execute("SELECT event_id FROM report_events").fetchall() == [(good,)]
    assert db.execute("SELECT * FROM event_quarantine").fetchall() == [
        (bad, "INVALID_EVENT")
    ]


@pytest.mark.parametrize("at", ["0001-01-01 00:00:00+00", "10000-01-01 00:00:00+00"])
def test_out_of_range_timestamp_does_not_block_valid_neighbor(db, monkeypatch, at):
    connect = publisher.connect

    def utc_connect(dsn):
        conn = connect(dsn)
        conn.execute("SET TIME ZONE 'UTC'")
        return conn

    monkeypatch.setattr(publisher, "connect", utc_connect)
    seed(db)
    dashboard.record_view(db, COMPANY, "admin", "drafts", 0)
    bad = uuid4()
    db.execute(
        """INSERT INTO outbox_events
           SELECT %s,company_id,NULL,event_name,%s,%s::timestamptz,payload,NULL
           FROM outbox_events""",
        (bad, f"{COMPANY}:{bad}", at),
    )
    db.commit()
    assert publish() == 2
    assert db.execute("SELECT * FROM event_quarantine").fetchall() == [
        (bad, "INVALID_EVENT")
    ]
    assert (
        db.execute("SELECT event_id FROM report_events").fetchall()
        == db.execute(
            "SELECT event_id FROM outbox_events WHERE event_id<>%s", (bad,)
        ).fetchall()
    )


def test_concurrent_workers_skip_locked_rows_and_respect_limit(db, database_url):
    seed(db)
    for i in range(5):
        dashboard.record_view(db, COMPANY, "admin", "drafts", i)
    db.commit()
    db.execute("SELECT * FROM outbox_events LIMIT 1 FOR UPDATE")
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(publish, database_url, limit=2) for _ in range(2)]
        try:
            assert [job.result(timeout=5) for job in jobs] == [2, 2]
        finally:
            db.commit()
    assert publish() == 1
    assert db.execute("SELECT count(*) FROM report_events").fetchone() == (5,)


@pytest.fixture
def workflow(db, database_url):
    seed(db)
    db.commit()
    app = create_app(database_url)
    app.config.update(TESTING=True, QUOTE_CLOCK=lambda: NOW)
    client = app.test_client()

    def login(role):
        user, email = DEMO_USERS[role]
        with client.session_transaction() as state:
            state.update(
                company_id=COMPANY,
                user_id=user,
                email=email,
                role=role,
                csrf_token="test",
            )

    def post(path, **data):
        return client.post(path, data={"csrf_token": "test", **data})

    def authorize(path, action, **fields):
        otp = post(path + "/code", action=action, **fields).json
        return post(
            path + "/confirm",
            action=action,
            challenge_id=otp["challenge_id"],
            code=otp["mock_code"],
        ).json

    login("operator")
    return client, login, post, authorize


def _weekly_review(db, post):
    assert (
        post(
            "/weekly/review",
            week_start="2026-12-21",
            requested_date="2026-12-24",
            request_id=str(uuid4()),
            bill_id=["bill-1", "bill-2"],
        ).status_code
        == 303
    )
    return db.execute("SELECT batch_id FROM payment_batches").fetchone()[0]


def _standalone_review(post):
    draft = post("/drafts").json["draft_id"]
    code = "00090000010000000000000000000018616670000010001"
    for action in ("lookup", "save"):
        assert post(f"/drafts/{draft}/{action}", payment_code=code).status_code == 200
    return post(
        "/mock-registry/boletos/quote",
        draft_id=draft,
        canonical_payment_code=code,
        timing="now",
    ).json


@pytest.mark.parametrize("member", [False, True])
def test_pending_payment_cannot_supply_decision_evidence(db, workflow, member):
    _, _, post, authorize = workflow
    if member:
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
        db.execute("UPDATE companies SET ap_payment_execution_enabled=true")
        db.commit()
        bid = _weekly_review(db, post)
        result = authorize(f"/batches/{bid}", "submit")
    else:
        bid = None
        quote = _standalone_review(post)
        result = authorize(
            f"/payments/{quote['payment_id']}", "submit", quote_id=quote["quote_id"]
        )
    assert result["status"] == "PENDING_APPROVAL"
    pid = db.execute("SELECT payment_id FROM payments ORDER BY payment_id").fetchone()[
        0
    ]
    for name, actor, fields in (
        ("ap_payment_approved", "demo-001", {"approval_latency_ms": 0}),
        ("ap_payment_rejected", "demo-002", {"rejection_reason": "WRONG_PAYEE"}),
    ):
        payload = {"payment_id": pid, "approver_user_id": actor, **fields}
        db.execute(
            """INSERT INTO outbox_events VALUES (gen_random_uuid(),%s,%s,%s,%s,%s,%s,NULL)""",
            (COMPANY, bid, name, f"{COMPANY}:{pid}", NOW, Jsonb(payload)),
        )
    entry = str(uuid4())
    db.execute(
        """INSERT INTO outbox_events
           SELECT gen_random_uuid(),company_id,batch_id,'ap_payment_reversed',%s,%s,
                  jsonb_build_object('payment_id',payment_id,'bill_id',bill_id,
                     'reversal_entry_id',%s::text,'amount_centavos',amount_centavos,
                     'reversal_reason','PROVIDER_REVERSAL'),NULL
           FROM payments WHERE payment_id=%s""",
        (f"{COMPANY}:{entry}", NOW, entry, pid),
    )
    expected = {"ap_payment_approved", "ap_payment_rejected", "ap_payment_reversed"}
    if member:
        # Pending and automatic batches both have a null approved_by_user_id.
        db.execute("""INSERT INTO outbox_events
            SELECT gen_random_uuid(), company_id, batch_id, 'ap_batch_approved',
                   company_id || ':' || batch_id || ':' || authorized_terms_hash, submitted_at_sp,
                   jsonb_build_object('batch_id',batch_id,'approval_rule','none','approver_user_id',NULL,
                     'authorized_terms_hash',authorized_terms_hash,'total_centavos',total_centavos), NULL
            FROM payment_batches""")
        expected.add("ap_batch_approved")
    db.commit()
    publish()
    assert set(
        db.execute("""SELECT event_name,reason FROM event_quarantine
            JOIN outbox_events USING(event_id)""")
    ) == {(name, "INVALID_EVENT") for name in expected}
    assert not db.execute(
        "SELECT 1 FROM report_events WHERE event_name=ANY(%s)", (list(expected),)
    ).fetchone()


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_standalone_decisions_survive_later_policy_change(db, workflow, decision):
    client, login, post, authorize = workflow
    quote = _standalone_review(post)
    path = f"/payments/{quote['payment_id']}"
    fields = {"quote_id": quote["quote_id"]}
    assert authorize(path, "submit", **fields)["status"] == "PENDING_APPROVAL"
    login("approver")
    later = NOW.replace(second=1, microsecond=999)
    client.application.config["QUOTE_CLOCK"] = lambda: later
    if decision == "approve":
        assert authorize(path, "approve", **fields)["status"] == "AUTHORIZED"
    else:
        assert post(path + "/reject", reason="WRONG_PAYEE").json["status"] == "REJECTED"
    policy.save(db, COMPANY, "demo-003", "none", None, NOW.replace(second=2))
    db.commit()
    publish()
    assert db.execute("SELECT * FROM event_quarantine").fetchall() == []
    assert db.execute("""SELECT event_name FROM report_events
        WHERE event_name LIKE 'ap_payment_%' AND payload ? 'payment_id'
        ORDER BY event_name""").fetchall() == [
        ("ap_payment_approved" if decision == "approve" else "ap_payment_rejected",),
        ("ap_payment_submitted",),
    ]


@pytest.mark.parametrize("changed", [False, True])
def test_money_events_reject_changed_source_values(db, workflow, changed):
    _, _, post, authorize = workflow
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.execute("UPDATE companies SET ap_payment_execution_enabled=true")
    policy.save(db, COMPANY, "demo-003", "none", None, NOW)
    if changed:
        # The first refusal fences the second member before adapter acceptance.
        db.execute(
            "INSERT INTO mock_payment_outcomes VALUES ('clara-demo','bill-1','AMOUNT_CHANGED')"
        )
    db.commit()
    bid = _weekly_review(db, post)
    result = authorize(f"/batches/{bid}", "submit")
    assert result["status"] == ("FAILED" if changed else "SETTLED")
    publish()
    assert db.execute("SELECT * FROM event_quarantine").fetchall() == []
    # Alter the consumer's copy, not the append-only outbox.
    with db.cursor(row_factory=dict_row) as cur:
        for name, field in (
            ("ap_registry_quote_fetched", "interest_centavos"),
            ("ap_batch_dispatched", "total_centavos"),
            ("ap_payment_execution_attempted", "attempt_number"),
            ("ap_payment_failed", "attempt_number")
            if changed
            else ("ap_payment_settled", "amount_centavos"),
            ("ap_reconciliation_logged", "ledger_delta_centavos"),
            ("ap_batch_completed", "paid_centavos"),
        ):
            event = cur.execute(
                "SELECT * FROM outbox_events WHERE event_name=%s LIMIT 1", (name,)
            ).fetchone()
            assert _valid(db, event), name
            event["payload"][field] += 1
            assert not _valid(db, event), name


@pytest.mark.parametrize("decision", ["reject", "approve", "automatic"])
def test_real_workflow_keeps_member_context_and_distinct_observations(
    db, workflow, decision
):
    client, login, post, authorize = workflow
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.execute("UPDATE companies SET ap_payment_execution_enabled=true")
    db.execute(
        "INSERT INTO mock_payment_outcomes VALUES ('clara-demo','bill-2','REGISTRY_TIMEOUT')"
    )
    policy.save(db, COMPANY, "demo-003", "none", None, NOW)
    if decision != "automatic":
        policy.save(db, COMPANY, "demo-003", "one_approver", "demo-002", NOW)
    db.commit()
    draft = post("/drafts").json["draft_id"]
    assert (
        post(f"/drafts/{draft}/lookup", payment_code="not a boleto").status_code == 400
    )
    client.post(
        f"/drafts/{draft}/upload",
        data=b"private file",
        headers={"X-CSRF-Token": "test", "X-File-Extension": ".xml"},
    )
    bid = _weekly_review(db, post)
    path = f"/batches/{bid}"
    result = authorize(path, "submit")
    if decision != "automatic":
        assert result["status"] == "PENDING_APPROVAL"
        login("approver")
    if decision == "reject":
        assert post(path + "/reject", reason="WRONG_PAYEE").json["status"] == "REJECTED"
    else:
        if decision == "approve":
            result = authorize(path, "approve")
        assert result["status"] == "PROCESSING"
        db.execute("""INSERT INTO mock_payment_updates (idempotency_key,outcome)
            SELECT idempotency_key, CASE bill_id WHEN 'bill-1' THEN 'REVERSED' ELSE 'INVALID_PAYEE_DATA' END
            FROM payments""")
        db.commit()
        assert post(path + "/reconcile").json["status"] == "PARTIALLY_SETTLED"
    total = db.execute("SELECT count(*) FROM outbox_events").fetchone()[0]
    assert publish() == total
    assert db.execute("SELECT * FROM event_quarantine").fetchall() == []
    assert db.execute("SELECT count(*) FROM report_events").fetchone() == (total,)
    names = {
        row[0] for row in db.execute("SELECT DISTINCT event_name FROM report_events")
    }
    assert {
        "ap_approval_policy_updated",
        "ap_payment_draft_started",
        "ap_bill_uploaded",
        "ap_bill_validation_rejected",
        "ap_batch_created",
        "ap_registry_quote_fetched",
        "ap_payment_submitted",
    } <= names
    if decision != "reject":
        assert ("ap_payment_approved" in names) == (decision == "approve")
        assert {
            "ap_batch_approved",
            "ap_batch_dispatched",
            "ap_payment_execution_attempted",
            "ap_payment_settled",
            "ap_payment_failed",
            "ap_payment_reversed",
            "ap_payment_timeout_observed",
            "ap_reconciliation_logged",
            "ap_batch_completed",
        } <= names
    else:
        assert "ap_payment_rejected" in names
    assert db.execute(
        """SELECT count(*),count(DISTINCT occurred_at_sp) FROM report_events
        WHERE event_name='ap_payment_submitted' AND batch_id=%s""",
        (bid,),
    ).fetchone() == (2, 1)
    assert (
        db.execute("""SELECT log_id FROM reconciliation_logs EXCEPT
        SELECT split_part(business_key,':',2) FROM report_events WHERE event_name='ap_reconciliation_logged'""").fetchall()
        == []
    )
