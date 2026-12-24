ALTER TABLE payment_batches
    ADD COLUMN is_scheduled boolean NOT NULL DEFAULT false,
    ADD UNIQUE (company_id, batch_id, is_scheduled);
CREATE TRIGGER preserve_batch_schedule BEFORE UPDATE ON payment_batches FOR EACH ROW
    WHEN (OLD.is_scheduled IS DISTINCT FROM NEW.is_scheduled) EXECUTE FUNCTION reject_mutation();

ALTER TABLE registry_quotes
    DROP CONSTRAINT quote_owner,
    ADD CONSTRAINT quote_owner CHECK (CASE WHEN payment_id IS NULL THEN
        batch_id IS NOT NULL AND draft_id IS NOT NULL AND draft_id <> ''
    ELSE batch_id IS NULL AND draft_id IS NULL END),
    ADD FOREIGN KEY (company_id, batch_id, is_scheduled)
        REFERENCES payment_batches (company_id, batch_id, is_scheduled);

ALTER TABLE payments
    ADD COLUMN is_noon_retry boolean NOT NULL DEFAULT false,
    ADD COLUMN schedule_paused boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT noon_retry_state CHECK (NOT is_noon_retry OR (
        is_scheduled AND supersedes_payment_id IS NOT NULL AND authorized_at_sp IS NOT NULL
        AND status IN ('PROCESSING', 'PAID', 'FAILED', 'REVERSED')
        AND (dispatch_state IS NULL OR review_quote_id IS NOT NULL)
    ));
DROP INDEX one_payment_per_member;
CREATE UNIQUE INDEX one_payment_per_member ON payments (company_id, batch_id, bill_id, is_noon_retry)
    WHERE batch_id IS NOT NULL AND review_quote_id IS NOT NULL;

-- Keep the original view's column order, including display_status before the new fields.
CREATE OR REPLACE VIEW payment_overview AS
    SELECT payment_id, company_id, bill_id, batch_id, draft_id, supersedes_payment_id,
        idempotency_key, payload_hash, requester_user_id, approval_rule_snapshot,
        designated_approver_id, approved_by_user_id, submitted_at_sp, approved_at_sp,
        authorized_terms_hash, pix_entitlement_verified_at_dispatch, requested_date,
        effective_settlement_date, attempted_at_sp, amount_centavos, rail, entry_channel,
        is_scheduled, status, rejection_code, settled_at_sp, attempt_id, dispatch_state,
        dispatch_owner_id, dispatch_lease_expires_at_sp, batch_ref, review_quote_id, authorized_at_sp,
        CASE WHEN authorized_at_sp IS NOT NULL AND status IN ('DRAFT', 'PENDING_APPROVAL')
             THEN 'AUTHORIZED' ELSE status END AS display_status, is_noon_retry, schedule_paused
    FROM payments;

-- An accepted send must still reconcile. All other live schedules require fresh consent
-- after a stop, even if both switches are back on before the next scheduler pass.
CREATE FUNCTION pause_schedules(tenant text) RETURNS void LANGUAGE sql AS $$
    UPDATE public.payments p SET schedule_paused = true
    WHERE (tenant IS NULL OR p.company_id = tenant) AND p.is_scheduled AND NOT p.schedule_paused
      AND (p.status IN ('PENDING_APPROVAL', 'SCHEDULED', 'RETRY_SCHEDULED') OR
          (p.status = 'PROCESSING' AND NOT EXISTS (
              SELECT FROM public.adapter_acceptance a WHERE a.idempotency_key = p.idempotency_key
                AND a.decision = 'ACCEPTED')));
$$;
SELECT pause_schedules(NULL);

CREATE FUNCTION pause_on_stop() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'companies' THEN
        PERFORM public.pause_schedules(OLD.company_id);
    ELSE
        PERFORM public.pause_schedules(NULL);
    END IF;
    RETURN NULL;
END;
$$;
CREATE TRIGGER pause_on_stop AFTER UPDATE ON companies FOR EACH ROW
    WHEN ((OLD.ap_payment_execution_enabled AND NOT NEW.ap_payment_execution_enabled)
       OR (OLD.ap_scheduled_payments_enabled AND NOT NEW.ap_scheduled_payments_enabled))
    EXECUTE FUNCTION pause_on_stop();
CREATE TRIGGER pause_on_stop AFTER UPDATE ON global_flags FOR EACH ROW
    WHEN ((OLD.ap_payment_execution_enabled AND NOT NEW.ap_payment_execution_enabled)
       OR (OLD.ap_scheduled_payments_enabled AND NOT NEW.ap_scheduled_payments_enabled))
    EXECUTE FUNCTION pause_on_stop();
CREATE TRIGGER pause_on_missing_flags AFTER DELETE OR TRUNCATE ON global_flags
    FOR EACH STATEMENT EXECUTE FUNCTION pause_on_stop();

CREATE FUNCTION check_schedule_permission() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM public.global_flags g CROSS JOIN public.companies c
        WHERE c.company_id = NEW.company_id AND g.ap_scheduled_payments_enabled
          AND c.ap_scheduled_payments_enabled AND g.ap_payment_execution_enabled
          AND c.ap_payment_execution_enabled) THEN
        NEW.schedule_paused := true;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_schedule_permission BEFORE INSERT OR UPDATE OF status, is_scheduled ON payments
    FOR EACH ROW WHEN (NEW.is_scheduled AND NEW.status IN ('SCHEDULED', 'RETRY_SCHEDULED'))
    EXECUTE FUNCTION check_schedule_permission();
