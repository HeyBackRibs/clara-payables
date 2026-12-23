# Opportunity Assessment

## Problem & Value Proposition

- STAKEHOLDER CLAIM: Brazilian SMB finance teams manage supplier bills across disconnected bank portals, spreadsheets, and ad-hoc chat approvals.
- ASSUMPTION: Manual barcode entry causes typing errors, missed due dates, late fines, and reconciliation delays (`EVIDENCE GAP:` await pilot telemetry).
- ASSUMPTION: Companies lack one audit trail linking invoices, installments, bills, approvals, and Clara Conta debits.
- **Value Proposition**: Clara Accounts Payable centralizes bill capture, single-approver control, and `boleto de cobrança` settlement from Clara Conta.
- Selected pilot partners also access feature-flagged Pix supplier transfers inside the same approval and ledger workflow.
- **Mock Objective**: Reproducing Current MVP establishes a deterministic web baseline before engineering builds Wave 2 pilot improvements.

## Target Market & User Segment

- **Primary Pilot Cohort**: 40 Brazilian companies selected for the pilot (source: stakeholder brief). Active Clara Conta status remains `EVIDENCE GAP:` until `companies.csv` arrives.
- **Primary User Personas**:
  - **Finance Operator**: Uploads or types supplier bills, chooses immediate or scheduled dates, and tracks payment status on web.
  - **Finance Approver**: Reviews pending payments, inspects payee details and quotes, and executes single-layer approval with 5-digit OTP.
  - **Company Admin**: Configures company approval policy (`none` or `one_approver`) and monitors Clara Conta balance.
- **Segment Validation Plan**: Analyze forthcoming `companies.csv`, `bills.csv`, `payments.csv`, and `requests.csv`. Measure segment mix, external bank-file share, overdue rates, and top blockers.
- **Explicitly Out of Scope for Current MVP**:
  - 48-digit utility bills (`utility_bill`), strictly rejected at live ingestion and execution.
  - Multi-layer approvals (2–5 tiers), DDA UI, email agent, weekly batches, batch Pix, TED, and mobile UI.

## Opportunity Size & Impact

- **Pilot Cohort Size**: 40 selected companies (source: stakeholder brief).
- **Addressable Volume Funnel (12-Month Pilot Cohort)**:
  - **Total Supplier Obligations**: `EVIDENCE GAP:` unobservable unless pilot companies share external ERP data.
  - **Observed Known Bill TPV (`bills.csv`)**: ASSUMPTION: R$ 500,000 monthly per company totals R$ 240,000,000 yearly across 40 companies (`EVIDENCE GAP:`).
  - **Eligible-Rail Bill TPV**: Excludes 48-digit utility bills and non-allowlisted Pix (`EVIDENCE GAP:` rail mix pending `bills.csv`).
  - **Capturable Pilot TPV (Base)**: ASSUMPTION: 35.0% `clara_payables_share_of_wallet_pct` settles R$ 84,000,000 annual principal TPV across 28,000 payments (`TARGET:`).
- **Strategic Platform Impact**: Holding supplier prefunding balances in Clara Conta expands digital account deposits (`ASSUMPTION:` incremental attribution requires Treasury validation).

## Success Metrics & Revenue Strategy

- **North Star Metric (12-Month Horizon)**: `clara_payables_share_of_wallet_pct` = `(SUM(principal_centavos of unique PAID bills via Clara Conta, excluding REVERSED) / SUM(principal_centavos of unique known supplier bills across 40 companies)) * 100`.
  - Report Total Observed Share (including external settlements) alongside Eligible-Rail Share (excluding utility bills and disabled Pix).
  - Baseline: EVIDENCE GAP: pending `bills.csv` and `payments.csv`. Base target: TARGET: 35.0% (Downside 15.0%, Upside 55.0%, `ASSUMPTION:`).
- **Leading Input Metrics (Canonical Set — Matching `prd.md`)**:
  - `weekly_active_paying_companies`: TARGET: >= 32 of 40 companies settle >= 1 bill per week.
  - `bill_upload_to_submission_conversion_pct`: TARGET: >= 80.0% of started drafts reach submitted status.
  - `median_approval_turnaround_hours`: TARGET: <= 4.0 hours from submission to final approval.
- **Guardrail Metrics (Canonical Set — Matching `prd.md`)**:
  - `first_attempt_settlement_success_rate_pct`: TARGET: >= 95.0% of eligible first execution attempts (excluding user-canceled drafts and `ALREADY_PAID_ELSEWHERE`) settle `PAID`.
  - `duplicate_payout_count`: TARGET: 0 duplicate payouts across retries, timeouts, and concurrent clicks.
  - `utility_bill_leakage_count`: TARGET: 0 accepted 48-digit utility bills at ingestion and execution.
  - `cutoff_rollover_accuracy_pct`: TARGET: 100% exact next-business-day rollover in `America/Sao_Paulo`.
- **Revenue Strategy**:
  - Clara Conta charges R$ 0 direct fees for boletos and Pix ([Clara Conta Digital](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara)).
  - Direct revenue relies on incremental AP float yield (`ASSUMPTION:` 8.0% net spread above 20% CDI). `EVIDENCE GAP:` confirm with Treasury.
  - Corporate card retention benefits stay excluded from base financial viability gates.

## Competitive Landscape & Alternatives

