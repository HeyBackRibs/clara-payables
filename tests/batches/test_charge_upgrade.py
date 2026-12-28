import csv
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path

import pytest
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from payables import (
    authorization,
    balances,
    batches,
    boletos,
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
def legacy(_cluster, request):
    first_pending = getattr(request, "param", "032")
    dsn = make_conninfo(_cluster.info.dsn, dbname="payables_charge_upgrade")
    _cluster.execute("CREATE DATABASE payables_charge_upgrade")
    try:
        with db.connect(dsn) as conn:
            with conn.transaction():
                conn.execute(
                    "CREATE TABLE schema_migrations (version text PRIMARY KEY)"
                )
                for path in sorted((Path(__file__).parents[2] / "sql").glob("*.sql")):
                    if path.name >= first_pending:
                        break
                    conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute(
                        "INSERT INTO schema_migrations VALUES (%s)", (path.name,)
                    )
                seed(conn)
            yield conn, dsn
    finally:
        _cluster.execute("DROP DATABASE payables_charge_upgrade WITH (FORCE)")


def _reserve(conn, fine, holiday_interest, saturday_interest, *, rates=(200, 3)):
    conn.execute("""
        UPDATE global_flags SET ap_payment_execution_enabled=true;
        UPDATE companies SET ap_payment_execution_enabled=true, approval_rule='none',
            approver_user_id=NULL, daily_limit_centavos=21000;
        INSERT INTO ledger_entries VALUES ('top-up','clara-demo',NULL,'FUNDING',1000,21000,
            '2026-12-28 09:00 America/Sao_Paulo');
        INSERT INTO payment_batches (company_id,batch_id,batch_idempotency_key,request_id,
            payload_hash,week_start,requested_date,effective_settlement_date,requester_user_id,
            status,item_count,total_centavos)
        VALUES ('clara-demo','legacy','batch-key',gen_random_uuid(),'review','2026-12-21',
            '2026-12-28','2026-12-28','demo-001','DRAFT',2,NULL);
    """)
    conn.execute(
        """INSERT INTO bills (company_id,bill_id,type,source,payment_code,canonical_payment_code,
            due_date,amount_centavos,fine_centavos,daily_interest_centavos,payee_name,
            payee_document,late_terms_verified)
        SELECT 'clara-demo',id,'boleto','typed',code,code,due,10001,%s,%s,'Gráfica Ipê',
            '00000000000004',true FROM (VALUES
            ('holiday','00190000330000000000000000000000116710000010001',DATE '2026-12-25'),
            ('saturday','00190000330000000000000000000000716720000010001',DATE '2026-12-26')
        ) AS old(id,code,due)""",
        rates,
    )
    conn.execute(
        """INSERT INTO registry_quotes (quote_id,company_id,batch_id,bill_id,draft_id,quoted_at_sp,
            requested_date,settlement_date,is_scheduled,rail,payee_document,due_date,
            principal_centavos,fine_centavos,daily_interest_centavos,interest_centavos,quote_centavos)
        SELECT gen_random_uuid(),company_id,'legacy',bill_id,bill_id,'2026-12-28 11:59 America/Sao_Paulo',
            '2026-12-28','2026-12-28',false,type,payee_document,due_date,amount_centavos,
            %s,daily_interest_centavos,interest,amount_centavos + %s + interest
        FROM bills JOIN (VALUES ('holiday',%s),('saturday',%s))
            AS old(bill_id,interest) USING (bill_id)""",
        (fine, fine, holiday_interest, saturday_interest),
    )
    return _release_batch(conn, NOW)


def _release_batch(conn, now):
    batch = batches.lock_batch(conn, COMPANY, "legacy")
    # Build the reservation from columns that existed before the rate migration.
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("""
            SELECT q.*, b.canonical_payment_code, b.type, b.source,
                   NULL AS pid, NULL AS idempotency_key
            FROM registry_quotes q JOIN bills b USING (company_id, bill_id)
            WHERE q.company_id='clara-demo' AND q.batch_id='legacy' AND NOT q.is_recheck
            ORDER BY q.bill_id
        """).fetchall()
    total, digest = weekly.reviewed_terms(rows, now.date())
    conn.execute(
        """UPDATE payment_batches SET total_centavos=%s, reviewed_terms_hash=%s
           WHERE batch_id='legacy'""",
        (total, digest),
    )
    batch = batches.lock_batch(conn, COMPANY, "legacy")
    batches._eligible(conn, batch, rows, "submit")
    batches._submit(conn, batch, rows, now)
    batches._approve(conn, batch, rows, now)
    members = [
        authorization.payment(conn, COMPANY, q["pid"], batch_id="legacy") for q in rows
    ]
    available = reservation.funds(conn, COMPANY, total, now.date())
    return batches.release(conn, batch, members, now, available)


def _open_code(index):
    fields = ("001900003", "0000000000", f"{index:010d}")
    prefix = "".join(field + str(boletos._field_digit(field)) for field in fields)
    digit = boletos._general_digit(prefix + "0" * 15)
    return f"{prefix}{digit}{'0' * 14}"


@pytest.mark.parametrize(
    "batch_amount,single_amount,daily,verified_first",
    [
        (1999, 10001, 3, None),
        (25, 25, 0, None),  # At 25 only the nominal fine changes.
        pytest.param(25, 25, 0, True, id="verified-first"),
        pytest.param(25, 25, 0, False, id="unverified-first"),
    ],
)
def test_upgrade_fences_on_time_reservations_with_unverified_zero_rates(
    legacy, sends, batch_amount, single_amount, daily, verified_first
):
    conn, dsn = legacy
    run = Run(conn, dsn)
    run.policy("none")
    now = run.now
    # Build typed drafts against the original schema, before draft channels existed.
    pid = "single"
    with conn.transaction():
        conn.execute(
            """INSERT INTO bills (company_id,bill_id,type,source,payment_code,canonical_payment_code,
                due_date,amount_centavos,fine_centavos,daily_interest_centavos,payee_name,
                payee_document,late_terms_verified)
            SELECT 'clara-demo',id,'boleto','typed',code,code,due,amount,0,0,'Gráfica Ipê',
                '00000000000004',false FROM (VALUES
                ('first',%s,DATE '2026-12-24',%s), ('second',%s,DATE '2026-12-24',%s),
                ('single',%s,DATE '2026-12-25',%s)) AS old(id,code,due,amount)""",
            (
                _open_code(1),
                batch_amount,
                _open_code(2),
                batch_amount,
                _open_code(3),
                single_amount,
            ),
        )
        conn.execute("""
            INSERT INTO payments (company_id,payment_id,bill_id,draft_id,requester_user_id,
                idempotency_key,payload_hash,amount_centavos,rail,entry_channel,status)
            SELECT company_id,bill_id,bill_id,bill_id,'demo-001',gen_random_uuid(),'terms',
                amount_centavos,'boleto','web','DRAFT' FROM bills WHERE NOT late_terms_verified;
            INSERT INTO payment_drafts (company_id,draft_id,requester_user_id,payment_id,
                source,canonical_payment_code)
            SELECT company_id,draft_id,requester_user_id,payment_id,source,canonical_payment_code
            FROM payments JOIN bills USING (company_id,bill_id);
        """)
        # Before 032 an on-time review recorded the typed bill's placeholder rates.
        conn.execute("""
            UPDATE global_flags SET ap_payment_execution_enabled=true;
            UPDATE companies SET ap_payment_execution_enabled=true;
            INSERT INTO payment_batches (company_id,batch_id,batch_idempotency_key,request_id,
                payload_hash,week_start,requested_date,effective_settlement_date,requester_user_id,
                status,item_count,total_centavos)
            VALUES ('clara-demo','legacy','batch-key',gen_random_uuid(),'review','2026-12-21',
                '2026-12-24','2026-12-24','demo-001','DRAFT',2,NULL);
        """)
        conn.execute(
            """INSERT INTO registry_quotes (quote_id,company_id,bill_id,payment_id,batch_id,draft_id,
                quoted_at_sp,requested_date,settlement_date,is_scheduled,rail,payee_document,due_date,
                principal_centavos,fine_centavos,daily_interest_centavos,interest_centavos,quote_centavos)
            SELECT gen_random_uuid(),company_id,bill_id,
                CASE WHEN p.payment_id=%(pid)s THEN p.payment_id END,
                CASE WHEN p.payment_id<>%(pid)s THEN 'legacy' END,
                CASE WHEN p.payment_id<>%(pid)s THEN p.draft_id END,
                '2026-12-24 11:59 America/Sao_Paulo','2026-12-24','2026-12-24',false,
                b.type,b.payee_document,b.due_date,b.amount_centavos,0,b.daily_interest_centavos,
                0,b.amount_centavos
            FROM payments p JOIN bills b USING (company_id,bill_id) WHERE NOT b.late_terms_verified""",
            {"pid": pid},
        )
        if verified_first is not None:
            conn.execute(
                """UPDATE bills SET late_terms_verified=true, fine_centavos=0,
                       daily_interest_centavos=0 WHERE bill_id='first'"""
            )
        conn.execute("""
            UPDATE payments p SET review_quote_id=q.quote_id FROM registry_quotes q
            WHERE p.payment_id=q.payment_id
        """)
        p = dispatch.lock(conn, COMPANY, pid)
        bill = authorization._lock_review(conn, p, "submit")
        digest = authorization.check_terms(conn, p, "submit", bill, now, {})
        authorization._record(conn, p, "submit", digest, now)
        p = authorization.payment(conn, COMPANY, pid)
        available = reservation.funds(conn, COMPANY, p["total"], now.date())
        single = reservation.claim(conn, p, now, available)
        first, second = _release_batch(conn, now)
        if verified_first is not None:
            (verified_pid,) = conn.execute(
                "SELECT payment_id FROM payments WHERE batch_id='legacy' AND bill_id='first'"
            ).fetchone()
            if (first.payment_id == verified_pid) != verified_first:
                first, second = second, first

    with conn.transaction():
        db.migrate(conn)
        assert (
            conn.execute("""
            SELECT d.entry_channel, p.entry_channel
            FROM payment_drafts d JOIN payments p USING (company_id, payment_id)
        """).fetchall()
            == [("web", "web")] * 3
        )
        held = balances.balance(conn, COMPANY)["active_holds_centavos"]
        assert held == 2 * batch_amount + single_amount

    run.now += timedelta(seconds=1)
    registry = local_registry(dsn, COMPANY, run.app.config["QUOTE_CLOCK"])
    with run.app.app_context():
        for _ in range(2):
            for claim, batch in ((single, None), (first, "legacy"), (second, "legacy")):
                stopped = dispatch.send(dsn, registry, COMPANY, claim, batch_id=batch)
                assert stopped["rejection_code"] == "AMOUNT_CHANGED"
                assert not sends

    assert conn.execute("""
        SELECT p.payment_id,q.quote_centavos,q.fine_centavos,q.daily_interest_centavos,q.charge_from,
               a.decision,p.attempted_at_sp,l.entry_type,l.amount_centavos
        FROM payments p JOIN registry_quotes q ON q.quote_id=p.review_quote_id
        JOIN adapter_acceptance a ON a.idempotency_key=p.idempotency_key
        JOIN ledger_entries l ON l.payment_id=p.payment_id
        ORDER BY p.payment_id,l.entry_type
    """).fetchall() == [
        (claim_id, amount, 0, 0, None, "FENCED_UNSENT", None, kind, amount)
        for claim_id, amount in sorted(
            [
                (first.payment_id, batch_amount),
                (second.payment_id, batch_amount),
                (pid, single_amount),
            ]
        )
        for kind in ("HOLD", "RELEASE")
    ]
    nominal_fine = {10001: 200, 25: 0}[single_amount]
    assert conn.execute(
        """SELECT rejection_code,nominal_fine_centavos,daily_interest_centavos,
                  fine_ppm,daily_interest_ppm,fine_centavos,interest_centavos,quote_centavos
           FROM registry_quotes WHERE payment_id=%s AND charge_from IS NOT NULL""",
        (pid,),
    ).fetchall() == [
        ("AMOUNT_CHANGED", nominal_fine, daily, 20000, 330, None, None, None)
    ]
    assert conn.execute("""
        SELECT authorization_invalidated_at_sp IS NOT NULL FROM payment_batches
    """).fetchone() == (True,)


def _open_saturday(db):
    db.execute("""UPDATE provider_calendar SET is_business_day=true,
                  business_open_time='08:00', business_close_time='18:00',
                  boleto_cutoff_time='17:00' WHERE business_date='2026-12-26'""")
    db.commit()


@pytest.mark.parametrize("legacy", ["033"], indirect=True)
@pytest.mark.parametrize("linked", [False, True], ids=["032", "v2"])
def test_csv_requires_explicit_quote_for_equal_total_calendar_refusal(legacy, linked):
    conn, dsn = legacy
    with conn.transaction():
        if linked:
            db.migrate(conn)
        holiday, saturday = _reserve(conn, 0, 0, 0, rates=(0, 0))

    _open_saturday(conn)
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        p = dispatch.lock(conn, COMPANY, saturday.payment_id, batch_id="legacy")
        # Both schemas calculate grace on insert, even when every charge is zero.
        fresh = cur.execute(
            """INSERT INTO registry_quotes (quote_id,company_id,batch_id,bill_id,draft_id,
                quoted_at_sp,requested_date,settlement_date,is_scheduled,rail,payee_document,
                due_date,principal_centavos,fine_centavos,daily_interest_centavos,
                interest_centavos,quote_centavos,is_recheck)
            SELECT gen_random_uuid(),company_id,batch_id,bill_id,draft_id,%s,requested_date,
                settlement_date,is_scheduled,rail,payee_document,due_date,principal_centavos,
                fine_centavos,daily_interest_centavos,interest_centavos,quote_centavos,true
            FROM registry_quotes WHERE quote_id=%s RETURNING *""",
            (NOW, p["review_quote_id"]),
        ).fetchone()
        assert conn.execute("""
            SELECT charge_from::text, settlement_date-charge_from, quote_centavos
            FROM registry_quotes WHERE bill_id='saturday' ORDER BY is_recheck
        """).fetchall() == [("2026-12-28", 0, 10001), ("2026-12-26", 2, 10001)]
        dispatch.fence(conn, p, NOW, "AMOUNT_CHANGED", fresh if linked else None)
        dispatch.finish(conn, p, NOW, "AMOUNT_CHANGED")

    with conn.transaction():
        db.migrate(conn)
    response = Run(conn, dsn).login("admin").get("/account/reconciliation.csv")
    assert response.status_code == 200
    rows = list(csv.DictReader(StringIO(response.text)))

    assert len(rows) == 4
    for claim in (holiday, saturday):
        review, refusal = [r for r in rows if r["payment_id"] == claim.payment_id]
        assert review["status"] == "CLAIM_ACQUIRED"
        assert review["effective_due_date"] == "2026-12-28"
        assert review["days_late"] == review["interest_days"] == "0"
        assert refusal["status"] == "DEFINITIVE_FAILED"
        assert refusal["rejection_code"] == "AMOUNT_CHANGED"
        assert (
            refusal["registry_quote_centavos"]
            == refusal["principal_centavos"]
            == "10001"
        )
        assert refusal["fine_centavos"] == refusal["interest_centavos"] == "0"
        if linked and claim == saturday:
            assert refusal["effective_due_date"] == "2026-12-26"
            assert refusal["days_late"] == refusal["interest_days"] == "2"
            assert refusal["daily_interest_centavos"] == "0"
        else:
            assert not any(
                refusal[key]
                for key in (
                    "pricing_version",
                    "due_date",
                    "effective_due_date",
                    "settlement_date",
                    "days_late",
                    "interest_days",
                    "fine_ppm",
                    "daily_interest_ppm",
                    "nominal_fine_centavos",
                    "daily_interest_centavos",
                )
            )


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


@pytest.mark.parametrize(
    "legacy,charge_from,fine,holiday_interest,saturday_interest",
    [
        pytest.param("032", None, 200, 9, 6, id="pre-032"),
        # 032 already grants grace on Monday: only the pricing version changes.
        pytest.param("033", NOW.date(), 0, 0, 0, id="032"),
    ],
    indirect=["legacy"],
)
def test_upgrade_preserves_accepted_timeout_and_fences_unsent_sibling(
    legacy, sends, charge_from, fine, holiday_interest, saturday_interest
):
    conn, dsn = legacy
    accepted = 10001 + fine + holiday_interest
    unsent = 10001 + fine + saturday_interest
    with conn.transaction():
        first, second = _reserve(conn, fine, holiday_interest, saturday_interest)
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
        held = balances.balance(conn, COMPANY)["active_holds_centavos"]
        assert held == accepted + unsent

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
                    0 if resolved else accepted
                )
                assert conn.execute("""
                    SELECT bill_id,pricing_version,charge_from,fine_centavos,interest_centavos,
                           quote_centavos
                    FROM registry_quotes WHERE NOT is_recheck ORDER BY bill_id
                """).fetchall() == [
                    ("holiday", None, charge_from, fine, holiday_interest, accepted),
                    ("saturday", None, charge_from, fine, saturday_interest, unsent),
                ]

    assert conn.execute("""
        SELECT bill_id,entry_type,l.amount_centavos FROM ledger_entries l
        JOIN payments USING (company_id,payment_id) ORDER BY bill_id,entry_type
    """).fetchall() == [
        ("holiday", "DEBIT", accepted),
        ("holiday", "HOLD", accepted),
        ("saturday", "HOLD", unsent),
        ("saturday", "RELEASE", unsent),
    ]
    assert conn.execute("""
        SELECT bill_id,decision,r.status,r.idempotency_key,r.registry_quote_centavos
        FROM reconciliation_logs r JOIN adapter_acceptance USING (company_id,idempotency_key)
        WHERE r.status IN ('CONFIRMED_PAID','DEFINITIVE_FAILED') ORDER BY bill_id
    """).fetchall() == [
        ("holiday", "ACCEPTED", "CONFIRMED_PAID", key, accepted),
        ("saturday", "FENCED_UNSENT", "DEFINITIVE_FAILED", other_key, unsent),
    ]
    assert conn.execute(
        "SELECT count(*) FROM outbox_events WHERE event_name='ap_batch_completed'"
    ).fetchone() == (1,)
