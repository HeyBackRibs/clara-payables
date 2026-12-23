\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path = pg_catalog;
SELECT pg_advisory_xact_lock(hashtext('payables.migrations'));

DO $$
DECLARE
    workspace oid := (SELECT oid FROM pg_namespace WHERE nspname = current_user);
    table_name text;
BEGIN
    IF workspace IS NULL OR current_user IN ('public', 'history', 'pg_catalog') THEN
        RAISE EXCEPTION 'Connect as the original workspace role with its own schema';
    END IF;
    IF (SELECT array_agg(version ORDER BY version) FROM public.schema_migrations)
        IS DISTINCT FROM ARRAY['001_workspace.sql', '002_payments.sql', '003_history.sql'] THEN
        RAISE EXCEPTION 'Expected only workspace migrations 001 through 003';
    END IF;

    FOREACH table_name IN ARRAY ARRAY[
        'global_flags', 'companies', 'users', 'invoices', 'installments', 'bills',
        'provider_calendar', 'payment_batches', 'payments', 'ledger_entries',
        'reconciliation_logs', 'bill_external_settlements', 'approval_policy_audit_logs',
        'boundary_audit_logs', 'adapter_acceptance', 'outbox_events'
    ] LOOP
        IF NOT EXISTS (SELECT FROM pg_class WHERE relnamespace = workspace
                       AND relname = table_name AND relkind = 'r') THEN
            RAISE EXCEPTION 'Missing workspace table %.%', current_user, table_name;
        END IF;
        EXECUTE format('ALTER TABLE %I.%I SET SCHEMA public', current_user, table_name);
    END LOOP;
    EXECUTE format('ALTER FUNCTION %I.reject_mutation() SET SCHEMA public', current_user);
END;
$$;
COMMIT;
