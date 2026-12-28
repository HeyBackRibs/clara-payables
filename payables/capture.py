from datetime import date, timedelta
from typing import NamedTuple
from uuid import uuid4

from flask import current_app, request
from psycopg import Connection
from psycopg.types.json import Jsonb
from werkzeug.datastructures import MultiDict
from werkzeug.exceptions import RequestEntityTooLarge

from . import boletos, calendar, drafts, registry
from .decisions import DecisionError, decision_time, require_boleto_request

_MESSAGES = {
    "INVALID_FORM": "Submit a single value for each field.",
    "INVALID_PAYMENT_CODE": "Check the 47-digit boleto code, including the check digits.",
    "DRAFT_SAVED": "This draft has already been saved. Open it from Drafts.",
    "DRAFT_NOT_SAVED": "Save the draft before reviewing or canceling it.",
    "INVALID_SETTLEMENT_DATE": "For Schedule Date, choose a future date in São Paulo.",
    "SCHEDULING_DISABLED": "Scheduling is unavailable. Choose Pay Now to review today’s payment date.",
    "CALENDAR_UNAVAILABLE": "The provider calendar is incomplete for this date. No quote is available.",
    "ALREADY_PAID_ELSEWHERE": "The registry reports that this boleto was paid at another bank.",
    "EXPIRED_OR_CANCELED_BOLETO": "The registry reports that this boleto expired or was canceled.",
    "INVALID_PAYEE_DATA": "The registry could not verify the payee. Check the boleto with your supplier.",
    "AMOUNT_CHANGED": "The registry reports a different amount. Check the boleto before reviewing again.",
    "QUOTE_OUT_OF_RANGE": "The updated amount exceeds the supported range. Check the boleto.",
    "DUE_CALENDAR_UNAVAILABLE": "The provider calendar does not cover the due date. Restore the missing dates and review again.",
    "REGISTRY_TIMEOUT": "The registry did not respond. Retry Review to get a new quote.",
    "PROVIDER_INTERNAL_ERROR": "The registry is unavailable. Retry Review later.",
    "BILL_UNAVAILABLE": "This boleto is already awaiting approval, scheduled, in progress or settled.",
    "BILL_RECONCILIATION_REQUIRED": "The existing bill conflicts with the boleto code. Reconcile it before creating a draft.",
    "AMOUNT_MISMATCH": "The amount must match the value encoded in the boleto.",
    "DUE_DATE_MISMATCH": "The due date must match the date encoded in the boleto.",
    "UNSUPPORTED_UTILITY_BILL": "Utility bills with 48 digits are not supported. Use a boleto de cobrança.",
    "PIX_RAIL_DISABLED": "Pix is unavailable. Use a boleto de cobrança.",
    "FILE_TOO_LARGE": "Choose a file of 10 MB or less.",
    "UNSUPPORTED_FILE_TYPE": "Choose a PDF, XML, PNG or JPG file.",
    "EXTRACTION_FAILED": "We could not read a single boleto code. Try the sample file or type the code.",
    "DRAFT_NOT_FOUND": "Draft not found.",
    "DRAFT_CLOSED": "This draft is no longer open. Refresh Payments to see its status.",
    "DUPLICATE_DRAFT": "Only the original operator can manage this boleto’s existing draft. Check Drafts or contact your administrator.",
    "DRAFT_CONFLICT": "This draft was already saved with different details. Refresh Payments.",
    "BILL_CONFLICT": "The details differ from the existing boleto. Check the identifier again.",
    "LOOKUP_REQUIRED": "Check the current identifier before saving.",
    "INVALID_PAYEE_NAME": "Enter the payee name on one line (up to 160 characters).",
    "INVALID_PAYEE_DOCUMENT": "Enter an 11-digit CPF or a 14-character CNPJ ending in two digits.",
    "INVALID_AMOUNT": "Enter a positive amount in reais, for example 100,01.",
    "INVALID_DUE_DATE": "Enter a valid due date.",
    "INVALID_EXPENSE_DETAILS": "Expense details cannot exceed 500 characters.",
}


