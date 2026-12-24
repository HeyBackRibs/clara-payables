-- Remember the offered set separately from the operator's narrower selection.
ALTER TABLE payment_batches ADD COLUMN retry_scope text[];
CREATE TRIGGER preserve_retry_scope BEFORE UPDATE ON payment_batches FOR EACH ROW
    WHEN (OLD.retry_scope IS DISTINCT FROM NEW.retry_scope) EXECUTE FUNCTION reject_mutation();
