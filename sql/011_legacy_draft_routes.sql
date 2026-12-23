-- Keep the set of live owners and IDs stable until each collision is repaired.
LOCK TABLE payments, payment_drafts IN SHARE ROW EXCLUSIVE MODE;

WITH legacy AS (
    SELECT p.company_id, p.payment_id, p.draft_id,
           count(*) OVER (PARTITION BY p.company_id, p.draft_id) AS uses
    FROM payments p
    WHERE p.status = 'DRAFT'
      AND p.batch_id IS NULL
      AND p.submitted_at_sp IS NULL
      AND NOT EXISTS (
          SELECT FROM payment_drafts d
          WHERE d.company_id = p.company_id AND d.payment_id = p.payment_id
      )
)
UPDATE payments p
SET draft_id = gen_random_uuid()::text
FROM legacy l
WHERE p.company_id = l.company_id AND p.payment_id = l.payment_id
  AND (l.draft_id LIKE '%/%' OR l.draft_id IN ('.', '..') OR l.uses > 1
       OR EXISTS (
           SELECT FROM payment_drafts d
           WHERE d.company_id = l.company_id AND d.draft_id = l.draft_id
       ));
