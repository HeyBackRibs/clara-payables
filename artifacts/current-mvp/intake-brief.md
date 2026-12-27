# Intake Brief

## Verified Facts

- Clara operates a Brazil Accounts Payable module connected to Clara Conta ([Clara Contas a Pagar](https://www.clara.com/pt-br/produtos/contas-a-pagar)).
- Public Clara docs detail payment creation, approvals, and statuses ([Clara Payment Guide](https://ajuda.clara.com/hc/pt-br/articles/42531424668307-Como-fa%C3%A7o-um-pagamento-pela-Clara)). Clara Conta charges R$ 0 boleto/Pix transfer fees ([Clara Conta Digital](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara)); platform subscription pricing stays separate.
- Repository guardrails in `.omp/AGENTS.md` mandate integer centavos (`BRL`), `America/Sao_Paulo` timestamps, `provider_calendar.csv` cut-offs, idempotency, feature flags, and immutable logs.

### Pilot evidence received

The seven files in `data/` describe a historical sample through 31 October 2026, not the mock's results. The [pilot baseline](instrumentation-spec.md#pilot-baseline) uses 3 August–31 October inclusive in `America/Sao_Paulo`. The import accepted all 13,058 rows without quarantine.

| Evidence | What it establishes | What it does not establish |
| --- | --- | --- |
| `companies.csv` | All 40 companies paid through Clara and elsewhere, per `payments.csv`. Nineteen report using bank files elsewhere. | Whether any specific payment used a file or why it went elsewhere |
| `invoices.csv` + `installments.csv` | 2,481 invoices reconcile to 4,016 installments and R$ 12,684,545.35 in each file. | Complete supplier spend. Do not add the two totals. |
| `bills.csv` + `payments.csv` | 4,130 bill IDs, 2,148 attempts. Clara settled 25.16% of unique standard boleto principal due. | A complete cross-bank history for Pix or utilities, or proof of ledger debits |
| `provider_calendar.csv` | 153 dates, 1 August–31 December. All 104 business days have a 17:00 cutoff. | Business opening and closing hours, or January provider coverage |
| `requests.csv` | 90 Portuguese notes across 38 companies, split 45 each between Sales and Customer Happiness. | Independent votes, confirmed incidents or willingness to switch |

**Decision:** Use [the weekly run](../clara-session/exec-one-pager.md) to move supplier payments from existing banks to Clara Conta. Build P0 and validate real queues together. Test workflow, liquidity and governance in parallel. Evaluate [unit contribution](pnl-model.md) in the pilot and fixed-cost recovery across Clara Brazil’s broader business customer base.

### Commercial decision for the production pilot

The [pilot terms](./prd.md#pro-preview-and-ga-pricing) cover all 40 firms, including the four with two approvers. Every Payables feature costs R$ 0 for 90 days, regardless of balance or Card spend. This keeps fees out of the switching test.

From Week 6, offer **Pro Preview** only after [Governance passes](launch-plan.md#production-pilot). Explain the [GA price and waiver](pnl-model.md#revenue--value-drivers) before explicit opt-in. Measure repeat use, stated preferences and actual balance changes separately. Preview is not consent to pay.

After Day 90, offer paid Pro only when multi-level governance and automated NF-e and receipt accounting exports ship together. Require fresh acceptance at general availability (GA). Keep Core and basic NF-e matching free. Never remove mandatory approvals.

### Approved Mock Scope (Stakeholder Decisions)

- Model 1 company workspace on Clara Conta with `operator`, `approver`, and `admin` roles. Use English web labels and defer mobile.
- Use `company_id` for the [90-day cohort](instrumentation-spec.md#pilot-baseline) of 40 historical companies. The exports grant no workspace access.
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
- STAKEHOLDER CLAIM: Bank-file workflows explain why finance teams prefer their main bank. The [segment comparison](opportunity-assessment.md#target-market--user-segment) supports an association, not causality.

## Assumptions & Evidence Gaps

- ASSUMPTION: The team estimates about 16 net AI-assisted engineering hours for the original MVP. Through #34, `git log --first-parent` records 33 merged PRs. At `8fee600`, `tokei payables sql tests` counts 31,071 code lines, excluding comments and blank lines.
- ASSUMPTION: [Cohort switching](opportunity-assessment.md#what-must-change-to-reach-the-targets) supports 42–45% in Week 6 and 46–49% in the week ending Day 90. Target 38–41% of cumulative principal across all 90 days.
- EVIDENCE GAP: Obtain draft, approval, eligibility, dispatch, ledger and boundary evidence before certifying incomplete scores.
- EVIDENCE GAP: Treasury must verify incremental balances and spread. Finance must verify clearing, support and build costs.

## Contradictions

- **Rail boundary**: Only `boleto de cobrança` is payable in the single-company workspace. Reject Pix and utilities at individual and batch ingestion and execution regardless of flags.
- **History vs. scope:** The exports include DDA, mobile, two-approver policies, Pix and 129 paid utilities. Keep them read-only. Investigate the utility classifications without treating them as approved behavior.
- **Identity:** Match 44-digit DDA and 47-digit entered forms within company. Preserve the original bill IDs for audit. Retain the old all-instrument report only for reconciliation.
- **Proposal vs. mock:** The next release targets one multi-date authorization, separate from the existing single-date demo. Incoming Pix funds the account only. The [proposals](prd.md#proposed-changes-for-validation) do not authorize supplier Pix or change the mock.
- **Resolved — Full commercial pack vs. concise memo rule**: `.omp/AGENTS.md` favors concise business-case memos. Stakeholder explicitly requested a full commercial documentation pack for Current MVP with clear `EVIDENCE GAP:` markers.

## Blocking Questions (One-Way Doors)

- **Reversible Decisions (`TWO-WAY DOOR` — Closed for Mock)**:
  - Swappable local mocks for boleto quotes and settlement, provider calendar, and 5-digit OTP.
  - English UI copy and a separate seven-file adapter for historical analysis.
- **New production features (`ONE-WAY DOOR` — verify applicable controls before exposure)**:
  - **DDA enrollment:** Record [CIP/Núclea](https://www.nuclea.com.br/dda-em-alta/) *sacado eletrônico* opt-in per CNPJ before queue access, including dry-runs. Viewing a bill never authorizes payment. Bind each required signer’s OTP to the batch, dates, beneficiaries and amounts. Retain auditable mandates and renew consent after changes.
  - **Safeguarding:** Legal must confirm Clara IP obligations under [BCB Resolution 80, article 22](https://www.bcb.gov.br/estabilidadefinanceira/exibenormativo?numero=80&tipo=Resolu%C3%A7%C3%A3o+BCB). Protect electronic money and reserve cleared funds before dispatch. Prohibit intraday overdrafts. Never treat customer funds as unrestricted working capital.
  - **Settlement:** Verify indirect CIP/SILOC clearing via a liquidating bank, including SLA, cutoff, finality, fees and liability. BTG Pactual is an example, not a confirmed partner. Before using any future cutoff, verify that the separately versioned operational provider calendar covers it. Keep the historical `provider_calendar.csv` and all other original exports unchanged.
  - **PLD/FT:** Apply [BCB Circular 3,978](https://normativos.bcb.gov.br/Lists/Normativos/Attachments/50905/Circ_3978_v6_L.pdf) risk controls. Match registry payee CNPJ to NF-e issuer. Require independent beneficiary evidence for unlinked DDAs. Of 78 across all dates, 59 matured (R$ 206,409.35). Investigate mismatches, including legitimate assignments. This matching rule is a product control.
  - **Inbound funding:** Before enabling the QR, verify payer identity, cleared receipts and applicable [PJ Pix limits](https://bcb.gov.br/meubc/faqs/s/pix). The ITP interest prompt collects no bank credentials and grants no mandate.
  - **Treasury Float & Attribution Verification**: Treasury must verify net CDI spread and incremental AP float balances before approving live pilot economics.
  - **Production Reconciliation & Ledger Sign-Off**: Risk and Accounting must approve debit, reversal and recovery procedures for new payment paths.

**Outside this pilot:** A future interbank debit requires separate [Open Finance participation and initiation authority](https://www.bcb.gov.br/estabilidadefinanceira/openfinance_participantes), customer consent and limit checks. The pilot never initiates that debit.

## Stage Diagnosis

- **Current stage:** The existing 40-company pilot settled [R$ 2,756,048.68 across rails](pnl-model.md#money-metric-expectations--sources). Keep payments running during the [Weeks 1–2 production canary](launch-plan.md#production-pilot). Reaching 3 → 10 → 40 firms by Day 14 requires exceptional volume. At historical average volume, allow about 54, 16 and 4 days respectively. In Week 1, Product guides 6–8 Core firms through dry-runs on real upcoming DDA queues.
- **P0 promotion:** Each stage needs at least 20 eligible standard first actual dispatches of its own. Resolve all outcomes and require >= 95.0% settlement, zero duplicate payouts and R$ 0.00 ledger drift. Hold promotion past Day 14 if any gate fails. Defer experiments until all three stages pass. Keep the original 90-day clock. The separate local mock never moves real funds.
- **From Week 6:** Expand each Core or Liquidity feature only after it passes its [own gates](launch-plan.md#production-pilot). Require evidence that recurring supplier payments shift to Clara with positive measured incremental unit contribution.

## Recommended Artifacts & Next Steps

1. Audit nine extra paid records ([R$ 102,641.49](./instrumentation-spec.md#pilot-baseline)) against debits, registry receipts, reversals and refunds. Investigate duplicate-payment complaints from two firms across banks separately. Neither source proves a loss.
2. Historical quote replay matches 452/452 standard boleto settlements (R$ 0.00 delta). Confirm general issuer terms separately. Investigate 11 scheduled standard boleto attempts with `AFTER_CUTOFF`.
3. Explain why 129 historical 48-digit utility bills settled on the boleto rail for R$ 141,233.22. Keep them outside live scope.
4. Trace 363 due NF-e installments without bills (R$ 1,092,919.29). Do not assume arrears or add them to the denominator.
5. Obtain actual balances for all 3,600 company-days. Separate new prefunding from existing balances and measure realized net spread.

## Action Items & Owners

| Action | Owner | Milestone | Exit Criterion |
| --- | --- | --- | --- |
| Reconcile financial exceptions | Payments + Accounting | Before expansion | Registry and ledger outcomes for each candidate repeat; boundary evidence for utilities |
| Guide real payment preparation | Product + Design | Week 1 | Identify funding, trust and authorization barriers on upcoming DDA items |
| Approve live stops | Product + Risk | Before P0 | Verify [low-volume, hourly and safety triggers](instrumentation-spec.md#guardrail-metrics), automatic stop and independent manual fallback |
| Verify registry pricing | Product + Payments | Before contract change | Provider confirms grace period, accrual start and rounding against dated examples |
| Close measurement gaps | Data + Product | Before promotion | Reconcile the [task evidence](task-breakdown.md) with event coverage and verified provider hours |
| Separate adoption from pricing | Product + Data + Finance | Day 90 | Verify zero Payables fees and compare switching before and after each invitation, including declines |
| Confirm the Pro offer | Finance + Legal | Before GA billing | Finalize Card activity and reversal rules, waiver disclosures and separate consent for the full bundle |
| Approve live P&L, vendor liability, ledger invariants, reversals, and recovery | Finance + Treasury + Legal + Risk + Accounting + Eng | Before new exposure | Signed live P&L, vendor SLA/liability contracts, and production ledger/reconciliation sign-off |

*Last Updated: 2026-12-26*
