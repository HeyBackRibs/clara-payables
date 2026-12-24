-- Even an accepted morning send can lead to a new attempt at noon. A stop
-- revokes that future permission, never reconciliation of the original key.
CREATE OR REPLACE FUNCTION pause_schedules(tenant text) RETURNS void LANGUAGE sql AS $$
    UPDATE public.payments p SET schedule_paused = true
    WHERE (tenant IS NULL OR p.company_id = tenant) AND p.is_scheduled AND NOT p.schedule_paused
      AND p.status IN ('PENDING_APPROVAL', 'SCHEDULED', 'RETRY_SCHEDULED', 'PROCESSING');
$$;

DROP TRIGGER pause_on_missing_flags ON global_flags;
CREATE TRIGGER pause_on_missing_flags AFTER DELETE ON global_flags
    FOR EACH ROW EXECUTE FUNCTION pause_on_stop();
CREATE TRIGGER pause_on_truncate AFTER TRUNCATE ON global_flags
    FOR EACH STATEMENT EXECUTE FUNCTION pause_on_stop();

DROP TRIGGER check_schedule_permission ON payments;
CREATE TRIGGER check_schedule_permission BEFORE INSERT OR UPDATE OF status, is_scheduled ON payments
    FOR EACH ROW WHEN (NEW.is_scheduled AND NEW.status IN ('PENDING_APPROVAL', 'SCHEDULED', 'RETRY_SCHEDULED'))
    EXECUTE FUNCTION check_schedule_permission();

-- An intervening stop cannot be ruled out for schedules authorized before this migration.
SELECT pause_schedules(NULL);
