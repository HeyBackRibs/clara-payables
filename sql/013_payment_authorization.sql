-- Invoices supply explicit mock charges (including zero). Standalone captures do not.
ALTER TABLE bills ADD COLUMN late_terms_verified boolean;

ALTER TABLE registry_quotes ADD UNIQUE (company_id, bill_id, payment_id, quote_id);
ALTER TABLE payments
    ADD COLUMN review_quote_id uuid,
    ADD COLUMN authorized_at_sp timestamptz,
    ADD FOREIGN KEY (company_id, bill_id, payment_id, review_quote_id)
        REFERENCES registry_quotes (company_id, bill_id, payment_id, quote_id),
    ADD CONSTRAINT complete_authorization CHECK (authorized_at_sp IS NULL OR (
        submitted_at_sp IS NOT NULL AND authorized_at_sp >= submitted_at_sp
        AND authorized_terms_hash IS NOT NULL AND approval_rule_snapshot IS NOT NULL
        AND (approval_rule_snapshot = 'none' OR approved_by_user_id IS NOT NULL)
    ));

-- A completed rehearsal is neither actionable nor PROCESSING until Tx-3 reserves funds.
CREATE VIEW payment_overview AS
    SELECT p.*, CASE WHEN authorized_at_sp IS NOT NULL AND status IN ('DRAFT', 'PENDING_APPROVAL')
                     THEN 'AUTHORIZED' ELSE status END AS display_status
    FROM payments p;

ALTER TABLE payment_drafts DROP CONSTRAINT payment_drafts_status_check,
    ADD CHECK (status IN ('DRAFT', 'CANCELED', 'SUBMITTED'));
ALTER TABLE approval_policy_audit_logs ADD COLUMN reassigned_payment_id text,
    ADD FOREIGN KEY (company_id, reassigned_payment_id) REFERENCES payments (company_id, payment_id);
ALTER TABLE boundary_audit_logs ADD COLUMN actor_user_id text;

-- Accept a retry only for the same authenticated decision; no code is stored here.
CREATE TABLE authorization_receipts (
    challenge_id uuid PRIMARY KEY,
    code_digest bytea NOT NULL,
    company_id text NOT NULL,
    payment_id text NOT NULL,
    user_id text NOT NULL,
    action text NOT NULL CHECK (action IN ('submit', 'approve')),
    decided_at_sp timestamptz NOT NULL,
    UNIQUE (company_id, payment_id, action),
    FOREIGN KEY (company_id, payment_id) REFERENCES payments (company_id, payment_id),
    FOREIGN KEY (company_id, user_id) REFERENCES users
);
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON authorization_receipts
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();
REVOKE ALL ON authorization_receipts FROM PUBLIC;
