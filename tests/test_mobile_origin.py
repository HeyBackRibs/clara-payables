from uuid import uuid4

import pytest

from payables import capture, drafts, publisher
from payables.seed import seed
from tests.batches.conftest import Run

COMPANY = "clara-demo"
USER = "demo-001"
CODE = "00090000010000000000000000000018616670000010001"


@pytest.mark.parametrize("origin,spoof", [("web", "mobile"), ("mobile", "web")])
def test_draft_origin_survives_save_replay_and_event_delivery(db, origin, spoof):
    seed(db)
    draft = capture.start_draft(db, COMPANY, USER, entry_channel=origin)
    db.commit()
    drafts.lookup(db, COMPANY, USER, draft, CODE, "typed")
    saved = drafts.save(db, COMPANY, USER, draft, CODE, {"entry_channel": spoof})
    assert drafts.save(db, COMPANY, USER, draft, CODE, {}) == saved
    assert db.execute("""
        SELECT d.entry_channel, p.entry_channel FROM payment_drafts d
        JOIN payments p USING (company_id, draft_id, payment_id)
    """).fetchall() == [(origin, origin)]

    bad = str(uuid4())
    capture._event(
        db,
        COMPANY,
        "ap_payment_draft_started",
        {"draft_id": bad, "entry_channel": "other", "source": "unselected"},
        bad,
    )
    db.commit()
    assert publisher.publish() == 2
    assert db.execute("SELECT payload FROM report_events").fetchall() == [
        ({"draft_id": draft, "entry_channel": origin, "source": "unselected"},)
    ]
    assert db.execute("SELECT reason FROM event_quarantine").fetchall() == [
        ("INVALID_EVENT",)
    ]


@pytest.mark.parametrize("weekly", [False, True], ids=["manual", "batch"])
def test_web_replacement_follows_mobile_payment_origin(db, database_url, weekly):
    seed(db)
    db.execute("""
        INSERT INTO payments (company_id, payment_id, bill_id, requester_user_id,
            idempotency_key, payload_hash, amount_centavos, rail, entry_channel, status, attempt_id)
        VALUES ('clara-demo', 'prior', 'bill-1', 'demo-001', 'key', 'terms', 10001,
                'boleto', 'mobile', 'CANCELED', 'attempt')
    """)
    if weekly:
        db.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
        db.execute("UPDATE companies SET ap_payment_execution_enabled=true")
        db.commit()
        run = Run(db, database_url)
        batch = run.review(ids=("bill-1",))
        assert run.confirm(batch, run.code(batch)).json["status"] == "PENDING_APPROVAL"
    else:
        draft = capture.start_draft(db, COMPANY, USER)
        drafts.lookup(db, COMPANY, USER, draft, CODE, "typed")
        drafts.save(db, COMPANY, USER, draft, CODE, {})
    # A manual draft starts on web; a generated member draft follows the payment.
    assert db.execute("""
        SELECT p.supersedes_payment_id, p.entry_channel, d.entry_channel FROM payments p
        JOIN payment_drafts d USING (company_id, draft_id, payment_id)
    """).fetchall() == [("prior", "mobile", "mobile" if weekly else "web")]
