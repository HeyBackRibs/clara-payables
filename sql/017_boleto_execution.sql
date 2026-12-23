-- Fault injection is local DB setup, never an option on a payment request.
CREATE TABLE mock_payment_outcomes (
    company_id text NOT NULL,
    bill_id text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN (
        'PAID', 'PROCESSING', 'REGISTRY_TIMEOUT', 'AMBIGUOUS_PROVIDER_ERROR',
        'PROVIDER_INTERNAL_ERROR', 'EXPIRED_OR_CANCELED_BOLETO', 'INVALID_PAYEE_DATA',
        'AMOUNT_CHANGED', 'ALREADY_PAID_ELSEWHERE'
    )),
    PRIMARY KEY (company_id, bill_id),
    FOREIGN KEY (company_id, bill_id) REFERENCES bills
);

-- Freeze the initial result at acceptance. Only one later answer and one reversal
-- may follow it, both tied to that key, never to a future attempt for this bill.
CREATE TABLE mock_payment_updates (
    idempotency_key text NOT NULL REFERENCES adapter_acceptance,
    outcome text NOT NULL CHECK (outcome IN (
        'PAID', 'REVERSED', 'PROVIDER_INTERNAL_ERROR', 'EXPIRED_OR_CANCELED_BOLETO',
        'INVALID_PAYEE_DATA', 'AMOUNT_CHANGED', 'ALREADY_PAID_ELSEWHERE'
    )),
    recorded_at_sp timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (idempotency_key, outcome)
);
CREATE UNIQUE INDEX one_mock_resolution ON mock_payment_updates (idempotency_key)
    WHERE outcome <> 'REVERSED';
CREATE FUNCTION check_mock_update() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    original text;
BEGIN
    SELECT mock_request->>'outcome' INTO original FROM public.adapter_acceptance
    WHERE idempotency_key = NEW.idempotency_key AND decision = 'ACCEPTED';
    IF original IS NULL OR (CASE WHEN NEW.outcome = 'REVERSED' THEN
        original <> 'PAID' AND NOT EXISTS (
            SELECT FROM public.mock_payment_updates
            WHERE idempotency_key = NEW.idempotency_key AND outcome = 'PAID')
        ELSE original NOT IN ('PROCESSING', 'REGISTRY_TIMEOUT', 'AMBIGUOUS_PROVIDER_ERROR')
        END) THEN
        RAISE EXCEPTION 'Conflicting registry outcome' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER verify_mock_update BEFORE INSERT ON mock_payment_updates
    FOR EACH ROW EXECUTE FUNCTION check_mock_update();
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON mock_payment_updates
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();
REVOKE ALL ON mock_payment_outcomes, mock_payment_updates FROM PUBLIC;

ALTER TABLE bill_external_settlements DROP CONSTRAINT bill_external_settlements_detected_source_check,
    ADD CHECK (detected_source IN ('registry_quote', 'registry_pay', 'csv_import'));

-- A delayed worker must never inherit another payment's dispatch permission.
CREATE TRIGGER preserve_execution_identity BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.attempt_id IS NOT NULL AND OLD.review_quote_id IS NOT NULL AND
          (OLD.idempotency_key, OLD.payload_hash, OLD.attempt_id, OLD.dispatch_owner_id,
           OLD.dispatch_lease_expires_at_sp, OLD.supersedes_payment_id, OLD.batch_id,
           OLD.approved_by_user_id, OLD.approved_at_sp, OLD.authorized_at_sp)
          IS DISTINCT FROM
          (NEW.idempotency_key, NEW.payload_hash, NEW.attempt_id, NEW.dispatch_owner_id,
           NEW.dispatch_lease_expires_at_sp, NEW.supersedes_payment_id, NEW.batch_id,
           NEW.approved_by_user_id, NEW.approved_at_sp, NEW.authorized_at_sp))
    EXECUTE FUNCTION reject_mutation();
