-- Preserve unmatched observations, but never let a backdated hold legitimize one.
ALTER TABLE reconciliation_logs ADD COLUMN hold_entry_id text REFERENCES ledger_entries(entry_id);

CREATE FUNCTION bind_observed_hold() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    SELECT h.entry_id INTO NEW.hold_entry_id
    FROM public.ledger_entries h
    WHERE h.company_id = NEW.company_id AND h.payment_id = NEW.payment_id
      AND h.entry_type = 'HOLD';
    RETURN NEW;
END;
$$;

CREATE TRIGGER bind_observed_hold BEFORE INSERT ON reconciliation_logs FOR EACH ROW
    WHEN (NEW.status IN ('CONFIRMED_PAID', 'DEFINITIVE_FAILED'))
    EXECUTE FUNCTION bind_observed_hold();

-- Tx-5 writes the definitive observation, terminal payment and posting, in that order.
-- Uniqueness prevents a second posting; the first one must justify consuming its hold.
CREATE FUNCTION verify_hold_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM 1
    FROM public.payments p
    JOIN public.ledger_entries h USING (company_id, payment_id)
    JOIN public.reconciliation_logs r USING (company_id, payment_id)
    WHERE p.company_id = NEW.company_id AND p.payment_id = NEW.payment_id
      AND p.dispatch_state = 'TERMINAL' AND p.amount_centavos = NEW.amount_centavos
      AND h.entry_id = r.hold_entry_id AND h.entry_type = 'HOLD'
      AND h.amount_centavos = NEW.amount_centavos
      AND h.created_at_sp <= r.created_at_sp AND r.created_at_sp <= NEW.created_at_sp
      AND r.attempt_id = p.attempt_id AND r.idempotency_key = p.idempotency_key
      AND r.settled_at_sp IS NOT DISTINCT FROM p.settled_at_sp
      AND r.rejection_code IS NOT DISTINCT FROM p.rejection_code
      AND CASE WHEN NEW.entry_type = 'DEBIT' THEN
          p.status = 'PAID' AND r.status = 'CONFIRMED_PAID' AND public.valid_dispatch_result(p, r)
      ELSE
          p.status IN ('FAILED', 'RETRY_SCHEDULED') AND r.status = 'DEFINITIVE_FAILED'
          AND r.rejection_code IS NOT NULL AND r.settled_at_sp IS NULL
          AND (public.valid_dispatch_result(p, r) OR (
              -- Migration 006 admits a local refusal only while still RESERVED_UNSENT.
              p.status = 'FAILED' AND r.provider_outcome IS NULL
              AND r.registry_quote_centavos = r.principal_centavos::numeric + r.fine_centavos + r.interest_centavos
              AND (r.registry_quote_centavos = p.amount_centavos OR r.rejection_code = 'AMOUNT_CHANGED')
              -- Absence is not evidence: a late ACCEPTED must lose the same unique key.
              AND EXISTS (
                  SELECT 1 FROM public.adapter_acceptance a
                  WHERE a.company_id = p.company_id AND a.idempotency_key = p.idempotency_key
                    AND a.decision = 'FENCED_UNSENT' AND a.decided_at_sp <= NEW.created_at_sp
              )
          ))
      END
    FOR UPDATE OF p;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Ledger resolution requires matching terminal evidence' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER require_hold_evidence AFTER INSERT ON ledger_entries FOR EACH ROW
    WHEN (NEW.entry_type IN ('DEBIT', 'RELEASE')) EXECUTE FUNCTION verify_hold_evidence();

-- A retry gets a new payment. The resolved attempt cannot go back in flight.
CREATE TRIGGER preserve_terminal_dispatch BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.dispatch_state = 'TERMINAL' AND NEW.dispatch_state IS DISTINCT FROM 'TERMINAL')
    EXECUTE FUNCTION reject_mutation();
