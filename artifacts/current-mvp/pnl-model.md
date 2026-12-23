# P&L Model

## Executive Summary & Financial Verdict

- **Verdict**: **RECOMMENDED GO FOR LOCAL MOCK (R$ 40,000 PROPOSED ESTIMATE) — HOLD LIVE SCALE UNTIL TREASURY & CSV VALIDATION**.
- **Investment Separation**: Local Current MVP web mock requires R$ 40,000 one-time engineering build (`ASSUMPTION:`) and generates R$ 0 direct revenue.
- **Live-Pilot Economics (40 Companies, 12m)**: Live pilot adds R$ 60,000 build and R$ 80,000 recurring OpEx. Total OpEx equals R$ 180,000 (`ASSUMPTION:`).
- Steady-state Base Net Contribution equals R$ 16,000 (`ESTIMATE:`) at 35.0% Share of Wallet. Staged calendar ramp payback reaches Month 15 (Month 12 cumulative cash flow: -R$ 25,792).
- Downside Net Contribution drops to -R$ 105,000 (`ASSUMPTION:`). Combined adverse stress drops Net Contribution to -R$ 124,000 (`ESTIMATE:`).
- All live revenue and cost drivers remain `EVIDENCE GAP:` until `./data/` CSVs, Treasury spread, and vendor invoices arrive.

## Money Metric Expectations & Sources

| Money Metric | Current Baseline | Downside (12m) | Base (12m) | Upside (12m) | Provenance |
| --- | --- | --- | --- | --- | --- |
| Pilot company count | 40 companies | 40 companies | 40 companies | 40 companies | Verified (stakeholder brief) |
| Total observed pilot supplier bill TPV (annual) | `EVIDENCE GAP:` pending `bills.csv` | R$ 240,000,000 | R$ 240,000,000 | R$ 240,000,000 | `ASSUMPTION:` R$ 500,000/month/company |
| `clara_payables_share_of_wallet_pct` | `EVIDENCE GAP:` pending CSVs | 15.0% | 35.0% | 55.0% | `ASSUMPTION:` steady-state adoption |
| `settled_tpv_brl` (annual principal) | `EVIDENCE GAP:` pending `payments.csv` | R$ 36,000,000 | R$ 84,000,000 | R$ 132,000,000 | Derived (`Total TPV * Share of Wallet`) |
| Average ticket per settled payment | `EVIDENCE GAP:` pending `payments.csv` | R$ 3,000 | R$ 3,000 | R$ 3,000 | `ASSUMPTION:` B2B supplier ticket |
| Settled payment count (annual) | `EVIDENCE GAP:` pending `payments.csv` | 12,000 payments | 28,000 payments | 44,000 payments | Derived (`settled_tpv_brl / R$ 3,000`) |
| Rail mix (Boleto % / Partner Pix %) | `EVIDENCE GAP:` pending `payments.csv` | 100% / 0% | 75% / 25% | 50% / 50% | `ASSUMPTION:` partner Pix allowlist growth |
| Incremental AP float attribution | `EVIDENCE GAP:` pending Treasury counterfactual | 100.0% | 100.0% | 100.0% | `ASSUMPTION:` stress-tested at 90% below |
| AP prefunding float holding period | `EVIDENCE GAP:` pending Treasury data | 15.0 days | 15.0 days | 15.0 days | `ASSUMPTION:` 360-day commercial convention |
| `avg_float_balance_brl` | `EVIDENCE GAP:` pending Treasury data | R$ 1,500,000 | R$ 3,500,000 | R$ 5,500,000 | Derived (`settled_tpv_brl * 15 / 360`) |
| Net float yield spread (annualized) | `EVIDENCE GAP:` pending Treasury data | 8.0% | 8.0% | 8.0% | `ASSUMPTION:` net of 20% CDI paid to customer ([Clara Help Center](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara)) |
| Blended variable COGS per settled payment | `EVIDENCE GAP:` pending Payments Ops | R$ 3.75 | R$ 3.00 | R$ 2.50 | Derived from component table below |
| Fixed build and pilot OpEx (12m full burden) | `EVIDENCE GAP:` pending Finance/Eng | R$ 180,000 | R$ 180,000 | R$ 180,000 | `ASSUMPTION:` R$ 100k upfront + R$ 80k recurring |

## Revenue & Value Drivers

