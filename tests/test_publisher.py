from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from uuid import uuid4

import pytest
from psycopg import errors
from psycopg.types.json import Jsonb

from payables import balances, dashboard, policy
from payables.app import create_app
from payables.calendar import SP
from payables.publisher import publish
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
    assert publish() == 9
    assert db.execute("SELECT payload FROM report_events").fetchall() == [(base,)]
    assert (
        db.execute("SELECT to_jsonb(q) - 'event_id' FROM event_quarantine q").fetchall()
        == [({"reason": "INVALID_EVENT"},)] * 8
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


@pytest.mark.parametrize("decision", ["reject", "approve"])
def test_real_workflow_keeps_member_context_and_distinct_observations(
    db, database_url, decision
):
    seed(db)
    db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
    db.execute("UPDATE companies SET ap_payment_execution_enabled=true")
    db.execute(
        "INSERT INTO mock_payment_outcomes VALUES ('clara-demo','bill-2','REGISTRY_TIMEOUT')"
    )
    policy.save(db, COMPANY, "demo-003", "none", None, NOW)
    policy.save(db, COMPANY, "demo-003", "one_approver", "demo-002", NOW)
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

    def authorize(action):
        otp = post(path + "/code", action=action).json
        return post(
            path + "/confirm",
            action=action,
            challenge_id=otp["challenge_id"],
            code=otp["mock_code"],
        ).json

    login("operator")
    draft = post("/drafts").json["draft_id"]
    assert (
        post(f"/drafts/{draft}/lookup", payment_code="not a boleto").status_code == 400
    )
    client.post(
        f"/drafts/{draft}/upload",
        data=b"private file",
        headers={"X-CSRF-Token": "test", "X-File-Extension": ".xml"},
    )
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
    bid = db.execute("SELECT batch_id FROM payment_batches").fetchone()[0]
    path = f"/batches/{bid}"
    assert authorize("submit")["status"] == "PENDING_APPROVAL"
    login("approver")
    if decision == "reject":
        assert post(path + "/reject", reason="WRONG_PAYEE").json["status"] == "REJECTED"
    else:
        assert authorize("approve")["status"] == "PROCESSING"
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
    if decision == "approve":
        assert {
            "ap_payment_approved",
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
