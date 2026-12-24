# Opportunity Assessment

## Problem & Value Proposition

- STAKEHOLDER CLAIM: Brazilian SMB finance teams manage supplier bills across disconnected bank portals, spreadsheets, and ad-hoc chat approvals.
- ASSUMPTION: Manual barcode entry causes typing errors, missed due dates, late fines, and reconciliation delays.
- ASSUMPTION: Companies lack one audit trail linking invoices, installments, bills, approvals, and Clara Conta debits.
- **Value Proposition**: A finance team collects the week's `boleto de cobrança` bills and approves one batch on Clara Conta. The batch goes out once for the updated total. Each boleto gets a result, and retries skip `PAID` items.
- **Current MVP (P0)**: Test this weekly run locally in 1 mocked company workspace. Retain individual boleto entry.
- **Outside registry mock**: Request an updated amount for the payment date. Simulate refusals, timeouts, and partial failures so operators can reconcile each boleto.

## Target Market & User Segment

- **Primary Pilot Cohort**: Evaluate 40 selected Brazilian companies over 90 days (source: stakeholder brief). The 7 future CSV exports retain `company_id` for analysis, not web access.
- EVIDENCE GAP: Verify active Clara Conta status with `companies.csv`.
- **Primary User Personas**:
  - **Finance Operator**: Uploads or types supplier bills, chooses immediate or scheduled dates, and tracks payment status on web.
  - **Finance Approver**: Reviews pending payments, inspects payee details and quotes, and executes single-layer approval with 5-digit OTP.
  - **Company Admin**: Configures company approval policy (`none` or `one_approver`) and monitors Clara Conta balance.
- **Segment Validation Plan**: Analyze forthcoming `companies.csv`, `bills.csv`, `payments.csv`, and `requests.csv`. Measure segment mix, external bank-file share, overdue rates, and top blockers.
- **Explicitly Out of Scope for Current MVP**:
  - Reject 48-digit utility bills (`utility_bill`) and Pix at ingestion and execution, individually and in batches.
  - Exclude multi-layer approvals (2–5 tiers), DDA UI, email agent, TED, and mobile UI.

## Opportunity Size & Impact

- EVIDENCE GAP: Observed 90-day pilot bill TPV awaits `bills.csv`. Total supplier obligations outside those records require external ERP data.
- EVIDENCE GAP: Measure historical eligible volume after excluding utilities and Pix without verified due-date entitlement. Verify actual Clara settlements against `payments.csv`.
- ASSUMPTION: Supplier prefunding increases Clara Conta deposits. Treasury must verify incremental balances.
- **Illustrative Base case (`pnl-model.md`)**: R$ 45,000,000 settled over 90 days yields +R$ 85,000 operating contribution. After upfront costs, Net Contribution totals -R$ 15,000. These volumes do not estimate observed demand.
- **Recurring breakeven**: TARGET: >= R$ 8,574,000 settled over 90 days. That requires 2,858 payments at R$ 7.00 gross profit each.
- **Full build recovery**: TARGET: >= R$ 51,429,000 settled over 90 days (17,143 payments under the same assumptions).

## Success Metrics & Revenue Strategy

- **North Star Metric (90-Day Horizon)**: `clara_payables_share_of_wallet_pct` = `(SUM(bills.amount_centavos for 90-day cohort bills PAID via Clara Conta, excluding REVERSED) / SUM(bills.amount_centavos for all unique 90-day cohort bills)) * 100`.
  - Include unique bills across the 40 companies with `bills.due_date` in the 90-day pilot window. Count each bill once across batches and retries.
  - Report Total Observed Share with external settlements in the denominator. Report historical Eligible-Rail Share separately, excluding utilities and Pix without verified due-date entitlement from both sums. Missing entitlement history blocks this view.
- EVIDENCE GAP: Baseline and percentage target await `bills.csv` and `payments.csv`. Use the illustrative settled TPV thresholds above for financial planning.
- **Leading Input Metrics (Canonical Set — Matching `prd.md`)**:
  - `weekly_active_paying_companies`: TARGET: >= 32 of 40 pilot companies settle >= 1 unique bill or batch per week.
  - `bill_upload_to_submission_conversion_pct`: TARGET: >= 80.0% of started drafts reach submitted status.
  - `median_approval_turnaround_hours`: TARGET: <= 8.0 business hours from submission to final approval. Count business time on `provider_calendar` business days in `America/Sao_Paulo`.
- **Guardrail Metrics (Canonical Set — Matching `prd.md`)**:
  - `first_attempt_settlement_success_rate_pct`: TARGET: >= 95.0% of eligible first execution attempts (excluding user-canceled drafts and `ALREADY_PAID_ELSEWHERE`) settle `PAID`.
  - Hold expansion below 95.0% first-attempt success. Roll back below 90.0%.
  - `duplicate_payout_count`: TARGET: 0 duplicate payouts across retries, timeouts, and concurrent clicks.
  - `utility_bill_leakage_count`: TARGET: 0 accepted 48-digit utility bills at ingestion and execution.
  - `cutoff_rollover_accuracy_pct`: TARGET: 100% exact next-business-day rollover in `America/Sao_Paulo`.
- **Revenue Strategy**:
  - Clara Conta charges R$ 0 direct fees for boletos and Pix ([Clara Conta Digital](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara)).
  - ASSUMPTION: Incremental AP float earns an 8.0% annual net spread, or 2.0% over 90 days.
  - Corporate card retention benefits stay excluded from base financial viability gates.

## Competitive Landscape & Alternatives

