CREATE TABLE global_flags (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    ap_payment_execution_enabled boolean NOT NULL DEFAULT false,
    ap_scheduled_payments_enabled boolean NOT NULL DEFAULT false
);
INSERT INTO global_flags DEFAULT VALUES;

CREATE TABLE companies (
    company_id text PRIMARY KEY,
    name text NOT NULL,
    document_cnpj text NOT NULL,
    segment text NOT NULL,
    size text NOT NULL,
    user_count integer NOT NULL CHECK (user_count >= 0),
    approval_rule text NOT NULL CHECK (approval_rule IN ('none', 'one_approver')),
    approver_user_id text,
    pays_by_file_other_bank boolean NOT NULL,
    daily_limit_centavos bigint NOT NULL CHECK (daily_limit_centavos >= 0),
    balance_centavos bigint NOT NULL CHECK (balance_centavos >= 0),
    ap_payment_execution_enabled boolean NOT NULL DEFAULT false,
    ap_pix_rail_enabled boolean NOT NULL DEFAULT false,
    ap_scheduled_payments_enabled boolean NOT NULL DEFAULT false,
    CHECK ((approval_rule = 'one_approver') = (approver_user_id IS NOT NULL)),
    approver_active boolean GENERATED ALWAYS AS (true) STORED
);

CREATE TABLE users (
    company_id text NOT NULL REFERENCES companies,
    user_id text NOT NULL,
    email text NOT NULL,
    role text NOT NULL CHECK (role IN ('operator', 'approver', 'admin')),
    password_hash text NOT NULL,
    active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (company_id, user_id),
    UNIQUE (company_id, email),
    UNIQUE (company_id, user_id, active)
);

-- A designated user must remain active; seed the company before its users.
ALTER TABLE companies ADD FOREIGN KEY (company_id, approver_user_id, approver_active)
    REFERENCES users (company_id, user_id, active) DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE invoices (
    company_id text NOT NULL REFERENCES companies,
    invoice_id text NOT NULL,
    payee_document text NOT NULL,
    payee_name text NOT NULL,
    invoice_number text NOT NULL,
    issue_date date NOT NULL,
    total_centavos bigint NOT NULL CHECK (total_centavos > 0),
    PRIMARY KEY (company_id, invoice_id)
);

CREATE TABLE installments (
    company_id text NOT NULL,
    installment_id text NOT NULL,
    invoice_id text NOT NULL,
    installment_number integer NOT NULL CHECK (installment_number > 0),
    due_date date NOT NULL,
    amount_centavos bigint NOT NULL CHECK (amount_centavos > 0),
    PRIMARY KEY (company_id, installment_id),
    FOREIGN KEY (company_id, invoice_id) REFERENCES invoices
);

CREATE TABLE bills (
    company_id text NOT NULL REFERENCES companies,
    bill_id text NOT NULL,
    installment_id text,
    type text NOT NULL CHECK (type = 'boleto'),
    source text NOT NULL CHECK (source IN ('typed', 'upload')),
    payment_code text NOT NULL,
    canonical_payment_code text NOT NULL CHECK (canonical_payment_code ~ '^[0-9]{47}$'),
    due_date date NOT NULL,
    amount_centavos bigint NOT NULL CHECK (amount_centavos > 0),
    fine_centavos bigint NOT NULL CHECK (fine_centavos >= 0),
    daily_interest_centavos bigint NOT NULL CHECK (daily_interest_centavos >= 0),
    payee_document text NOT NULL,
    attachment_uri text,
    is_historical_import boolean NOT NULL DEFAULT false CHECK (NOT is_historical_import),
    PRIMARY KEY (company_id, bill_id),
    FOREIGN KEY (company_id, installment_id) REFERENCES installments,
    CHECK (translate(payment_code, ' .-', '') = canonical_payment_code)
);
CREATE UNIQUE INDEX bills_canonical ON bills (company_id, canonical_payment_code)
    WHERE type = 'boleto' AND NOT is_historical_import;

CREATE FUNCTION reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Immutable data in %', TG_TABLE_NAME USING ERRCODE = '23514';
END;
$$;

CREATE TRIGGER immutable_bill_identity BEFORE UPDATE ON bills FOR EACH ROW
    WHEN ((OLD.company_id, OLD.bill_id, OLD.canonical_payment_code, OLD.amount_centavos)
        IS DISTINCT FROM (NEW.company_id, NEW.bill_id, NEW.canonical_payment_code, NEW.amount_centavos))
    EXECUTE FUNCTION reject_mutation();

CREATE TABLE provider_calendar (
    business_date date PRIMARY KEY,
    is_business_day boolean NOT NULL,
    business_open_time time,
    business_close_time time,
    boleto_cutoff_time time,
    timezone text NOT NULL CHECK (timezone = 'America/Sao_Paulo'),
    CHECK (NOT is_business_day OR (
        business_open_time IS NOT NULL AND business_close_time IS NOT NULL
        AND boleto_cutoff_time IS NOT NULL AND business_open_time < business_close_time
    ))
);
