# P&L Model

## Executive Summary & Financial Verdict

- **Recommendation**: Seek approval for the reversible Phase A local mock. Hold live funds until Finance, Treasury, Legal, Risk, and Accounting approve the `ONE-WAY DOOR` decision.
- ASSUMPTION: Phase A costs R$ 40,000 and generates R$ 0 direct revenue. One Clara Conta workspace simulates weekly boleto batches and individual boleto payments.
- The conditional live pilot covers 40 companies over 90 days, including 13 weekly boleto batch cycles.
- ESTIMATE: Base generates +R$ 85,000 after recurring costs but leaves R$ 15,000 unrecovered at day 90.
- ESTIMATE: Only Upside recovers the entire build within 90 days. Combined adverse stress loses R$ 14,500 before build costs.

## Money Metric Expectations & Sources

- EVIDENCE GAP: Total Observed 90-Day Pilot Bill TPV awaits `bills.csv`. Sum original principal once per `(company_id, bill_id)` with `bills.due_date` in the rolling 90-day pilot window.
- EVIDENCE GAP: `clara_payables_share_of_wallet_pct` baseline and target await `bills.csv` and `payments.csv`. Divide Clara Conta `PAID` principal excluding `REVERSED` by all unique cohort principal and multiply by 100.
- Report Total Observed Share and Eligible-Rail Share separately. Include external settlements in the observed denominator.
- ASSUMPTION: The three bands illustrate aggregate 90-day settled volumes, not forecasts or per-company averages. Count each settled boleto once, not each batch, quote, or retry.

| Money Metric | Current Baseline | Downside (90 days) | Base (90 days) | Upside (90 days) | Provenance |
| --- | --- | --- | --- | --- | --- |
| Pilot company count | 40 selected | 40 | 40 | 40 | Stakeholder brief; not local workspaces |
| `settled_tpv_brl` (principal) | Unknown | R$ 18,000,000 | R$ 45,000,000 | R$ 60,000,000 | Illustrative bands pending CSVs |
| Average settled ticket | Unknown | R$ 3,000 | R$ 3,000 | R$ 3,000 | Illustrative ticket |
| Settled payments | Unknown | 6,000 | 15,000 | 20,000 | Settled principal / average ticket |
| Boleto / individual partner Pix | Unknown | 100% / 0% | 75% / 25% | 50% / 50% | Conditional live cost scenarios only; no Pix execution or rollout in the mock |
| Incremental AP float attribution | Unknown | 100% | 100% | 100% | Treasury counterfactual pending |
| Float holding period | Unknown | 15 days | 15 days | 15 days | Treasury balance history pending |
| `avg_float_balance_brl` | Unknown | R$ 3,000,000 | R$ 7,500,000 | R$ 10,000,000 | Settled principal × 15 / 90 |
| Annual net spread / 90-day yield | Unknown | 8.0% / 2.0% | 8.0% / 2.0% | 8.0% / 2.0% | Commercial 360-day convention |
| Variable COGS per settlement | Unknown | R$ 3.75 | R$ 3.00 | R$ 2.50 | Component estimates below |
| Full 90-day OpEx | Unknown | R$ 120,000 | R$ 120,000 | R$ 120,000 | Proposed build plus recurring costs |

## Revenue & Value Drivers

- [Clara Conta Digital](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara) lists no direct boleto or Pix fees. Exclude card retention and existing balances from incremental revenue.
- ASSUMPTION: Treasury earns 8.0% annual net spread after customer yield. Apply `8.0% × 90 / 360 = 2.0%` to average incremental float.
- `float_yield_revenue_brl = avg_float_balance_brl × incremental_attribution × 2.0%`. Each illustrative payment contributes `R$ 3,000 × 15 / 90 × 2.0% = R$ 10.00` revenue.

## COGS & Variable Costs

- ASSUMPTION: Clearing costs R$ 2.00 per boleto and R$ 0.40 per Pix payment. Allocate failed registry calls, retries, uploads, and support across settlements.
- Calculate `variable_rail_and_registry_cogs_brl` as settled payments times blended unit cost. Reconcile actual expenses by unique `cost_event_id`.

| Variable Cost Component per Settlement | Downside | Base | Upside |
| --- | --- | --- | --- |
| Rail clearing weighted by mix | R$ 2.00 | R$ 1.60 | R$ 1.20 |
| Registry refusals, timeouts and retry lookups | R$ 0.35 | R$ 0.20 | R$ 0.15 |
| Upload extraction and document storage | R$ 0.25 | R$ 0.25 | R$ 0.25 |
| Customer Happiness exception support | R$ 1.15 | R$ 0.95 | R$ 0.90 |
| **Total per settlement** | **R$ 3.75** | **R$ 3.00** | **R$ 2.50** |

