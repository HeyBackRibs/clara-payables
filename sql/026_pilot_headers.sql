-- The pilot supplies NF-e keys, percentage rates and local dates, not
-- invoice numbers, centavo penalties or request timestamps.
ALTER TABLE history.invoices
    ALTER COLUMN payee_name DROP NOT NULL,
    ALTER COLUMN invoice_number DROP NOT NULL,
    ADD COLUMN nfe_key text,
    ADD COLUMN installments integer CHECK (installments > 0),
    ADD CHECK ((payee_name IS NOT NULL AND invoice_number IS NOT NULL)
               OR (nfe_key IS NOT NULL AND installments IS NOT NULL));

ALTER TABLE history.bills
    ALTER COLUMN fine_centavos DROP NOT NULL,
    ALTER COLUMN daily_interest_centavos DROP NOT NULL,
    ADD COLUMN fine_percent numeric CHECK (fine_percent >= 0),
    ADD COLUMN daily_interest_percent numeric CHECK (daily_interest_percent >= 0),
    ADD COLUMN received_date date,
    ADD COLUMN pix_key text,
    ADD CHECK ((fine_centavos IS NOT NULL AND daily_interest_centavos IS NOT NULL)
               OR (fine_percent IS NOT NULL AND daily_interest_percent IS NOT NULL
                   AND received_date IS NOT NULL));

ALTER TABLE history.payments
    ALTER COLUMN entry_channel DROP NOT NULL,
    ALTER COLUMN is_scheduled DROP NOT NULL,
    ADD CHECK ((entry_channel IS NOT NULL AND is_scheduled IS NOT NULL)
               OR (paid_from IS NOT DISTINCT FROM 'other_bank'
                   AND entry_channel IS NULL AND is_scheduled IS NULL));

ALTER TABLE history.provider_calendar ADD COLUMN pix_available boolean;

ALTER TABLE history.requests
    ALTER COLUMN created_at_sp DROP NOT NULL,
    ADD COLUMN created_date date,
    ADD CHECK (num_nonnulls(created_at_sp, created_date) = 1);
