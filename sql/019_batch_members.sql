-- Rechecks have their own cost identity, but cannot become reviewed terms.
DROP INDEX weekly_review_member;
ALTER TABLE registry_quotes
    ADD COLUMN is_recheck boolean NOT NULL DEFAULT false CHECK (NOT is_recheck OR batch_id IS NOT NULL),
    ADD COLUMN review_target text GENERATED ALWAYS AS (CASE
        WHEN is_recheck THEN NULL
        WHEN batch_id IS NULL THEN 'payment:' || payment_id
        ELSE 'batch:' || batch_id END) STORED,
    ADD UNIQUE (company_id, bill_id, review_target, quote_id);
CREATE UNIQUE INDEX weekly_review_member ON registry_quotes (company_id, batch_id, bill_id)
    WHERE batch_id IS NOT NULL AND NOT is_recheck;

ALTER TABLE payments
    DROP CONSTRAINT payments_company_id_bill_id_payment_id_review_quote_id_fkey,
    ADD COLUMN review_target text GENERATED ALWAYS AS (CASE
        WHEN batch_id IS NULL THEN 'payment:' || payment_id
        ELSE 'batch:' || batch_id END) STORED,
    ADD FOREIGN KEY (company_id, bill_id, review_target, review_quote_id)
        REFERENCES registry_quotes (company_id, bill_id, review_target, quote_id);
ALTER TABLE registry_quotes DROP CONSTRAINT registry_quotes_company_id_bill_id_payment_id_quote_id_key;
CREATE UNIQUE INDEX one_payment_per_member ON payments (company_id, batch_id, bill_id)
    WHERE batch_id IS NOT NULL AND review_quote_id IS NOT NULL;

-- Lock the parent so submission and a new original quote cannot race.
CREATE FUNCTION check_weekly_quote() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.is_recheck THEN
        IF NOT EXISTS (SELECT FROM public.registry_quotes
            WHERE company_id = NEW.company_id AND batch_id = NEW.batch_id
              AND bill_id = NEW.bill_id AND draft_id = NEW.draft_id AND NOT is_recheck) THEN
            RAISE EXCEPTION 'Missing original weekly quote' USING ERRCODE = '23503';
        END IF;
    ELSIF (SELECT reviewed_terms_hash IS NOT NULL OR status <> 'DRAFT'
        FROM public.payment_batches WHERE company_id = NEW.company_id AND batch_id = NEW.batch_id
          AND request_id IS NOT NULL FOR SHARE) THEN
        RAISE EXCEPTION 'Closed weekly review' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_weekly_quote BEFORE INSERT ON registry_quotes FOR EACH ROW
    WHEN (NEW.batch_id IS NOT NULL) EXECUTE FUNCTION check_weekly_quote();

-- Legacy fixtures have no review. Weekly members must not bypass the FK via NULL.
CREATE FUNCTION check_weekly_member() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT FROM public.payment_batches WHERE company_id = NEW.company_id
        AND batch_id = NEW.batch_id AND request_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Missing weekly review quote' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_weekly_member BEFORE INSERT OR UPDATE OF company_id, batch_id, review_quote_id
    ON payments FOR EACH ROW WHEN (NEW.batch_id IS NOT NULL AND NEW.review_quote_id IS NULL)
    EXECUTE FUNCTION check_weekly_member();
CREATE TRIGGER preserve_weekly_member BEFORE DELETE ON payments FOR EACH ROW
    WHEN (OLD.batch_id IS NOT NULL AND OLD.review_quote_id IS NOT NULL AND OLD.submitted_at_sp IS NOT NULL)
    EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER preserve_member_key BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.batch_id IS NOT NULL AND OLD.review_quote_id IS NOT NULL AND OLD.submitted_at_sp IS NOT NULL
          AND (OLD.batch_id, OLD.idempotency_key, OLD.payload_hash)
              IS DISTINCT FROM (NEW.batch_id, NEW.idempotency_key, NEW.payload_hash))
    EXECUTE FUNCTION reject_mutation();

ALTER TABLE payment_batches ADD CONSTRAINT weekly_authorization CHECK (
    request_id IS NULL OR submitted_at_sp IS NULL OR
    (reviewed_terms_hash IS NOT NULL AND authorized_terms_hash IS NOT DISTINCT FROM reviewed_terms_hash
     AND approval_rule_snapshot IS NOT NULL)
);
CREATE TRIGGER preserve_weekly_terms BEFORE UPDATE ON payment_batches FOR EACH ROW
    WHEN (OLD.request_id IS NOT NULL AND OLD.submitted_at_sp IS NOT NULL AND (
        (OLD.company_id, OLD.batch_id, OLD.request_id, OLD.batch_idempotency_key, OLD.payload_hash,
         OLD.requester_user_id, OLD.week_start, OLD.requested_date, OLD.effective_settlement_date,
         OLD.reviewed_terms_hash, OLD.authorized_terms_hash, OLD.submitted_at_sp,
         OLD.approval_rule_snapshot, OLD.item_count, OLD.total_centavos)
        IS DISTINCT FROM
        (NEW.company_id, NEW.batch_id, NEW.request_id, NEW.batch_idempotency_key, NEW.payload_hash,
         NEW.requester_user_id, NEW.week_start, NEW.requested_date, NEW.effective_settlement_date,
         NEW.reviewed_terms_hash, NEW.authorized_terms_hash, NEW.submitted_at_sp,
         NEW.approval_rule_snapshot, NEW.item_count, NEW.total_centavos)
        OR (OLD.approved_at_sp IS NOT NULL AND (OLD.approved_at_sp, OLD.approved_by_user_id)
            IS DISTINCT FROM (NEW.approved_at_sp, NEW.approved_by_user_id))
        OR (OLD.dispatched_at_sp IS NOT NULL AND OLD.dispatched_at_sp IS DISTINCT FROM NEW.dispatched_at_sp)
    )) EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER preserve_weekly_completion BEFORE UPDATE ON payment_batches FOR EACH ROW
    WHEN (OLD.request_id IS NOT NULL AND OLD.completed_at_sp IS NOT NULL AND
          (OLD.status, OLD.completed_at_sp, OLD.paid_count, OLD.failed_count, OLD.paid_centavos)
          IS DISTINCT FROM
          (NEW.status, NEW.completed_at_sp, NEW.paid_count, NEW.failed_count, NEW.paid_centavos))
    EXECUTE FUNCTION reject_mutation();
