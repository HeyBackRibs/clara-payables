-- Unresolved dispatches always participate in the existing payments_claim index.
ALTER TABLE payments ADD CONSTRAINT dispatch_status CHECK (
    dispatch_state IS NULL OR
    CASE WHEN dispatch_state = 'TERMINAL' THEN
        status IN ('PAID', 'FAILED', 'RETRY_SCHEDULED', 'REVERSED', 'CANCELED')
    ELSE status = 'PROCESSING' END
);

-- A reversal or retry cancellation can follow, but cannot resolve a live dispatch.
CREATE TRIGGER preserve_dispatch_claim BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.dispatch_state <> 'TERMINAL' AND (
        (NEW.company_id, NEW.bill_id) IS DISTINCT FROM (OLD.company_id, OLD.bill_id)
        OR NEW.dispatch_state IS NULL
        OR (OLD.dispatch_state = 'DISPATCH_SENT_UNKNOWN'
            AND NEW.dispatch_state NOT IN ('DISPATCH_SENT_UNKNOWN', 'TERMINAL'))
        OR (NEW.dispatch_state = 'TERMINAL' AND NEW.status NOT IN ('PAID', 'FAILED', 'RETRY_SCHEDULED'))
    )) EXECUTE FUNCTION reject_mutation();

CREATE TRIGGER preserve_dispatch_claim_on_delete BEFORE DELETE ON payments FOR EACH ROW
    WHEN (OLD.dispatch_state <> 'TERMINAL') EXECUTE FUNCTION reject_mutation();

ALTER TABLE payments ADD CONSTRAINT payment_approval_evidence CHECK (
    (approved_by_user_id IS NULL) = (approved_at_sp IS NULL)
    AND (approval_rule_snapshot <> 'one_approver' OR approved_by_user_id = designated_approver_id)
);
ALTER TABLE payment_batches ADD CONSTRAINT batch_approval_evidence CHECK (
    (approved_by_user_id IS NULL) = (approved_at_sp IS NULL)
    AND (approval_rule_snapshot <> 'one_approver' OR approved_by_user_id = designated_approver_id)
);

CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON bill_external_settlements
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();
