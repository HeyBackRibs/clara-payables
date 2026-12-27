# Opportunity Assessment

## Problem & Value Proposition

**Clara saw the bills but missed the payments.** Other banks settled 1,080 standard boletos due in the [pilot window](instrumentation-spec.md#pilot-baseline), worth R$ 4.11M. DDA showed every one before its due week. None had a recorded Clara attempt. Three further external settlements concern later maturities.

**Decision:** Launch a weekly DDA payment run. Let operators choose dates and submit once. Let authorized reviewers approve the whole schedule with one OTP-bound action per signer. A date edit requires an immediate CIP re-quote and fresh consent. Release each dated group once and reconcile every item.
- **Value Proposition**: A finance team collects the week's `boleto de cobrança` bills and approves one batch on Clara Conta. The batch goes out once for the updated total. Each boleto gets a result, and retries skip `PAID` items.
- **Current MVP (P0)**: Test this weekly run locally in 1 mocked company workspace. Retain individual boleto entry.
- **Outside registry mock**: Request an updated amount for the payment date. Simulate refusals, timeouts, and partial failures so operators can reconcile each boleto.

## Target Market & User Segment

Source: `companies.csv`, `bills.csv` and `payments.csv`, 3 August–31 October 2026. Count matching DDA and entered forms once within each company. The table uses standard boleto principal by printed due date. The bank-file flag describes the company, not an individual payment.

| Uses payment files at another bank | Companies | Boletos due | Clara principal | External principal | Clara share of due value |
| --- | ---: | ---: | ---: | ---: | ---: |
| Yes | 19 | 803 | R$ 325,083.37 | R$ 3,002,908.87 | 9.47% |
| No | 21 | 795 | R$ 1,142,494.64 | R$ 1,106,419.29 | 47.55% |

The difference persists within SMB, mid-market and enterprise groups. First-attempt success looks similar once teams try Clara: 50/67 (74.63%) versus 285/379 (75.20%). This comparison groups all standard boleto attempts in the period by obligation, including future due dates. It cannot certify dispatch rates.

**Workflow Core:** Start with the ten mid-market or enterprise companies that use files elsewhere and have no configured approver. Their 457 external boletos represent R$ 2,291,605.24, or 55.77% of all external boleto value due. Three firms account for 61.58% of that value. Clara captured 10.27% of their due principal versus 49.00% at eight comparable non-file companies. This comparison does not control for supplier mix, ERP, balances or banking relationships.

Confirm each mandate before enrollment. Test the approver experience in rehearsal when no approver applies. Never add a signer just for the experiment or remove a control to increase adoption.
- **Primary User Personas**:
  - **Finance Operator**: Uploads or types supplier bills, chooses immediate or scheduled dates, and tracks payment status on web.
  - **Finance Approver**: Reviews pending payments, inspects payee details and quotes, and executes single-layer approval with 5-digit OTP.
  - **Company Admin**: Configures company approval policy (`none` or `one_approver`) and monitors Clara Conta balance.
- **Validation plan:** Record CIP/Núclea *sacado eletrônico* opt-in per CNPJ before DDA access. In Week 1, Product guides 6–8 Core firms through dry-runs on real upcoming DDA queues alongside P0. Test the [dated plan](prd.md#proposed-changes-for-validation) against actual mandates, balances and file requirements.
- **Explicitly Out of Scope for Current MVP**:
  - Reject 48-digit utility bills (`utility_bill`) and Pix at ingestion and execution, individually and in batches.
  - Exclude multi-layer approvals (2–5 tiers), DDA UI, email agent, TED, and mobile UI.

## Opportunity Size & Impact

The [due-date cohort](instrumentation-spec.md#pilot-baseline) includes 1,598 distinct standard boletos worth R$ 5,833,656.42. Clara settled 437 for R$ 1,467,578.01. Other banks settled 1,080 for **R$ 4,109,328.16**. The remaining 81 have no observed settlement (R$ 256,750.25). Do not classify them as external payments or arrears. The other three external settlements concern bills due after October.

**Why DDA first:** Count a matched obligation as DDA if any representation came from DDA. The feed covers 1,476/1,598 due boletos (92.37%) and R$ 5,460,270.38 (93.60%). Upload and typing alone account for 6.40% of value. Clara already settled 119/122 of those bills (97.54% by count, 99.28% by value). Source: `bills.csv` and `payments.csv`.

### Ranked hypotheses

**H1 · Weekly preparation, trust and authority.** File users or two-approver firms account for R$ 3,037,712.05 of external principal. Count the union once. This identifies where to test the hypothesis, not what caused every lost payment.

- **Workflow:** Group external obligations by company and Monday of the printed due week. In Core, 449/457 bills fall in 93 multi-item company-weeks. Of those, 92 span multiple settlement dates. Confirm that operators run two weeks through Clara without exporting a file.
- **Trust:** Clara settled 4.63% of DDA-only principal, excluding items with an upload or typed copy. Across the full export, 518 pairs represent the same boleto in both formats. Nine obligations show two Clara settlements each. Audit R$ 102,641.49 of extra records against debits, reversals and refunds. Check cross-bank complaints from two firms separately; the notes do not identify the affected obligations. Source: `requests.csv` and `payments.csv`.
- **Authority:** The four two-approver firms show 0.85% Clara share and R$ 471,269.98 outside. Other banks settled five of six boletos at or above R$ 50,000, worth R$ 313,149.89. These overlap segments. Of 40 companies, 22 list one user. Invite signers only in Governance. Add no Governance approvers or value-based restrictions in Core or Liquidity. Keep all beneficiary, funding, authorization, registry and execution checks, including for single-user and `none` firms. Source: `companies.csv`, `bills.csv` and `payments.csv`.

**H2 · Cash sits elsewhere.** The other 19 firms use no bank file and require at most one approver. Clara settled R$ 1,140,181.63 of R$ 2,363,937.27 due (48.23%). Other banks settled R$ 1,071,616.11. Cash constraints can also limit H1. Source: `companies.csv`, `bills.csv` and `payments.csv`.

Count one [funding gap](launch-plan.md#production-pilot) per firm and payment date if approval or D−1 shows a shortfall. For `none`, use final submission as the approval point without adding a signer. Compare linked, cleared, unreversed Pix credits against the peak shortfall without those credits through the last pre-release check. Require coverage by the inclusive provider cutoff and full funds at release. Never reuse credits. A QR click proves no transfer.

**H3 · First-run failures undermine repeat use.** Across the pilot, 111/446 first Clara boleto attempts failed or met rejection (24.89%). Cutoff accounts for 80 and an amount below the updated quote for 23. Under independent outcomes, `1 − (335/446)^15` implies a 98.63% chance of at least one exception in a 15-boleto run. This is a stress illustration, not an observed batch failure rate. Common cutoffs correlate failures. Execution cannot explain the absence of attempts on externally paid bills. Source: `payments.csv`.

**Coverage:** Join `installments.csv` to `bills.csv` by company and installment after resolving invoice ownership. Of 2,240 installments due, 363 worth R$ 1,092,919.29 have no linked bill. Of 78 unlinked DDAs across all dates, 59 matured by 31 October (R$ 206,409.35). None of those 59 had an observed attempt. Investigate both gaps before estimating total supplier spending. Never add invoice and bill totals. Source: `invoices.csv`, `installments.csv`, `bills.csv`, `payments.csv`.

### What must change to reach the targets

ASSUMPTION: Keep the historical due mix constant. Apply the following switching rates to each segment’s **external** principal, not to total principal. These are testable requirements for lift, not forecasts or observed conversion.

| Exclusive segment | Firms | External principal | Week 6 example | Day 90 exit example |
| --- | ---: | ---: | ---: | ---: |
| Workflow Core | 10 | R$ 2,291,605.24 | 35% | 40% |
| Liquidity | 19 | R$ 1,071,616.11 | 20% | 30% |
| Governance | 4 | R$ 471,269.98 | 10% | 10% |
| Other file users, P0 only during tests | 7 | R$ 274,836.83 | 0% | 0% |
| Additional principal at a comparable quarter’s volume | 40 | R$ 4,109,328.16 outside | R$ 1,063,512.05 | R$ 1,285,253.93 |
| Clara share of due value | | 25.16% baseline | 43.39% | 47.19% |

The [commercial model](pnl-model.md) rounds the exit share to 47.2% before sizing the next quarter. The cumulative target also needs early switching. With uniform daily principal, one path averages 25.16% on days 1–17, 34% on days 18–35 and 43.39% on days 36–42. At 46% on days 43–83 and 47.2% on days 84–90, the cumulative share reaches 39.55%. Recalculate from actual due principal. Faster engineering buys time to test; it does not produce adoption.

## Success Metrics & Revenue Strategy

- **North Star Metric:** `standard_boleto_share_pct` measures the share of unique standard boleto principal due that Clara Conta settles. Count a canonical obligation once per company. Exclude reversals from paid principal; retain all due principal.
- **Baseline:** 25.16% across 40 firms. Use 47.55% in non-file firms as a benchmark, not a causal estimate.
- TARGET: Trailing seven-day share of 42–45% at Week 6 and 46–49% at Day 90. Target 38–41% across all 90 days, weighting by principal.
- Keep historical `clara_payables_share_of_wallet_pct` separate. Compare external routing for repeat suppliers and report concentration alongside aggregate progress.
- **Leading Input Metrics (Canonical Set — Matching `prd.md`)**:
  - `weekly_active_paying_companies`: TARGET: >= 32 of 40 pilot companies settle >= 1 unique bill or batch per week.
  - `bill_upload_to_submission_conversion_pct`: TARGET: >= 80.0% of started drafts reach submitted status.
  - `median_approval_turnaround_hours`: TARGET: <= 8.0 business hours from submission to final approval. Count business time on `provider_calendar` business days in `America/Sao_Paulo`.
- **Guardrail Metrics (Canonical Set — Matching `prd.md`)**:
  - `first_attempt_settlement_success_rate_pct`: TARGET: >= 95.0% of eligible first execution attempts (excluding user-canceled drafts and `ALREADY_PAID_ELSEWHERE`) settle `PAID`.
  - Hold expansion below 95.0% first-attempt success. Apply [hourly rollback](instrumentation-spec.md#guardrail-metrics) below 90.0% across at least 20 resolved eligible standard first dispatches in any rolling hour. Zero-floor stops require no minimum volume.
  - **Production only:** Require Product and Risk sign-off on the [additional stop](instrumentation-spec.md#guardrail-metrics) before P0. Count up to 20 consecutive resolved eligible standard first dispatches across exposed firms and stages, without time expiry. Automatically stop unsent work within five minutes of the third definitive failure or reversal, even before 20 outcomes.
  - `duplicate_payout_count`: TARGET: 0 duplicate payouts across retries, timeouts, and concurrent clicks.
  - `utility_bill_leakage_count`: TARGET: 0 accepted 48-digit utility bills at ingestion and execution.
  - `cutoff_rollover_accuracy_pct`: TARGET: 100% exact next-business-day rollover in `America/Sao_Paulo`.
- **Revenue Strategy**:
  - Clara Conta charges R$ 0 direct fees for boletos and Pix ([Clara Conta Digital](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara)).
  - ASSUMPTION: Incremental AP float earns an 8.0% annual net spread, or 2.0% over 90 days.
  - **Pilot:** Charge all 40 firms R$ 0 for 90 days, including the four with two approvers. Charging for a partial bundle would mix price sensitivity with workflow adoption.
  - **Pro Preview:** Test interest in advanced governance, not paid conversion. Measure repeat use and [balance-consolidation intent](instrumentation-spec.md#pro-preview-measurement) separately from actual incremental balances.
  - **GA:** Keep Core and the NF-e match badge free. Offer [Pro at R$ 390/month](pnl-model.md#revenue--value-drivers) only with multi-level governance and full automated NF-e and payment receipt accounting exports. Require separate, explicit acceptance after the pilot. Waive the fee while either the balance or Card condition holds.
  - Count incremental funding once. Exclude possible Corporate Card benefits from the base case.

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
- **Observed advantage:** The [external cohort](#opportunity-size--impact) was visible through DDA before each due week. Median notice was 24 days. Visibility is not permission to pay.

## Market Window (Why Now)

Source: `requests.csv`, 1 August–31 October, including one note before the 90-day KPI window. Group related requests by meaning and count each company once per group. Groups can overlap. The [reporting tool](../../README.md#internal-pilot-reporting) instead uses keyword matches within the 90-day window.

| Customer concern | Notes | Companies | Interpretation |
| --- | ---: | ---: | --- |
| Duplicate payments, DDA confusion or invoice linkage | 25 | 18 | Verify obligation identity and reconcile actual movements before increasing volume. |
| Scheduling, batch upload or CNAB | 20 | 17 | Only two discovery companies raised one of these topics. Validate demand directly. |
| Approval rules | 15 | 13 | Separate threshold requests from a second approver. Do not infer policy from a support note. |
| Open Finance | 13 | 11 | Explore funding constraints separately from the payment workflow. |

In `payments.csv`, cutoff and stale-amount rejections account for 103 of 111 first boleto exceptions. Of 446 obligations with Clara attempts, 335 settled on the first attempt and 443 eventually settled. Improve pricing and cutoff handling independently of the switching hypothesis.

## Go-to-Market Strategy

- **Mock Rollout**: Exercise 1 local company with default-deny execution and scheduling flags. `ap_payment_execution_enabled` stops batch and individual execution when off. `ap_pix_rail_enabled` is historical only; test denial even when true. `ap_scheduled_payments_enabled` controls scheduling.
- **Live pilot:** Start disjoint experiments in Week 3 at the earliest, after the [40-firm P0 stage](launch-plan.md#production-pilot) clears. Withhold pricing prompts from Day 1 through three full weeks of testing. Test configurable tiers only in Governance, such as CFO sign-off at >= R$ 50,000.
- **Week 6 at the earliest:** Delay expansion and Preview if testing slips. Auto-promote each passing Core or Liquidity feature to eligible accounts after testing. Require evidence that recurring supplier payments shift to Clara with positive measured incremental unit contribution. Invite firms to Pro Preview only after Governance passes. Disclose GA terms before opt-in. Separate switching before and after each invitation because future waivers can influence current funding.
- **Not this quarter:** Defer the CNAB parser until firms confirm dependence, and automatic interbank initiation pending licensing and limits. Keep supplier Pix and utilities out. Require human consent even for small repeat suppliers.
- **Why not automatic approval?** Find suppliers with at least two distinct due standard boletos per firm. Of 1,598 bills, 804 meet that condition and do not exceed R$ 2,000. They represent 50.3% of count but only 11.0% of value. Supplier repetition alone cannot authenticate a new DDA claim.
- **Live Onboarding**: Customer Happiness guides admins through approval policy, funding, and the first weekly boleto batch.
- **Feedback Capture**: Sales and Customer Happiness record pilot friction in a separate restricted rollout feedback log. Keep all seven historical exports read-only, including `requests.csv`.

## Critical Success Factors & 4 Big Risks

| Risk Category | Specific Risk | Owner | Validation Method & Pass/Fail Threshold | Timing & Decision Consequence |
| --- | --- | --- | --- | --- |
| **Value Risk** | Weekly preparation fails to change bank choice. | Product Lead + Data | Compare each firm’s prior routing, recurring suppliers and confirmed external payments. Test the three [adoption gates](launch-plan.md#production-pilot) independently. | Start with the Week 1 dry-run. Hold a failing feature, not unrelated passing experiments. Never infer switching from clicks alone. |
| **Usability Risk** | Operators or approvers misread cut-off rollovers, overdue quotes, OTP codes, or utility-bill rejections. | Product Design | Run moderated web mock tests with 8 operators and 4 approvers; pass >= 90% unassisted completion and 0 wrong-date approvals. | Before mock Stage 1; block the new workflow until its copy and flows pass. |
| **Feasibility Risk** | Concurrent clicks, registry timeouts, quote drift, or float math cause duplicate debits or ledger deltas. | Engineering Lead | Run deterministic failure-injection tests (concurrency, lost response, cutoff, crash recovery); pass = 0 duplicate debits and 0 centavo ledger delta. | Stage 0 Local Gate; any failure blocks Stage 1 flag enablement. |
| **Business Viability Risk** | Same-day funding grows volume but destroys contribution. Free uptake can overstate paid demand. | Finance + Treasury | Recompute DDA unit contribution from attributable balance-days and actual costs. At GA, count collected Pro fees separately from waivers. | Verify the budget for each new feature before launch. Require positive measured unit economics and evidence for shared cost coverage before GA. |

## Go / Discover / No-Go Recommendation

- **Verdict: GO.** Stage [production P0](launch-plan.md#production-pilot) at 3 → 10 → 40 firms. Day 14 is a stretch, not a forecast. Start customer dry-runs in parallel. Keep existing payments running.
- **Volume risk:** The [446 first-attempt proxies](instrumentation-spec.md#pilot-baseline) across 40 firms in 90 days do not verify dispatches. At average volume, the stages need roughly 54, 16 and 4 calendar days respectively, about 74 total.
- **Day 14 stretch:** The [5/5/4 calendar-day plan](launch-plan.md#production-pilot) needs daily averages of 4, 4 and 5 eligible dispatches respectively. Verify upcoming payable queues before exposure.
- **P0 promotion:** Each stage needs at least 20 eligible standard first actual dispatches from that stage alone. Hold promotion until all outcomes resolve and all gates pass. If volume falls short, defer dates but keep measuring Days 1–90. Never extend or charge automatically.
- **Before enabling each feature:** Confirm mandates, funding and budget. Pass usability, sandbox and rollback tests. Obtain applicable [ONE-WAY DOOR approvals](intake-brief.md#blocking-questions-one-way-doors).
- **Before each feature expansion:** Require that feature’s [live adoption gate](launch-plan.md#production-pilot), valid permissions and complete safety evidence. Require zero duplicate payouts, utility acceptance and ledger drift, plus at least 95% eligible first-attempt success.
- **Before GA:** Verify switching and positive incremental unit contribution against [actual funding and costs](pnl-model.md#unit-economics--breakeven). Demonstrate credible shared OpEx coverage across the Brazil business base.

## Assumptions & Evidence Gaps

- ASSUMPTION: The ten companies represent a repeatable opportunity. Validate willingness to move their next run before extrapolating.
- EVIDENCE GAP: Confirm historical company Pix entitlements and any additional external payments. Confirm supplier, bank and ERP coverage.
- EVIDENCE GAP: Obtain attributable balances, net spread, actual costs, human usability results and signed operating evidence.
- EVIDENCE GAP: Confirm contractual charge rules and reconcile repeated payments before expanding exposure.
- EVIDENCE GAP: Only paid GA conversions can validate willingness to pay for the complete bundle.

*Decided: 2026-12-26*
