"""In-process boleto registry for the authenticated quote endpoint. No dispatch."""

from datetime import date, datetime
from uuid import uuid4

from psycopg import Connection


def quotes_available(conn: Connection, company: str, bill_ids: list[str]) -> bool:
    """Read-only mock availability for a saved selection, never a price or authorization."""
    return (
        conn.execute(
            """SELECT 1 FROM public.mock_quote_failures
           WHERE company_id=%s AND bill_id=ANY(%s) LIMIT 1""",
            (company, bill_ids),
        ).fetchone()
        is None
    )


def mock_terms(principal: int) -> tuple[int, int]:
    """Synthetic issuer terms: 2% once and 0.033% per day, half-up per component."""
    return (principal * 2 + 50) // 100, (principal * 33 + 50_000) // 100_000


def price(bill: dict, settlement: date, charge_from: date | None):
    """Price the settlement without moving the printed due date or the weekly cohort."""
    if charge_from is None:
        return None, None, None, "DUE_CALENDAR_UNAVAILABLE", None
    late = max(0, (settlement - charge_from).days)
    fine = bill["fine_centavos"] if late else 0
    interest = bill["daily_interest_centavos"] * late
    total = bill["amount_centavos"] + fine + interest
    error = "QUOTE_OUT_OF_RANGE" if total > 2**63 - 1 else None
    return total, fine, interest, error, late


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
    reviewed_id = draft.get("review_quote_id")
    fault, charge_from, original_start = conn.execute(
        """SELECT (SELECT rejection_code FROM public.mock_quote_failures
                   WHERE company_id = %s AND bill_id = %s),
                  public.boleto_charge_date(%s, %s),
                  (SELECT coalesce(charge_from, due_date) FROM public.registry_quotes
                   WHERE quote_id = %s AND company_id = %s AND bill_id = %s)""",
        (*identity, bill["due_date"], settlement, reviewed_id, *identity),
    ).fetchone()
    rates_changed = False
    if not bill["late_terms_verified"]:
        fine_rate, daily = mock_terms(bill["amount_centavos"])
        rates_changed = (fine_rate, daily) != (
            bill["fine_centavos"],
            bill["daily_interest_centavos"],
        )
        bill = {**bill, "fine_centavos": fine_rate, "daily_interest_centavos": daily}
    total, fine, interest, error, late = price(bill, settlement, charge_from)
    error = fault or error
    if not error and reviewed_id is None and not bill["late_terms_verified"]:
        # Only a new review may adopt rates. A recheck must not bless them for a retry.
        conn.execute(
            """UPDATE public.bills SET fine_centavos=%s, daily_interest_centavos=%s,
                      late_terms_verified=true WHERE company_id=%s AND bill_id=%s""",
            (fine_rate, daily, *identity),
        )
    batch_id = draft.get("batch_id")

    # Keep the failed call's cost identity too. No known tariff means NULL, not free.
    quote_id = uuid4()
    conn.execute(
        """INSERT INTO public.registry_quotes
           (quote_id, company_id, bill_id, payment_id, quoted_at_sp, requested_date,
            settlement_date, is_scheduled, rail, payee_document, due_date, principal_centavos,
            daily_interest_centavos, fine_centavos, interest_centavos, quote_centavos, rejection_code,
            batch_id, draft_id, is_recheck)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'boleto', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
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
            bill["amount_centavos"],
            bill["daily_interest_centavos"],
            None if error else fine,
            None if error else interest,
            None if error else total,
            error,
            batch_id,
            draft["draft_id"] if batch_id is not None else None,
            draft.get("is_recheck", False),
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
    result = {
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
        "principal_centavos": bill["amount_centavos"],
        "fine_centavos": fine,
        "daily_interest_centavos": bill["daily_interest_centavos"],
        "interest_centavos": interest,
        "quote_centavos": total,
    }
    if reviewed_id is not None:
        # A zero applied fine or interest can conceal a different nominal rate or date.
        result["terms_changed"] = rates_changed or original_start != charge_from
    return result