- ASSUMPTION: Companies paying by bank file (`pays_by_file_other_bank`) face high switching costs at traditional banks.
- **Digital PJ Banks**: Cora documents configurable payment and Pix approval policies ([Cora Approval Policy](https://www.cora.com.br/blog/politica-interna-acesso-conta-pj/)).
- **Integrated ERP Accounts**: Omie Cash documents native boleto, utility, and tax settlement ([Omie Cash](https://ajuda.omie.com.br/pt-BR/articles/4302064-pagamentos-com-omie-cash-conta-completa-boletos-contas-ou-tributos)).
- EVIDENCE GAP: Verify pilot bank mix and broader competitor coverage.
- **Status Quo (Do Nothing)**: STAKEHOLDER CLAIM: Teams keep using existing bank portals and spreadsheets. Migrating supplier payment workflows carries operational risk.

## Differentiator (Why Us)

- Clara serves over 45,000 companies across corporate cards and expense management ([Clara Brasil](https://www.clara.com/pt-br)).
- ASSUMPTION: Existing login, KYC, and accounting records reduce onboarding friction for Clara card customers.
- EVIDENCE GAP: Pilot CSVs measure activation within the 40 selected companies only. Full card-to-AP conversion requires a non-pilot denominator.
- Aligning the Current MVP mock to the provisional 7-CSV contract lets Product quantify paid-elsewhere collisions (`paid_from = other_bank`) immediately when telemetry lands.

## Market Window (Why Now)

- The local mock lets Product test weekly payment failures before the 40-company exports arrive.
- ASSUMPTION: Companies paying by file elsewhere risk reverting if friction persists. Test this with `payments.csv` and `requests.csv`.
- Enforcing centavo precision, idempotency, and cut-off invariants before Wave 2 prevents expensive financial incidents during pilot expansion.

## Go-to-Market Strategy

- **Mock Rollout**: Exercise 1 local company with default-deny execution and scheduling flags. `ap_payment_execution_enabled` stops batch and individual execution when off. `ap_pix_rail_enabled` is historical only; test denial even when true. `ap_scheduled_payments_enabled` controls scheduling.
- **Conditional Live Pilot**: After `ONE-WAY DOOR` sign-off, progress from 0 to 5, 20, then 40 companies. Check guardrails before each expansion.
- **Live Onboarding**: Customer Happiness guides admins through approval policy, funding, and the first weekly boleto batch.
- **Feedback Capture**: Sales and Customer Happiness log structured pilot friction in `requests.csv` to prioritize Wave 2 features.

## Critical Success Factors & 4 Big Risks

| Risk Category | Specific Risk | Owner | Validation Method & Pass/Fail Threshold | Timing & Decision Consequence |
| --- | --- | --- | --- | --- |
| **Value Risk** | Bank files retain most payments. | Product Lead | Measure both wallet shares and compare 90-day settled TPV with the Base recurring threshold of R$ 8,574,000. | After CSV delivery, investigate shortfalls through `requests.csv` before expansion. |
| **Usability Risk** | Operators or approvers misread cut-off rollovers, overdue quotes, OTP codes, or utility-bill rejections. | Product Design | Run moderated web mock tests with 8 operators and 4 approvers; pass >= 90% unassisted completion and 0 wrong-date approvals. | Before Stage 1 Canary; fail blocks pilot onboarding until UX copy and flows pass. |
| **Feasibility Risk** | Concurrent clicks, registry timeouts, quote drift, or float math cause duplicate debits or ledger deltas. | Engineering Lead | Run deterministic failure-injection tests (concurrency, lost response, cutoff, crash recovery); pass = 0 duplicate debits and 0 centavo ledger delta. | Stage 0 Local Gate; any failure blocks Stage 1 flag enablement. |
| **Business Viability Risk** | Float revenue fails to cover costs. | Finance + Treasury | Recompute `pnl-model.md` with observed volume, float days, attribution, spread, and vendor fees. Test operating contribution and full 90-day Net Contribution separately. | Before live approval, flag operating losses. Hold scale if 90-day Net Contribution stays negative. |

## Go / Discover / No-Go Recommendation

- **Verdict**: **GO (Local Current MVP Web Mock & Pilot Discovery Only) — HOLD LIVE EXECUTION & GA SCALE**.
- **Conditions Required Before Live Money Movement or Scale Beyond 40 Companies**:
  - Complete all open `ONE-WAY DOOR` gates in `intake-brief.md` (CIP/Pix contracts, settlement liability, Treasury spread, production reconciliation sign-off).
  - Pass all 4 Big Risk validation gates with 0 duplicate payouts, 0 utility-bill leakages, and >= 95.0% first-attempt settlement success.
  - Verify operating viability with observed CSV volume and Treasury inputs. Require nonnegative 90-day Net Contribution before scale.
- **Base operating sensitivity**: Vary one input at a time. Recalculate combined changes rather than treating these limits as guarantees.
  - Float hold: >= 6.50 days. Incremental attribution: >= 43.34%.
  - Annual net spread: >= 3.47%. Unit COGS: <= R$ 8.66.

## Assumptions & Evidence Gaps

- ASSUMPTION: The illustrative Base scenario uses a 15-day float hold and R$ 3,000 ticket.
- ASSUMPTION: Existing Clara card customers prefer managing supplier payments inside Clara Conta over Omie Cash or Cora PJ.
- EVIDENCE GAP: Verified pilot segmentation, eligible-rail TPV, external payment share, and request themes await the 7 CSV exports.
- EVIDENCE GAP: Incremental AP float attribution, net CDI spread, and vendor fees await Treasury and Finance confirmation.
- EVIDENCE GAP: Moderated operator/approver usability test scores and deterministic concurrency recovery results await mock implementation.

*Decided: 2026-12-23*
