from datetime import UTC, date, datetime

import pytest
from psycopg import errors

from payables.calendar import resolve
from payables.db import connect
from payables.safety_checks import checks
from payables.seed import seed

CUTOFF = datetime(2026, 12, 24, 20, tzinfo=UTC)
MONDAY = date(2026, 12, 28)


def _quote(db, audit_id, at, effective):
    db.execute(
        """INSERT INTO boundary_audit_logs
           (audit_id,company_id,boundary,decided_at_sp,rail_classification,accepted,action,
            requested_date,effective_settlement_date,calendar_version,rejection_code)
           VALUES (%s,'clara-demo','validation',%s,'boleto',%s,'quote','2026-12-24',%s,%s,%s)""",
        (
            audit_id,
            at,
            effective is not None,
            effective,
            "v" if effective else None,
            None if effective else "CALENDAR_UNAVAILABLE",
        ),
    )


def test_cutoff_edit_neither_invalidates_correct_quotes_nor_excuses_errors(db):
    seed(db)
    db.execute("SET TIME ZONE 'UTC'")
    _quote(db, "at-cutoff", CUTOFF, CUTOFF.date())
    wrong_at = CUTOFF.replace(hour=19, minute=59)
    _quote(db, "wrong", wrong_at, MONDAY)
    db.execute("""UPDATE provider_calendar SET boleto_cutoff_time='16:00'
                  WHERE business_date='2026-12-24'""")
    _quote(db, "after-edit", CUTOFF, MONDAY)
    assert dict(db.execute("SELECT audit_id,expected_date FROM safety_calendar")) == {
        "at-cutoff": CUTOFF.date(),
        "wrong": CUTOFF.date(),
        "after-edit": MONDAY,
    }
    result = checks(db, CUTOFF)
    assert result["breaches"] == {"cutoff": wrong_at}
    assert result["cutoff_rollover_accuracy_pct"] == "66.67"


def test_calendar_gap_and_repair_preserve_prior_rollover_and_refusal(db):
    seed(db)
    late = CUTOFF.replace(microsecond=1)
    _quote(db, "before", late, MONDAY)
    missing = db.execute(
        "DELETE FROM provider_calendar WHERE business_date='2026-12-26' RETURNING *"
    ).fetchone()
    assert not checks(db, late)["breaches"]
    _quote(db, "refused", late, None)
    db.execute("INSERT INTO provider_calendar VALUES (%s,%s,%s,%s,%s,%s)", missing)
    _quote(db, "repaired", late, MONDAY)
    assert dict(db.execute("SELECT audit_id,expected_date FROM safety_calendar")) == {
        "before": MONDAY,
        "refused": None,
        "repaired": MONDAY,
    }
    result = checks(db, late)
    assert not result["breaches"]
    assert result["cutoff_rollover_accuracy_pct"] == "100.00"


def test_calendar_cannot_change_between_resolution_and_audit(db):
    seed(db)
    db.commit()
    with connect() as writer:
        effective, _ = resolve(db, CUTOFF.date(), CUTOFF)
        with pytest.raises(errors.LockNotAvailable), writer.transaction():
            writer.execute("LOCK TABLE provider_calendar IN ROW EXCLUSIVE MODE NOWAIT")
        _quote(db, "resolved", CUTOFF, effective)
        db.commit()
        writer.execute("LOCK TABLE provider_calendar IN ROW EXCLUSIVE MODE NOWAIT")
        db.execute("SET TRANSACTION READ ONLY")
        db.execute("SET LOCAL lock_timeout='1s'")
        assert resolve(db, CUTOFF.date(), CUTOFF)[0] == effective
