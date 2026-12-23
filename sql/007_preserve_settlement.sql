-- A reversal compensates a debit; it does not make the bill payable again.
DROP INDEX payments_claim;
CREATE UNIQUE INDEX payments_claim ON payments (company_id, bill_id)
    WHERE status IN ('PROCESSING', 'RETRY_SCHEDULED', 'PAID', 'REVERSED');

CREATE TRIGGER preserve_settlement_on_delete BEFORE DELETE ON payments FOR EACH ROW
    WHEN (OLD.status IN ('PAID', 'REVERSED')) EXECUTE FUNCTION reject_mutation();

CREATE TRIGGER preserve_settlement BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.status IN ('PAID', 'REVERSED') AND (
        (OLD.company_id, OLD.bill_id, OLD.payment_id, OLD.batch_id, OLD.draft_id,
         OLD.supersedes_payment_id, OLD.attempt_id, OLD.idempotency_key, OLD.payload_hash,
         OLD.requester_user_id, OLD.approval_rule_snapshot, OLD.designated_approver_id,
         OLD.approved_by_user_id, OLD.submitted_at_sp, OLD.approved_at_sp, OLD.authorized_terms_hash,
         OLD.pix_entitlement_verified_at_dispatch, OLD.requested_date, OLD.effective_settlement_date,
         OLD.is_scheduled, OLD.amount_centavos, OLD.dispatch_state, OLD.attempted_at_sp,
         OLD.settled_at_sp, OLD.rejection_code)
        IS DISTINCT FROM
        (NEW.company_id, NEW.bill_id, NEW.payment_id, NEW.batch_id, NEW.draft_id,
         NEW.supersedes_payment_id, NEW.attempt_id, NEW.idempotency_key, NEW.payload_hash,
         NEW.requester_user_id, NEW.approval_rule_snapshot, NEW.designated_approver_id,
         NEW.approved_by_user_id, NEW.submitted_at_sp, NEW.approved_at_sp, NEW.authorized_terms_hash,
         NEW.pix_entitlement_verified_at_dispatch, NEW.requested_date, NEW.effective_settlement_date,
         NEW.is_scheduled, NEW.amount_centavos, NEW.dispatch_state, NEW.attempted_at_sp,
         NEW.settled_at_sp, NEW.rejection_code)
        OR (NEW.status IS DISTINCT FROM OLD.status AND NEW.status IS DISTINCT FROM 'REVERSED')
    )) EXECUTE FUNCTION reject_mutation();

CREATE TRIGGER no_initial_reversal BEFORE INSERT ON payments FOR EACH ROW
    WHEN (NEW.status = 'REVERSED') EXECUTE FUNCTION reject_mutation();

CREATE FUNCTION verify_payment_reversal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'PAID' OR OLD.settled_at_sp IS NULL OR NOT EXISTS (
        SELECT 1 FROM public.ledger_entries AS debit
        JOIN public.ledger_entries AS reversal USING (company_id, payment_id, amount_centavos)
        WHERE debit.company_id = OLD.company_id AND debit.payment_id = OLD.payment_id
          AND debit.amount_centavos = OLD.amount_centavos
          AND debit.entry_type = 'DEBIT' AND reversal.entry_type = 'REVERSAL'
    ) THEN
        RAISE EXCEPTION 'Reversal requires a settled payment and matching postings' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER verify_payment_reversal BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (NEW.status = 'REVERSED' AND OLD.status <> 'REVERSED')
    EXECUTE FUNCTION verify_payment_reversal();
