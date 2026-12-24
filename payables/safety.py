"""Local on-call controls. The watchdog never depends on outbox delivery."""

import json
import re
from datetime import datetime, timedelta
from hashlib import sha256

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from werkzeug.security import check_password_hash

from .calendar import SP
from .db import connect, lock_flags
from .decisions import EXECUTION_PATHS, PAUSED, DecisionError
from .recovery import sweep
from .safety_checks import checks
from .safety_rate import rates, sample_gate

COMPANY = "clara-demo"
DEADLINE = timedelta(seconds=300)
STALE = timedelta(seconds=60)


def _now(clock):
    when = clock() if clock else datetime.now(SP)
    if when.utcoffset() is None:
        raise ValueError("Expected an aware observation time")
    return when.astimezone(SP)


def prove(breach, readback, denials, *, page=None, manual=None):
    """Use actual probe confirmation times, never the flag read-back time as a substitute."""
    if not breach or not readback or set(denials) != set(EXECUTION_PATHS):
        return False
    if (page is not None or manual is not None) and not (
        page and manual and breach <= page <= manual <= readback
    ):
        return False
    return breach <= readback and all(
        reason == PAUSED and readback <= at <= breach + DEADLINE
        for reason, at in denials.values()
    )


def _record(conn, action, at, *, actor=None, breach=None, reasons=(), **details):
    return conn.execute(
        """INSERT INTO safety_actions(action,at_sp,actor,breach_at_sp,reasons,details)
        VALUES (%s,%s,%s,%s,%s,%s) RETURNING seq""",
        (action, at, actor, breach, list(reasons), Jsonb(details)),
    ).fetchone()[0]


def _latest(conn, *actions):
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            "SELECT * FROM safety_actions WHERE action=ANY(%s) ORDER BY seq DESC LIMIT 1",
            (list(actions),),
        ).fetchone()


def _master(conn, *, lock=False):
    query = "SELECT ap_payment_execution_enabled FROM global_flags"
    if lock:
        conn.execute("SET LOCAL lock_timeout='2s'")
        query += " FOR UPDATE"
    row = conn.execute(query).fetchone()
    if row is None:
        raise DecisionError("MISSING_MASTER")
    return row[0]


def _progress(conn, now):
    # These sources are append-only. Count expiry crossings even on idle days.
    return list(
        conn.execute(
            """SELECT (SELECT count(*) FROM boundary_audit_logs WHERE company_id=%(c)s),
        (SELECT count(*) FROM ledger_entries WHERE company_id=%(c)s),
        (SELECT count(*) FROM reconciliation_logs WHERE company_id=%(c)s),
        count(*),count(*) FILTER(WHERE dispatched_at_sp<=%(expired)s)
        FROM adapter_acceptance WHERE company_id=%(c)s""",
            {"c": COMPANY, "expired": now - timedelta(hours=1)},
        ).fetchone()
    )


def _facts(conn, now, sla_seconds=None, *, evidence=None):
    last = _latest(conn, "restart")
    rate = rates(
        conn, now, since=last["at_sp"] if last else None, sla_seconds=sla_seconds
    )
    cleared = {
        key
        for (key,) in conn.execute(
            "SELECT jsonb_array_elements_text(details->'cleared') FROM safety_actions WHERE action='restart'"
        )
    }
    safety = checks(conn, now, cleared=cleared, evidence=evidence)
    breached = dict(safety.pop("breaches"))
    at = rate.pop("rate_breach")
    if at is not None:
        breached["rate"] = at
    return {
        **rate,
        **safety,
        "breaches": sorted(breached),
        "breach_at_sp": min(breached.values(), default=None),
    }


def _admin(conn, email, password):
    row = conn.execute(
        """SELECT user_id,password_hash FROM users WHERE company_id=%s AND email=%s
                        AND active AND role='admin' FOR SHARE""",
        (COMPANY, email),
    ).fetchone()
    if not row or not check_password_hash(row[1], password):
        raise DecisionError("FORBIDDEN", 403)
    return row[0]


def _clearance(incident, evidence):
    return sha256(json.dumps([incident, sorted(evidence)]).encode()).hexdigest()


