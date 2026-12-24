-- A retry is a new weekly review, never a reopening of a settled batch.
ALTER TABLE payment_batches
    ADD COLUMN retry_of_batch_id text,
    ADD UNIQUE (company_id, requester_user_id, week_start, batch_id),
    ADD FOREIGN KEY (company_id, requester_user_id, week_start, retry_of_batch_id)
        REFERENCES payment_batches (company_id, requester_user_id, week_start, batch_id),
    ADD CHECK (retry_of_batch_id IS NULL OR (request_id IS NOT NULL AND retry_of_batch_id <> batch_id));
CREATE TRIGGER preserve_retry_source BEFORE UPDATE ON payment_batches FOR EACH ROW
    WHEN (OLD.retry_of_batch_id IS DISTINCT FROM NEW.retry_of_batch_id)
    EXECUTE FUNCTION reject_mutation();
