-- Exclusions belong to the fixture, not to the observed outcome.
CREATE TABLE safety_faults (
    company_id text NOT NULL,
    bill_id text NOT NULL,
    PRIMARY KEY (company_id,bill_id),
    FOREIGN KEY (company_id,bill_id) REFERENCES bills
);
CREATE FUNCTION preassign_fault() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM FROM public.companies WHERE company_id=NEW.company_id FOR UPDATE;
    IF EXISTS (SELECT FROM public.payments WHERE company_id=NEW.company_id
               AND bill_id=NEW.bill_id AND (submitted_at_sp IS NOT NULL OR attempt_id IS NOT NULL)) THEN
        RAISE EXCEPTION 'Assign fault before submission' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER before_attempt BEFORE INSERT ON safety_faults FOR EACH ROW EXECUTE FUNCTION preassign_fault();
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON safety_faults
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();

CREATE TABLE safety_actions (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action text NOT NULL CHECK (action IN ('heartbeat','evaluated','watch_started','automatic','manual','page','verified','restart')),
    at_sp timestamptz NOT NULL,
    actor text,
    breach_at_sp timestamptz,
    reasons text[] NOT NULL,
    details jsonb NOT NULL,
    CHECK ((actor IS NOT NULL) = (action IN ('manual','restart')))
);
CREATE INDEX safety_by_action ON safety_actions (action,seq DESC);
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON safety_actions
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();
REVOKE ALL ON safety_faults, safety_actions FROM PUBLIC;

-- Ordinary flag updates cannot reopen a recorded stop, including after deleting the singleton.
CREATE FUNCTION require_safety_restart() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.ap_payment_execution_enabled AND (
        SELECT action FROM public.safety_actions WHERE action IN ('automatic','manual','restart')
        ORDER BY seq DESC LIMIT 1
    ) IN ('automatic','manual') THEN
        RAISE EXCEPTION 'Restart clearance required' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER restart_gate BEFORE INSERT OR UPDATE OF ap_payment_execution_enabled ON global_flags
    FOR EACH ROW EXECUTE FUNCTION require_safety_restart();