- Clara Conta charges R$ 0 direct fees for boletos and Pix transfers ([Clara Conta Digital](https://ajuda.clara.com/hc/pt-br/articles/22006122601491-Informa%C3%A7%C3%B5es-e-vantagens-da-Conta-Digital-da-Clara)).
- Direct `float_yield_revenue_brl` equals `avg_float_balance_brl * incremental_attribution * 8.0%` net annual spread (`ASSUMPTION:` excludes card retention).
- **Counterfactual Attribution Gate**: Base assumes 100% incremental AP float. At 90% incremental attribution, Base revenue falls to R$ 252,000 and Net Contribution turns -R$ 12,000 (`ESTIMATE:`).
- Downside Revenue: `R$ 1,500,000 * 8.0% = R$ 120,000` (`ASSUMPTION:`).
- Base Revenue: `R$ 3,500,000 * 8.0% = R$ 280,000` (`ASSUMPTION:`).
- Upside Revenue: `R$ 5,500,000 * 8.0% = R$ 440,000` (`ASSUMPTION:`).
- Steady-state Revenue per settled payment equals R$ 10.00 across all 3 scenarios (`R$ 3,000 * (15/360) * 8.0%`, `ESTIMATE:`).

## COGS & Variable Costs

- Variable costs (`variable_rail_and_registry_cogs_brl`) derive from rail mix (`R$ 2.00` boleto clearing; `R$ 0.40` Pix clearing), uploads, unsuccessful quotes/retries, and support (`ASSUMPTION:` pending processor invoices).

| Variable Cost Component (per Settled Payment) | Downside (100% Boleto) | Base (75% Boleto / 25% Pix) | Upside (50% Boleto / 50% Pix) | Driver Basis (`ASSUMPTION:`) |
| --- | --- | --- | --- | --- |
| Blended rail clearing fee | R$ 2.00 | R$ 1.60 | R$ 1.20 | `boleto_pct * R$ 2.00 + pix_pct * R$ 0.40` |
| Unsuccessful registry quotes and retry lookups | R$ 0.35 | R$ 0.20 | R$ 0.15 | Captures failed attempts, timeouts, and re-quotes |
| Upload OCR extraction and document storage | R$ 0.25 | R$ 0.25 | R$ 0.25 | 70% uploaded bills including rejected drafts |
| Incremental Customer Happiness exception support | R$ 1.15 | R$ 0.95 | R$ 0.90 | Support handling time per settled payment |
| **Total Blended Variable COGS per Settled Payment** | **R$ 3.75** | **R$ 3.00** | **R$ 2.50** | Exact sum of all 4 components |

- Downside COGS: `12,000 payments * R$ 3.75 = R$ 45,000` (`ASSUMPTION:`).
- Base COGS: `28,000 payments * R$ 3.00 = R$ 84,000` (`ASSUMPTION:`).
- Upside COGS: `44,000 payments * R$ 2.50 = R$ 110,000` (`ASSUMPTION:`).

## Fixed & Build Costs (OpEx)

- **Upfront Build Investment (Months 1–2, One-Time = R$ 100,000, `ASSUMPTION:`)**:
  - Phase A — Local Current MVP web mock and 7-CSV seed harness: R$ 40,000 (`ESTIMATE:`, proposed reversible build pending approval).
  - Phase B — Live CIP/Pix adapter integration, production ledger, and recovery workers: R$ 60,000 (`ESTIMATE:`, requires live `ONE-WAY DOOR` approval).
- **Recurring 12-Month Live Pilot OpEx (R$ 80,000/yr = R$ 6,667/mo, `ASSUMPTION:`)**:
  - Engineering maintenance, on-call monitoring, and calendar updates (0.25 FTE): R$ 30,000 (`ESTIMATE:`).
  - Cloud hosting, relational database, immutable reconciliation log storage, and disaster recovery: R$ 15,000 (`ESTIMATE:`).
  - Compliance, legal review, and daily ledger exception reconciliation operations: R$ 20,000 (`ESTIMATE:`).
  - Pilot Customer Happiness onboarding and Sales enablement for 40 companies: R$ 15,000 (`ESTIMATE:`).
- **Exclusions**: Vendor fixed monthly minimums remain `EVIDENCE GAP:` until CIP/Pix processor contracts arrive.
- Total Full-Burden Fixed & Build Costs (OpEx) across 12 months: R$ 180,000 (`ASSUMPTION:`).

## P&L Scenarios (Downside / Base / Upside)

*(Steady-state 12-month live-pilot cohort economics across 40 companies; all inputs `ASSUMPTION:` pending CSV and Treasury data.)*

| Line Item | Downside | Base | Upside |
| --- | --- | --- | --- |
| Revenue | R$ 120,000 | R$ 280,000 | R$ 440,000 |
| COGS | R$ 45,000 | R$ 84,000 | R$ 110,000 |
| Gross Profit | R$ 75,000 | R$ 196,000 | R$ 330,000 |
| Gross Margin % | 62.5% | 70.0% | 75.0% |
| Fixed & Build Costs (OpEx) | R$ 180,000 | R$ 180,000 | R$ 180,000 |
| Net Contribution | -R$ 105,000 | R$ 16,000 | R$ 150,000 |

## Unit Economics & Breakeven

- **Base Contribution Margin per Payment**: `R$ 10.00 - R$ 3.00 = R$ 7.00` gross profit (`70.0%` margin, `ASSUMPTION:`).
- **Exact Whole-Payment Breakeven (12m Steady State)**: `ceil(R$ 180,000 / R$ 7.00) = 25,715 payments` (`ESTIMATE:`).
- **Exact Breakeven Share of Wallet**: `25,715 / 80,000 = 32.1438%` (executable decision floor: `>= 32.15%`, `ESTIMATE:`).
- **Steady-State Gross-Profit Multiple (Non-Calendar)**: Base `R$ 180,000 / R$ 16,333.33 = 11.0 months`; Upside `6.5 months` (`ESTIMATE:`).
- **Staged Calendar Ramp Payback** (Months 1–2 build `-R$ 50,000/mo`; Month 3 starts `R$ 6,666.67/mo` OpEx at 5/20/40 company ramp):
  - **Base Calendar Payback**: Month 12 cumulative cash flow equals `-R$ 25,792`. Cumulative cash flow turns nonnegative in **Month 15** (`ESTIMATE:`).
  - **Upside Calendar Payback**: Month 12 cumulative cash flow equals `R$ 70,521`. Payback occurs in **Month 9** (`ESTIMATE:`).
  - **Downside Calendar Payback**: Month 12 cumulative cash flow equals `-R$ 112,760`. Steady-state Gross Profit (`R$ 75,000`) trails recurring OpEx (`R$ 80,000`), giving **no finite payback** (`ESTIMATE:`).

## Sensitivity Analysis (What Breaks the Model)

| Driver / Stress Case | Base Input | Exact Break-Even Bound | Executable Gate | Impact on 12m Net Contribution (`ESTIMATE:`) |
| --- | --- | --- | --- | --- |
| `clara_payables_share_of_wallet_pct` | 35.0% | 32.1438% (25,715 tx) | >= 32.15% | 32.1% yields -R$ 240; each 1 pp drop cuts R$ 5,600 |
| AP float holding duration | 15.0 days | 14.1429 days | >= 14.15 days | 14.0 days yields -R$ 2,667; 13.8 days yields -R$ 6,400 |
| Incremental float attribution | 100.0% | 94.2857% | >= 94.29% | 90.0% attribution flips Net Contribution to -R$ 12,000 |
| Net float yield spread | 8.0% | 7.5429% | >= 7.55% | 7.5% spread cuts Base Revenue to R$ 262,500 (-R$ 1,500 Net) |
| Blended variable COGS per payment | R$ 3.00 | R$ 3.5714 | <= R$ 3.57 | R$ 3.60 COGS flips Net Contribution to -R$ 800 |
| **Combined Adverse Stress Case** | 25% SoW, 12d float, 7.0% spread, 90% attrib, R$ 3.50 COGS | — | — | Revenue R$ 126,000, COGS R$ 70,000, GP R$ 56,000, Net **-R$ 124,000** |

## Assumptions & Evidence Gaps

- ASSUMPTION: Phase A local mock costs R$ 40,000 one-time and requires no live processor fees.
- ASSUMPTION: Pilot models R$ 500,000 monthly TPV per company and R$ 3,000 ticket. Float uses 15 days at 8.0% spread.
- ASSUMPTION: COGS uses 100%, 75%, and 50% boleto mix at R$ 2.00 boleto and R$ 0.40 Pix fees.
- EVIDENCE GAP: Verified eligible bill TPV, ticket distribution, rail mix, and retry counts await `bills.csv` and `payments.csv`.
- EVIDENCE GAP: Incremental AP balance counterfactual, net CDI spread, and day-count convention await Clara Treasury sign-off.
- EVIDENCE GAP: Contracted CIP/Pix clearing fees, vendor minimums, infrastructure costs, and support handling time await Finance and Ops verification.

*Last Updated: 2026-12-23*
