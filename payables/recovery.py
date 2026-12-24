"""One restartable pass. Recovery owns no send permissions."""

from datetime import datetime

from . import batches, dispatch, settlement
from .adapter import local_registry, reversed_keys
from .calendar import SP
from .db import connect, lock_flags
from .decisions import decision_time

_COMPANY = "clara-demo"


def sweep(dsn=None, *, clock=None):
    clock = clock or (lambda: datetime.now(SP))
    registry = local_registry(dsn, _COMPANY, clock)
    # Snapshot candidates only. The original-key handler locks and rechecks the
    # live payment after the registry request, including when another worker won.
    with connect(dsn) as conn:
        candidates = conn.execute(
            """SELECT p.payment_id, p.idempotency_key, p.batch_id
               FROM payments p LEFT JOIN payment_batches b USING (company_id,batch_id)
               WHERE p.company_id=%s AND p.rail='boleto' AND p.attempt_id IS NOT NULL
                 AND p.review_quote_id IS NOT NULL AND p.authorized_at_sp IS NOT NULL
                 AND (p.batch_id IS NULL OR b.request_id IS NOT NULL)
                 AND (p.status='PROCESSING' OR (p.status='PAID' AND p.idempotency_key=ANY(%s)))
               ORDER BY p.batch_id,p.bill_id,p.payment_id""",
            (_COMPANY, reversed_keys(conn, _COMPANY)),
        ).fetchall()
    with registry.application.app_context():
        for pid, key, bid in candidates:
            dispatch.reconcile(dsn, registry, _COMPANY, pid, key, batch_id=bid)
        _finalize(dsn)


def _finalize(dsn):
    # An interrupted finalizer can leave no individual payment to poll.
    with connect(dsn) as conn:
        ready = conn.execute(
            """SELECT b.batch_id FROM payment_batches b
               WHERE b.company_id=%s AND b.status='PROCESSING' AND b.request_id IS NOT NULL
                 AND b.dispatched_at_sp IS NOT NULL AND NOT EXISTS (
                    SELECT FROM payments p WHERE p.company_id=b.company_id AND p.batch_id=b.batch_id
                    AND p.status IN ('PROCESSING','RETRY_SCHEDULED'))
               ORDER BY b.batch_id""",
            (_COMPANY,),
        ).fetchall()
    for (bid,) in ready:
        with connect(dsn) as conn:
            lock_flags(conn, _COMPANY)
            batch = batches.lock_batch(conn, _COMPANY, bid)
            if batch["status"] == "PROCESSING" and batches.valid_binding(conn, batch):
                settlement.complete_batch(conn, batch, decision_time())
