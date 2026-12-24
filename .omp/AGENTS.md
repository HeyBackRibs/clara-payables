# Clara Conta — Payables Business Case

## Scope & Domain Invariants
- Build an end-to-end payment run app for one company on Clara Conta: weekly boletos -> approved batch -> goes out once -> exact updated amount -> per-boleto result.
- **Strict rail filter:** ONLY `boleto de cobrança`. Explicitly reject `utility bill` and `Pix` at ingestion and execution boundaries.
- **Money arithmetic:** Represent all monetary values as integer minor units (centavos) or exact `Decimal`. NEVER use IEEE-754 `float` / `parseFloat` for amounts, fines, interest, or totals.
- **Timezone & cut-off:** Use explicit `America/Sao_Paulo` timezone everywhere. Business days and boleto cut-off times MUST come from `provider_calendar.csv` (never naive local clock).
- **Idempotency & partial failures:** Every boleto payment and batch execution must be idempotent so retries or partial failures from the mocked boleto registry NEVER double-pay a boleto.
- **External boleto registry (mocked):** Returns updated amount (principal + fine + daily interest) for a given payment date and deterministically supports refusals, timeouts, and partial batch failures.

## Production Guardrails
- **Tests:** Every code path that moves money must have deterministic tests with real behavioral assertions (exact centavos, cut-off rollover, refusal/retry idempotency, utility/Pix rejection). Never write tautological or permissive tests.
- **Feature flag:** Gate batch payment execution behind an explicit feature flag with safe rollback semantics.
- **Reconciliation log:** Append an immutable log entry for every payment attempt (batch id, boleto id, idempotency key, registry quote, status, rejection code, timestamps) so every movement can be reconciled.
- **Ponytail:** Keep Ponytail in `lite` (or `off` inside payment core). Never trim financial edge-case tests, idempotency guards, or reconciliation logs.

## Before requesting payment review
- **TASK-007 is blocked** until PostgreSQL enforces the [ledger evidence prerequisite](../artifacts/current-mvp/task-breakdown.md#definition-of-ready--done) and its real-database regressions pass on `main`. A test-only diagnostic is not enforcement. Do not implement payment execution before this gate and Engineering Lead sign-off.
- For each changed transition, use the [engineering contract](../docs/engineering/current-mvp-design.md). Exercise the allowed edge, a forbidden edge, an identical retry after a lost response, and a changed payload or actor. Assert persisted state, exact ledger delta and event/receipt counts, including evidence on denial.
- Where operations compete, use independent PostgreSQL sessions and bounded synchronization, not sleeps. Test a hold, revocation, expiry or cutoff **between** review and confirmation. For mixed results, keep the paid sibling intact, release only definitive failures, and retain the unknown member's claim and hold until original-key reconciliation.
- Check existing SQL constraints/triggers, Flask `before_request`, service guards and tests before adding another safeguard. Cite the enforcing path and regression in the PR; distinguish schema guarantees from application checks. Update `.headgate.yml` context if a cited guarantee changes.
- **Batch follow-up fixes.** Fix all blockers from a round together, test locally and request one review on the new head. After the first round without blockers, allow at most one optional follow-up batch per PR. Defer further polish. Always fix correctness issues and review every changed head. Use `/headgate replay` for status refreshes. See [Operate](../scripts/mac-runner/README.md#operate).
- Run the affected test modules plus `./scripts/verify.sh --changed`. Mark a small, representative regression `preflight` when a new failure class needs fast feedback. CI runs the full suite; preflight is not launch qualification.

## Workflow & Deliverables Hygiene
- **Commits:** Make small, atomic commits from the start. NEVER squash, amend, or rebase away real model mistakes; preserve a clean traceable commit showing a real model error and its fix.
- **AI session history:** Always launch OMP via `./scripts/omp-build.sh` or `./scripts/omp-live.sh` so transcripts stay inside `./.omp-sessions/`. Before submission, run `./scripts/omp-export-sessions.sh` to generate browsable HTML transcripts in `./docs/ai-sessions/`.
- **Data analysis & one-pager:** Analyze CSVs in `./data/` with reproducible Python scripts (exact figures, no hand-waving). Use `dexter` in Fast Path only (`exec-one-pager`, `check-pnl`, rollout/rollback checklist).
- **Verification:** Keep `./scripts/verify.sh --changed` fast (< 5s) so it runs smoothly both during build and during the 15-minute live session.
