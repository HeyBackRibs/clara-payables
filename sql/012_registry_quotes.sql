-- Local fixture controls only. A client cannot choose the registry response.
CREATE TABLE mock_quote_failures (
    company_id text NOT NULL,
    bill_id text NOT NULL,
    rejection_code text NOT NULL CHECK (rejection_code IN (
        'ALREADY_PAID_ELSEWHERE', 'EXPIRED_OR_CANCELED_BOLETO', 'INVALID_PAYEE_DATA',
        'AMOUNT_CHANGED', 'REGISTRY_TIMEOUT', 'PROVIDER_INTERNAL_ERROR'
    )),
    PRIMARY KEY (company_id, bill_id),
    FOREIGN KEY (company_id, bill_id) REFERENCES bills
);

-- One cost identity per actual call, not a payment attempt or an authorization.
CREATE TABLE registry_quotes (
    quote_id uuid PRIMARY KEY,
    company_id text NOT NULL,
    payment_id text NOT NULL,
    bill_id text NOT NULL,
    quoted_at_sp timestamptz NOT NULL,
    requested_date date NOT NULL,
    settlement_date date NOT NULL CHECK (settlement_date >= requested_date),
    is_scheduled boolean NOT NULL,
    rail text NOT NULL CHECK (rail = 'boleto'),
    payee_document text NOT NULL,
    due_date date NOT NULL,
    principal_centavos bigint NOT NULL CHECK (principal_centavos > 0),
    fine_centavos bigint CHECK (fine_centavos >= 0),
    daily_interest_centavos bigint NOT NULL CHECK (daily_interest_centavos >= 0),
    interest_centavos bigint CHECK (interest_centavos >= 0),
    quote_centavos bigint CHECK (quote_centavos > 0),
    quote_cogs_centavos bigint CHECK (quote_cogs_centavos >= 0),
    rejection_code text,
    FOREIGN KEY (company_id, bill_id, payment_id) REFERENCES payments (company_id, bill_id, payment_id),
    CHECK (CASE WHEN rejection_code IS NULL THEN
        quote_centavos IS NOT NULL AND fine_centavos IS NOT NULL AND interest_centavos IS NOT NULL
        AND (settlement_date > due_date OR fine_centavos = 0)
        AND interest_centavos = greatest(0, settlement_date - due_date) * daily_interest_centavos
        AND quote_centavos = principal_centavos + fine_centavos + interest_centavos
    ELSE quote_centavos IS NULL AND fine_centavos IS NULL AND interest_centavos IS NULL END)
);
REVOKE ALL ON registry_quotes, mock_quote_failures FROM PUBLIC;
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON registry_quotes
    FOR EACH STATEMENT EXECUTE FUNCTION reject_mutation();
