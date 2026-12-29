"""Operator-owned weekly reviews. A quote set is a draft, not payment authorization."""

import json
from datetime import date, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from flask import request
from psycopg.rows import dict_row

from . import boletos, calendar, registry
from .capture import _MESSAGES, _audit, _event, _quote_event
from .decisions import DecisionError, decision_time, require_boleto_request
from .eligibility import week_bills

_WEEK = timedelta(days=7)
_LAST_START = date.max - timedelta(days=6)
_ERRORS = {
    "INVALID_WEEK": "Choose a valid week using the date picker.",
    "INVALID_SETTLEMENT_DATE": "Choose today or a later payment date in São Paulo.",
    "NO_BILLS_SELECTED": "Select at least one eligible boleto to review.",
    "DUPLICATE_BILL": "Select each boleto only once.",
    "BILL_UNAVAILABLE": "A selected boleto is no longer available for this week. Check the list and review again.",
    "STALE_REVIEW": "The selection or its terms changed. Check the latest review before continuing.",
    "IDEMPOTENCY_PAYLOAD_CONFLICT": "This request was already used for another selection. Review the current list again.",
}


def _date(value, error):
    try:
        day = date.fromisoformat(value)
    except ValueError as exc:
        raise DecisionError(error, 400) from exc
    if day.isoformat() != value:
        raise DecisionError(error, 400)
    return day


def week_start(day):
    start = day - timedelta(days=day.weekday())
    if start > _LAST_START:
        raise DecisionError("INVALID_WEEK", 400)
    return start


def _digest(parts):
    return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def reviewed_terms(members, settlement):
    """One binding over sorted, unique items, including their actual price components."""
    if not members or any(q.get("quote_centavos") is None for q in members):
        return None, None
    total = sum(q["quote_centavos"] for q in members)
    if total > 2**63 - 1:
        return None, None
    items = sorted(
        (
            q["bill_id"],
            q["payee_document"],
            "boleto",
            str(q["due_date"]),
            q["principal_centavos"],
            q["fine_centavos"],
            q["daily_interest_centavos"],
            q["interest_centavos"],
            q["quote_centavos"],
            q.get("pricing_version"),
            str(q.get("effective_due_date") or q.get("charge_from")),
            q.get("nominal_fine_centavos"),
            q.get("fine_ppm"),
            q.get("daily_interest_ppm"),
        )
        for q in members
    )
    return total, _digest([settlement.isoformat(), items, total])


def _selection(form):
    # Only internal bill IDs are selectable. Classify attempts to inject a rail separately.
    require_boleto_request(form)
    for code in form.getlist("canonical_payment_code"):
        try:
            boletos.canonical(code)
        except ValueError as exc:
            raise DecisionError(str(exc), 400) from exc
    if (
        request.args
        or request.files
        or form.keys()
        - {
            "csrf_token",
            "week_start",
            "requested_date",
            "request_id",
            "prior_batch_id",
            "bill_id",
            "new_run",
        }
        or any(
            (k != "bill_id" and len(values) != 1) or any("\x00" in v for v in values)
            for k, values in form.lists()
        )
    ):
        raise DecisionError("INVALID_FORM", 400)
    try:
        key = UUID(form.get("request_id", ""))
    except ValueError as exc:
        raise DecisionError("INVALID_FORM", 400) from exc
    if key.version != 4 or str(key) != form["request_id"]:
        raise DecisionError("INVALID_FORM", 400)
    ids = sorted(form.getlist("bill_id"))
    if not ids:
        raise DecisionError("NO_BILLS_SELECTED", 400)
    if not ids[0]:
        raise DecisionError("INVALID_FORM", 400)
    if len(set(ids)) != len(ids):
        raise DecisionError("DUPLICATE_BILL", 400)
    return key, ids


