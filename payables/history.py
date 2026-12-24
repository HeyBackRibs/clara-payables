import csv
import re
from collections.abc import Iterator
from datetime import date, datetime, time
from pathlib import Path

from psycopg import Connection, DataError, IntegrityError, sql
from psycopg.types.json import Jsonb

from payables import pilot_csv
from payables.calendar import SP

# Key columns first; only these fixed names ever reach SQL identifiers.
_COLUMNS = {
    "companies": "company_id document_cnpj segment size user_count approval_rule pays_by_file_other_bank",
    "invoices": "company_id invoice_id payee_document payee_name invoice_number issue_date total_centavos",
    "installments": "company_id installment_id invoice_id installment_number due_date amount_centavos",
    "bills": (
        "company_id bill_id installment_id type source payment_code due_date amount_centavos "
        "fine_centavos daily_interest_centavos payee_document"
    ),
    "payments": (
        "company_id payment_id bill_id attempted_at_sp amount_centavos rail paid_from "
        "entry_channel is_scheduled status rejection_code settled_at_sp"
    ),
    "provider_calendar": (
        "business_date is_business_day boleto_cutoff_time timezone business_open_time business_close_time"
    ),
    "requests": "company_id request_id source_team created_at_sp note_pt_br",
}
_OPTIONAL_HEADERS = {"business_open_time", "business_close_time"}


def _csv_lines(file: Iterator[str]) -> Iterator[str]:
    # PostgreSQL cannot store NUL in text or in the raw JSONB quarantine payload.
    for line in file:
        if "\x00" in line:
            raise csv.Error("embedded NUL")
        yield line


def _centavos(value: str | None, source: str, number: int, column: str) -> int:
    if column.endswith("_brl"):
        if not value or not re.fullmatch(r"[0-9]+\.[0-9]{2}", value):
            raise ValueError(f"{source}.csv row {number}: invalid {column}")
        value = value.replace(".", "")
    if value and re.fullmatch(r"[0-9]+", value):
        digits = value.lstrip("0") or "0"
        if len(digits) <= 19 and (amount := int(digits)) < 2**63:
            return amount
    raise ValueError(f"{source}.csv row {number}: invalid {column}")


def _parse(column: str, value: str | None, pilot: bool) -> object:
    if not value or not value.strip():
        if not pilot and column in {"entry_channel", "is_scheduled"}:
            raise ValueError
        if pilot and column == "pix_available":
            raise ValueError
        return None
    if column == "paid_from" and value.lower() == "clara":
        return "clara_conta"
    if column == "source" and value.lower() == "dda":
        return "dda"
    if column in {"type", "rail"} and value.lower() == "pix":
        return "pix"
    if column in {
        "is_business_day",
        "is_scheduled",
        "pays_by_file_other_bank",
        "pix_available",
    }:
        if pilot:
            if value not in {"yes", "no"}:
                raise ValueError
            return value == "yes"
        if value.lower() not in {"true", "false", "1", "0"}:
            raise ValueError
        return value.lower() in {"true", "1"}
    if column in {"user_count", "installment_number", "installments"}:
        if not re.fullmatch(r"[0-9]+", value):
            raise ValueError
        return int(value)
    if column.endswith("_date"):
        return date.fromisoformat(value)
    if column.endswith("_at_sp") and not pilot:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            raise ValueError
        return timestamp
    if column.endswith("_time"):
        local_time = time.fromisoformat(value)
        if local_time.tzinfo is not None:
            raise ValueError
        return local_time
    return pilot_csv.parse(column, value) if pilot else value


_Parents = dict[str, set[tuple[object, ...]]]


def _parents_accepted(
    source: str, values: tuple[object, ...], parents: _Parents
) -> bool:
    if (
        source in {"invoices", "bills", "requests"}
        and values[:1] not in parents["companies"]
    ):
        return False
    # Composite references use the third column for the parent ID within the company.
    if source == "installments":
        return (values[0], values[2]) in parents["invoices"]
    if source == "bills" and values[2] is not None:
        return (values[0], values[2]) in parents["installments"]
    if source == "payments":
        return (values[0], values[2]) in parents["bills"]
    return True


