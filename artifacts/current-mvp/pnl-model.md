# P&L Model

## Executive Summary & Financial Verdict

**Decision: test switching without charging for Payables.** Under the [pilot terms](#revenue--value-drivers), all 40 firms pay R$ 0 for 90 days, including the four with two approvers. Measure incremental contribution from actual balances and costs, not subscription intent. Assess fixed-cost recovery across Clara Brazil’s business accounts at general availability (GA).

At the [proposed targets](../clara-session/exec-one-pager.md), a 47.2% exit share implies R$ 1.29M more principal per comparable quarter. It does not imply that much incremental volume during the ramp. Neither volume nor cash held for customers constitutes revenue.

## Money Metric Expectations & Sources

**Verified:** `companies.csv`, `bills.csv` and `payments.csv`, 3 August–31 October 2026, São Paulo time. Match 44/47-digit equivalents within company. Use printed due dates for share, not settlement dates. Exclude Pix and utilities. See [measurement rules](instrumentation-spec.md#pilot-baseline).

| Standard boleto principal due | Count | Principal | Use |
| --- | ---: | ---: | --- |
| All unique obligations | 1,598 | R$ 5,833,656.42 | Denominator, including 81 without observed settlement |
| Clara, once per obligation | 437 | R$ 1,467,578.01 | 25.16% North Star baseline; exclude reversals |
| Other banks | 1,080 | R$ 4,109,328.16 | External ticket R$ 3,804.93; all visible through DDA |
| Workflow Core, external only | 457 | R$ 2,291,605.24 | Subset, not additional volume; ticket R$ 5,014.45 |

The historical all-rail settlement report counts 916 Clara payments, R$ 2,751,008.31 in principal and R$ 2,756,048.68 including charges. It includes 17 future-due bills, 129 utilities and repeated paid records. Never use this total as shifted principal.

### Pilot conversion versus steady state

ASSUMPTION: Hold due principal and external ticket mix constant. For target share `s`, incremental principal = `s × 5,833,656.42 − 1,467,578.01`. Divide by `4,109,328.16 / 1,080` for settlement equivalents. Use exact ratios and round aggregate BRL half up to centavos. Expected counts are cost weights, not instructions.

| Share scenario | Incremental principal | Equivalent boletos | External value to win |
| --- | ---: | ---: | ---: |
| Day 1–90 cumulative: 38–41% | R$ 749,211.43–924,221.12 | 197–243 | 18.23–22.49% |
| Day 90 exit: 46–49%, sustained for another quarter | R$ 1,215,903.94–1,390,913.64 | 320–366 | 29.59–33.85% |
| Exactly 47.0%, sustained | R$ 1,274,240.51 | 335 | 31.01% |
| Planning example: 47.2%, sustained | R$ 1,285,907.82 | 338 | 31.29% |

ASSUMPTION: These pilot cases pair adoption with one, seven or fifteen incremental days. They illustrate exposure, not a causal relationship. Apply 8% net annual spread on a 360-day basis and R$ 2.45 per additional DDA boleto. Do not allocate GA overhead here.

| First 90 days, incremental only | Downside | Base | Upside |
| --- | ---: | ---: | ---: |
| Cumulative share / incremental days | 38% / 1 | 39.5% / 7 | 41% / 15 |
| Principal | R$ 749,211.43 | R$ 836,716.28 | R$ 924,221.12 |
| Payables fees and subscriptions billed | R$ 0.00 | R$ 0.00 | R$ 0.00 |
| Additional `avg_float_balance_brl` | R$ 8,324.57 | R$ 65,077.93 | R$ 154,036.85 |
| `float_yield_revenue_brl` | R$ 166.49 | R$ 1,301.56 | R$ 3,080.74 |
| `variable_rail_and_registry_cogs_brl` | R$ 482.42 | R$ 538.76 | R$ 595.11 |
| Incremental contribution before shared costs | −R$ 315.93 | R$ 762.80 | R$ 2,485.63 |

## Revenue & Value Drivers

- **Days 1–90:** All Payables features are free. No balance or Card activity requirement, deferred fees or retroactive charges. Pilot subscription revenue is R$ 0 in every scenario.
- **Pro Preview:** From Week 6, invite eligible firms only if [Governance passes](launch-plan.md#production-pilot). Disclose future pricing and waiver terms before opt-in. Preview acceptance signals interest, not a subscription or billing consent.
- **Free Core:** Keep [basic payments](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara) and the NF-e match badge free at GA. Preserve mandatory approvals regardless of plan.
- **Pro at GA:** After Day 90, launch multi-level governance and full automated accounting exports for NF-e and payment receipts together. Charge R$ 390/month per company only after separate, explicit acceptance of the complete offer. Neither the pilot deadline nor Preview enrollment triggers billing.
- **Automatic waiver:** Charge R$ 0 while the monthly average Clara Conta balance is at least R$ 100,000. Active Clara Corporate Card spend independently qualifies. Define the Card activity window and reversal treatment before billing. Count no fees from waived accounts.
- **Incremental yield:** Multiply incremental principal by attributable holding days and net annual spread, then divide by 360. Average incremental balance equals attributable principal-days divided by 90. For actuals, compare daily balances with expected balances without this initiative. Do not infer prefunding from invoice lead time.
- **Strategic upside:** Test whether permitted DDA cash-flow signals improve Card underwriting and retention. Require lawful purpose, privacy and credit-risk review. Assume zero benefit until measured.

## COGS & Variable Costs

ASSUMPTION: P0 lowers first-attempt exceptions from 24.89% to at most 5%, roughly an 80% reduction. Test the support effect independently. The historical first-attempt proxy does not certify the live dispatch gate.

| Per additional boleto | Prior blended estimate | DDA batch estimate | Why |
| --- | ---: | ---: | --- |
| Clearing | R$ 2.00 | R$ 2.00 | Verify partner contract |
| Registry, failures and lookups | R$ 0.20 | R$ 0.20 | Check extra synchronous quotes and changes |
| PDF extraction and storage | R$ 0.25 | R$ 0.00 | No upload or OCR on DDA-only intake |
| Customer Happiness | R$ 0.95 | R$ 0.25 | Assumed fewer cutoff and amount tickets |
| **Total** | **R$ 3.40** | **R$ 2.45** | Applies to DDA, not manual intake |

Reconcile actual expenses by unique `cost_event_id`. Include rejected calls, timeouts, support and any incremental funding, messaging, fraud or export costs. Never charge only successful calls.

## Fixed & Build Costs (OpEx)

ASSUMPTION: Budget **R$ 40,000 once** for the AI-assisted build and partner hardening, excluding a CNAB parser. Verify staffing, assurance, integration and remaining work. This planning envelope neither establishes accounting capitalization nor authorizes spending.

ASSUMPTION: Budget **R$ 20,000 per quarter** across the Brazil platform. Allow R$ 7,500 for maintenance and on-call, R$ 3,750 for infrastructure, R$ 5,000 for controls and R$ 3,750 for onboarding. Recheck costs as usage grows.

## P&L Scenarios (Downside / Base / Upside)

**GA cost hurdle, not a sales forecast.** At the external average ticket, use the minimum whole quarterly volume that covers shared OpEx with seven days of incremental funding. Keep that volume fixed at 5,766 additional DDA boletos (R$ 21,939,246.45) to isolate duration risk. This stress test excludes Pro fees, fee-waiver balances and Card upside. Never add the pilot a second time.

| Line item, BRL per quarter | Downside | Base | Upside |
| --- | ---: | ---: | ---: |
| Incremental funding days | 1 | 7 | 15 |
| Revenue | 4875.39 | 34127.72 | 73130.82 |
| COGS | 14126.70 | 14126.70 | 14126.70 |
| Gross Profit | -9251.31 | 20001.02 | 59004.12 |
| Gross Margin % | -189.76% | 58.61% | 80.68% |
| Recurring expenses | 20000.00 | 20000.00 | 20000.00 |
| Operating contribution | -29251.31 | 1.02 | 39004.12 |
| One-time build | 40000.00 | 40000.00 | 40000.00 |
| Fixed & Build Costs (OpEx) | 60000.00 | 60000.00 | 60000.00 |
| Net Contribution | -69251.31 | -39998.98 | -995.88 |

Operating contribution subtracts recurring expenses only. Net Contribution subtracts both recurring expenses and the one-time build from gross profit in the first quarter. The combined cost line sums those expenses; never deduct it twice. This matches the [dashboard definitions](instrumentation-spec.md). One-day funding never pays back at this mix. Seven days barely covers operations. At fifteen days, constant quarterly contribution recovers the build in just over one quarter, before any ramp.

## Unit Economics & Breakeven

`Gross profit per boleto = exact mean ticket × 8% × incremental days / 360 − R$ 2.45`. Break-even days equal `2.45 × 360 / (ticket × 8%)`. Display days to two decimals; compare unrounded inputs.

| Ticket basis | Break-even | One day | Seven days / margin | Fifteen days / margin |
| --- | ---: | ---: | ---: | ---: |
| Workflow Core · R$ 5,014.45 | 2.20 days | −R$ 1.34 | +R$ 5.35 / 68.59% | +R$ 14.26 / 85.34% |
| All external · R$ 3,804.93 | 2.90 days | −R$ 1.60 | +R$ 3.47 / 58.61% | +R$ 10.23 / 80.68% |

**GA only: separate routes to quarterly coverage**, before additional servicing costs, taxes or collection losses. These are scale scenarios, not pilot revenue or conversion targets:

- **Core alone:** Divide R$ 20,000 by unrounded seven-day external unit profit. Breakeven requires 5,766 transactions. At 5,765 the shortfall is R$ 2.45.
- **Pro fees alone:** 18 paying accounts × R$ 390 × 3 months = R$ 21,060. Seventeen pay R$ 19,890, leaving R$ 110 uncovered.
- **Balance waivers alone:** R$ 100,000 × 8% × 90/360 = R$ 2,000 per quarter, about R$ 667 per 30-day month. Ten such incremental balances gross R$ 20,000. The waiver uses total balances; profit depends on the incremental portion. A fee waiver guarantees neither balances nor yield.

For a blended case, deduct variable service costs and count each attributable balance-day once. Never add yield on the same prefunding to waiver yield. Count neither fees nor assumed card income on a card-only waiver.

## Sensitivity Analysis (What Breaks the Model)

- **Instant Pix pass-through:** One attributable day loses R$ 1.34 on the Core ticket. True same-day funding with zero attributable days loses the full R$ 2.45. Measure this mix before expanding the funding feature.
- **Attribution:** At seven days and 8% spread, external-ticket contribution turns negative below roughly 41.39% incremental attribution. At full attribution, the spread threshold is 3.31%.
- **Support:** If support stays at R$ 0.95, DDA cost rises to R$ 3.15. Seven-day external contribution falls to R$ 2.77 per boleto.
- **Waivers:** At half incremental balance attribution, ten waivers gross R$ 10,000 per quarter. Test customer willingness to buy Pro separately from waiver qualification.

## Assumptions & Evidence Gaps

- EVIDENCE GAP: Obtain 3,600 company-day balances, incremental attribution and Treasury’s realized spread after customer remuneration and safeguarding costs.
- EVIDENCE GAP: Verify processor tariffs, service costs, incremental engineering spend, qualifying accounts, paid conversion and retention. Historical exports do not establish GA demand.
- EVIDENCE GAP: Reconcile nine repeated paid records, reversals and refunds before assigning losses. Confirm settlement liability and recovery costs.

**Decision:** Use the pilot to verify switching, actual hold time and positive variable contribution by cohort. Compare routing before and after the Preview invitation: the future waiver can influence funding even at R$ 0 today. Separate [stated preferences](instrumentation-spec.md#pro-preview-measurement) from incremental balances. At GA, verify paid conversion against collections, not opt-ins or waivers. Keep the [payment safety gates](launch-plan.md#production-pilot) independent of profitability.

*Last Updated: 2026-12-26*