## Fixed & Build Costs (OpEx)

- ASSUMPTION: Upfront build totals R$ 100,000. Phase A awaits budget approval; Phase B requires separate live approval.
  - Phase A: R$ 40,000 for the reversible local mock, outside registry simulation, and seven-CSV import harness.
  - Phase B: R$ 60,000 for live rail adapters, production ledger, and recovery workers.
- ASSUMPTION: Recurring OpEx totals R$ 20,000 over 90 live days.
  - Engineering maintenance, on-call monitoring, and calendar updates: R$ 7,500.
  - Cloud, database, and immutable log storage: R$ 3,750.
  - Compliance and ledger exception operations: R$ 5,000.
  - Pilot onboarding and Sales enablement: R$ 3,750.
- Total 90-day OpEx: `R$ 100,000 + R$ 20,000 = R$ 120,000`.

## P&L Scenarios (Downside / Base / Upside)

| Line Item | Downside | Base | Upside |
| --- | --- | --- | --- |
| Revenue | R$ 60,000 | R$ 150,000 | R$ 200,000 |
| COGS | R$ 22,500 | R$ 45,000 | R$ 50,000 |
| Gross Profit | R$ 37,500 | R$ 105,000 | R$ 150,000 |
| Gross Margin % | 62.5% | 70.0% | 75.0% |
| Fixed & Build Costs (OpEx) | R$ 120,000 | R$ 120,000 | R$ 120,000 |
| Net Contribution | -R$ 82,500 | -R$ 15,000 | R$ 30,000 |

## Unit Economics & Breakeven

- Base gross profit per settled payment: `R$ 10.00 - R$ 3.00 = R$ 7.00` (70.0% margin).
- **90-day recurring-only breakeven**: `ceil(R$ 20,000 / R$ 7.00) = 2,858` payments, or `>= R$ 8,574,000` settled TPV.
- **90-day full-burden breakeven**: `ceil(R$ 120,000 / R$ 7.00) = 17,143` payments, or `>= R$ 51,429,000` settled TPV.
- Operating contribution equals gross profit less recurring OpEx. Net contribution also subtracts the upfront build.
- ASSUMPTION: Payback extrapolates constant daily operating contribution beyond day 90 where necessary. Divide R$ 100,000 by daily contribution and round to nearest day or tenth of a 30-day month.

| Measure | Downside | Base | Upside |
| --- | --- | --- | --- |
| 90-day operating contribution | +R$ 17,500 | +R$ 85,000 | +R$ 130,000 |
| Upfront build payback | 514 live days / 17.1 months | 106 live days / 3.5 months | 69 live days / 2.3 months |

## Sensitivity Analysis (What Breaks the Model)

Change one Base input at a time. Operating thresholds cover R$ 45,000 COGS plus R$ 20,000 recurring costs unless unit COGS varies. Round each gate toward safety.

| Driver | Base | Calculation | Executable gate | Coverage |
| --- | --- | --- | --- | --- |
| Float holding period | 15 days | 15 × 65,000 / 150,000 | >= 6.50 days | Operating |
| Incremental attribution | 100% | 65,000 / 150,000 | >= 43.34% | Operating |
| Annual net spread | 8.0% | 8.0% × 65,000 / 150,000 | >= 3.47% | Operating |
| Unit COGS | R$ 3.00 | (150,000 - 20,000) / 15,000 | <= R$ 8.66 | Operating |
| 90-day settled TPV | R$ 45,000,000 | 17,143 × R$ 3,000 | >= R$ 51,429,000 | Full build and recurring costs |

- **Combined Adverse 90-Day Stress**: Use R$ 18,000,000 TPV and 10 float days. Apply 7.0% annual spread, 80% attribution, and R$ 3.75 unit COGS.
- Revenue: `R$ 18,000,000 × 10 / 360 × 7.0% × 80% = R$ 28,000`. COGS: `6,000 × R$ 3.75 = R$ 22,500`.
- Gross profit: R$ 5,500. Operating contribution: -R$ 14,500. Net contribution: -R$ 114,500.

## Assumptions & Evidence Gaps

- ASSUMPTION: Each volume band uses the same illustrative ticket, holding period, and net spread.
- EVIDENCE GAP: Verify eligible principal, ticket distribution, rail mix, and retry counts against `bills.csv` and `payments.csv`.
- EVIDENCE GAP: Treasury must validate incremental balances, net spread, and the day-count convention.
- EVIDENCE GAP: Finance and Operations must verify processor fees, vendor minimums, infrastructure, build costs, and support time.

*Last Updated: 2026-12-23*