def _event(conn, company, name, payload, key=None, *, at=None, batch_id=None):
    event_id = uuid4()
    if name == "ap_bill_validation_rejected":
        key = f"{payload['draft_id']}:{payload['boundary']}:{event_id}"
    conn.execute(
        """INSERT INTO public.outbox_events
               (event_id, company_id, event_name, business_key, occurred_at_sp, payload, batch_id)
           VALUES (%s, %s, %s, %s, coalesce(%s, CURRENT_TIMESTAMP), %s, %s)""",
        (
            event_id,
            company,
            name,
            f"{company}:{key or event_id}",
            at,
            Jsonb(payload),
            batch_id,
        ),
    )


class Upload(NamedTuple):
    extension: str
    size: int
    code: str | None
    error: str | None
    size_is_lower_bound: bool = False


def read_upload() -> Upload:
    ext = request.headers.get("X-File-Extension", "").lower()
    if ext not in boletos.EXTENSIONS:
        ext = "unsupported"
    size = request.content_length
    if size is not None and size > boletos.MAX_BYTES:
        return Upload(ext, size, None, "FILE_TOO_LARGE")
    try:
        data = request.get_data(cache=False)
    except RequestEntityTooLarge:
        return Upload(
            ext, boletos.MAX_BYTES + 1, None, "FILE_TOO_LARGE", size_is_lower_bound=True
        )
    if len(data) > boletos.MAX_BYTES:
        # The bounded read stops at the sentinel; the stream may contain more.
        return Upload(ext, len(data), None, "FILE_TOO_LARGE", size_is_lower_bound=True)
    try:
        return Upload(ext, len(data), boletos.extract(data, ext), None)
    except ValueError as exc:
        return Upload(ext, len(data), None, str(exc))


def _audit(
    conn,
    company,
    user,
    draft_id,
    action,
    rail,
    payment_id,
    error,
    *,
    quote_id=None,
    audit_id=None,
    at=None,
    requested=None,
    effective=None,
    version=None,
    batch_id=None,
):
    # Attribute a rejected override to the attempted rail, not the stored boleto.
    if error == "PIX_RAIL_DISABLED":
        rail = "pix"
    elif error == "UNSUPPORTED_UTILITY_BILL":
        rail = "utility_bill"
    if action in ("batch_review", "batch_retry"):
        boundary = "selection"
    elif action in ("lookup", "upload", "quote"):
        boundary = "validation"
    elif action in ("start", "save", "cancel", "discard"):
        boundary = "capture"
    elif action in ("reserve", "dispatch", "pay", "reconcile", "schedule", "retry"):
        boundary = "execution"
    else:
        boundary = "authorization"
    return conn.execute(
        """INSERT INTO public.boundary_audit_logs
               (audit_id, company_id, payment_id, draft_id, boundary, decided_at_sp, rail_classification,
                accepted, rejection_code, action, ap_payment_execution_enabled,
                ap_pix_rail_enabled, ap_scheduled_payments_enabled,
                requested_date, effective_settlement_date, calendar_version, actor_user_id, batch_id)
           SELECT %s, c.company_id, %s, d.draft_id, %s, coalesce(%s, CURRENT_TIMESTAMP), %s, %s, %s, %s,
                  coalesce(g.ap_payment_execution_enabled, false) AND c.ap_payment_execution_enabled,
                  c.ap_pix_rail_enabled,
                  coalesce(g.ap_scheduled_payments_enabled, false) AND c.ap_scheduled_payments_enabled,
                  %s, %s, %s, %s, %s
           FROM public.companies c LEFT JOIN public.global_flags g ON true
           LEFT JOIN public.payment_drafts d ON d.company_id = c.company_id
               AND (d.requester_user_id = %s OR d.payment_id = %s) AND d.draft_id = %s
           WHERE c.company_id = %s
           RETURNING boundary, draft_id, rail_classification""",
        (
            audit_id or quote_id or str(uuid4()),
            payment_id,
            boundary,
            at,
            rail,
            error is None,
            error,
            action,
            requested,
            effective,
            version,
            user,
            batch_id,
            user,
            payment_id,
            draft_id,
            company,
        ),
    ).fetchone()


