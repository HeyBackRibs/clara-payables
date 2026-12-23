-- An attempt may have many timeout observations but only one definitive outcome.
CREATE UNIQUE INDEX reconciliation_terminal_attempt ON reconciliation_logs (attempt_id)
    WHERE status IN ('DEFINITIVE_FAILED', 'CONFIRMED_PAID');

ALTER TABLE payments ADD CONSTRAINT live_dispatch_attempt CHECK (
    dispatch_state NOT IN ('DISPATCHING', 'DISPATCH_SENT_UNKNOWN') OR attempt_id IS NOT NULL
);

CREATE FUNCTION verify_dispatch_resolution() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.payment_id, NEW.batch_id, NEW.attempt_id, NEW.idempotency_key, NEW.amount_centavos)
        IS DISTINCT FROM
       (OLD.payment_id, OLD.batch_id, OLD.attempt_id, OLD.idempotency_key, OLD.amount_centavos) THEN
        RAISE EXCEPTION 'Cannot change an unresolved dispatch identity or amount' USING ERRCODE = '23514';
    END IF;

    IF NEW.dispatch_state = 'RESERVED_UNSENT' THEN
        RAISE EXCEPTION 'A dispatched attempt cannot return to reserved' USING ERRCODE = '23514';
    END IF;

    -- Append the original-key result before changing the claim in the same transaction.
    IF NEW.dispatch_state = 'TERMINAL' AND NOT EXISTS (
        SELECT 1 FROM public.reconciliation_logs AS log
        JOIN public.adapter_acceptance AS adapter USING (company_id, idempotency_key)
        WHERE log.attempt_id = OLD.attempt_id AND log.payment_id = OLD.payment_id
          AND log.idempotency_key = OLD.idempotency_key
          AND log.status IN ('DEFINITIVE_FAILED', 'CONFIRMED_PAID')
          AND log.registry_quote_centavos = OLD.amount_centavos
          AND log.rejection_code IS NOT DISTINCT FROM NEW.rejection_code
          AND log.principal_centavos::numeric + log.fine_centavos + log.interest_centavos = OLD.amount_centavos
          AND CASE WHEN NEW.status = 'PAID' THEN
              adapter.decision = 'ACCEPTED' AND log.status = 'CONFIRMED_PAID'
              AND log.provider_outcome = 'PAID' AND log.settled_at_sp = NEW.settled_at_sp
              AND log.rejection_code IS NULL
          ELSE
              log.status = 'DEFINITIVE_FAILED' AND log.settled_at_sp IS NULL AND NEW.settled_at_sp IS NULL
              AND CASE WHEN adapter.decision = 'FENCED_UNSENT' THEN
                  NEW.status = 'FAILED' AND log.provider_outcome = 'FENCED_UNSENT'
              ELSE
                  log.provider_outcome = 'FAILED'
                  AND log.rejection_code IN ('EXPIRED_OR_CANCELED_BOLETO', 'INVALID_PAYEE_DATA',
                      'AMOUNT_CHANGED', 'ALREADY_PAID_ELSEWHERE', 'PROVIDER_INTERNAL_ERROR')
                  AND (NEW.status = 'FAILED' OR
                       (NEW.status = 'RETRY_SCHEDULED' AND log.rejection_code = 'PROVIDER_INTERNAL_ERROR'))
              END
          END
    ) THEN
        RAISE EXCEPTION 'Dispatch requires a matching definitive result' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER verify_dispatch_resolution BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.dispatch_state IN ('DISPATCHING', 'DISPATCH_SENT_UNKNOWN'))
    EXECUTE FUNCTION verify_dispatch_resolution();
