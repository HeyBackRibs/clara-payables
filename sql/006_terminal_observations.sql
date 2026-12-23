-- Validate an observation before it occupies the attempt's only terminal slot.
-- A refused re-quote records the observed amount, not a change to the authorized amount.
CREATE FUNCTION valid_dispatch_result(p public.payments, obs public.reconciliation_logs)
RETURNS boolean LANGUAGE sql STABLE AS $$
    SELECT obs.registry_quote_centavos = obs.principal_centavos::numeric + obs.fine_centavos + obs.interest_centavos
       AND (obs.registry_quote_centavos = p.amount_centavos OR
            (obs.status = 'DEFINITIVE_FAILED' AND obs.rejection_code = 'AMOUNT_CHANGED'))
       AND EXISTS (
           SELECT 1 FROM public.adapter_acceptance AS adapter
           WHERE adapter.company_id = p.company_id AND adapter.idempotency_key = p.idempotency_key
             AND CASE WHEN adapter.decision = 'FENCED_UNSENT' THEN
                 obs.status = 'DEFINITIVE_FAILED' AND obs.provider_outcome = 'FENCED_UNSENT'
                 AND obs.settled_at_sp IS NULL
             WHEN obs.status = 'CONFIRMED_PAID' THEN
                 obs.provider_outcome = 'PAID' AND obs.settled_at_sp IS NOT NULL AND obs.rejection_code IS NULL
             ELSE
                 obs.status = 'DEFINITIVE_FAILED' AND obs.provider_outcome = 'FAILED'
                 AND obs.settled_at_sp IS NULL AND obs.rejection_code IN (
                     'EXPIRED_OR_CANCELED_BOLETO', 'INVALID_PAYEE_DATA', 'AMOUNT_CHANGED',
                     'ALREADY_PAID_ELSEWHERE', 'PROVIDER_INTERNAL_ERROR')
             END
       );
$$;

CREATE FUNCTION verify_terminal_observation() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    payment public.payments;
BEGIN
    SELECT * INTO STRICT payment FROM public.payments WHERE payment_id = NEW.payment_id FOR UPDATE;
    -- A reservation can be aborted locally before the adapter takes ownership.
    IF payment.dispatch_state = 'RESERVED_UNSENT' AND NEW.status = 'DEFINITIVE_FAILED'
        AND NEW.provider_outcome IS NULL AND NEW.settled_at_sp IS NULL THEN
        RETURN NEW;
    END IF;
    IF (payment.dispatch_state IN ('DISPATCHING', 'DISPATCH_SENT_UNKNOWN')
        AND public.valid_dispatch_result(payment, NEW)) IS NOT TRUE THEN
        RAISE EXCEPTION 'Invalid terminal observation for payment attempt' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER verify_terminal_observation BEFORE INSERT ON reconciliation_logs FOR EACH ROW
    WHEN (NEW.status IN ('DEFINITIVE_FAILED', 'CONFIRMED_PAID'))
    EXECUTE FUNCTION verify_terminal_observation();

CREATE OR REPLACE FUNCTION verify_dispatch_resolution() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.payment_id, NEW.batch_id, NEW.attempt_id, NEW.idempotency_key, NEW.amount_centavos)
        IS DISTINCT FROM
       (OLD.payment_id, OLD.batch_id, OLD.attempt_id, OLD.idempotency_key, OLD.amount_centavos)
        OR NEW.dispatch_state = 'RESERVED_UNSENT' THEN
        RAISE EXCEPTION 'Cannot reassign or reset an unresolved dispatch' USING ERRCODE = '23514';
    END IF;

    IF NEW.dispatch_state = 'TERMINAL' AND NOT EXISTS (
        SELECT 1 FROM public.reconciliation_logs AS log
        WHERE log.attempt_id = OLD.attempt_id AND log.payment_id = OLD.payment_id
          AND log.idempotency_key = OLD.idempotency_key
          AND log.status IN ('DEFINITIVE_FAILED', 'CONFIRMED_PAID')
          AND public.valid_dispatch_result(OLD, log)
          AND log.rejection_code IS NOT DISTINCT FROM NEW.rejection_code
          AND log.settled_at_sp IS NOT DISTINCT FROM NEW.settled_at_sp
          AND CASE WHEN NEW.status = 'PAID' THEN log.status = 'CONFIRMED_PAID'
                   WHEN NEW.status = 'FAILED' THEN log.status = 'DEFINITIVE_FAILED'
                   WHEN NEW.status = 'RETRY_SCHEDULED' THEN log.provider_outcome = 'FAILED'
                       AND log.rejection_code = 'PROVIDER_INTERNAL_ERROR'
          END
    ) THEN
        RAISE EXCEPTION 'Dispatch requires a matching definitive result' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