def _save(conn, company, user, start, requested, audit, schedule_enabled, form):
    key, ids = _selection(form)
    prior = form.get("prior_batch_id", "")
    if form.get("new_run") not in (None, "yes"):
        raise DecisionError("INVALID_FORM", 400)
    binding = [company, user, start.isoformat(), requested.isoformat(), prior, ids]
    if "new_run" in form:
        binding.append("new_run")
    payload = _digest(binding)
    # The company lock also serializes draft starts and demo actions using this UUID.
    if conn.execute(
        """SELECT 1 FROM boundary_audit_logs WHERE company_id=%s AND audit_id=%s
           UNION ALL
           SELECT 1 FROM payment_batches WHERE company_id=%s AND request_id=%s
             AND requester_user_id<>%s""",
        (company, f"demo:{key}", company, key, user),
    ).fetchone():
        raise DecisionError("IDEMPOTENCY_PAYLOAD_CONFLICT")
    # lock_flags already serialized this company's writers. Lock the whole selection
    # before the current draft and any individual payments for those bills.
    conn.execute(
        """SELECT bill_id FROM bills WHERE company_id=%s AND bill_id=ANY(%s)
                    ORDER BY bill_id FOR UPDATE""",
        (company, ids),
    )
    rows = conn.execute(
        """SELECT batch_id, request_id, payload_hash, status, retry_of_batch_id, retry_scope FROM payment_batches
        WHERE company_id=%s AND requester_user_id=%s AND request_id IS NOT NULL
          AND (request_id=%s OR (week_start=%s AND status='DRAFT'))
        ORDER BY batch_id FOR UPDATE""",
        (company, user, key, start),
    ).fetchall()
    current = ""
    replay = False
    source = offered = None
    for batch_id, request_id, saved, status, source, offered in rows:
        if request_id == key:
            if status != "DRAFT":
                raise DecisionError("STALE_REVIEW")
            if payload != saved:
                raise DecisionError("IDEMPOTENCY_PAYLOAD_CONFLICT")
            audit["batch_id"] = batch_id
            replay = True
            break
        current = batch_id
    if not replay and current != prior:
        raise DecisionError("STALE_REVIEW")
    conn.execute(
        """SELECT payment_id FROM payments WHERE company_id=%s AND bill_id=ANY(%s)
                    ORDER BY payment_id FOR UPDATE""",
        (company, ids),
    )
    choices = {row["bill_id"]: row for row in week_bills(conn, company, user, start)}
    audit["at"] = now = decision_time()
    if "new_run" in form:
        source = None
    scope = None
    if source:
        available = _retry_bills(conn, company, source, choices.values())
        if not set(ids).issubset(available):
            raise DecisionError("STALE_REVIEW" if replay else "BILL_UNAVAILABLE")
        # A failure confirmed while the form was open was not an explicit removal.
        scope = sorted(set(offered or ()).union(ids))
    if replay:
        # Reuse the immutable quotes, but never acknowledge a stale result as current.
        snapshot = _saved(conn, company, user, start, now, choices)
        if not snapshot or snapshot["stale"]:
            raise DecisionError("STALE_REVIEW")
        audit.update(
            effective=snapshot["effective_settlement_date"], version=snapshot["version"]
        )
        return
    for bid in ids:
        if bid not in choices:
            raise DecisionError("BILL_UNAVAILABLE")
        if error := choices[bid]["error"]:
            raise DecisionError(
                error
                if error
                in (
                    "PIX_RAIL_DISABLED",
                    "UNSUPPORTED_UTILITY_BILL",
                    "INVALID_PAYMENT_CODE",
                )
                else "BILL_UNAVAILABLE"
            )
    _create(
        conn,
        company,
        user,
        start,
        requested,
        audit,
        choices,
        ids,
        key,
        payload,
        current,
        retry_of=source,
        scope=scope,
        scheduled=schedule_enabled and requested > now.date(),
    )