def dashboard(conn, now, *, sla_seconds=None):
    flags = conn.execute(
        """SELECT g.ap_payment_execution_enabled, c.ap_payment_execution_enabled,
        g.ap_scheduled_payments_enabled AND c.ap_scheduled_payments_enabled
        FROM companies c CROSS JOIN global_flags g WHERE c.company_id=%s""",
        (COMPANY,),
    ).fetchone()
    verified = _latest(conn, "verified")
    last = _latest(conn, "restart", "automatic", "manual", "page", "verified")
    evaluated = _latest(conn, "evaluated")
    stop = _latest(conn, "automatic", "manual", "restart")
    incident = stop["seq"] if stop and stop["action"] != "restart" else None
    if verified and verified["details"]["incident"] != incident:
        verified = None
    evidence = set()
    facts = _facts(conn, now, sla_seconds, evidence=evidence)
    facts["incident"] = incident
    facts["rate_incident_recorded"] = conn.execute(
        """SELECT EXISTS (SELECT FROM safety_actions WHERE action IN ('automatic','manual','restart')
                          AND 'rate'=ANY(reasons))"""
    ).fetchone()[0]
    return {
        **facts,
        "sample_50": sample_gate(facts, 50),
        "sample_200": sample_gate(facts, 200),
        "verification_pending": bool(incident and not verified),
        "clearance_digest": _clearance(incident, evidence)
        if incident and evidence
        else None,
        "as_of": now,
        "enabled": bool(flags and flags[0]),
        "allowed": bool(flags and flags[1]),
        "scheduling": bool(flags and flags[2]),
        "controller_at": evaluated["at_sp"] if evaluated else None,
        "latest_action": last["action"] if last else None,
        "last_verification": verified["details"] if verified else None,
    }


def status(dsn=None, *, clock=None, sla_seconds=None):
    if sla_seconds is not None and sla_seconds <= 0:
        raise ValueError("Invalid SLA")
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return dashboard(conn, _now(clock), sla_seconds=sla_seconds)


def heartbeat(dsn=None, *, clock=None):
    with connect(dsn) as conn:
        _record(conn, "heartbeat", _now(clock))


def watch(dsn=None, *, clock=None):
    """Run separately from evaluate. An unhandled qualifying breach pages immediately."""
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        now = _now(clock)
        try:
            enabled = _master(conn)
        except DecisionError:
            _record(conn, "page", now, reason="MISSING_MASTER")
            return {"paged": True, "reason": "MISSING_MASTER", "at_sp": now}
        handled = _latest(conn, "evaluated", "watch_started")
        beat = _latest(conn, "evaluated", "heartbeat", "watch_started")
        last = _latest(conn, "manual", "automatic", "restart")
        verified = _latest(conn, "verified")
        try:
            with conn.transaction():
                # A blocked evidence query must not silence the independent page.
                conn.execute("SET LOCAL lock_timeout='500ms'")
                conn.execute("SET LOCAL statement_timeout='5s'")
                facts = _facts(conn, now)
                progress = _progress(conn, now)
        except (ValueError, ArithmeticError, psycopg.Error):
            _record(conn, "page", now, reason="EVIDENCE_UNAVAILABLE")
            return {"paged": True, "reason": "EVIDENCE_UNAVAILABLE", "at_sp": now}
        reason = None
        if enabled and not handled:
            _record(conn, "watch_started", now, progress=progress)
        if facts["breaches"] and (enabled or not last or last["action"] == "restart"):
            reason = "UNHANDLED_BREACH"
        elif (
            last
            and last["action"] != "restart"
            and (
                enabled
                or not verified
                or verified["seq"] < last["seq"]
                or not verified["details"]["confirmed"]
            )
        ):
            reason = "DENIAL_NOT_VERIFIED"
        elif enabled and beat and now - beat["at_sp"] >= STALE:
            reason = "MISSING_HEARTBEAT"
        elif (
            enabled
            and handled
            and now - handled["at_sp"] >= STALE
            and progress != handled["details"]["progress"]
        ):
            reason = "STALLED_WATERMARK"
        if reason:
            _record(
                conn,
                "page",
                now,
                breach=facts["breach_at_sp"],
                reasons=facts["breaches"],
                reason=reason,
            )
        return {"paged": bool(reason), "reason": reason, "at_sp": now, **facts}


def _verify(dsn, clock, incident):
    # A second transaction reads the committed flag. No live dispatch is used as a probe.
    with connect(dsn) as conn:
        enabled = _master(conn, lock=True)
        stopped = _latest(conn, "manual", "automatic", "restart")
        if enabled or not stopped or stopped["seq"] != incident:
            raise DecisionError("STOP_NOT_CONFIRMED")
        readback = _now(clock)
        breach = stopped["breach_at_sp"]
        within = breach <= readback <= breach + DEADLINE if breach else None
        _record(
            conn,
            "verified",
            readback,
            breach=breach,
            reasons=stopped["reasons"],
            incident=incident,
            scope="master",
            readback=readback.isoformat(),
            confirmed=not enabled,
            master_within_deadline=within,
        )
    return {
        "breaches": stopped["reasons"],
        "enabled": False,
        "breach_at_sp": breach,
        "master_off_at_sp": readback,
        "path": stopped["action"],
        "master_within_deadline": within,
    }


def _disable(conn, at, actor, breach, reasons, page=None):
    conn.execute("UPDATE global_flags SET ap_payment_execution_enabled=false")
    return _record(
        conn,
        "manual" if actor else "automatic",
        at,
        actor=actor,
        breach=breach,
        reasons=reasons,
        page_at=page.isoformat() if page else None,
    )


