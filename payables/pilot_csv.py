import re
from datetime import datetime
from decimal import Decimal

from payables.calendar import SP

# Destination -> pilot header. Keep tenant and row keys first for history lookups.
FIELDS = {
    "companies": {
        "company_id": "company_id",
        "document_cnpj": "company_document",
        "segment": "segment",
        "size": "size_band",
        "user_count": "users",
        "approval_rule": "approval_rule",
        "pays_by_file_other_bank": "also_pays_by_file_at_other_bank",
    },
    "invoices": {
        "company_id": "company_id",
        "invoice_id": "invoice_id",
        "payee_document": "supplier_document",
        "nfe_key": "nfe_key",
        "issue_date": "issued_at",
        "total_centavos": "total_brl",
        "installments": "installments",
    },
    "installments": {
        "installment_id": "installment_id",
        "invoice_id": "invoice_id",
        "installment_number": "number",
        "due_date": "due_date",
        "amount_centavos": "amount_brl",
    },
    "bills": {
        "company_id": "company_id",
        "bill_id": "bill_id",
        "installment_id": "installment_id",
        "type": "type",
        "source": "source",
        "payment_code": "boleto_code",
        "pix_key": "pix_key",
        "due_date": "due_date",
        "amount_centavos": "face_amount_brl",
        "fine_percent": "fine_percent",
        "daily_interest_percent": "daily_interest_percent",
        "payee_document": "payee_document",
        "received_date": "received_at",
    },
    "payments": {
        "company_id": "company_id",
        "payment_id": "payment_id",
        "bill_id": "bill_id",
        "attempted_at_sp": "attempted_at",
        "amount_centavos": "amount_brl",
        "rail": "rail",
        "paid_from": "paid_from",
        "entry_channel": "entry",
        "is_scheduled": "scheduled",
        "status": "status",
        "rejection_code": "rejection_code",
        "settled_at_sp": "settled_at",
    },
    "provider_calendar": {
        "business_date": "date",
        "is_business_day": "business_day",
        "boleto_cutoff_time": "boleto_cutoff",
        "pix_available": "pix_available",
        "timezone": "time_zone",
    },
    "requests": {
        "company_id": "company_id",
        "request_id": "request_id",
        "source_team": "source",
        "created_date": "created_at",
        "note_pt_br": "note",
    },
}


def parse(column: str, value: str) -> object:
    if column.endswith("_percent"):
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
            raise ValueError
        return Decimal(value)
    if column.endswith("_at_sp"):
        if not re.match(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", value):
            raise ValueError
        stamp = datetime.fromisoformat(value)
        return (
            stamp.replace(tzinfo=SP) if stamp.tzinfo is None else stamp.astimezone(SP)
        )
    if column == "type" and value == "utility":
        return "utility_bill"
    if column in {"approval_rule", "source_team"}:
        return value.lower().replace(" ", "_")
    if column == "status":
        return value.upper()
    return value
