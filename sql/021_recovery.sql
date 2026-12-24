-- Operational cursors convey no payment authority. Advance before doing work so
-- one bad key cannot monopolize subsequent runs, including after a process exit.
CREATE TABLE recovery_cursors (
    company_id text NOT NULL REFERENCES companies,
    queue text NOT NULL CHECK (queue IN ('payment','batch')),
    last_id text NOT NULL DEFAULT '',
    PRIMARY KEY (company_id, queue)
);
REVOKE ALL ON recovery_cursors FROM PUBLIC;

-- A reversal notification is only a reason to query the original registry key.
CREATE VIEW registry_reversals AS
    SELECT p.company_id, p.payment_id FROM mock_payment_updates u
    JOIN payments p USING (idempotency_key)
    WHERE p.status='PAID' AND u.outcome='REVERSED';
