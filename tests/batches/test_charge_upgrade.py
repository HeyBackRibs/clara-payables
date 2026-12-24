from datetime import datetime, timedelta
from pathlib import Path

import pytest
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

from payables import (
    authorization,
    balances,
    batches,
    db,
    dispatch,
    reservation,
    settlement,
    weekly,
)
from payables.adapter import local_registry
from payables.calendar import SP
from payables.seed import seed
from tests.batches.conftest import Run

COMPANY = "clara-demo"
NOW = datetime(2026, 12, 28, 12, tzinfo=SP)


@pytest.fixture
def legacy(_cluster):
    dsn = make_conninfo(_cluster.info.dsn, dbname="payables_charge_upgrade")
    _cluster.execute("CREATE DATABASE payables_charge_upgrade")
    try:
        with db.connect(dsn) as conn:
            with conn.transaction():
                conn.execute(
                    "CREATE TABLE schema_migrations (version text PRIMARY KEY)"
                )
                for path in sorted((Path(__file__).parents[2] / "sql").glob("*.sql")):
                    if path.name >= "032":
                        break
                    conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute(
                        "INSERT INTO schema_migrations VALUES (%s)", (path.name,)
                    )
                seed(conn)
            yield conn, dsn
    finally:
        _cluster.execute("DROP DATABASE payables_charge_upgrade WITH (FORCE)")


