ALTER TABLE payment_batches
    ADD COLUMN request_id uuid,
    ADD COLUMN requested_date date,
    ADD COLUMN reviewed_terms_hash text,
    ADD UNIQUE (company_id, requester_user_id, request_id),
    ADD UNIQUE (company_id, batch_id, requested_date, effective_settlement_date),
    ALTER COLUMN total_centavos DROP NOT NULL,
    ADD CONSTRAINT weekly_review_terms CHECK (CASE WHEN request_id IS NULL THEN
        requested_date IS NULL AND reviewed_terms_hash IS NULL AND total_centavos IS NOT NULL
    ELSE
        requested_date IS NOT NULL AND requested_date <= effective_settlement_date
        AND extract(isodow FROM week_start) = 1
        AND (reviewed_terms_hash IS NULL) = (total_centavos IS NULL)
        AND (total_centavos IS NOT NULL OR (status IN ('DRAFT', 'CANCELED') AND paid_centavos IS NULL))
    END);
CREATE UNIQUE INDEX weekly_open_review ON payment_batches (company_id, requester_user_id, week_start)
    WHERE request_id IS NOT NULL AND status = 'DRAFT';

-- A weekly quote has no payment yet, so the existing payment FK cannot guard its bill.
-- Matching both dates also excludes legacy batches, whose requested_date is NULL.
ALTER TABLE registry_quotes
    ADD COLUMN batch_id text,
    ADD COLUMN draft_id text,
    ALTER COLUMN payment_id DROP NOT NULL,
    ADD CONSTRAINT quote_owner CHECK (CASE WHEN payment_id IS NULL THEN
        batch_id IS NOT NULL AND draft_id IS NOT NULL AND draft_id <> '' AND NOT is_scheduled
    ELSE batch_id IS NULL AND draft_id IS NULL END),
    ADD FOREIGN KEY (company_id, bill_id) REFERENCES bills,
    ADD FOREIGN KEY (company_id, batch_id, requested_date, settlement_date)
        REFERENCES payment_batches (company_id, batch_id, requested_date, effective_settlement_date),
    ADD UNIQUE (company_id, payment_id, quote_id);
CREATE UNIQUE INDEX weekly_review_member ON registry_quotes (company_id, batch_id, bill_id)
    WHERE payment_id IS NULL;

-- A standalone challenge must never reference a weekly review's quote.
ALTER TABLE payment_otp DROP CONSTRAINT payment_otp_quote_id_fkey,
    ADD FOREIGN KEY (company_id, payment_id, quote_id)
        REFERENCES registry_quotes (company_id, payment_id, quote_id);