def _create(
    conn,
    company,
    user,
    start,
    requested,
    audit,
    choices,
    ids,
    key,
    payload,
    current=None,
    retry_of=None,
    scope=None,
    scheduled=False,
):
    now = audit["at"]
    if requested < now.date():
        raise DecisionError("INVALID_SETTLEMENT_DATE", 400)
    try:
        effective, version = calendar.resolve(conn, requested, now)
    except ValueError as exc:
        raise DecisionError("CALENDAR_UNAVAILABLE") from exc
    audit.update(effective=effective, version=version)
    if current:
        conn.execute(
            """UPDATE payment_batches SET status='CANCELED'
                        WHERE company_id=%s AND batch_id=%s AND status='DRAFT'""",
            (company, current),
        )
    audit["batch_id"] = batch = str(uuid4())
    conn.execute(
        """INSERT INTO payment_batches (company_id, batch_id, batch_idempotency_key,
         request_id, payload_hash, week_start, requested_date, effective_settlement_date,
         requester_user_id, status, item_count, total_centavos, retry_of_batch_id, retry_scope,is_scheduled)
         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'DRAFT',%s,NULL,%s,%s,%s)""",
        (
            company,
            batch,
            str(uuid4()),
            key,
            payload,
            start,
            requested,
            effective,
            user,
            len(ids),
            retry_of,
            scope,
            scheduled,
        ),
    )
    _event(
        conn,
        company,
        "ap_batch_created",
        {
            "batch_id": batch,
            "week_start": start.isoformat(),
            "item_count": len(ids),
            "requested_date": requested.isoformat(),
        },
        batch,
        at=now,
        batch_id=batch,
    )
    quotes = []
    for bid in ids:
        bill = choices[bid]
        draft_id = bill["draft_id"] or str(uuid4())
        draft = {
            "bill": bill,
            "payment_id": None,
            "batch_id": batch,
            "draft_id": draft_id,
        }
        q = registry.quote(conn, company, draft, requested, effective, scheduled, now)
        _audit(
            conn,
            company,
            user,
            bill["draft_id"],
            "quote",
            "boleto",
            None,
            q.get("error"),
            quote_id=q["quote_id"],
            **audit,
        )
        if not q.get("error"):
            _quote_event(conn, company, draft_id, q, now, batch_id=batch)
        quotes.append(q)
    total, digest = reviewed_terms(quotes, effective)
    if total is not None:
        conn.execute(
            """UPDATE payment_batches SET total_centavos=%s, reviewed_terms_hash=%s
                        WHERE company_id=%s AND batch_id=%s""",
            (total, digest, company, batch),
        )


def retry_candidates(conn, batch):
    """Only the last proven failure on a still-available bill can be replaced."""
    if batch["status"] not in ("FAILED", "PARTIALLY_SETTLED", "PROCESSING"):
        return {}
    company, user, start = (
        batch["company_id"],
        batch["requester_user_id"],
        batch["week_start"],
    )
    return _retry_bills(
        conn, company, batch["batch_id"], week_bills(conn, company, user, start)
    )


def _retry_bills(conn, company, source, bills):
    failed = {
        row[0]
        for row in conn.execute(
            """SELECT p.bill_id FROM payments p
           WHERE p.company_id=%s AND p.batch_id=%s AND p.status='FAILED'
             AND p.rejection_code NOT IN ('ALREADY_PAID_ELSEWHERE','EXPIRED_OR_CANCELED_BOLETO')
             AND NOT EXISTS (SELECT FROM payments s WHERE s.company_id=p.company_id
                              AND s.supersedes_payment_id=p.payment_id)""",
            (company, source),
        )
    }
    if not failed:
        return {}
    # The shared weekly checks include terminal proof, RELEASE, prior debits,
    # external settlement, canonical duplicates and all outstanding claims.
    return {
        row["bill_id"]: row
        for row in bills
        if row["bill_id"] in failed and not row["error"] and not row["draft_id"]
    }