def _requested_date(today: date, form: MultiDict[str, str]) -> tuple[date, bool]:
    raw = form.get("settlement_date", "")
    timing = form.get("timing", "schedule" if raw else "now")
    if timing == "now" and not raw:
        return today, False
    try:
        selected = date.fromisoformat(raw)
    except ValueError:
        raise drafts.DraftError("INVALID_SETTLEMENT_DATE") from None
    if timing != "schedule" or selected.isoformat() != raw or selected <= today:
        raise drafts.DraftError("INVALID_SETTLEMENT_DATE")
    return selected, True


def start_draft(conn, company, user, *, entry_channel="web"):
    draft_id = drafts.start(conn, company, user, entry_channel=entry_channel)
    _event(
        conn,
        company,
        "ap_payment_draft_started",
        {"draft_id": draft_id, "entry_channel": entry_channel, "source": "unselected"},
        draft_id,
    )
    return draft_id


def _demo_boleto(
    conn: Connection, schedule_enabled: bool, form: MultiDict[str, str]
) -> dict[str, str]:
    timing = form.get("timing", "now")
    if (
        form.keys() - {"csrf_token", "demo", "rail", "timing"}
        or form["demo"] != "1"
        or timing not in ("now", "schedule")
    ):
        raise drafts.DraftError("INVALID_FORM")
    if timing == "schedule" and not schedule_enabled:
        raise drafts.DraftError("SCHEDULING_DISABLED")
    try:
        now = decision_time()
        requested = now.date() + timedelta(days=timing == "schedule")
        settlement, _ = calendar.resolve(conn, requested, now)
    except OverflowError:
        raise drafts.DraftError("CALENDAR_UNAVAILABLE") from None
    sample = boletos.demo_boleto(settlement)
    sample["settlement_date"] = settlement.isoformat()
    return sample


def _quote_event(conn, company, draft_id, quote, at, *, batch_id=None):
    _event(
        conn,
        company,
        "ap_registry_quote_fetched",
        {
            "draft_id": draft_id,
            "bill_id": quote["bill_id"],
            "cost_event_id": quote["quote_id"],
            "principal_centavos": quote["principal_centavos"],
            "fine_centavos": quote["fine_centavos"],
            "interest_centavos": quote["interest_centavos"],
            "requested_date": quote["requested_date"],
            "effective_settlement_date": quote["settlement_date"],
            "cutoff_rolled": quote["cutoff_rolled"],
            "quote_cogs_centavos": None,
        },
        quote["quote_id"],
        at=at,
        batch_id=batch_id,
    )


def _mobile_fields(action: str, form: MultiDict[str, str]) -> None:
    require_boleto_request(form)
    if action == "lookup":
        expected = {"demo", "timing"} if "demo" in form else {"payment_code"}
    elif action == "save":
        expected = {
            "payment_code",
            "payee_name",
            "payee_document",
            "due_date",
            "amount_centavos",
            "expense_details",
        }
    elif action == "quote":
        expected = {"canonical_payment_code", "timing"}
        if form.get("timing") == "schedule":
            expected.add("settlement_date")
    else:
        expected = set()
    if request.args or form.keys() != expected:
        raise drafts.DraftError("INVALID_FORM")


