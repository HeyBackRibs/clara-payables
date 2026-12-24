CREATE TABLE public.report_events (LIKE public.outbox_events INCLUDING INDEXES);
ALTER TABLE public.report_events DROP COLUMN delivered_at_sp;

-- Keep the offending envelope exclusively in the restricted outbox.
CREATE TABLE public.event_quarantine (
    event_id uuid PRIMARY KEY,
    reason text NOT NULL CHECK (reason IN ('INVALID_EVENT', 'CONFLICT'))
);
REVOKE ALL ON public.report_events, public.event_quarantine FROM PUBLIC;

CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON public.report_events
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_mutation();
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON public.event_quarantine
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_mutation();

CREATE TRIGGER retain_events BEFORE DELETE OR TRUNCATE ON public.outbox_events
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_mutation();
CREATE TRIGGER immutable_envelope BEFORE UPDATE OF event_id, company_id, batch_id,
    event_name, business_key, occurred_at_sp, payload ON public.outbox_events
    FOR EACH STATEMENT EXECUTE FUNCTION public.reject_mutation();
CREATE TRIGGER acknowledge_once BEFORE UPDATE OF delivered_at_sp ON public.outbox_events
    FOR EACH ROW WHEN (OLD.delivered_at_sp IS NOT NULL OR NEW.delivered_at_sp IS NULL)
    EXECUTE FUNCTION public.reject_mutation();
CREATE INDEX outbox_pending ON public.outbox_events (occurred_at_sp, event_id)
    WHERE delivered_at_sp IS NULL;
