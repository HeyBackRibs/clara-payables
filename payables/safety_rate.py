"""First actual sends and their rolling settlement evidence, independent of delivery."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

_HOUR = timedelta(hours=1)


def _below_floor(paid, resolved):
    return resolved >= 20 and 100 * paid < 90 * resolved


def sample_gate(facts, minimum):
    """Assess one engineering sample from safety.dashboard, not stage sign-off."""
    if facts["breaches"] or facts["rate_active"]:
        return "ROLLBACK"
    first = facts["first"]
    if (
        facts["incident"] is not None
        or facts["rate_incident_recorded"]
        or facts["incomplete"]
        or facts["duplicate_payout_count"]
        or facts["utility_bill_leakage_count"]
        or facts["batch_pix_count"]
        or facts["unauthorized_count"]
        or facts["ledger_delta_centavos"]
        or facts["cutoff_error_count"]
        or facts["cutoff_rollover_accuracy_pct"] != "100.00"
        or facts["unresolved"]
        or facts["processing"]
        or facts["resolved"] != first
        or not first
        or first < minimum
        or 100 * facts["paid"] < 95 * first
    ):
        return "HOLD"
    return "PASS"


def _rolling(outcomes, now, since):
    # A dispatch belongs to every window ending in [sent, sent + 1h).
    # Its contribution becomes known only at resolution, then changes on reversal.
    edges = defaultdict(list)
    for sent, resolved_at, success, reversed_at in outcomes:
        edges[sent].append((resolved_at, int(success), 1))
        edges[sent + _HOUR].append((resolved_at, -int(success), -1))
        edges.setdefault(resolved_at, [])
        if reversed_at is not None:
            edges[sent].append((reversed_at, -1, 0))
            edges[sent + _HOUR].append((reversed_at, 1, 0))
            edges.setdefault(reversed_at, [])

    paid = resolved = 0
    breach = None
    pending = {}
    active = False
    for end in sorted(edges):
        if end > now:
            break
        # Coalesce ties before testing. Only late changes in this cohort need replay.
        for at, dp, dr in edges[end]:
            if at <= end:
                paid += dp
                resolved += dr
            else:
                p, r = pending.get(at, (0, 0))
                if p + dp or r + dr:
                    pending[at] = p + dp, r + dr
                else:
                    pending.pop(at, None)
        dp, dr = pending.pop(end, (0, 0))
        paid += dp
        resolved += dr

        below = _below_floor(paid, resolved)
        if below and not active and (since is None or end > since):
            breach = end if breach is None else min(end, breach)
        active = below
        if not edges[end] or (breach is not None and breach <= end):
            continue

        # A late result can newly breach a *past* dispatch window, never backdate
        # the incident or move the attempt into the result's current window.
        p, r = paid, resolved
        for at in sorted(pending):
            if at > now or (breach is not None and at >= breach):
                break
            dp, dr = pending[at]
            p += dp
            r += dr
            was_below, below = below, _below_floor(p, r)
            if below and not was_below and (since is None or at > since):
                breach = at
                break

    return {
        "rolling_paid": paid,
        "rolling_resolved": resolved,
        "rate_active": active,
        "rate_breach": breach,
    }


def rates(conn, now, *, since=None, sla_seconds=None):
    rows = conn.execute(
        """SELECT a.dispatched_at_sp,
                  row_number() OVER (PARTITION BY p.company_id, p.bill_id
                      ORDER BY a.dispatched_at_sp, r.attempt_number, p.payment_id) = 1
                      AND f.bill_id IS NULL
                      AND r.rejection_code IS DISTINCT FROM 'ALREADY_PAID_ELSEWHERE',
                  r.created_at_sp, r.status = 'CONFIRMED_PAID', v.created_at_sp,
                  CASE WHEN l.payment_id IS NULL THEN h.amount_centavos END
           FROM adapter_acceptance a JOIN payments p USING (company_id, idempotency_key)
           LEFT JOIN safety_faults f USING (company_id, bill_id)
           LEFT JOIN reconciliation_logs r ON r.attempt_id = p.attempt_id
               AND p.dispatch_state = 'TERMINAL'
               AND r.status IN ('CONFIRMED_PAID', 'DEFINITIVE_FAILED')
               AND r.created_at_sp <= %(now)s
           LEFT JOIN ledger_entries h ON h.payment_id = p.payment_id
               AND h.entry_type = 'HOLD' AND h.created_at_sp <= %(now)s
           LEFT JOIN ledger_entries l ON l.payment_id = p.payment_id
               AND l.entry_type IN ('DEBIT', 'RELEASE') AND l.created_at_sp <= %(now)s
           LEFT JOIN ledger_entries v ON v.payment_id = p.payment_id
               AND v.entry_type = 'REVERSAL' AND v.created_at_sp <= %(now)s
           WHERE a.company_id = 'clara-demo' AND a.decision = 'ACCEPTED'
             AND a.dispatched_at_sp <= %(now)s""",
        {"now": now},
    )
    first = paid = unresolved = held = over_sla = 0
    oldest = None
    outcomes = []
    for sent, eligible, result, success, reversal, hold in rows:
        if result is None:
            unresolved += 1
            held += hold or 0
            if oldest is None or sent < oldest:
                oldest = sent
            if sla_seconds is not None and now - sent > timedelta(seconds=sla_seconds):
                over_sla += 1
        if eligible:
            first += 1
            if result is not None:
                paid += success and reversal is None
                outcomes.append((sent, result, success, reversal))
    (processing,) = conn.execute(
        """SELECT count(*) FROM payments
           WHERE company_id = 'clara-demo' AND status = 'PROCESSING'"""
    ).fetchone()
    return {
        "first": first,
        "paid": paid,
        "resolved": len(outcomes),
        "success_pct": (
            f"{Decimal(100 * paid) / first:.2f}" if first else "INSUFFICIENT_DATA"
        ),
        "unresolved": unresolved,
        "held_centavos": held,
        "oldest_seconds": (now - oldest) // timedelta(seconds=1) if oldest else None,
        "over_sla": over_sla if sla_seconds is not None else None,
        "processing": processing,
        **_rolling(outcomes, now, since),
    }