def capture(
    conn: Connection,
    company: str,
    user: str,
    draft_id: str | None,
    action: str,
    upload: Upload | None,
    schedule_enabled: bool,
    *,
    form: MultiDict[str, str] | None = None,
):
    """Commit denials as evidence, never the rejected operation's writes."""
    mobile = form is not None
    if form is None:
        form = request.form if action not in ("upload", "load") else MultiDict()
    rail = "unselected"
    result = {}
    error = None
    now = requested = effective = version = None
    demo = None
    try:
        if mobile:
            _mobile_fields(action, form)
        if any(len(values) != 1 for _, values in form.lists()):
            raise drafts.DraftError("INVALID_FORM")
        if action in ("lookup", "upload", "save", "quote"):
            # Only server-issued, owned identifiers may enter the event stream.
            if action == "quote":
                if form.keys() - {
                    "draft_id",
                    "rail",
                    "pix_key",
                    "canonical_payment_code",
                    "timing",
                    "settlement_date",
                    "csrf_token",
                }:
                    raise drafts.DraftError("INVALID_FORM")
                if not mobile:
                    draft = drafts.for_review(conn, company, user, draft_id)
                    result["payment_id"] = draft["payment_id"]
            elif not conn.execute(
                """SELECT 1 FROM public.payment_drafts
                   WHERE company_id = %s AND draft_id = %s AND requester_user_id = %s FOR UPDATE""",
                (company, draft_id, user),
            ).fetchone():
                raise drafts.DraftError("DRAFT_NOT_FOUND")
            if action == "upload":
                if upload is None:
                    raise drafts.DraftError("DRAFT_CLOSED")
                charge = str(uuid4())
                _event(
                    conn,
                    company,
                    "ap_bill_uploaded",
                    {
                        "draft_id": draft_id,
                        "cost_event_id": charge,
                        "file_ext": upload.extension,
                        "file_size_bytes": upload.size,
                        "file_size_is_lower_bound": upload.size_is_lower_bound,
                        "extraction_status": "failed" if upload.error else "success",
                        "ocr_cogs_centavos": None,
                    },
                    charge,
                )
                if upload.error:
                    raise drafts.DraftError(upload.error)
                raw, method = upload.code, "boleto"
            else:
                field = (
                    "canonical_payment_code" if action == "quote" else "payment_code"
                )
                raw = form.get(field, "")
                method = form.get("rail", "boleto")
            try:
                if not mobile:
                    require_boleto_request()
                if action == "lookup" and "demo" in form:
                    demo = _demo_boleto(conn, schedule_enabled, form)
                    raw = demo.pop("payment_code")
                code = boletos.canonical(raw, method)
            except ValueError as exc:
                rail = "invalid"
                raise drafts.DraftError(str(exc)) from exc
            rail = "boleto"
            # Reviewing can materialize a legacy draft. Reject native overrides first.
            if action == "quote" and mobile:
                draft = drafts.for_review(conn, company, user, draft_id)
                result["payment_id"] = draft["payment_id"]

        with conn.transaction():
            if action == "start":
                draft_id = start_draft(conn, company, user)
                result = {"draft_id": draft_id}
            elif action == "load":
                result = drafts.load(conn, company, user, draft_id)
            elif action in ("lookup", "upload"):
                source = "upload" if action == "upload" else "typed"
                result = drafts.lookup(conn, company, user, draft_id, code, source)
                if demo is not None:
                    if result["bill"]:
                        raise drafts.DraftError("BILL_UNAVAILABLE")
                    result["demo"] = demo
                if not result["bill"]:
                    amount, _ = boletos.encoded_terms(code)
                    result["encoded_amount_centavos"] = str(amount) if amount else None
                    if mobile and demo is not None:
                        demo["amount_centavos"] = str(amount)
            elif action == "save":
                if mobile:
                    cents = form["amount_centavos"]
                    if (
                        len(cents) > 19
                        or not cents.isascii()
                        or not cents.isdigit()
                        or cents.startswith("0")
                    ):
                        raise drafts.DraftError("INVALID_AMOUNT")
                    if form["due_date"] != form["due_date"].strip():
                        raise drafts.DraftError("INVALID_DUE_DATE")
                    form = form.copy()
                    form["amount"] = f"{cents[:-2] or '0'},{cents[-2:].zfill(2)}"
                result = drafts.save(conn, company, user, draft_id, code, form)
            elif action == "quote":
                if code != draft["payment_code"]:
                    raise drafts.DraftError("DRAFT_CONFLICT")
                now = current_app.config["QUOTE_CLOCK"]()
                if now.utcoffset() is None:
                    now = None
                    raise drafts.DraftError("CALENDAR_UNAVAILABLE")
                now = now.astimezone(calendar.SP)
                requested, scheduled = _requested_date(now.date(), form)
                if scheduled and not schedule_enabled:
                    raise drafts.DraftError("SCHEDULING_DISABLED")
                try:
                    effective, version = calendar.resolve(conn, requested, now)
                except ValueError:
                    # Keep the calendar lock until the denial's evidence is frozen.
                    error = "CALENDAR_UNAVAILABLE"
                else:
                    result = registry.quote(
                        conn, company, draft, requested, effective, scheduled, now
                    )
                    error = result.get("error")
                    if not error:
                        _quote_event(conn, company, draft_id, result, now)
            elif action in ("cancel", "discard"):
                result = drafts.cancel(
                    conn, company, user, draft_id, saved=action == "cancel"
                )
                if result["payment_id"]:
                    rail = "boleto"
    except (drafts.DraftError, DecisionError) as exc:
        error = str(exc)

    if action != "load":
        if action == "quote" and result.get("payment_id"):
            conn.execute(
                """UPDATE payments SET review_quote_id = %s
                   WHERE company_id = %s AND payment_id = %s AND status = 'DRAFT'
                     AND submitted_at_sp IS NULL""",
                (None if error else result["quote_id"], company, result["payment_id"]),
            )
        boundary, owned_id, rail = _audit(
            conn,
            company,
            user,
            draft_id,
            action,
            rail,
            result.get("payment_id"),
            error,
            quote_id=result.get("quote_id"),
            at=now,
            requested=requested,
            effective=effective,
            version=version,
        )
        if action in ("cancel", "discard"):
            result.pop("payment_id", None)
        if owned_id and error in (
            "INVALID_PAYMENT_CODE",
            "UNSUPPORTED_UTILITY_BILL",
            "PIX_RAIL_DISABLED",
        ):
            _event(
                conn,
                company,
                "ap_bill_validation_rejected",
                {
                    "draft_id": owned_id,
                    "bill_type": rail,
                    "rejection_code": error,
                    "boundary": boundary,
                },
            )
    if error:
        status = {
            "DRAFT_NOT_FOUND": 404,
            "FILE_TOO_LARGE": 413,
            "DRAFT_CLOSED": 409,
            "DRAFT_NOT_SAVED": 409,
            "DRAFT_SAVED": 409,
            "BILL_UNAVAILABLE": 409,
            "BILL_RECONCILIATION_REQUIRED": 409,
            "DRAFT_CONFLICT": 409,
            "BILL_CONFLICT": 409,
            "DUPLICATE_DRAFT": 409,
            "SCHEDULING_DISABLED": 409,
            "CALENDAR_UNAVAILABLE": 409,
            "ALREADY_PAID_ELSEWHERE": 409,
            "EXPIRED_OR_CANCELED_BOLETO": 409,
            "INVALID_PAYEE_DATA": 409,
            "AMOUNT_CHANGED": 409,
            "QUOTE_OUT_OF_RANGE": 409,
            "DUE_CALENDAR_UNAVAILABLE": 409,
            "REGISTRY_TIMEOUT": 504,
            "PROVIDER_INTERNAL_ERROR": 502,
        }.get(error, 400)
        return {"error": error, "message": _MESSAGES[error]}, status
    if action == "quote":
        for key, value in result.items():
            if key.endswith("_centavos"):
                result[key] = str(value)
    if result.get("bill"):
        # Do not round-trip centavos through JavaScript Number, even for large principals.
        result["bill"]["amount_centavos"] = str(result["bill"]["amount_centavos"])
    return result
