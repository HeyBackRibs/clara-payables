ALTER TABLE bills ADD COLUMN payee_name text;

CREATE UNIQUE INDEX payments_live_draft ON payments (company_id, bill_id)
    WHERE status = 'DRAFT';
ALTER TABLE payments ADD UNIQUE (company_id, payment_id, draft_id, requester_user_id);

CREATE TABLE payment_drafts (
    company_id text NOT NULL,
    draft_id text NOT NULL,
    requester_user_id text NOT NULL,
    source text CHECK (source IN ('typed', 'upload')),
    canonical_payment_code text CHECK (canonical_payment_code ~ '^[0-9]{47}$'),
    payment_id text,
    expense_details text NOT NULL DEFAULT '' CHECK (length(expense_details) <= 500),
    status text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'CANCELED')),
    PRIMARY KEY (company_id, draft_id),
    UNIQUE (company_id, payment_id),
    FOREIGN KEY (company_id, requester_user_id) REFERENCES users,
    FOREIGN KEY (company_id, payment_id, draft_id, requester_user_id)
        REFERENCES payments (company_id, payment_id, draft_id, requester_user_id),
    CHECK ((source IS NULL) = (canonical_payment_code IS NULL)),
    CHECK (payment_id IS NULL OR canonical_payment_code IS NOT NULL)
);
