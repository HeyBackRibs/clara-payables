CREATE TABLE payment_batches (
    company_id text NOT NULL REFERENCES companies,
    batch_id text NOT NULL CHECK (batch_id <> ''),
    batch_idempotency_key text NOT NULL UNIQUE,
    payload_hash text NOT NULL,
    week_start date NOT NULL,
    effective_settlement_date date NOT NULL,
    total_centavos bigint NOT NULL CHECK (total_centavos > 0),
    authorized_terms_hash text,
    authorization_invalidated_at_sp timestamptz,
    requester_user_id text NOT NULL,
    approval_rule_snapshot text CHECK (approval_rule_snapshot IN ('none', 'one_approver')),
    designated_approver_id text,
    approved_by_user_id text,
    submitted_at_sp timestamptz,
    approved_at_sp timestamptz,
    dispatched_at_sp timestamptz,
    completed_at_sp timestamptz,
    status text NOT NULL CHECK (status IN ('DRAFT', 'PENDING_APPROVAL', 'SCHEDULED', 'PROCESSING',
        'CANCELED', 'REJECTED', 'SETTLED', 'PARTIALLY_SETTLED', 'FAILED')),
    item_count integer NOT NULL CHECK (item_count > 0),
    paid_count integer CHECK (paid_count >= 0),
    failed_count integer CHECK (failed_count >= 0),
    paid_centavos bigint CHECK (paid_centavos BETWEEN 0 AND total_centavos),
    PRIMARY KEY (company_id, batch_id),
    FOREIGN KEY (company_id, requester_user_id) REFERENCES users,
    FOREIGN KEY (company_id, designated_approver_id) REFERENCES users,
    FOREIGN KEY (company_id, approved_by_user_id) REFERENCES users,
    CHECK (requester_user_id <> approved_by_user_id),
    CHECK (approval_rule_snapshot <> 'one_approver' OR designated_approver_id IS NOT NULL),
    CHECK (completed_at_sp IS NULL OR (paid_count IS NOT NULL AND failed_count IS NOT NULL
        AND paid_centavos IS NOT NULL AND paid_count + failed_count = item_count))
);

CREATE TRIGGER preserve_invalidation BEFORE UPDATE ON payment_batches FOR EACH ROW
    WHEN (OLD.authorization_invalidated_at_sp IS NOT NULL AND
        OLD.authorization_invalidated_at_sp IS DISTINCT FROM NEW.authorization_invalidated_at_sp)
    EXECUTE FUNCTION reject_mutation();

