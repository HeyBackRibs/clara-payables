-- Grace depends on the printed date's calendar, even for an early payment.
CREATE OR REPLACE FUNCTION public.boleto_charge_date(printed date, settlement date)
RETURNS date LANGUAGE plpgsql STABLE STRICT AS $$
DECLARE
    candidate date := printed;
    day_row public.provider_calendar%ROWTYPE;
BEGIN
    IF NOT isfinite(printed) OR NOT isfinite(settlement) THEN
        RETURN NULL;
    END IF;
    LOOP
        SELECT * INTO day_row FROM public.provider_calendar WHERE business_date = candidate;
        IF NOT FOUND OR day_row.timezone IS DISTINCT FROM 'America/Sao_Paulo'
            OR day_row.boleto_cutoff_time = time '24:00' THEN
            RETURN NULL;
        END IF;
        IF day_row.is_business_day THEN
            IF day_row.boleto_cutoff_time IS NOT NULL
                AND day_row.business_open_time < day_row.business_close_time
                AND day_row.business_close_time < time '24:00' THEN
                RETURN candidate;
            END IF;
            RETURN NULL;
        END IF;
        candidate := candidate + 1;
    END LOOP;
END;
$$;

-- Round a nonnegative rate once over its entire accrual period, ties to even.
CREATE FUNCTION public.boleto_rate_centavos(principal bigint, ppm integer, days integer DEFAULT 1)
RETURNS numeric LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT whole + CASE WHEN remainder > 500000 OR (remainder = 500000 AND mod(whole, 2) = 1)
                        THEN 1 ELSE 0 END
    FROM (SELECT div(n, 1000000) AS whole, mod(n, 1000000) AS remainder
          FROM (SELECT principal::numeric * ppm * days AS n) product) parts;
$$;

ALTER TABLE public.bills
    ADD COLUMN fine_ppm integer CHECK (fine_ppm >= 0),
    ADD COLUMN daily_interest_ppm integer CHECK (daily_interest_ppm >= 0),
    ADD CONSTRAINT boleto_bill_rates CHECK (
        (fine_ppm IS NULL AND daily_interest_ppm IS NULL) OR
        (fine_ppm IS NOT NULL AND daily_interest_ppm IS NOT NULL AND late_terms_verified IS TRUE
         AND fine_centavos = public.boleto_rate_centavos(amount_centavos, fine_ppm)
         AND daily_interest_centavos = public.boleto_rate_centavos(amount_centavos, daily_interest_ppm))
    );

-- Add the default separately: existing append-only receipts have no version or rate evidence.
ALTER TABLE public.registry_quotes
    DROP CONSTRAINT boleto_quote_amounts,
    ADD COLUMN pricing_version smallint,
    ADD COLUMN fine_ppm integer CHECK (fine_ppm >= 0),
    ADD COLUMN daily_interest_ppm integer CHECK (daily_interest_ppm >= 0),
    ADD COLUMN nominal_fine_centavos bigint CHECK (nominal_fine_centavos >= 0);

CREATE OR REPLACE FUNCTION public.record_boleto_charge_date() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    bill record;
BEGIN
    NEW.charge_from := public.boleto_charge_date(NEW.due_date, NEW.settlement_date);
    IF NEW.rejection_code IS NULL THEN
        SELECT due_date, amount_centavos, fine_centavos, daily_interest_centavos,
               fine_ppm, daily_interest_ppm INTO bill
        FROM public.bills WHERE company_id = NEW.company_id AND bill_id = NEW.bill_id FOR SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Missing quote bill' USING ERRCODE = '23503';
        END IF;
        NEW.nominal_fine_centavos := coalesce(NEW.nominal_fine_centavos, bill.fine_centavos);
        IF (NEW.due_date, NEW.principal_centavos, NEW.nominal_fine_centavos,
            NEW.daily_interest_centavos, NEW.fine_ppm, NEW.daily_interest_ppm) IS DISTINCT FROM
           (bill.due_date, bill.amount_centavos, bill.fine_centavos,
            bill.daily_interest_centavos, bill.fine_ppm, bill.daily_interest_ppm) THEN
            RAISE EXCEPTION 'Quote does not match bill terms' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

ALTER TABLE public.registry_quotes
    ALTER COLUMN pricing_version SET DEFAULT 2,
    ADD CONSTRAINT boleto_quote_amounts CHECK (
        pricing_version IS NOT DISTINCT FROM 2
        AND (fine_ppm IS NULL) = (daily_interest_ppm IS NULL)
        AND CASE WHEN rejection_code IS NULL THEN
            charge_from IS NOT NULL AND quote_centavos IS NOT NULL
            AND nominal_fine_centavos IS NOT NULL AND fine_centavos IS NOT NULL
            AND interest_centavos IS NOT NULL
            AND fine_centavos = CASE WHEN settlement_date > charge_from THEN nominal_fine_centavos ELSE 0 END
            AND interest_centavos = CASE
                WHEN settlement_date <= charge_from THEN 0
                WHEN daily_interest_ppm IS NULL THEN daily_interest_centavos::numeric * (settlement_date - due_date)
                ELSE public.boleto_rate_centavos(principal_centavos, daily_interest_ppm, settlement_date - due_date)
            END
            AND quote_centavos = principal_centavos::numeric + fine_centavos + interest_centavos
        ELSE quote_centavos IS NULL AND fine_centavos IS NULL AND interest_centavos IS NULL
            AND (fine_ppm IS NULL OR (
                nominal_fine_centavos IS NOT NULL
                AND nominal_fine_centavos = public.boleto_rate_centavos(principal_centavos, fine_ppm)
                AND daily_interest_centavos = public.boleto_rate_centavos(principal_centavos, daily_interest_ppm)
            ))
        END
    ) NOT VALID;

-- A drift refusal can record a different quote from the authorized one, even at equal totals.
ALTER TABLE public.registry_quotes ADD UNIQUE (company_id, bill_id, quote_id);
ALTER TABLE public.reconciliation_logs
    ADD COLUMN changed_quote_id uuid,
    ADD FOREIGN KEY (company_id, bill_id, changed_quote_id)
        REFERENCES public.registry_quotes (company_id, bill_id, quote_id),
    ADD CHECK (changed_quote_id IS NULL OR
        (status = 'DEFINITIVE_FAILED' AND rejection_code IS NOT DISTINCT FROM 'AMOUNT_CHANGED'));