def _reserve(conn):
    # Fixed historical prices, checked by 012 against the printed holiday and Saturday.
    conn.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true, approval_rule='none',
            approver_user_id=NULL, daily_limit_centavos=21000;
        INSERT INTO ledger_entries VALUES ('top-up','clara-demo',NULL,'FUNDING',1000,21000,
            '2026-12-28 09:00 America/Sao_Paulo');
        INSERT INTO bills (company_id,bill_id,type,source,payment_code,canonical_payment_code,
            due_date,amount_centavos,fine_centavos,daily_interest_centavos,payee_name,
            payee_document,late_terms_verified)
        SELECT 'clara-demo',id,'boleto','typed',code,code,due,10001,200,3,'Gráfica Ipê',
            '00000000000004',true FROM (VALUES
            ('holiday','00190000330000000000000000000000116710000010001',DATE '2026-12-25'),
            ('saturday','00190000330000000000000000000000716720000010001',DATE '2026-12-26')
        ) AS old(id,code,due);
        INSERT INTO payment_batches (company_id,batch_id,batch_idempotency_key,request_id,
            payload_hash,week_start,requested_date,effective_settlement_date,requester_user_id,
            status,item_count,total_centavos)
        VALUES ('clara-demo','legacy','batch-key',gen_random_uuid(),'review','2026-12-21',
            '2026-12-28','2026-12-28','demo-001','DRAFT',2,NULL);
        INSERT INTO registry_quotes (quote_id,company_id,batch_id,bill_id,draft_id,quoted_at_sp,
            requested_date,settlement_date,is_scheduled,rail,payee_document,due_date,
            principal_centavos,fine_centavos,daily_interest_centavos,interest_centavos,quote_centavos)
        SELECT gen_random_uuid(),company_id,'legacy',bill_id,bill_id,'2026-12-28 11:59 America/Sao_Paulo',
            '2026-12-28','2026-12-28',false,type,payee_document,due_date,amount_centavos,
            fine_centavos,daily_interest_centavos,interest,total
        FROM bills JOIN (VALUES ('holiday',9,10210),('saturday',6,10207))
            AS old(bill_id,interest,total) USING (bill_id)
    """)
    batch = batches.lock_batch(conn, COMPANY, "legacy")
    rows = batches._members(conn, batch)
    total, digest = weekly.reviewed_terms(rows, NOW.date())
    conn.execute(
        """UPDATE payment_batches SET total_centavos=%s, reviewed_terms_hash=%s
           WHERE batch_id='legacy'""",
        (total, digest),
    )
    batch = batches.lock_batch(conn, COMPANY, "legacy")
    batches._eligible(conn, batch, rows, "submit")
    batches._submit(conn, batch, rows, NOW)
    batches._approve(conn, batch, rows, NOW)
    members = [
        authorization.payment(conn, COMPANY, q["pid"], batch_id="legacy") for q in rows
    ]
    available = reservation.funds(conn, COMPANY, total, NOW.date())
    return batches.release(conn, batch, members, NOW, available)


def _accept_timeout(conn, dsn, first):
    with conn.transaction():
        p = dispatch.lock(conn, COMPANY, first.payment_id, batch_id="legacy")
        conn.execute(
            "UPDATE payments SET dispatch_state='DISPATCHING' WHERE payment_id=%s",
            (first.payment_id,),
        )
        settlement.observe(conn, p, NOW, "DISPATCH_STARTED")
    key = p["idempotency_key"]
    receipt = {"payload": reservation.payload(p), "outcome": "REGISTRY_TIMEOUT"}
    with conn.transaction():
        conn.execute(
            """INSERT INTO adapter_acceptance VALUES (%s,%s,'ACCEPTED',%s,%s,%s)""",
            (key, COMPANY, NOW, NOW, Jsonb(receipt)),
        )
        conn.execute(
            "UPDATE payments SET attempted_at_sp=%s WHERE payment_id=%s",
            (NOW, first.payment_id),
        )
        settlement.attempted(conn, p, NOW)
    registry = local_registry(dsn, COMPANY, lambda: NOW)
    with registry.application.app_context():
        dispatch.reconcile(
            dsn, registry, COMPANY, first.payment_id, key, batch_id="legacy"
        )
    return key


def test_upgrade_preserves_accepted_timeout_and_fences_unsent_sibling(legacy, sends):
    conn, dsn = legacy
    with conn.transaction():
        first, second = _reserve(conn)
    key = _accept_timeout(conn, dsn, first)
    with conn.transaction():
        (other_key,) = conn.execute(
            "SELECT idempotency_key FROM payments WHERE payment_id=%s",
            (second.payment_id,),
        ).fetchone()
        assert conn.execute(
            "SELECT bill_id,dispatch_state FROM payments ORDER BY bill_id"
        ).fetchall() == [
            ("holiday", "DISPATCH_SENT_UNKNOWN"),
            ("saturday", "RESERVED_UNSENT"),
        ]
        db.migrate(conn)
        assert balances.balance(conn, COMPANY)["active_holds_centavos"] == 20417

    for resolved in (False, True):
        if resolved:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO mock_payment_updates (idempotency_key,outcome) VALUES (%s,'PAID')",
                    (key,),
                )
        for _ in range(2):
            run = Run(conn, dsn)
            run.now = NOW + timedelta(seconds=1)
            registry = local_registry(dsn, COMPANY, run.app.config["QUOTE_CLOCK"])
            with run.app.app_context():
                stopped = dispatch.send(
                    dsn, registry, COMPANY, second, batch_id="legacy"
                )
            assert stopped["rejection_code"] == "AMOUNT_CHANGED"
            result = run.post("/batches/legacy/reconcile").json
            assert result["status"] == (
                "PARTIALLY_SETTLED" if resolved else "PROCESSING"
            )
            assert result["invalidated"] and not sends
            with conn.transaction():
                assert balances.balance(conn, COMPANY)["active_holds_centavos"] == (
                    0 if resolved else 10210
                )
                assert conn.execute("""
                    SELECT bill_id,charge_from,fine_centavos,interest_centavos,quote_centavos
                    FROM registry_quotes WHERE NOT is_recheck ORDER BY bill_id
                """).fetchall() == [
                    ("holiday", None, 200, 9, 10210),
                    ("saturday", None, 200, 6, 10207),
                ]

    assert conn.execute("""
        SELECT bill_id,entry_type,l.amount_centavos FROM ledger_entries l
        JOIN payments USING (company_id,payment_id) ORDER BY bill_id,entry_type
    """).fetchall() == [
        ("holiday", "DEBIT", 10210),
        ("holiday", "HOLD", 10210),
        ("saturday", "HOLD", 10207),
        ("saturday", "RELEASE", 10207),
    ]
    assert conn.execute("""
        SELECT bill_id,decision,r.status,r.idempotency_key,r.registry_quote_centavos
        FROM reconciliation_logs r JOIN adapter_acceptance USING (company_id,idempotency_key)
        WHERE r.status IN ('CONFIRMED_PAID','DEFINITIVE_FAILED') ORDER BY bill_id
    """).fetchall() == [
        ("holiday", "ACCEPTED", "CONFIRMED_PAID", key, 10210),
        ("saturday", "FENCED_UNSENT", "DEFINITIVE_FAILED", other_key, 10207),
    ]
    assert conn.execute(
        "SELECT count(*) FROM outbox_events WHERE event_name='ap_batch_completed'"
    ).fetchone() == (1,)
