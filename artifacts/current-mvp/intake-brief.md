# Intake Brief

## Verified Facts

- Clara operates a Brazil Accounts Payable module connected to Clara Conta ([Clara Contas a Pagar](https://www.clara.com/pt-br/produtos/contas-a-pagar)).
- Public Clara docs detail payment creation, approvals, and statuses ([Clara Payment Guide](https://ajuda.clara.com/hc/pt-br/articles/42531424668307-Como-fa%C3%A7o-um-pagamento-pela-Clara)). Clara Conta charges R$ 0 boleto/Pix transfer fees ([Clara Conta Digital](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara)); platform subscription pricing stays separate.
- Repository guardrails in `.omp/AGENTS.md` mandate integer centavos (`BRL`), `America/Sao_Paulo` timestamps, `provider_calendar.csv` cut-offs, idempotency, feature flags, and immutable logs.

### Approved Mock Scope (Stakeholder Decisions)

- Model 1 company workspace on Clara Conta with `operator`, `approver`, and `admin` roles. Use English web labels and defer mobile.
- Keep `company_id` for the 7 future CSV exports covering 40 selected companies. Evaluate that business cohort over 90 days.
- **P0 weekly boleto batch payment run**: Collect the week's `boleto de cobrança` bills. Dispatch the approved batch once for the updated total and show a result for each boleto.
- Retain typed and uploaded boletos, immediate and scheduled. Reject Pix and 48-digit utility bills everywhere.
- Apply `none` or `one_approver` and 5-digit OTP. Forbid self-approval.
- Default all flags to deny. `ap_payment_execution_enabled` controls batch and individual execution. `ap_scheduled_payments_enabled` controls scheduling. Retain `ap_pix_rail_enabled` for historical analysis and denial tests only.
- Mock the outside boleto registry, calendar, and OTP locally. The registry returns the updated amount for a payment date, refuses the request, or fails.

### Outside Boleto Registry & Batch Recovery

| Mock request | Input and result |
| --- | --- |
| `POST /mock-registry/boletos/quote` | Send the boleto and payment date. Quote principal alone through the first provider business day on or after the printed due date. For later settlement, add one fine and interest for all calendar days since the printed date (REQ-006). Return a refusal or failure if the registry cannot quote. |
| `POST /mock-registry/boletos/pay` | Send the boleto, payment date, approved amount and per-boleto idempotency key. Return the payment result or error for that boleto. |
| `GET /mock-registry/boletos/status/{idempotency_key}` | Look up the original payment result by key. Resolve uncertain outcomes before retrying. |

- Simulate refusals deterministically: `ALREADY_PAID_ELSEWHERE`, `EXPIRED_OR_CANCELED_BOLETO`, `INVALID_PAYEE_DATA`, `AMOUNT_CHANGED`.
- Inject `REGISTRY_TIMEOUT` and `PROVIDER_INTERNAL_ERROR` for individual boletos to exercise partial failures.
- Record each batch in `payment_batches`. Enforce batch and per-boleto idempotency. Place all `HOLD`s atomically before dispatch.
- Append immutable `reconciliation_logs` with `batch_id` for each batch item attempt. Never repay a `PAID` boleto.
- Report `SETTLED`, `PARTIALLY_SETTLED`, or `FAILED` from final per-boleto results.

## Stakeholder Claims

- STAKEHOLDER CLAIM: Finance teams juggle fragmented bank portals, spreadsheets, and ad-hoc approvals for supplier bills.
- STAKEHOLDER CLAIM: Building a local mock of Current MVP accelerates pilot diagnostics before engineering builds Wave 2 features.
- STAKEHOLDER CLAIM: Future pilot exports will include 7 CSV files covering 40 companies and 90 Portuguese support notes (`requests.csv`).
- STAKEHOLDER CLAIM: Forthcoming CSV exports will contain fields for DDA sources, mobile entry, external bank payments, and 2-approver policies.

## Assumptions & Evidence Gaps

- EVIDENCE GAP: Observed 90-day pilot bill TPV awaits `bills.csv`. Include unique bills with `bills.due_date` in the pilot window.
- ASSUMPTION: Clara Conta pays 20% of CDI ([Clara Conta Digital](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara)) and retains an 8.0% annual net spread.
- EVIDENCE GAP: Historical pilot configuration and baseline `clara_payables_share_of_wallet_pct` remain unknown until CSV exports arrive in `./data/`.
- EVIDENCE GAP: Exact CSV column names, key formats, historical attempt semantics, and rejection code enums remain unverified.
- EVIDENCE GAP: Observed first-attempt settlement success rate and qualitative pilot blockers await `payments.csv` and `requests.csv`.
- EVIDENCE GAP: Treasury net spread, CIP/Pix clearing fees, and support handling costs await Finance and Operations evidence.

## Contradictions

- **Rail boundary**: Only `boleto de cobrança` is payable in the single-company workspace. Reject Pix and utilities at individual and batch ingestion and execution regardless of flags.
- **Resolved — Provisional CSV columns vs. Current MVP UI**: Stakeholder notes describe `DDA`, `mobile`, and `two_approvers` in future CSVs. Current MVP UI covers web, typed/upload entry, and 0 or 1 approver. The provisional relational model retains those fields read-only.
- **Resolved — Full commercial pack vs. concise memo rule**: `.omp/AGENTS.md` favors concise business-case memos. Stakeholder explicitly requested a full commercial documentation pack for Current MVP with clear `EVIDENCE GAP:` markers.

## Blocking Questions (One-Way Doors)

- **Reversible Decisions (`TWO-WAY DOOR` — Closed for Mock)**:
  - Swappable local mocks for boleto quotes and settlement, provider calendar, and 5-digit OTP.
  - English UI copy and provisional 7-CSV adapter schema for local simulation.
- **Open Live-Execution Gates (`ONE-WAY DOOR` — Required Before Any Live Money Movement)**:
  - **External Vendor Contracts**: Finance and Legal must approve CIP SLAs, clearing fees, and settlement liability before live disbursements.
  - **Treasury Float & Attribution Verification**: Treasury must verify net CDI spread and incremental AP float balances before approving live pilot economics.
  - **Production Reconciliation & Ledger Sign-Off**: Risk and Accounting must approve production debit, reversal, and crash-recovery procedures before enabling live funds.

## Stage Diagnosis

- **Current Stage**: Define transitioning into Deliver for the reversible Current MVP web mock (`bet_size: new_product_or_major_bet`; `commercial_bet: true`).
- **Readiness Status**: Scope contradictions and reversible mock design choices are closed. Live-money `ONE-WAY DOOR` gates stay open and block production execution.
- **Discovery Dependency**: Pilot CSVs will calibrate observable adoption metrics. Finance, Treasury, and Engineering must separately validate live unit economics.

## Recommended Artifacts & Next Steps

1. Complete Stage 1 baseline documents under `artifacts/current-mvp/`: `intake-brief.md`, `opportunity-assessment.md`, `pnl-model.md`, and `prd.md`.
2. Pass automated writing, grounding, contract, and P&L arithmetic validation across all 4 Stage 1 documents.
3. Complete 1 independent quality review across all Stage 1 documents and resolve every critical and warning finding.
4. Obtain written Product Owner sign-off on Stage 1 documents and frozen canonical requirements, flags, events, and metrics.
5. Produce 3 downstream delivery documents in parallel: `task-breakdown.md`, `instrumentation-spec.md`, and `launch-plan.md`.
6. Pass cross-document traceability, flag, event, and money-metric alignment checks plus 1 final independent review.

## Action Items & Owners

| Action | Owner | Milestone | Exit Criterion |
| --- | --- | --- | --- |
| Finalize Stage 1 pack (`intake-brief`, `opportunity-assessment`, `pnl-model`, `prd`) | Product Lead | Pre-Approval Gate | Zero critical or warning validation, P&L, or independent review findings |
| Approve Stage 1 scope, frozen canonical IDs, and mock boundaries | Product Owner | Stage 1 Sign-Off | Written approval authorizing downstream delivery documentation |
| Produce `task-breakdown.md`, `instrumentation-spec.md`, and `launch-plan.md` | Delivery Team | Stage 2 Pack Gate | 100% requirement traceability and zero cross-document flag or event drift |
| Ingest 7 pilot CSV exports into `./data/` and measure baselines | Data + Product Lead | Post-CSV Delivery | Verified pilot TPV, wallet share, rejection rates, and request themes |
| Approve live P&L, vendor liability, ledger invariants, reversals, and recovery | Finance + Treasury + Legal + Risk + Accounting + Eng | Pre-Live Money Gate | Signed live P&L, vendor SLA/liability contracts, and production ledger/reconciliation sign-off |

*Last Updated: 2026-12-23*