CREATE TABLE payments (
    payment_id text PRIMARY KEY,
    company_id text NOT NULL,
    bill_id text NOT NULL,
    batch_id text,
    draft_id text,
    supersedes_payment_id text UNIQUE CHECK (supersedes_payment_id <> payment_id),
    idempotency_key text NOT NULL UNIQUE,
    payload_hash text NOT NULL,
    requester_user_id text NOT NULL,
    approval_rule_snapshot text CHECK (approval_rule_snapshot IN ('none', 'one_approver')),
    designated_approver_id text,
    approved_by_user_id text,
    submitted_at_sp timestamptz,
    approved_at_sp timestamptz,
    authorized_terms_hash text,
    pix_entitlement_verified_at_dispatch boolean NOT NULL DEFAULT false,
    requested_date date,
    effective_settlement_date date,
    attempted_at_sp timestamptz,
    amount_centavos bigint NOT NULL CHECK (amount_centavos > 0),
    rail text NOT NULL CHECK (rail = 'boleto'),
    entry_channel text NOT NULL CHECK (entry_channel = 'web'),
    is_scheduled boolean NOT NULL DEFAULT false,
    status text NOT NULL CHECK (status IN ('DRAFT', 'PENDING_APPROVAL', 'SCHEDULED', 'PROCESSING',
        'CANCELED', 'REJECTED', 'RETRY_SCHEDULED', 'PAID', 'FAILED', 'REVERSED')),
    rejection_code text,
    settled_at_sp timestamptz,
    attempt_id text UNIQUE,
    dispatch_state text CHECK (dispatch_state IN ('RESERVED_UNSENT', 'DISPATCHING',
        'DISPATCH_SENT_UNKNOWN', 'TERMINAL')),
    dispatch_owner_id text,
    dispatch_lease_expires_at_sp timestamptz,
    CHECK (requester_user_id <> approved_by_user_id),
    CHECK (approval_rule_snapshot <> 'one_approver' OR designated_approver_id IS NOT NULL),
    FOREIGN KEY (company_id, bill_id) REFERENCES bills,
    FOREIGN KEY (company_id, batch_id) REFERENCES payment_batches,
    FOREIGN KEY (company_id, requester_user_id) REFERENCES users,
    FOREIGN KEY (company_id, designated_approver_id) REFERENCES users,
    FOREIGN KEY (company_id, approved_by_user_id) REFERENCES users,
    UNIQUE (company_id, payment_id),
    UNIQUE (company_id, bill_id, payment_id),
    FOREIGN KEY (company_id, bill_id, supersedes_payment_id)
        REFERENCES payments (company_id, bill_id, payment_id),
    UNIQUE (company_id, idempotency_key),
    -- A nullable batch in a composite FK would skip all checks for individual payments.
    batch_ref text GENERATED ALWAYS AS (coalesce(batch_id, '')) STORED,
    UNIQUE (company_id, bill_id, payment_id, batch_ref, attempt_id, idempotency_key)
);
CREATE UNIQUE INDEX payments_claim ON payments (company_id, bill_id)
    WHERE status IN ('PROCESSING', 'RETRY_SCHEDULED', 'PAID');

CREATE TABLE ledger_entries (
    entry_id text PRIMARY KEY,
    company_id text NOT NULL REFERENCES companies,
    payment_id text,
    entry_type text NOT NULL CHECK (entry_type IN ('FUNDING', 'HOLD', 'DEBIT', 'RELEASE', 'REVERSAL')),
    amount_centavos bigint NOT NULL CHECK (amount_centavos > 0),
    available_balance_after_centavos bigint NOT NULL CHECK (available_balance_after_centavos >= 0),
    created_at_sp timestamptz NOT NULL,
    CHECK ((entry_type = 'FUNDING') = (payment_id IS NULL)),
    FOREIGN KEY (company_id, payment_id) REFERENCES payments (company_id, payment_id),
    UNIQUE (payment_id, entry_type)
);
CREATE UNIQUE INDEX ledger_hold_resolution ON ledger_entries (payment_id)
    WHERE entry_type IN ('DEBIT', 'RELEASE');

CREATE TABLE reconciliation_logs (
    log_id text PRIMARY KEY,
    company_id text NOT NULL,
    bill_id text NOT NULL,
    payment_id text NOT NULL,
    batch_id text,
    batch_ref text GENERATED ALWAYS AS (coalesce(batch_id, '')) STORED,
    attempt_id text NOT NULL,
    idempotency_key text NOT NULL,
    attempt_number integer NOT NULL CHECK (attempt_number > 0),
    registry_quote_centavos bigint CHECK (registry_quote_centavos > 0),
    principal_centavos bigint NOT NULL CHECK (principal_centavos > 0),
    fine_centavos bigint NOT NULL CHECK (fine_centavos >= 0),
    interest_centavos bigint NOT NULL CHECK (interest_centavos >= 0),
    status text NOT NULL,
    rejection_code text,
    provider_outcome text,
    clearing_cogs_centavos bigint CHECK (clearing_cogs_centavos >= 0),
    created_at_sp timestamptz NOT NULL,
    settled_at_sp timestamptz,
    FOREIGN KEY (company_id, bill_id) REFERENCES bills,
    FOREIGN KEY (company_id, batch_id) REFERENCES payment_batches,
    FOREIGN KEY (company_id, bill_id, payment_id, batch_ref, attempt_id, idempotency_key)
        REFERENCES payments (company_id, bill_id, payment_id, batch_ref, attempt_id, idempotency_key)
);