- **Traditional Bank Portals**: Companies paying by bank file (`pays_by_file_other_bank`) use incumbent portals (`EVIDENCE GAP:` bank mix). `ASSUMPTION:` high switching friction persists.
- **Digital PJ Banks (for example, Cora)**: Document configurable payment and Pix approval policies ([Cora Approval Policy](https://www.cora.com.br/blog/politica-interna-acesso-conta-pj/)). Other digital-bank parity remains `EVIDENCE GAP:`.
- **Integrated ERP Accounts (for example, Omie Cash)**: Document native boleto, utility, and tax settlement ([Omie Cash](https://ajuda.omie.com.br/pt-BR/articles/4302064-pagamentos-com-omie-cash-conta-completa-boletos-contas-ou-tributos)). Other ERP parity remains `EVIDENCE GAP:`.
- **Status Quo (Do Nothing)**: STAKEHOLDER CLAIM: Teams keep using existing bank portals and spreadsheets. Migrating supplier payment workflows carries operational risk.

## Differentiator (Why Us)

- Clara serves over 45,000 companies across corporate cards and expense management ([Clara Brasil](https://www.clara.com/pt-br)).
- HYPOTHESIS (`ASSUMPTION:`): Clara card customers activate Clara AP with lower onboarding friction because login, KYC, and accounting already exist.
- `EVIDENCE GAP:` Pilot CSVs measure activation within the 40 selected companies only; full card-to-AP conversion requires a non-pilot denominator.
- Aligning the Current MVP mock to the provisional 7-CSV contract lets Product quantify paid-elsewhere collisions (`paid_from = other_bank`) immediately when telemetry lands.

## Market Window (Why Now)

- Clara launched Accounts Payable to 40 pilot customers and needs a verified mock environment before CSV diagnostics begin.
- HYPOTHESIS (`ASSUMPTION:`): Companies paying by file elsewhere (`pays_by_file_other_bank`) risk reverting if friction persists. `EVIDENCE GAP:` confirm via `payments.csv` and `requests.csv`.
- Enforcing centavo precision, idempotency, and cut-off invariants before Wave 2 prevents expensive financial incidents during pilot expansion.

## Go-to-Market Strategy

- **Mock Rollout**: Gate simulated execution with 3 default-deny flags (`ap_payment_execution_enabled`, `ap_pix_rail_enabled`, `ap_scheduled_payments_enabled`). Progress across 0, 5, 20, and 40 mock companies (`prd.md`).
- **Live Onboarding (Post ONE-WAY DOOR)**: Customer Happiness guides admins to set `none` or `one_approver`, fund Clara Conta, and pay one boleto.
- **Feedback Capture**: Sales and Customer Happiness log structured pilot friction in `requests.csv` to prioritize Wave 2 features.

## Critical Success Factors & 4 Big Risks

| Risk Category | Specific Risk | Owner | Validation Method & Pass/Fail Threshold | Timing & Decision Consequence |
| --- | --- | --- | --- | --- |
| **Value Risk** | Customers stay on bank files, keeping `clara_payables_share_of_wallet_pct` below breakeven. | Product Lead | Measure Total Observed Share (pass >= 32.15% Base) and report Eligible-Rail Share separately alongside `requests.csv` blockers. | Post-CSV Discovery; < 32.15% fails financial gate (fixable blockers route to Wave 2 discovery, not GA). |
| **Usability Risk** | Operators or approvers misread cut-off rollovers, overdue quotes, OTP codes, or utility-bill rejections. | Product Design | Run moderated web mock tests with 8 operators and 4 approvers; pass >= 90% unassisted completion and 0 wrong-date approvals. | Before Stage 1 Canary; fail blocks pilot onboarding until UX copy and flows pass. |
| **Feasibility Risk** | Concurrent clicks, registry timeouts, quote drift, or float math cause duplicate debits or ledger deltas. | Engineering Lead | Run deterministic failure-injection tests (concurrency, lost response, cutoff, crash recovery); pass = 0 duplicate debits and 0 centavo ledger delta. | Stage 0 Local Gate; any failure blocks Stage 1 flag enablement. |
| **Business Viability Risk** | Incremental float falls below 94.29% attribution or 14.15 days, or unit COGS exceeds R$ 3.57. | Finance + Treasury | Recompute `pnl-model.md` with Treasury net spread, observed float days, incremental attribution, and vendor fees; pass = nonnegative 12m Net Contribution. | Pre-Live Money & Pre-GA Gate; negative contribution blocks live scale until pricing or COGS improves. |

## Go / Discover / No-Go Recommendation

- **Verdict**: **GO (Local Current MVP Web Mock & Pilot Discovery Only) — HOLD LIVE EXECUTION & GA SCALE**.
- **Conditions Required Before Live Money Movement or Scale Beyond 40 Companies**:
  - Complete all open `ONE-WAY DOOR` gates in `intake-brief.md` (CIP/Pix contracts, settlement liability, Treasury spread, production reconciliation sign-off).
  - Pass all 4 Big Risk validation gates with 0 duplicate payouts, 0 utility-bill leakages, and >= 95.0% first-attempt settlement success.
  - Confirm nonnegative incremental Net Contribution under observed CSV volume and Treasury inputs. Require >= 14.15 float days, >= 94.29% attribution, and <= R$ 3.57 unit COGS.

## Assumptions & Evidence Gaps

- ASSUMPTION: Pilot companies average R$ 500,000 monthly supplier bills and 15 days of incremental AP prefunding balances.
- ASSUMPTION: Existing Clara card customers prefer managing supplier payments inside Clara Conta over Omie Cash or Cora PJ.
- EVIDENCE GAP: Verified pilot segmentation, eligible-rail TPV, external payment share, and request themes await the 7 CSV exports.
- EVIDENCE GAP: Incremental AP float attribution, net CDI spread, and vendor fees await Treasury and Finance confirmation.
- EVIDENCE GAP: Moderated operator/approver usability test scores and deterministic concurrency recovery results await mock implementation.

*Decided: 2026-12-23*