CREATE TRIGGER preserve_schedule_stop BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.schedule_paused AND NOT NEW.schedule_paused) EXECUTE FUNCTION reject_mutation();

-- Only the original accepted 08:00 attempt can supply consent for a replacement.
-- The single-payment quote is attached after insertion, before reservation.
CREATE FUNCTION check_noon_retry() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM FROM public.payments p
    JOIN public.reconciliation_logs r USING (company_id, payment_id, attempt_id, idempotency_key)
    JOIN public.ledger_entries l USING (company_id, payment_id, amount_centavos)
    JOIN public.adapter_acceptance a USING (company_id, idempotency_key)
    JOIN public.registry_quotes q ON q.quote_id = p.review_quote_id
    WHERE p.payment_id = NEW.supersedes_payment_id AND p.company_id = NEW.company_id
      AND p.bill_id = NEW.bill_id AND p.batch_id IS NOT DISTINCT FROM NEW.batch_id
      AND p.status = 'FAILED' AND p.is_scheduled AND NOT p.is_noon_retry AND NOT p.schedule_paused
      AND p.dispatch_state = 'TERMINAL' AND p.rejection_code = 'PROVIDER_INTERNAL_ERROR'
      AND r.status = 'DEFINITIVE_FAILED' AND r.rejection_code = p.rejection_code
      AND r.provider_outcome = 'FAILED' AND r.hold_entry_id IS NOT NULL AND l.entry_type = 'RELEASE'
      AND a.decision = 'ACCEPTED' AND a.dispatched_at_sp = p.attempted_at_sp
      AND date_trunc('minute', a.dispatched_at_sp AT TIME ZONE 'America/Sao_Paulo') =
          p.effective_settlement_date + time '08:00'
      AND p.draft_id IS NOT NULL AND q.is_scheduled AND q.requested_date = p.requested_date
      AND q.settlement_date = p.effective_settlement_date AND q.quote_centavos = p.amount_centavos
      AND (p.batch_id IS NULL OR NEW.review_quote_id = p.review_quote_id)
      AND (p.draft_id, p.requester_user_id, p.approval_rule_snapshot, p.designated_approver_id,
           p.approved_by_user_id, p.submitted_at_sp, p.approved_at_sp, p.authorized_at_sp,
           p.authorized_terms_hash, p.requested_date, p.effective_settlement_date, p.amount_centavos)
          IS NOT DISTINCT FROM
          (NEW.draft_id, NEW.requester_user_id, NEW.approval_rule_snapshot, NEW.designated_approver_id,
           NEW.approved_by_user_id, NEW.submitted_at_sp, NEW.approved_at_sp, NEW.authorized_at_sp,
           NEW.authorized_terms_hash, NEW.requested_date, NEW.effective_settlement_date, NEW.amount_centavos)
    FOR UPDATE OF p;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'No matching released scheduled attempt' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER check_noon_retry BEFORE INSERT ON payments FOR EACH ROW
    WHEN (NEW.is_noon_retry) EXECUTE FUNCTION check_noon_retry();
CREATE TRIGGER require_fresh_retry BEFORE INSERT ON payments FOR EACH ROW
    WHEN (NEW.is_noon_retry AND (NEW.status <> 'PROCESSING' OR NEW.dispatch_state IS NOT NULL
          OR NEW.attempt_id IS NOT NULL OR NEW.attempted_at_sp IS NOT NULL))
    EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER preserve_noon_identity BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.is_noon_retry IS DISTINCT FROM NEW.is_noon_retry OR (OLD.is_noon_retry AND
        (OLD.payment_id, OLD.company_id, OLD.bill_id, OLD.batch_id, OLD.supersedes_payment_id,
         OLD.idempotency_key, OLD.payload_hash, OLD.draft_id, OLD.requester_user_id,
         OLD.approval_rule_snapshot, OLD.designated_approver_id, OLD.approved_by_user_id,
         OLD.submitted_at_sp, OLD.approved_at_sp, OLD.authorized_at_sp, OLD.authorized_terms_hash,
         OLD.requested_date, OLD.effective_settlement_date, OLD.amount_centavos) IS DISTINCT FROM
        (NEW.payment_id, NEW.company_id, NEW.bill_id, NEW.batch_id, NEW.supersedes_payment_id,
         NEW.idempotency_key, NEW.payload_hash, NEW.draft_id, NEW.requester_user_id,
         NEW.approval_rule_snapshot, NEW.designated_approver_id, NEW.approved_by_user_id,
         NEW.submitted_at_sp, NEW.approved_at_sp, NEW.authorized_at_sp, NEW.authorized_terms_hash,
         NEW.requested_date, NEW.effective_settlement_date, NEW.amount_centavos)))
    EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER preserve_noon_retry BEFORE DELETE ON payments FOR EACH ROW
    WHEN (OLD.is_noon_retry) EXECUTE FUNCTION reject_mutation();
CREATE TRIGGER preserve_closed_schedule BEFORE UPDATE ON payments FOR EACH ROW
    WHEN (OLD.is_scheduled AND OLD.dispatch_state = 'TERMINAL' AND OLD.status IN ('FAILED', 'CANCELED')
          AND (OLD.status, OLD.rejection_code) IS DISTINCT FROM (NEW.status, NEW.rejection_code))
    EXECUTE FUNCTION reject_mutation();