CREATE TABLE bill_external_settlements (
    external_settlement_id text PRIMARY KEY,
    company_id text NOT NULL,
    bill_id text NOT NULL,
    paid_from text NOT NULL CHECK (paid_from = 'other_bank'),
    detected_source text NOT NULL CHECK (detected_source IN ('registry_quote', 'csv_import')),
    effective_at_sp timestamptz NOT NULL,
    recorded_at_sp timestamptz NOT NULL,
    FOREIGN KEY (company_id, bill_id) REFERENCES bills
);

CREATE TABLE approval_policy_audit_logs (
    audit_id text PRIMARY KEY,
    company_id text NOT NULL REFERENCES companies,
    changed_by_user_id text NOT NULL,
    old_rule text NOT NULL CHECK (old_rule IN ('none', 'one_approver')),
    new_rule text NOT NULL CHECK (new_rule IN ('none', 'one_approver')),
    old_approver_id text,
    new_approver_id text,
    changed_at_sp timestamptz NOT NULL,
    FOREIGN KEY (company_id, changed_by_user_id) REFERENCES users,
    FOREIGN KEY (company_id, old_approver_id) REFERENCES users,
    FOREIGN KEY (company_id, new_approver_id) REFERENCES users
);

CREATE TABLE boundary_audit_logs (
    audit_id text PRIMARY KEY,
    company_id text NOT NULL REFERENCES companies,
    payment_id text,
    batch_id text,
    boundary text NOT NULL,
    decided_at_sp timestamptz NOT NULL,
    rail_classification text NOT NULL,
    accepted boolean NOT NULL,
    rejection_code text,
    action text NOT NULL,
    requested_date date,
    effective_settlement_date date,
    calendar_version text,
    ap_payment_execution_enabled boolean,
    ap_pix_rail_enabled boolean,
    ap_scheduled_payments_enabled boolean,
    FOREIGN KEY (company_id, payment_id) REFERENCES payments (company_id, payment_id),
    FOREIGN KEY (company_id, batch_id) REFERENCES payment_batches
);
REVOKE ALL ON boundary_audit_logs FROM PUBLIC;

CREATE TABLE adapter_acceptance (
    idempotency_key text PRIMARY KEY,
    company_id text NOT NULL,
    decision text NOT NULL CHECK (decision IN ('ACCEPTED', 'FENCED_UNSENT')),
    decided_at_sp timestamptz NOT NULL,
    dispatched_at_sp timestamptz,
    mock_request jsonb,
    FOREIGN KEY (company_id, idempotency_key) REFERENCES payments (company_id, idempotency_key),
    CHECK ((decision = 'ACCEPTED') = (dispatched_at_sp IS NOT NULL)),
    CHECK ((decision = 'ACCEPTED') = (mock_request IS NOT NULL))
);

CREATE TABLE outbox_events (
    event_id uuid PRIMARY KEY,
    company_id text NOT NULL REFERENCES companies,
    batch_id text,
    event_name text NOT NULL,
    business_key text NOT NULL,
    occurred_at_sp timestamptz NOT NULL,
    payload jsonb NOT NULL,
    delivered_at_sp timestamptz,
    FOREIGN KEY (company_id, batch_id) REFERENCES payment_batches,
    UNIQUE (company_id, event_name, business_key)
);

DO $$
DECLARE
    evidence_table text;
BEGIN
    FOREACH evidence_table IN ARRAY ARRAY['ledger_entries', 'reconciliation_logs',
        'approval_policy_audit_logs', 'boundary_audit_logs', 'adapter_acceptance']
    LOOP
        EXECUTE format('CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON %I
            FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation()', evidence_table);
    END LOOP;
END;
$$;
