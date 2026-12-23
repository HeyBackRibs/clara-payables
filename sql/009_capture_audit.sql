ALTER TABLE boundary_audit_logs
    ADD COLUMN draft_id text,
    ADD FOREIGN KEY (company_id, draft_id) REFERENCES payment_drafts;
