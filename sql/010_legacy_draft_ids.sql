UPDATE payments p
SET draft_id = gen_random_uuid()::text
WHERE p.status = 'DRAFT'
  AND p.batch_id IS NULL
  AND p.submitted_at_sp IS NULL
  AND (p.draft_id IS NULL OR p.draft_id ~ '^[[:space:]]*$' OR length(p.draft_id) > 100)
  AND NOT EXISTS (
      SELECT FROM payment_drafts d
      WHERE d.company_id = p.company_id AND d.payment_id = p.payment_id
  );