def retry(conn, batch, audit):
    company, user, start = (
        batch["company_id"],
        batch["requester_user_id"],
        batch["week_start"],
    )
    source = batch["batch_id"]
    choices = retry_candidates(conn, batch)
    if not choices:
        raise DecisionError("NO_RETRYABLE_ITEMS")
    current = conn.execute(
        """SELECT batch_id, retry_of_batch_id, retry_scope FROM payment_batches
           WHERE company_id=%s AND requester_user_id=%s AND week_start=%s
             AND request_id IS NOT NULL AND status='DRAFT'""",
        (company, user, start),
    ).fetchone()
    audit["at"] = now = decision_time()
    audit["requested"] = now.date()
    scope = ids = sorted(choices)
    result = {"status": "DRAFT", "week_start": start.isoformat()}
    if current:
        bid, retry_of, offered = current
        if retry_of != source:
            raise DecisionError("REVIEW_IN_PROGRESS")
        saved = _saved(conn, company, user, start, now, choices)
        # Preserve explicit removals; only newly eligible failures join the selection.
        selected = set(saved["quotes"])
        refreshed = (selected & choices.keys()) | (choices.keys() - set(offered or ()))
        if not refreshed:
            raise DecisionError("RETRY_SELECTION_CHANGED")
        if (
            refreshed == selected
            and not saved["stale"]
            and saved["requested_date"] == now.date()
            and saved["total_centavos"] is not None
        ):
            audit.update(
                batch_id=bid,
                effective=saved["effective_settlement_date"],
                version=saved["version"],
            )
            return {**result, "batch_id": bid}
        ids = sorted(refreshed)
        # A temporarily unavailable item must not lose its explicit removal.
        scope = sorted(choices.keys() | set(offered or ()))
    payload = _digest([company, user, source, now.date().isoformat(), ids])
    _create(
        conn,
        company,
        user,
        start,
        now.date(),
        audit,
        choices,
        ids,
        uuid4(),
        payload,
        current=current[0] if current else None,
        retry_of=source,
        scope=scope,
    )
    return {**result, "batch_id": audit["batch_id"]}


def review(conn, company, user, schedule_enabled, *, form=None):
    if form is None:
        form = request.form
    audit = {}
    start = error = None
    try:
        day = _date(form.get("week_start", ""), "INVALID_WEEK")
        start = week_start(day)
        if day != start:
            raise DecisionError("INVALID_WEEK", 400)
        requested = _date(form.get("requested_date", ""), "INVALID_SETTLEMENT_DATE")
        audit["requested"] = requested
        _save(conn, company, user, start, requested, audit, schedule_enabled, form)
    except DecisionError as exc:
        error = exc
    rail = {
        "PIX_RAIL_DISABLED": "pix",
        "UNSUPPORTED_UTILITY_BILL": "utility_bill",
        "INVALID_PAYMENT_CODE": "invalid",
    }.get(str(error), "boleto")
    _audit(
        conn,
        company,
        user,
        None,
        "batch_review",
        rail,
        None,
        str(error) if error else None,
        **audit,
    )
    return start, error, audit.get("requested")


