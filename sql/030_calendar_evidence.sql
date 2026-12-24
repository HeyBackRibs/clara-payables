-- No backfill: today's calendar cannot establish what an older decision saw.
CREATE TABLE public.safety_calendar (
    audit_id text PRIMARY KEY REFERENCES public.boundary_audit_logs (audit_id),
    expected_date date
);
REVOKE ALL ON public.safety_calendar FROM PUBLIC;
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.safety_calendar
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_mutation();

CREATE FUNCTION public.record_safety_calendar() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    local_at timestamp := NEW.decided_at_sp AT TIME ZONE 'America/Sao_Paulo';
    candidate date := greatest(NEW.requested_date, local_at::date);
    expected date;
    day_row record;
BEGIN
    -- Stop at the first gap or invalid day, even if a later business day exists.
    FOR day_row IN
        SELECT business_date, is_business_day, boleto_cutoff_time, timezone
        FROM public.provider_calendar WHERE business_date >= candidate ORDER BY business_date
    LOOP
        EXIT WHEN day_row.business_date <> candidate OR day_row.timezone <> 'America/Sao_Paulo'
            OR day_row.boleto_cutoff_time = time '24:00'
            OR (day_row.is_business_day AND day_row.boleto_cutoff_time IS NULL);
        IF day_row.is_business_day AND
           (candidate > local_at::date OR local_at::time <= day_row.boleto_cutoff_time) THEN
            expected := candidate;
            EXIT;
        END IF;
        candidate := candidate + 1;
    END LOOP;
    -- A recorded NULL means calendar coverage was unavailable at decision time.
    INSERT INTO public.safety_calendar (audit_id, expected_date) VALUES (NEW.audit_id, expected);
    RETURN NEW;
END;
$$;
CREATE TRIGGER freeze_calendar AFTER INSERT ON public.boundary_audit_logs
    FOR EACH ROW WHEN (NEW.company_id = 'clara-demo' AND NEW.rail_classification = 'boleto'
        AND NEW.requested_date IS NOT NULL AND NEW.boundary NOT IN ('import','history')
        AND NEW.action NOT IN ('import','reconcile')
        AND (NEW.accepted OR NEW.calendar_version IS NOT NULL OR NEW.rejection_code = 'CALENDAR_UNAVAILABLE'))
    EXECUTE FUNCTION public.record_safety_calendar();
