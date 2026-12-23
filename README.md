# clara-payables

Local demo of one Clara Conta workspace and a separate historical CSV importer.
There is no payment execution or access to live funds. The seeded calendar,
business hours and cutoffs are synthetic examples in `America/Sao_Paulo`, not
provider figures.

## Start the demo

Use `uv`, Python 3.12 and a running local PostgreSQL 16 server. From the project
root, create a new database dedicated to the demo, then initialize and serve it:

```sh
uv sync --python 3.12
createdb clara_payables
export DATABASE_URL=postgresql:///clara_payables
uv run python -m payables init
uv run python -m payables serve --port 8000
```

Open [Login](http://127.0.0.1:8000/login) and select an Atlas Comércio role
to fill in the email and local demo password (`clara-demo`). You can edit both
fields before submitting the form to sign in.

| Role | Email |
| --- | --- |
| operator | `operator@clara.test` |
| approver | `approver@clara.test` |
| admin | `admin@clara.test` |

## Import history (optional)

After `init`, run `uv run python -m payables import-history DIRECTORY` with
`DATABASE_URL` still set. Replace `DIRECTORY` with the folder containing
`companies.csv`, `invoices.csv`, `installments.csv`, `bills.csv`, `payments.csv`,
`provider_calendar.csv` and `requests.csv`. See [the column contract](payables/history.py)
for headers. Use integer BRL centavos for money fields (`100` means R$ 1,00).

Include all parent records in the same seven-file import. Exact matches to stored
records count as accepted. Missing, rejected or conflicting parents put their
descendants in quarantine without changing previously stored data.
An embedded NUL byte aborts the whole snapshot: PostgreSQL cannot store it in
text or quarantine JSON. Correct the source file before retrying.

The importer keeps read-only snapshots separate from the workspace, quarantines
invalid rows such as unknown enum values, and reports row counts and centavos
for reconciliation. Imports grant no login access and create no operational
payments. Never commit real credentials or pilot data.

## Checks

Put the PostgreSQL 16 `postgres` binary on `PATH` for the tests.

```sh
uv run pytest -q
./scripts/verify.sh --changed
```