def _saved(conn, company, user, start, now, choices):
    with conn.cursor(row_factory=dict_row) as cur:
        batch = cur.execute(
            """SELECT batch_id, requested_date, effective_settlement_date,
                   item_count, total_centavos, reviewed_terms_hash, authorization_invalidated_at_sp,
                   retry_of_batch_id,is_scheduled
            FROM payment_batches
            WHERE company_id=%s AND requester_user_id=%s AND week_start=%s
              AND request_id IS NOT NULL AND status='DRAFT'""",
            (company, user, start),
        ).fetchone()
        if not batch:
            return None
        rows = cur.execute(
            """SELECT q.bill_id, q.due_date, q.payee_document, q.principal_centavos,
                 q.fine_centavos, q.daily_interest_centavos, q.interest_centavos, q.quote_centavos,
                 q.rejection_code, q.charge_from, q.pricing_version, q.nominal_fine_centavos,
                 q.fine_ppm, q.daily_interest_ppm, q.settlement_date,
                 public.boleto_charge_date(q.due_date, q.settlement_date) AS current_charge_from
            FROM registry_quotes q
            WHERE q.company_id=%s AND q.batch_id=%s AND NOT q.is_recheck""",
            (company, batch["batch_id"]),
        ).fetchall()
    requested = batch["requested_date"]
    try:
        effective, version = calendar.resolve(conn, requested, now)
    except ValueError:
        effective = version = None
    stale = (
        batch["authorization_invalidated_at_sp"] is not None
        or len(rows) != batch["item_count"]
        or requested < now.date()
        or (batch["is_scheduled"] and requested <= now.date())
        or effective != batch["effective_settlement_date"]
        or reviewed_terms(rows, batch["effective_settlement_date"])
        != (batch["total_centavos"], batch["reviewed_terms_hash"])
    )
    quotes = {}
    for q in rows:
        bid = q["bill_id"]
        q["message"] = _MESSAGES.get(q["rejection_code"])
        if q["pricing_version"] == registry.PRICING_VERSION and not q["rejection_code"]:
            q["days_late"], q["interest_days"] = registry.late_days(
                q["due_date"], q["settlement_date"], q["charge_from"]
            )
        quotes[bid] = q
        bill = choices.get(bid)
        # This refusal itself excludes the bill. Its siblings' prices are still useful.
        if bill and bill["error"] == q["rejection_code"] == "ALREADY_PAID_ELSEWHERE":
            continue
        if not bill or bill["error"]:
            stale = True
        elif not stale and not q["rejection_code"]:
            stale = (
                q["payee_document"] != bill["payee_document"]
                or q["due_date"] != bill["due_date"]
                or q["pricing_version"] != registry.PRICING_VERSION
                or q["charge_from"] != q["current_charge_from"]
                or not bill["late_terms_verified"]
                or q["fine_ppm"] != bill["fine_ppm"]
                or q["daily_interest_ppm"] != bill["daily_interest_ppm"]
                or q["nominal_fine_centavos"] != bill["fine_centavos"]
                or q["daily_interest_centavos"] != bill["daily_interest_centavos"]
                or registry.price(bill, effective, q["charge_from"])[:4]
                != (
                    q["quote_centavos"],
                    q["fine_centavos"],
                    q["interest_centavos"],
                    None,
                )
            )
    # An incomplete review already shows its individual refusals and valid siblings.
    if not stale and batch["total_centavos"] is not None:
        stale = not registry.quotes_available(conn, company, list(quotes))
    batch.update(stale=stale, quotes=quotes, version=version)
    if stale:
        batch["total_centavos"] = None
    return batch


def page(conn, company, user, start, error, submitted_date, *, include_retry_ids=False):
    now = decision_time()
    today = now.date()
    if request.method != "POST":
        if (
            request.args.keys() - {"week_start"}
            or len(request.args.getlist("week_start")) > 1
        ):
            raise DecisionError("INVALID_FORM", 400)
        if "week_start" in request.args:
            start = week_start(_date(request.args["week_start"], "INVALID_WEEK"))
    if start is None:
        start = week_start(today)
    bills = week_bills(conn, company, user, start)
    choices = {b["bill_id"]: b for b in bills}
    saved = _saved(conn, company, user, start, now, choices)
    code = str(error) if error else None
    if error and code != "STALE_REVIEW":
        selection = set(request.form.getlist("bill_id"))
        requested = submitted_date
    else:
        selection = saved["quotes"] if saved else ()
        requested = saved["requested_date"] if saved else None
    eligible = [b for b in bills if not b["error"]]
    if include_retry_ids and saved and saved["retry_of_batch_id"]:
        available = _retry_bills(conn, company, saved["retry_of_batch_id"], eligible)
        saved["retry_eligible_ids"] = sorted(available)
        if not saved["quotes"].keys() <= available.keys():
            saved.update(stale=True, total_centavos=None)
    return {
        "weekly": True,
        "today": today,
        "week_start": start,
        "week_end": start + timedelta(days=6),
        "previous_week": start - _WEEK if start >= date.min + _WEEK else None,
        "next_week": start + _WEEK if start <= _LAST_START - _WEEK else None,
        "request_id": str(uuid4()),
        "requested_date": max(today, requested) if requested else today,
        "eligible": eligible,
        "excluded": [b for b in bills if b["error"]],
        "review": saved,
        "selected": {b["bill_id"] for b in eligible if b["bill_id"] in selection},
        "error_code": code,
        "error": _ERRORS.get(code) or _MESSAGES.get(code),
    }
