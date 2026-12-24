-- Coverage comes from the source owner, never from the first or last payment.
CREATE TABLE history.snapshot_coverage (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    through_date date NOT NULL,
    row_counts jsonb NOT NULL
);
CREATE TRIGGER immutable_rows BEFORE INSERT OR UPDATE OR DELETE ON history.snapshot_coverage
    FOR EACH ROW EXECUTE FUNCTION history.guard_snapshot();
CREATE TRIGGER immutable_table BEFORE TRUNCATE ON history.snapshot_coverage
    FOR EACH STATEMENT EXECUTE FUNCTION history.guard_snapshot();
