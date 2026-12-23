CREATE SCHEMA history;

CREATE TABLE history.companies (
    company_id text PRIMARY KEY,
    document_cnpj text NOT NULL,
    segment text NOT NULL,
    size text NOT NULL,
    user_count integer NOT NULL CHECK (user_count >= 0),
    approval_rule text NOT NULL CHECK (approval_rule IN ('none', 'one_approver', 'two_approvers')),
    pays_by_file_other_bank boolean NOT NULL
);

CREATE TABLE history.invoices (
    company_id text REFERENCES history.companies,
    invoice_id text,
    payee_document text NOT NULL,
    payee_name text NOT NULL,
    invoice_number text NOT NULL,
    issue_date date NOT NULL,
    total_centavos bigint NOT NULL CHECK (total_centavos >= 0),
    PRIMARY KEY (company_id, invoice_id)
);

CREATE TABLE history.installments (
    company_id text,
    installment_id text,
    invoice_id text NOT NULL,
    installment_number integer NOT NULL CHECK (installment_number > 0),
    due_date date NOT NULL,
    amount_centavos bigint NOT NULL CHECK (amount_centavos >= 0),
    PRIMARY KEY (company_id, installment_id),
    FOREIGN KEY (company_id, invoice_id) REFERENCES history.invoices
);

CREATE TABLE history.bills (
    company_id text REFERENCES history.companies,
    bill_id text,
    installment_id text,
    type text NOT NULL CHECK (type IN ('boleto', 'utility_bill', 'pix')),
    source text NOT NULL CHECK (source IN ('dda', 'upload', 'typed')),
    payment_code text,
    due_date date NOT NULL,
    amount_centavos bigint NOT NULL CHECK (amount_centavos >= 0),
    fine_centavos bigint NOT NULL CHECK (fine_centavos >= 0),
    daily_interest_centavos bigint NOT NULL CHECK (daily_interest_centavos >= 0),
    payee_document text NOT NULL,
    is_historical_import boolean NOT NULL DEFAULT true CHECK (is_historical_import),
    PRIMARY KEY (company_id, bill_id),
    FOREIGN KEY (company_id, installment_id) REFERENCES history.installments
);

CREATE TABLE history.payments (
    company_id text,
    payment_id text,
    bill_id text NOT NULL,
    attempted_at_sp timestamptz,
    amount_centavos bigint NOT NULL CHECK (amount_centavos >= 0),
    rail text NOT NULL CHECK (rail IN ('boleto', 'pix')),
    paid_from text CHECK (paid_from IN ('clara_conta', 'other_bank')),
    entry_channel text NOT NULL CHECK (entry_channel IN ('web', 'mobile')),
    is_scheduled boolean NOT NULL,
    status text NOT NULL CHECK (status IN (
        'DRAFT', 'CANCELED', 'PENDING_APPROVAL', 'REJECTED', 'SCHEDULED',
        'PROCESSING', 'RETRY_SCHEDULED', 'PAID', 'FAILED', 'REVERSED'
    )),
    rejection_code text,
    settled_at_sp timestamptz,
    PRIMARY KEY (company_id, payment_id),
    FOREIGN KEY (company_id, bill_id) REFERENCES history.bills
);

CREATE TABLE history.provider_calendar (
    business_date date PRIMARY KEY,
    is_business_day boolean NOT NULL,
    boleto_cutoff_time time,
    timezone text NOT NULL CHECK (timezone = 'America/Sao_Paulo'),
    business_open_time time,
    business_close_time time,
    CHECK (NOT is_business_day OR boleto_cutoff_time IS NOT NULL),
    CHECK (business_open_time < business_close_time)
);

CREATE TABLE history.requests (
    company_id text REFERENCES history.companies,
    request_id text,
    source_team text NOT NULL CHECK (source_team IN ('sales', 'customer_happiness')),
    created_at_sp timestamptz NOT NULL,
    note_pt_br text NOT NULL,
    PRIMARY KEY (company_id, request_id)
);

CREATE TABLE history.quarantine (
    source text NOT NULL,
    row_number bigint NOT NULL,
    reason text NOT NULL,
    amount_centavos bigint NOT NULL,
    payload jsonb NOT NULL,
    payload_hash bytea NOT NULL,
    PRIMARY KEY (source, row_number, payload_hash)
);

CREATE FUNCTION history.guard_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' AND current_setting('history.importing', true) = 'on' THEN
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME = 'companies' AND TG_OP = 'UPDATE' THEN
        IF OLD.approval_rule = 'two_approvers' OR NEW.approval_rule = 'two_approvers' THEN
            RAISE EXCEPTION 'UNSUPPORTED_APPROVAL_POLICY';
        END IF;
    END IF;
    RAISE EXCEPTION 'HISTORY_READ_ONLY';
END;
$$;

DO $$
DECLARE
    relation regclass;
BEGIN
    FOR relation IN SELECT oid FROM pg_class WHERE relnamespace = 'history'::regnamespace AND relkind = 'r'
    LOOP
        EXECUTE format('CREATE TRIGGER immutable_rows BEFORE INSERT OR UPDATE OR DELETE ON %s
                        FOR EACH ROW EXECUTE FUNCTION history.guard_snapshot()', relation);
        EXECUTE format('CREATE TRIGGER immutable_table BEFORE TRUNCATE ON %s
                        EXECUTE FUNCTION history.guard_snapshot()', relation);
    END LOOP;
END;
$$;
