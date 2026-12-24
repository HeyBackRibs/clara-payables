ALTER TABLE approval_policy_audit_logs
    ADD COLUMN reassigned_batch_id text,
    ADD FOREIGN KEY (company_id, reassigned_batch_id) REFERENCES payment_batches,
    ADD CHECK (num_nonnulls(reassigned_payment_id, reassigned_batch_id) <= 1);

-- A batch shares one failure budget, independent of any member's standalone codes.
ALTER TABLE payment_otp DROP CONSTRAINT payment_otp_pkey;
ALTER TABLE payment_otp
    ALTER COLUMN payment_id DROP NOT NULL,
    ADD COLUMN batch_id text,
    ADD CHECK (num_nonnulls(payment_id, batch_id) = 1),
    ADD CHECK (batch_id IS NULL OR quote_id IS NULL),
    ADD FOREIGN KEY (company_id, batch_id) REFERENCES payment_batches,
    ADD UNIQUE (company_id, payment_id),
    ADD UNIQUE (company_id, batch_id);

ALTER TABLE authorization_receipts
    ALTER COLUMN payment_id DROP NOT NULL,
    ADD COLUMN batch_id text,
    ADD CHECK (num_nonnulls(payment_id, batch_id) = 1),
    ADD FOREIGN KEY (company_id, batch_id) REFERENCES payment_batches,
    ADD UNIQUE (company_id, batch_id, action);

-- The existing company policy trigger already covers all submit codes. Only
-- touch OTP rows here: member changes must not lock their parent batch again.
CREATE FUNCTION invalidate_batch_codes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'bills' THEN
        UPDATE public.payment_otp o SET challenge_id = NULL, code_digest = NULL
        FROM public.registry_quotes q
        WHERE q.company_id = OLD.company_id AND q.bill_id = OLD.bill_id AND NOT q.is_recheck
          AND o.company_id = q.company_id AND o.batch_id = q.batch_id AND o.challenge_id IS NOT NULL;
    ELSIF TG_TABLE_NAME = 'users' THEN
        UPDATE public.payment_otp o SET challenge_id = NULL, code_digest = NULL
        FROM public.payment_batches b JOIN public.companies c USING (company_id)
        WHERE o.company_id = OLD.company_id AND b.company_id = o.company_id
          AND b.batch_id = o.batch_id AND o.challenge_id IS NOT NULL
          AND OLD.user_id IN (b.requester_user_id, b.designated_approver_id, o.user_id,
                              CASE WHEN o.action = 'submit' THEN c.approver_user_id END);
    ELSE
        UPDATE public.payment_otp SET challenge_id = NULL, code_digest = NULL
        WHERE challenge_id IS NOT NULL AND (company_id, batch_id) IN (
            (OLD.company_id, OLD.batch_id), (NEW.company_id, NEW.batch_id)
        );
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER invalidate_batch_code AFTER UPDATE ON payment_batches FOR EACH ROW
    WHEN (OLD IS DISTINCT FROM NEW) EXECUTE FUNCTION invalidate_batch_codes();
CREATE TRIGGER invalidate_batch_code AFTER INSERT ON registry_quotes FOR EACH ROW
    WHEN (NEW.batch_id IS NOT NULL AND NOT NEW.is_recheck) EXECUTE FUNCTION invalidate_batch_codes();
CREATE TRIGGER invalidate_batch_code AFTER UPDATE ON bills FOR EACH ROW
    WHEN (OLD IS DISTINCT FROM NEW) EXECUTE FUNCTION invalidate_batch_codes();
CREATE TRIGGER invalidate_batch_code AFTER UPDATE OR DELETE ON users FOR EACH ROW
    EXECUTE FUNCTION invalidate_batch_codes();
CREATE TRIGGER invalidate_batch_code AFTER UPDATE ON payments FOR EACH ROW
    WHEN ((OLD.batch_id IS NOT NULL OR NEW.batch_id IS NOT NULL) AND OLD IS DISTINCT FROM NEW)
    EXECUTE FUNCTION invalidate_batch_codes();
CREATE TRIGGER invalidate_batch_member_insert AFTER INSERT ON payments FOR EACH ROW
    WHEN (NEW.batch_id IS NOT NULL) EXECUTE FUNCTION invalidate_batch_codes();
CREATE TRIGGER invalidate_batch_member_delete AFTER DELETE ON payments FOR EACH ROW
    WHEN (OLD.batch_id IS NOT NULL) EXECUTE FUNCTION invalidate_batch_codes();
