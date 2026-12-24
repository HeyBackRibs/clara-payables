"""Restricted historical comparison. No code here is accepted as a payment instruction."""

import re
from collections import defaultdict

from .adoption import adoption
from .boletos import _field_digit, canonical


def _identity(bill):
    if bill["type"] != "boleto":
        return None
    raw = bill["payment_code"] or ""
    if re.fullmatch("[0-9]{44}", raw):
        # Barcode: bank/currency, general digit, factor/amount, then the free field.
        fields = (raw[:4] + raw[19:24], raw[24:34], raw[34:44])
        raw = "".join(field + str(_field_digit(field)) for field in fields) + raw[4:19]
    try:
        return canonical(raw)
    except ValueError:
        return None


def summarize(bills, payments, start, end, as_of, entitlements=None):
    companies = set()
    aliases = {}
    unique = {}
    conflicts = set()
    repeated = 0
    for bill in bills:
        company, bid = bill["company_id"], bill["bill_id"]
        companies.add(company)
        code = _identity(bill)
        key = (company, "boleto", code) if code else (company, "bill", bid)
        if key not in unique:
            unique[key] = dict(bill, payment_code=code) if code else bill
        first = unique[key]
        if (company, bid) in aliases:
            raise ValueError("Expected unique imported bill IDs")
        aliases[company, bid] = first["bill_id"]
        if first["bill_id"] != bid:
            repeated += 1
            if any(
                first[k] != bill[k]
                for k in (
                    "due_date",
                    "amount_centavos",
                    "payee_document",
                    "installment_id",
                )
            ):
                conflicts.add(key)

    paid = defaultdict(set)
    observations = []
    for payment in payments:
        company, bid = payment["company_id"], payment["bill_id"]
        representative = aliases[company, bid]
        if (
            payment["paid_from"] == "clara_conta"
            and payment["status"] == "PAID"
            and payment["settled_at_sp"] is not None
            and payment["settled_at_sp"] <= as_of
        ):
            paid[company, representative].add(payment["payment_id"])
        observations.append(
            payment if bid == representative else dict(payment, bill_id=representative)
        )
    metrics = adoption(
        companies, unique.values(), observations, start, end, as_of, entitlements
    )
    result = {
        "duplicate_bill_rows": repeated,
        "conflict_count": len(conflicts),
        "duplicate_paid_records": sum(len(ids) - 1 for ids in paid.values()),
        "affected_companies": len(
            {company for (company, _), ids in paid.items() if len(ids) > 1}
        ),
    }
    for prefix, view in (("unique", "observed"), ("eligible", "eligible")):
        for name, value in metrics[view].items():
            result[f"{prefix}_{name}"] = "INSUFFICIENT_DATA" if conflicts else value
    return result
