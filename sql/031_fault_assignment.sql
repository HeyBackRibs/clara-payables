-- A company row lock orders ordinary submissions but cannot refresh an older
-- snapshot. Both first writes must contend on the same unique bill key.
CREATE TABLE closed_fault_assignments (
    company_id text NOT NULL,
    bill_id text NOT NULL,
    PRIMARY KEY (company_id, bill_id)
);
CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON closed_fault_assignments
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();
REVOKE ALL ON closed_fault_assignments FROM PUBLIC;

CREATE FUNCTION close_fault_assignment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO public.closed_fault_assignments (company_id, bill_id)
    VALUES (NEW.company_id, NEW.bill_id) ON CONFLICT DO NOTHING;
    IF NOT FOUND AND TG_TABLE_NAME = 'safety_faults' THEN
        RAISE EXCEPTION 'Assign fault before submission' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

-- Keep the company-first preassignment guard. Payment writes need no new
-- parent locks; retries and subsequent attempts simply reuse the closed key.
CREATE TRIGGER close_on_fault AFTER INSERT ON safety_faults
    FOR EACH ROW EXECUTE FUNCTION close_fault_assignment();
CREATE TRIGGER close_on_submission
    AFTER INSERT OR UPDATE OF submitted_at_sp, attempt_id, company_id, bill_id ON payments
    FOR EACH ROW WHEN (NEW.submitted_at_sp IS NOT NULL OR NEW.attempt_id IS NOT NULL)
    EXECUTE FUNCTION close_fault_assignment();

-- Install both triggers before the backfill so no concurrent write is missed.
INSERT INTO closed_fault_assignments (company_id, bill_id)
SELECT company_id, bill_id FROM safety_faults
UNION
SELECT company_id, bill_id FROM payments
WHERE submitted_at_sp IS NOT NULL OR attempt_id IS NOT NULL;
