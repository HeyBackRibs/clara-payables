CREATE FUNCTION public.boleto_charge_date(printed date, settlement date)
RETURNS date LANGUAGE plpgsql STABLE STRICT AS $$
DECLARE
    candidate date := printed;
    day_row public.provider_calendar%ROWTYPE;
BEGIN
    IF settlement <= printed THEN
        RETURN printed;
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
        EXIT WHEN candidate = settlement;
        candidate := candidate + 1;
    END LOOP;
    RETURN NULL;
END;
$$;

-- Never infer historical evidence from today's calendar.
ALTER TABLE public.registry_quotes ADD COLUMN charge_from date;
CREATE FUNCTION public.record_boleto_charge_date() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.charge_from := public.boleto_charge_date(NEW.due_date, NEW.settlement_date);
    RETURN NEW;
END;
$$;
CREATE TRIGGER record_charge_date BEFORE INSERT ON public.registry_quotes
    FOR EACH ROW EXECUTE FUNCTION public.record_boleto_charge_date();

-- 012 left the formula unnamed. Identify it by the columns it checks, not a generated suffix.
DO $$
DECLARE
    formula name;
BEGIN
    SELECT c.conname INTO STRICT formula
    FROM pg_constraint c
    WHERE c.conrelid = 'public.registry_quotes'::regclass AND c.contype = 'c'
      AND c.conkey @> ARRAY(SELECT attnum FROM pg_attribute WHERE attrelid = c.conrelid
                            AND attname IN ('due_date', 'interest_centavos', 'quote_centavos'));
    EXECUTE format('ALTER TABLE public.registry_quotes DROP CONSTRAINT %I', formula);
END;
$$;

ALTER TABLE public.registry_quotes ADD CONSTRAINT boleto_quote_amounts CHECK (
    CASE WHEN rejection_code IS NULL THEN
        charge_from IS NOT NULL AND quote_centavos IS NOT NULL
        AND fine_centavos IS NOT NULL AND interest_centavos IS NOT NULL
        AND (settlement_date > charge_from OR fine_centavos = 0)
        AND interest_centavos = greatest(0, settlement_date - charge_from) * daily_interest_centavos::numeric
        AND quote_centavos = principal_centavos::numeric + fine_centavos + interest_centavos
    ELSE quote_centavos IS NULL AND fine_centavos IS NULL AND interest_centavos IS NULL END
) NOT VALID;