def _load(
    conn: Connection,
    source: str,
    reader: csv.DictReader,
    parents: _Parents,
    invoice_owners: dict[str, str | None],
) -> dict[str, int]:
    columns = _COLUMNS[source].split()
    headers = reader.fieldnames or []
    mapping = pilot_csv.FIELDS[source]
    pilot = set(headers) == set(mapping.values())
    missing = set(columns) - _OPTIONAL_HEADERS - set(headers)
    if (missing and not pilot) or len(set(headers)) != len(headers) or "" in headers:
        raise ValueError(f"{source}.csv: missing or ambiguous headers")
    if pilot:
        columns = list(mapping)
        if source == "installments":
            columns.insert(0, "company_id")

    key_size = 1 if source in {"companies", "provider_calendar"} else 2
    table = sql.Identifier("history", source)
    fields = sql.SQL(", ").join(map(sql.Identifier, columns))
    insert = sql.SQL(
        "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING RETURNING 1"
    ).format(table, fields, sql.SQL(", ").join(sql.Placeholder() for _ in columns))
    lookup = sql.SQL("SELECT {} FROM {} WHERE {}").format(
        fields,
        table,
        sql.SQL(" AND ").join(
            sql.SQL("{} = %s").format(sql.Identifier(key)) for key in columns[:key_size]
        ),
    )
    money = [name for name in columns if name.endswith("_centavos")]
    counts = {
        f"{group}_{unit}": 0
        for group in ("source", "accepted", "quarantined")
        for unit in ("rows", "centavos")
    }
    seen = set()
    ambiguous = set()
    unscoped_installments = set()
    for number, raw in enumerate(reader, start=2):
        row = raw
        if pilot:
            row = {name: raw[header] for name, header in mapping.items()}
            if source == "installments":
                row["company_id"] = invoice_owners.get(row["invoice_id"])
                if not row["company_id"]:
                    unscoped_installments.add(row["installment_id"])
        amounts = {
            name: _centavos(row[name], source, number, mapping[name] if pilot else name)
            for name in money
        }
        amount = amounts.get("amount_centavos", amounts.get("total_centavos", 0))
        reason = None
        try:
            if None in raw or None in raw.values():
                raise ValueError
            values = tuple(
                amounts[name] if name in amounts else _parse(name, row.get(name), pilot)
                for name in columns
            )
            key = values[:key_size]
            if key in seen:
                reason = "duplicate_key"
                check_parent = source in parents and key not in ambiguous
                if check_parent and conn.execute(lookup, key).fetchone() != values:
                    ambiguous.add(key)
            elif not _parents_accepted(source, values, parents):
                reason = "parent_not_accepted"
            else:
                # Isolate foreign key, enum and required-field failures to this source row.
                with conn.transaction():
                    if (
                        not conn.execute(insert, values).fetchone()
                        and conn.execute(lookup, key).fetchone() != values
                    ):
                        reason = "conflicting_snapshot"
                if reason is None:
                    seen.add(key)
        except ValueError:
            reason = "invalid_value"
        except (IntegrityError, DataError) as error:
            reason = error.diag.constraint_name or error.sqlstate
            if not reason:
                raise

        if reason:
            if source in parents and reason != "duplicate_key":
                # Parent IDs are text and may be known even when another field failed parsing.
                rejected_key = tuple(row[name] for name in columns[:key_size])
                if all(rejected_key) or source == "invoices":
                    ambiguous.add(rejected_key)
            conn.execute(
                """INSERT INTO history.quarantine (source, row_number, reason, amount_centavos, payload, payload_hash)
                   SELECT %s, %s, %s, %s, body, sha256(convert_to(body::text, 'UTF8'))
                   FROM (SELECT %s::jsonb AS body) AS raw ON CONFLICT DO NOTHING""",
                (source, number, reason, amount, Jsonb(raw)),
            )
        for group in ("source", "quarantined" if reason else "accepted"):
            counts[f"{group}_rows"] += 1
            counts[f"{group}_centavos"] += amount
    if source in parents:
        # A later matching replay still counts, but cannot resolve a conflicting input.
        seen.difference_update(ambiguous)
        if source == "invoices":
            # A tenantless installment must not select between two possible owners.
            for company, invoice in seen:
                if invoice in invoice_owners:
                    invoice_owners[invoice] = None
                else:
                    invoice_owners[invoice] = company
            for _, invoice in ambiguous:
                invoice_owners[invoice] = None
        if unscoped_installments:
            seen = {key for key in seen if key[1] not in unscoped_installments}
        parents[source] = seen
    return counts


def history_counts(conn: Connection) -> dict[str, int]:
    return {
        name: conn.execute(
            sql.SQL("SELECT count(*) FROM history.{}").format(sql.Identifier(name))
        ).fetchone()[0]
        for name in _COLUMNS
    }


def import_history(
    conn: Connection, directory: Path, *, through: date | None = None
) -> dict[str, dict[str, int]]:
    # Serialize offline snapshots and start the caller's transaction before any savepoint.
    conn.execute("LOCK TABLE history.companies IN SHARE ROW EXCLUSIVE MODE")
    report = {}
    invoice_owners: dict[str, str | None] = {}
    parents: _Parents = {
        name: set() for name in ("companies", "invoices", "installments", "bills")
    }
    with conn.transaction():
        conn.execute("SET LOCAL history.importing = 'on'")
        for source in _COLUMNS:
            try:
                with (directory / f"{source}.csv").open(
                    encoding="utf-8-sig", newline=""
                ) as file:
                    reader = csv.DictReader(_csv_lines(file), strict=True)
                    report[source] = _load(
                        conn, source, reader, parents, invoice_owners
                    )
            except (OSError, UnicodeError, csv.Error) as error:
                raise ValueError(f"Cannot read {source}.csv") from error
        original = conn.execute(
            "SELECT through_date,row_counts FROM history.snapshot_coverage"
        ).fetchone()
        if original or through is not None:
            if through is not None and through >= datetime.now(SP).date():
                raise ValueError("Coverage must end on a completed São Paulo day")
            counts = {name: rows["accepted_rows"] for name, rows in report.items()}
            clean = (
                counts == history_counts(conn)
                and not conn.execute(
                    "SELECT 1 FROM history.quarantine LIMIT 1"
                ).fetchone()
            )
            if original:
                # Even an import with no date must not append to a sealed snapshot.
                if not clean or original != (through or original[0], counts):
                    raise ValueError(
                        "Use a new database for another reporting snapshot"
                    )
            elif clean:
                conn.execute(
                    "INSERT INTO history.snapshot_coverage (through_date,row_counts) VALUES (%s,%s)",
                    (through, Jsonb(counts)),
                )
        conn.execute("SET LOCAL history.importing = 'off'")
    return report
