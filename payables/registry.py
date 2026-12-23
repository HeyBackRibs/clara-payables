"""In-process boleto registry for the authenticated quote endpoint. No dispatch."""

from datetime import date, datetime
from uuid import uuid4

from psycopg import Connection


def quote(
    conn: Connection,
    company: str,
    draft: dict,
    requested: date,
    settlement: date,
    scheduled: bool,
    now: datetime,
) -> dict:
    bill = draft["bill"]
    identity = (company, bill["bill_id"])
    fault = conn.execute(
        """SELECT rejection_code FROM public.mock_quote_failures
           WHERE company_id = %s AND bill_id = %s""",
        identity,
    ).fetchone()
    error = fault[0] if fault else None
    late = max(0, (settlement - bill["due_date"]).days)
    principal = bill["amount_centavos"]
    daily = bill["daily_interest_centavos"]
    fine = bill["fine_centavos"] if late else 0
    interest = daily * late
    total = principal + fine + interest
    if not error and late and not bill["late_terms_verified"]:
        error = "LATE_TERMS_UNKNOWN"
    if not error and total > 2**63 - 1:
        error = "QUOTE_OUT_OF_RANGE"

    # Keep the failed call's cost identity too. No known tariff means NULL, not free.
    quote_id = uuid4()
    conn.execute(
        """INSERT INTO public.registry_quotes
           (quote_id, company_id, bill_id, payment_id, quoted_at_sp, requested_date,
            settlement_date, is_scheduled, rail, payee_document, due_date, principal_centavos,
            daily_interest_centavos, fine_centavos, interest_centavos, quote_centavos, rejection_code)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'boleto', %s, %s, %s, %s, %s, %s, %s, %s)""",
        (
            quote_id,
            *identity,
            draft["payment_id"],
            now,
            requested,
            settlement,
            scheduled,
            bill["payee_document"],
            bill["due_date"],
            principal,
            daily,
            None if error else fine,
            None if error else interest,
            None if error else total,
            error,
        ),
    )
    if error == "ALREADY_PAID_ELSEWHERE":
        # Claim checks under the company and bill locks exclude previously recorded settlements.
        conn.execute(
            """INSERT INTO public.bill_external_settlements
               (external_settlement_id, company_id, bill_id, paid_from, detected_source,
                effective_at_sp, recorded_at_sp)
               VALUES (%s, %s, %s, 'other_bank', 'registry_quote', %s, %s)""",
            (str(quote_id), *identity, now, now),
        )
    if error:
        return {
            "payment_id": draft["payment_id"],
            "quote_id": str(quote_id),
            "error": error,
        }
    return {
        "quote_id": str(quote_id),
        "bill_id": bill["bill_id"],
        "payment_id": draft["payment_id"],
        "payee_name": bill["payee_name"],
        "payee_document": bill["payee_document"],
        "due_date": bill["due_date"].isoformat(),
        "requested_date": requested.isoformat(),
        "settlement_date": settlement.isoformat(),
        "cutoff_rolled": settlement != requested,
        "is_scheduled": scheduled,
        "days_late": late,
        "principal_centavos": principal,
        "fine_centavos": fine,
        "daily_interest_centavos": daily,
        "interest_centavos": interest,
        "quote_centavos": total,
    }
