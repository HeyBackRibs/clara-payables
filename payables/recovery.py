"""One restartable pass. Recovery owns no send permissions."""

import logging
from datetime import datetime

import psycopg
from psycopg import sql

from . import batches, dispatch, settlement
from .adapter import local_registry
from .calendar import SP
from .db import connect, lock_flags
from .decisions import DecisionError, decision_time

_log = logging.getLogger(__name__)
_COMPANY = "clara-demo"
_PAYMENTS = """SELECT p.payment_id,p.idempotency_key,p.batch_id
    FROM payments p LEFT JOIN payment_batches b USING (company_id,batch_id)
    WHERE p.company_id=%s AND p.rail='boleto' AND p.attempt_id IS NOT NULL
      AND p.review_quote_id IS NOT NULL AND p.authorized_at_sp IS NOT NULL
      AND (p.batch_id IS NULL OR b.request_id IS NOT NULL)
      AND (p.status='PROCESSING' OR EXISTS (SELECT FROM registry_reversals r
           WHERE r.company_id=p.company_id AND r.payment_id=p.payment_id))
    ORDER BY (p.payment_id <= %s), p.payment_id LIMIT %s"""
_BATCHES = sql.SQL("""SELECT b.batch_id FROM payment_batches b
    WHERE b.company_id=%s AND b.status='PROCESSING' AND b.request_id IS NOT NULL
      AND b.dispatched_at_sp IS NOT NULL AND NOT EXISTS (
          SELECT FROM payments p WHERE p.company_id=b.company_id AND p.batch_id=b.batch_id AND ({}))
    ORDER BY (b.batch_id <= %s), b.batch_id LIMIT %s""").format(
    settlement.UNRESOLVED_MEMBER
)


class RecoveryError(Exception):
    """A pass made independent progress but requires another attempt."""


def _page(dsn, queue, query, limit):
    # Commit each position immediately before its item, even on a short page.
    # This is not a claim: no transaction or lock spans the registry call.
    with connect(dsn) as conn:
        conn.autocommit = True
        conn.execute("SET lock_timeout='2s'")
        position = conn.execute(
            "SELECT last_id FROM recovery_cursors WHERE company_id=%s AND queue=%s",
            (_COMPANY, queue),
        ).fetchone()
        last = position[0] if position else ""
        for row in conn.execute(query, (_COMPANY, last, limit)):
            conn.execute(
                """INSERT INTO recovery_cursors(company_id,queue,last_id) VALUES (%s,%s,%s)
                   ON CONFLICT (company_id,queue) DO UPDATE SET last_id=excluded.last_id""",
                (_COMPANY, queue, row[0]),
            )
            yield row


def _finalize(dsn, bid):
    with connect(dsn) as conn:
        conn.execute("SET LOCAL lock_timeout='2s'")
        lock_flags(conn, _COMPANY)
        batch = batches.lock_batch(conn, _COMPANY, bid)
        if batch["status"] == "PROCESSING":
            if not batches.valid_binding(conn, batch):
                raise DecisionError("IDEMPOTENCY_PAYLOAD_CONFLICT")
            settlement.complete_batch(conn, batch, decision_time())


def sweep(dsn=None, *, clock=None, limit=25):
    if not 1 <= limit <= 100:
        raise ValueError("Expected a recovery limit from 1 to 100")
    registry = local_registry(dsn, _COMPANY, clock or (lambda: datetime.now(SP)))
    failed = 0
    with registry.application.app_context():
        for queue, query in (("payment", _PAYMENTS), ("batch", _BATCHES)):
            try:
                for row in _page(dsn, queue, query, limit):
                    try:
                        if queue == "payment":
                            pid, key, bid = row
                            dispatch.reconcile(
                                dsn, registry, _COMPANY, pid, key, batch_id=bid
                            )
                        else:
                            _finalize(dsn, row[0])
                    except (psycopg.Error, ValueError, OSError) as exc:
                        # Never print provider payloads, keys or database error details.
                        _log.error("Recovery %s failed: %s", queue, type(exc).__name__)
                        failed += 1
            except psycopg.Error as exc:
                _log.error("Recovery %s selection failed: %s", queue, exc.sqlstate)
                failed += 1
    if failed:
        raise RecoveryError(f"Recovery had {failed} failure(s); inspect and run again.")
