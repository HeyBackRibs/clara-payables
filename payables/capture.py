from typing import NamedTuple
from uuid import uuid4

from flask import request
from psycopg import Connection
from psycopg.types.json import Jsonb
from werkzeug.exceptions import RequestEntityTooLarge

from . import boletos, drafts

_MESSAGES = {
    "INVALID_FORM": "Submit a single value for each field.",
    "INVALID_PAYMENT_CODE": "Check the 47-digit boleto code, including the check digits.",
    "DRAFT_SAVED": "This draft has already been saved. Open it from Drafts.",
    "DRAFT_NOT_SAVED": "Only a saved payment draft can be canceled.",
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


def _event(conn, company, name, payload, key=None):
    event_id = uuid4()
    if name == "ap_bill_validation_rejected":
        key = f"{payload['draft_id']}:{payload['boundary']}:{event_id}"
    conn.execute(
        """INSERT INTO public.outbox_events
               (event_id, company_id, event_name, business_key, occurred_at_sp, payload)
           VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP, %s)""",
        (event_id, company, name, f"{company}:{key or event_id}", Jsonb(payload)),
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


def _audit(conn, company, user, draft_id, action, rail, payment_id, error):
    boundary = "validation" if action in ("lookup", "upload") else "capture"
    conn.execute(
        """INSERT INTO public.boundary_audit_logs
               (audit_id, company_id, payment_id, draft_id, boundary, decided_at_sp, rail_classification,
                accepted, rejection_code, action, ap_payment_execution_enabled,
                ap_pix_rail_enabled, ap_scheduled_payments_enabled)
           SELECT %s, c.company_id, %s, d.draft_id, %s, CURRENT_TIMESTAMP, %s, %s, %s, %s,
                  g.ap_payment_execution_enabled AND c.ap_payment_execution_enabled,
                  c.ap_pix_rail_enabled,
                  g.ap_scheduled_payments_enabled AND c.ap_scheduled_payments_enabled
           FROM public.companies c LEFT JOIN public.global_flags g ON true
           LEFT JOIN public.payment_drafts d ON d.company_id = c.company_id
               AND d.requester_user_id = %s AND d.draft_id = %s
           WHERE c.company_id = %s""",
        (
            str(uuid4()),
            payment_id,
            boundary,
            rail,
            error is None,
            error,
            action,
            user,
            draft_id,
            company,
        ),
    )
    return boundary


def capture(
    conn: Connection,
    company: str,
    user: str,
    draft_id: str | None,
    action: str,
    upload: Upload | None,
):
    """Commit denials as evidence, never the rejected operation's writes."""
    rail = "unselected"
    result = {}
    error = None
    try:
        if action not in ("upload", "load") and any(
            len(values) != 1 for _, values in request.form.lists()
        ):
            raise drafts.DraftError("INVALID_FORM")
        if action in ("lookup", "upload", "save"):
            # Only server-issued, owned identifiers may enter the event stream.
            if not conn.execute(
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
                raw = request.form.get("payment_code", "")
                method = request.form.get("rail", "boleto")
            try:
                code = boletos.canonical(raw, method)
            except ValueError as exc:
                rail = {
                    "PIX_RAIL_DISABLED": "pix",
                    "UNSUPPORTED_UTILITY_BILL": "utility_bill",
                }.get(str(exc), "invalid")
                raise drafts.DraftError(str(exc)) from exc
            rail = "boleto"

        with conn.transaction():
            if action == "start":
                draft_id = drafts.start(conn, company, user)
                _event(
                    conn,
                    company,
                    "ap_payment_draft_started",
                    {
                        "draft_id": draft_id,
                        "entry_channel": "web",
                        "source": "unselected",
                    },
                    draft_id,
                )
                result = {"draft_id": draft_id}
            elif action == "load":
                result = drafts.load(conn, company, user, draft_id)
            elif action in ("lookup", "upload"):
                source = "upload" if action == "upload" else "typed"
                result = drafts.lookup(conn, company, user, draft_id, code, source)
                if not result["bill"]:
                    amount, _ = boletos.encoded_terms(code)
                    result["encoded_amount_centavos"] = str(amount) if amount else None
            elif action == "save":
                result = drafts.save(conn, company, user, draft_id, code, request.form)
            elif action in ("cancel", "discard"):
                result = drafts.cancel(
                    conn, company, user, draft_id, saved=action == "cancel"
                )
                if result["payment_id"]:
                    rail = "boleto"
    except drafts.DraftError as exc:
        error = str(exc)

    if action != "load":
        boundary = _audit(
            conn, company, user, draft_id, action, rail, result.get("payment_id"), error
        )
        if action in ("cancel", "discard"):
            result.pop("payment_id", None)
        if error in (
            "INVALID_PAYMENT_CODE",
            "UNSUPPORTED_UTILITY_BILL",
            "PIX_RAIL_DISABLED",
        ):
            _event(
                conn,
                company,
                "ap_bill_validation_rejected",
                {
                    "draft_id": draft_id,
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
        }.get(error, 400)
        return {"error": error, "message": _MESSAGES[error]}, status
    if result.get("bill"):
        # Do not round-trip centavos through JavaScript Number, even for large principals.
        result["bill"]["amount_centavos"] = str(result["bill"]["amount_centavos"])
    return result
