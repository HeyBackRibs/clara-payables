-- Invalidate even when an edit is later reverted. Never clear failed attempts here.
CREATE FUNCTION invalidate_payment_codes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'payments' THEN
        UPDATE public.payment_otp SET challenge_id = NULL, code_digest = NULL
        WHERE company_id = OLD.company_id AND payment_id = OLD.payment_id AND challenge_id IS NOT NULL;
    ELSIF TG_TABLE_NAME = 'bills' THEN
        UPDATE public.payment_otp o SET challenge_id = NULL, code_digest = NULL
        FROM public.payments p WHERE p.company_id = OLD.company_id AND p.bill_id = OLD.bill_id
          AND o.company_id = p.company_id AND o.payment_id = p.payment_id AND o.challenge_id IS NOT NULL;
    ELSIF TG_TABLE_NAME = 'companies' THEN
        -- Ordinary policy changes cannot alter decisions already awaiting approval.
        UPDATE public.payment_otp SET challenge_id = NULL, code_digest = NULL
        WHERE company_id = OLD.company_id AND action = 'submit' AND challenge_id IS NOT NULL;
    ELSE
        UPDATE public.payment_otp o SET challenge_id = NULL, code_digest = NULL
        FROM public.payments p JOIN public.companies c USING (company_id)
        WHERE o.company_id = OLD.company_id AND p.company_id = o.company_id
          AND p.payment_id = o.payment_id AND o.challenge_id IS NOT NULL
          AND OLD.user_id IN (p.requester_user_id, p.designated_approver_id, o.user_id,
                              CASE WHEN o.action = 'submit' THEN c.approver_user_id END);
    END IF;
    RETURN NULL;
END;
$$;
CREATE TRIGGER invalidate_code AFTER UPDATE ON payments FOR EACH ROW
    WHEN (OLD IS DISTINCT FROM NEW) EXECUTE FUNCTION invalidate_payment_codes();
CREATE TRIGGER invalidate_code AFTER UPDATE ON bills FOR EACH ROW
    WHEN (OLD IS DISTINCT FROM NEW) EXECUTE FUNCTION invalidate_payment_codes();
CREATE TRIGGER invalidate_code AFTER UPDATE ON companies FOR EACH ROW
    WHEN ((OLD.approval_rule, OLD.approver_user_id) IS DISTINCT FROM
          (NEW.approval_rule, NEW.approver_user_id)) EXECUTE FUNCTION invalidate_payment_codes();
CREATE TRIGGER invalidate_code AFTER UPDATE OR DELETE ON users FOR EACH ROW
    EXECUTE FUNCTION invalidate_payment_codes();

-- Submitted terms cannot be replaced by a later review. Reassignment changes only the assignee.
CREATE TRIGGER preserve_submitted_terms BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.submitted_at_sp IS NOT NULL AND OLD.review_quote_id IS NOT NULL AND
          (OLD.company_id, OLD.payment_id, OLD.bill_id, OLD.draft_id, OLD.requester_user_id,
           OLD.review_quote_id, OLD.authorized_terms_hash, OLD.submitted_at_sp, OLD.approval_rule_snapshot,
           OLD.amount_centavos, OLD.rail, OLD.requested_date, OLD.effective_settlement_date, OLD.is_scheduled)
          IS DISTINCT FROM
          (NEW.company_id, NEW.payment_id, NEW.bill_id, NEW.draft_id, NEW.requester_user_id,
           NEW.review_quote_id, NEW.authorized_terms_hash, NEW.submitted_at_sp, NEW.approval_rule_snapshot,
           NEW.amount_centavos, NEW.rail, NEW.requested_date, NEW.effective_settlement_date, NEW.is_scheduled))
    EXECUTE FUNCTION reject_mutation();
