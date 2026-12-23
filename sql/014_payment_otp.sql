-- A payment's failure budget survives challenge replacement and invalidation.
CREATE TABLE payment_otp (
    company_id text NOT NULL,
    payment_id text NOT NULL,
    user_id text NOT NULL,
    action text NOT NULL CHECK (action IN ('submit', 'approve')),
    challenge_id uuid,
    quote_id uuid REFERENCES registry_quotes,
    terms_hash text NOT NULL,
    code_digest bytea,
    expires_at_sp timestamptz NOT NULL,
    failures integer NOT NULL DEFAULT 0 CHECK (failures BETWEEN 0 AND 3),
    locked_until_sp timestamptz,
    PRIMARY KEY (company_id, payment_id),
    FOREIGN KEY (company_id, payment_id) REFERENCES payments (company_id, payment_id),
    FOREIGN KEY (company_id, user_id) REFERENCES users,
    CHECK ((challenge_id IS NULL) = (code_digest IS NULL)),
    CHECK ((failures = 3) = (locked_until_sp IS NOT NULL))
);
REVOKE ALL ON payment_otp FROM PUBLIC;