def _finish(dsn, clock, incident):
    result = _verify(dsn, clock, incident)
    # Visit a full rotation. Unknown sends can stay on the queue indefinitely.
    with connect(dsn) as conn:
        count = conn.execute(
            """SELECT count(*) FROM payments p WHERE p.company_id=%s
            AND (p.status='PROCESSING' OR EXISTS (SELECT FROM registry_reversals r
                WHERE r.company_id=p.company_id AND r.payment_id=p.payment_id))""",
            (COMPANY,),
        ).fetchone()[0]
    for _ in range(0, max(1, count), 100):
        sweep(dsn, clock=clock, limit=100)
    return result


def evaluate(dsn=None, *, clock=None):
    # Never hold the emergency switch or company lock during evidence collection.
    with connect(dsn) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        now = _now(clock)
        epoch = _latest(conn, "manual", "automatic", "restart")
        facts = _facts(conn, now)
        progress = _progress(conn, now)

    requested = _now(clock)
    with connect(dsn) as conn:
        enabled = _master(conn, lock=True)
        observed = {
            **facts,
            "enabled": enabled,
            "path": None,
            "master_within_deadline": None,
            "master_off_at_sp": None,
        }
        if epoch != _latest(conn, "manual", "automatic", "restart"):
            # A stop or restart superseded this snapshot, even if the flag is back on.
            return {**observed, "superseded": True}
        latest = _latest(conn, "evaluated")
        if not latest or latest["at_sp"] <= now:
            _record(
                conn,
                "evaluated",
                now,
                breach=facts["breach_at_sp"],
                reasons=facts["breaches"],
                progress=progress,
            )
        # A plain flag change is not clearance. Seal an observed breach even
        # if the operator flipped the master before this evaluator ran.
        if not facts["breaches"] or (epoch and epoch["action"] != "restart"):
            return observed
        incident = _disable(
            conn, requested, None, facts["breach_at_sp"], facts["breaches"]
        )
    return _finish(dsn, clock, incident)


def stop(dsn=None, *, email, password, clock=None):
    """Out-of-band stop. No evaluator, publisher, or source query is required to switch off."""
    with connect(dsn) as conn:
        enabled = _master(conn, lock=True)
        actor = _admin(conn, email, password)
        last = _latest(conn, "restart", "automatic", "manual")
        if not enabled and last and last["action"] != "restart":
            incident = last["seq"]
        else:
            pages = conn.execute(
                """SELECT breach_at_sp,at_sp,reasons FROM safety_actions
                WHERE action='page' AND breach_at_sp IS NOT NULL AND seq>%s
                ORDER BY breach_at_sp,at_sp""",
                (last["seq"] if last else 0,),
            ).fetchall()
            breach, page = pages[0][:2] if pages else (None, None)
            reasons = sorted({reason for _, _, items in pages for reason in items})
            incident = _disable(conn, _now(clock), actor, breach, reasons, page)
    return _finish(dsn, clock, incident)


def restart(
    dsn=None,
    *,
    email,
    password,
    product,
    engineering,
    regressions,
    clock=None,
    remediation=None,
    clearance=None,
):
    with connect(dsn) as conn:
        enabled = _master(conn, lock=True)
        lock_flags(conn, COMPANY)
        actor = _admin(conn, email, password)
        last = _latest(conn, "manual", "automatic", "restart")
        verified = _latest(conn, "verified")
        if (
            enabled
            or not last
            or last["action"] == "restart"
            or not verified
            or verified["details"]["incident"] != last["seq"]
            or not verified["details"]["confirmed"]
            or regressions is not True
            or product == engineering
            or not all(
                re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", v or "")
                for v in (product, engineering)
            )
        ):
            raise DecisionError("RESTART_NOT_APPROVED")
        now = _now(clock)
        evidence = set()
        facts = _facts(conn, now, evidence=evidence)
        if (
            now < verified["at_sp"]
            or facts["rate_active"]
            or facts["processing"]
            or facts["unresolved"]
            or facts["ledger_delta_centavos"]
            or facts["incomplete"]
        ):
            raise DecisionError("RESTART_BLOCKED")
        # Bind the operator's remediation attestation to the precise source
        # rows reviewed, not merely a trigger name or a timestamp cutoff.
        if set(facts["breaches"]) - {"rate"}:
            if (
                not evidence
                or clearance != _clearance(last["seq"], evidence)
                or remediation in (product, engineering)
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", remediation or "")
            ):
                raise DecisionError("REMEDIATION_REQUIRED")
        elif remediation is not None or clearance is not None:
            raise DecisionError("STALE_CLEARANCE")
        _record(
            conn,
            "restart",
            now,
            actor=actor,
            product=product,
            engineering=engineering,
            regressions=True,
            # Manual stops may predate the evaluator's first rate observation.
            reasons=facts["breaches"],
            incident=last["seq"],
            remediation=remediation,
            cleared=sorted(evidence),
        )
        conn.execute("UPDATE global_flags SET ap_payment_execution_enabled=true")
        return {"enabled": _master(conn), "at_sp": now}
