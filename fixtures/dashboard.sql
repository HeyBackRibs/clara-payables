-- Optional dashboard snapshot for a fresh Atlas Comércio seed. No dispatch or flag changes.
DO $$
DECLARE
    item record;
    ref text;
    document text;
    terms_hash text;
    submitted timestamptz;
    approved timestamptz;
    reserved_at constant timestamptz := TIMESTAMPTZ '2026-12-23 10:15 America/Sao_Paulo';
BEGIN
    LOCK TABLE public.companies, public.global_flags, public.users, public.provider_calendar,
        public.invoices, public.installments, public.bills, public.payments, public.ledger_entries
        IN SHARE ROW EXCLUSIVE MODE;

    IF (SELECT count(*) FROM public.companies) <> 1 OR NOT EXISTS (
        SELECT FROM public.companies WHERE company_id = 'clara-demo' AND name = 'Atlas Comércio'
          AND document_cnpj = '00000000000001' AND approval_rule = 'one_approver'
          AND approver_user_id = 'demo-002' AND daily_limit_centavos = 20000 AND balance_centavos = 20000
          AND NOT (ap_payment_execution_enabled OR ap_pix_rail_enabled OR ap_scheduled_payments_enabled)
    ) OR NOT EXISTS (
        SELECT FROM public.global_flags WHERE NOT (ap_payment_execution_enabled OR ap_scheduled_payments_enabled)
    ) THEN
        RAISE EXCEPTION 'Dashboard fixture requires the seeded Atlas Comércio workspace with all flags off';
    END IF;

    -- The append-only hold identifies a completed load; never restore or overwrite later edits.
    IF EXISTS (SELECT FROM public.ledger_entries WHERE entry_id = 'dashboard-hold'
               AND company_id = 'clara-demo' AND payment_id = 'dashboard-3' AND entry_type = 'HOLD'
               AND amount_centavos = 10210 AND available_balance_after_centavos = 9790) THEN
        RETURN;
    END IF;

    IF (SELECT count(*) FROM public.users) <> 3 OR (SELECT count(*) FROM public.users WHERE active
        AND (user_id, role) IN (('demo-001', 'operator'), ('demo-002', 'approver'), ('demo-003', 'admin'))) <> 3
       OR (SELECT count(*) FROM public.ledger_entries) <> 1 OR NOT EXISTS (
           SELECT FROM public.ledger_entries WHERE entry_id = 'demo-funding' AND entry_type = 'FUNDING'
             AND amount_centavos = 20000 AND available_balance_after_centavos = 20000)
       OR (SELECT count(*) FROM public.invoices) <> 2 OR (SELECT count(*) FROM public.installments) <> 2
       OR (SELECT count(*) FROM public.bills) <> 2 OR (SELECT count(*) FROM public.bills b
           JOIN public.installments i USING (company_id, installment_id)
           JOIN public.invoices v USING (company_id, invoice_id)
           WHERE (b.bill_id, i.installment_id, v.invoice_id, b.amount_centavos, b.due_date) IN (
               ('bill-1', 'installment-1', 'invoice-1', 10001, DATE '2026-12-21'),
               ('bill-2', 'installment-2', 'invoice-2', 9790, DATE '2026-12-24'))
             AND b.payee_document = v.payee_document AND b.due_date = i.due_date
             AND b.amount_centavos = i.amount_centavos AND i.amount_centavos = v.total_centavos) <> 2
       OR (SELECT count(*) FROM public.provider_calendar WHERE is_business_day AND business_date IN (
           '2026-12-23', '2026-12-24', '2026-12-28', '2026-12-29', '2026-12-30', '2027-01-04')) <> 6
       OR EXISTS (SELECT FROM public.payments) OR EXISTS (SELECT FROM public.payment_batches)
       OR EXISTS (SELECT FROM public.bill_external_settlements) OR EXISTS (SELECT FROM public.approval_policy_audit_logs)
       OR EXISTS (SELECT FROM public.boundary_audit_logs) THEN
        RAISE EXCEPTION 'Dashboard fixture requires a pristine demo seed';
    END IF;

    FOR item IN SELECT * FROM (VALUES
        (3, 'São Bento Logística',   'upload', DATE '2026-12-23', 10210, 'PROCESSING',       '00090000010000000000000000000034316690000010210'),
        (4, 'Gráfica Ipê',           'typed',  DATE '2026-12-24',  6250, 'SCHEDULED',        '00090000010000000000000000000042616700000006250'),
        (5, 'Café do Vale',          'upload', DATE '2026-12-28',  2990, 'SCHEDULED',        '00090000010000000000000000000059116740000002990'),
        (6, 'Açu Embalagens',        'typed',  DATE '2026-12-24',  4875, 'PENDING_APPROVAL', '00090000010000000000000000000067516700000004875'),
        (7, 'Elétrica Horizonte',    'upload', DATE '2026-12-29',  9600, 'PENDING_APPROVAL', '00090000010000000000000000000075116750000009600'),
        (8, 'Oficina Vila Mariana',  'upload', DATE '2026-12-30', 15990, 'DRAFT',            '00090000010000000000000000000083416760000015990'),
        (9, 'Papelaria Estação Sul', 'typed',  DATE '2027-01-04',  7320, 'DRAFT',            '00090000010000000000000000000091816810000007320')
    ) AS sample(n, payee, source, due, amount, status, code) LOOP
        ref := 'dashboard-' || item.n;
        document := lpad((item.n + 1)::text, 14, '0');
        submitted := CASE WHEN item.status <> 'DRAFT' THEN reserved_at - interval '1 hour' END;
        approved := CASE WHEN item.status IN ('PROCESSING', 'SCHEDULED') THEN reserved_at - interval '5 minutes' END;
        terms_hash := encode(sha256(convert_to(concat_ws('|', ref, document, 'boleto', item.amount,
                             to_char(item.due, 'YYYY-MM-DD')), 'UTF8')), 'hex');

        INSERT INTO public.invoices (company_id, invoice_id, payee_document, payee_name,
                                     invoice_number, issue_date, total_centavos)
        VALUES ('clara-demo', ref, document, item.payee, 'DEMO-' || item.n, DATE '2026-12-14', item.amount);
        INSERT INTO public.installments (company_id, installment_id, invoice_id, installment_number,
                                         due_date, amount_centavos)
        VALUES ('clara-demo', ref, ref, 1, item.due, item.amount);
        INSERT INTO public.bills (company_id, bill_id, installment_id, type, source, payment_code,
                                  canonical_payment_code, due_date, amount_centavos, fine_centavos,
                                  daily_interest_centavos, payee_document)
        VALUES ('clara-demo', ref, ref, 'boleto', item.source, item.code, item.code, item.due, item.amount, 0, 0, document);
        INSERT INTO public.payments (company_id, payment_id, bill_id, draft_id, idempotency_key, payload_hash,
                                     requester_user_id, approval_rule_snapshot, designated_approver_id,
                                     submitted_at_sp, approved_by_user_id, approved_at_sp, authorized_terms_hash,
                                     requested_date, effective_settlement_date, amount_centavos, rail, entry_channel,
                                     is_scheduled, status, attempt_id, dispatch_state)
        VALUES ('clara-demo', ref, ref, 'draft-' || ref, 'key-' || ref, terms_hash, 'demo-001',
                CASE WHEN submitted IS NOT NULL THEN 'one_approver' END,
                CASE WHEN submitted IS NOT NULL THEN 'demo-002' END, submitted,
                CASE WHEN approved IS NOT NULL THEN 'demo-002' END, approved,
                CASE WHEN submitted IS NOT NULL THEN terms_hash END, item.due, item.due, item.amount,
                'boleto', 'web', item.status <> 'PROCESSING', item.status,
                CASE WHEN item.status = 'PROCESSING' THEN 'attempt-' || ref END,
                CASE WHEN item.status = 'PROCESSING' THEN 'RESERVED_UNSENT' END);
    END LOOP;

    INSERT INTO public.ledger_entries (entry_id, company_id, payment_id, entry_type, amount_centavos,
                                       available_balance_after_centavos, created_at_sp)
    SELECT 'dashboard-hold', company_id, payment_id, 'HOLD', amount_centavos, 20000 - amount_centavos, reserved_at
    FROM public.payments WHERE company_id = 'clara-demo' AND payment_id = 'dashboard-3';
    INSERT INTO public.reconciliation_logs (log_id, company_id, bill_id, payment_id, attempt_id, idempotency_key,
        attempt_number, registry_quote_centavos, principal_centavos, fine_centavos, interest_centavos, status, created_at_sp)
    SELECT 'dashboard-claim', company_id, bill_id, payment_id, attempt_id, idempotency_key,
           1, amount_centavos, amount_centavos, 0, 0, 'CLAIM_ACQUIRED', reserved_at
    FROM public.payments WHERE company_id = 'clara-demo' AND payment_id = 'dashboard-3';
END;
$$;
