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


_FINE_PPM = 20_000
_DAILY_PPM = 330
PRICING_VERSION = 2


def _charge(principal: int, ppm: int, days: int = 1) -> int:
    """Round once per component, with exact half-centavo ties going to even."""
    whole, remainder = divmod(principal * ppm * days, 1_000_000)
    return whole + (remainder > 500_000 or (remainder == 500_000 and whole % 2))


def mock_terms(principal: int) -> tuple[int, int]:
    """The nominal daily value is for display, not percentage accrual."""
    return _charge(principal, _FINE_PPM), _charge(principal, _DAILY_PPM)


def late_days(printed: date, settlement: date, grace: date) -> tuple[int, int]:
    if settlement <= grace:
        return 0, 0
    return (settlement - grace).days, (settlement - printed).days


def price(bill: dict, settlement: date, charge_from: date | None):
    if charge_from is None:
        return None, None, None, "DUE_CALENDAR_UNAVAILABLE", None, None
    principal = bill["amount_centavos"]
    late, days = late_days(bill["due_date"], settlement, charge_from)
    if not late:
        fine = interest = 0
    elif bill.get("daily_interest_ppm") is not None:
        fine = _charge(principal, bill["fine_ppm"])
        interest = _charge(principal, bill["daily_interest_ppm"], days)
    else:
        # Verified fixed cents (including zero) carry no recoverable percentage.
        fine = bill["fine_centavos"]
        interest = bill["daily_interest_centavos"] * days
    total = principal + fine + interest
    error = "QUOTE_OUT_OF_RANGE" if total > 2**63 - 1 else None
    return total, fine, interest, error, late, days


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
    fault, charge_from, fine_ppm, daily_ppm, old_grace, rates_changed = conn.execute(
        """SELECT f.rejection_code, public.boleto_charge_date(b.due_date, %s),
                  b.fine_ppm, b.daily_interest_ppm, q.charge_from,
                  (q.pricing_version, q.fine_ppm, q.daily_interest_ppm,
                   q.nominal_fine_centavos, q.daily_interest_centavos)
                  IS DISTINCT FROM (%s, b.fine_ppm, b.daily_interest_ppm,
                                    b.fine_centavos, b.daily_interest_centavos)
           FROM public.bills b
           LEFT JOIN public.mock_quote_failures f USING (company_id, bill_id)
           LEFT JOIN public.registry_quotes q ON q.quote_id=%s
               AND q.company_id=b.company_id AND q.bill_id=b.bill_id
           WHERE b.company_id=%s AND b.bill_id=%s""",
        (settlement, PRICING_VERSION, reviewed_id, *identity),
    ).fetchone()
    if not bill["late_terms_verified"]:
        fine_ppm, daily_ppm = _FINE_PPM, _DAILY_PPM
        bill["fine_centavos"], bill["daily_interest_centavos"] = mock_terms(
            bill["amount_centavos"]
        )
    bill["fine_ppm"], bill["daily_interest_ppm"] = fine_ppm, daily_ppm
    total, fine, interest, error, late, days = price(bill, settlement, charge_from)
    error = fault or error
    if not error and not bill["late_terms_verified"]:
        if reviewed_id is not None:
            # A recheck must never adopt replacement terms on behalf of a signer.
            error = "AMOUNT_CHANGED"
        else:
            conn.execute(
                """UPDATE public.bills SET fine_centavos=%s, daily_interest_centavos=%s,
                          fine_ppm=%s, daily_interest_ppm=%s, late_terms_verified=true
                   WHERE company_id=%s AND bill_id=%s""",
                (
                    bill["fine_centavos"],
                    bill["daily_interest_centavos"],
                    fine_ppm,
                    daily_ppm,
                    *identity,
                ),
            )
    batch_id = draft.get("batch_id")

    # Keep the failed call's cost identity too. No known tariff means NULL, not free.
    quote_id = uuid4()
    conn.execute(
        """INSERT INTO public.registry_quotes
           (quote_id, company_id, bill_id, payment_id, quoted_at_sp, requested_date,
            settlement_date, is_scheduled, rail, payee_document, due_date, principal_centavos,
            daily_interest_centavos, fine_centavos, interest_centavos, quote_centavos, rejection_code,
            batch_id, draft_id, is_recheck, pricing_version, nominal_fine_centavos,
            fine_ppm, daily_interest_ppm)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'boleto', %s, %s, %s, %s, %s, %s, %s, %s,
                   %s, %s, %s, %s, %s, %s, %s)""",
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
            PRICING_VERSION,
            bill["fine_centavos"],
            fine_ppm,
            daily_ppm,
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
        "interest_days": days,
        "effective_due_date": charge_from.isoformat(),
        "pricing_version": PRICING_VERSION,
        "nominal_fine_centavos": bill["fine_centavos"],
        "fine_ppm": fine_ppm,
        "daily_interest_ppm": daily_ppm,
        "principal_centavos": bill["amount_centavos"],
        "fine_centavos": fine,
        "daily_interest_centavos": bill["daily_interest_centavos"],
        "interest_centavos": interest,
        "quote_centavos": total,
    }
    if reviewed_id is not None:
        result["terms_changed"] = rates_changed or old_grace != charge_from
    return result
