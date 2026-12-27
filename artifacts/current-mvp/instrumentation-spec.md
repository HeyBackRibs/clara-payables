# Instrumentation Spec

## Overview

The [90-day proposal](../clara-session/exec-one-pager.md) adds features to the ongoing 40-company [production pilot](launch-plan.md#production-pilot). New features require legal, safety, provider and Finance clearance. The proposal authorizes neither payments nor spending. The [weekly boleto run](prd.md) models one local workspace with operator, approver and admin roles. It cannot move real funds. Separate standard runs, deliberate faults, historical imports, rehearsals, sandbox and live evidence. Assign fixtures before execution. Never remove unexpected failures or infer adoption from simulations.

Use `America/Sao_Paulo` throughout. Record each report's source, coverage, window and as-of timestamp. Recompute affected windows after late outcomes and reversals. Preserve the original gate decisions. Use integer BRL centavos, exact ratios for comparisons and Decimal for display. Return `INSUFFICIENT_DATA` for missing inputs, incomplete coverage or zero denominators; never substitute zero.

## North Star Metric

**Proposal: `standard_boleto_share_pct`.** Across all 40 firms, select standard cobrança by printed `bills.due_date`. Map DDA, upload and typed aliases to one validated 44/47-digit code per company. Join outcomes through those aliases. Divide principal with confirmed, unreversed Clara Conta `PAID` settlement by **all** unique standard principal due, times 100. Include external, unknown and unpaid obligations in the denominator, even when CIP blocks dispatch. Count `bills.amount_centavos` once per canonical key. Exclude charges, retries, utilities and Pix.

Day 1 starts the production P0 canary. Target 42–45% at Week 6 and 46–49% at Day 90, each over the last seven due dates inclusive. Target 38–41% cumulatively over Days 1–90. Divide period sums, never average weekly percentages. Compare with the [25.16% baseline](#pilot-baseline); file use and rollout cohorts do not establish causality.

**Existing report, diagnostic only:** `clara_payables_share_of_wallet_pct` retains its daily 40-company window from D−89 through D inclusive. Group by `(company_id, bill_id)` before joining outcomes. Count immutable principal once per bill ID.

| View | Denominator | Numerator | Result |
| --- | --- | --- | --- |
| Total Observed Share | All unique due principal, including unpaid, unsupported and other-bank bills | Same bills with a confirmed Clara Conta `PAID` settlement as of reporting, excluding `REVERSED` | 100 × numerator / denominator |
| Eligible-Rail Share | Restrict the same cohort to valid 47-digit cobrança and historical Pix with verified company entitlement on the printed due date | Apply the identical restriction to Clara principal | 100 × numerator / denominator |

Use effective-dated company entitlement records for read-only pilot analytics. Neither this history nor `ap_pix_rail_enabled` permits operational Pix. Exclude utilities from eligibility. Missing or ambiguous entitlement history blocks the affected view, not Total Observed Share. Keep external settlements in applicable denominators only. Use `bill_external_settlements` or verified export provenance; absence of a Clara settlement does not prove external payment.

**Illustrative example:** Clara pays 6,000 centavos of boleto principal. Another bank pays a 2,000-centavo boleto. A utility adds 2,000 centavos. Total Observed Share equals 60%; Eligible-Rail Share equals 75%. Reversing the Clara payment reduces both numerators to zero without changing either denominator.

## Pilot baseline

Follow [Internal pilot reporting](../../README.md#internal-pilot-reporting) in a fresh, dedicated database. Use `--through 2026-10-31` for both import and report. The 90 days cover 3 August through 31 October 2026 inclusive in São Paulo. Use outcomes from the loaded snapshot. Do not mix mock events into this history.

**Import receipt:** All seven files contributed 13,058 accepted rows and zero quarantined rows.

| File | Rows | Full export context |
| --- | ---: | --- |
| Companies | 40 | 19 use other-bank files and 21 do not. Approval rules: 26 none, 10 one, 4 two. |
| Invoices | 2,481 | R$12,684,545.35 |
| Installments | 4,016 | R$12,684,545.35; matches invoices |
| Bills | 4,130 | R$12,831,794.71 before normalization |
| Payments | 2,148 | R$7,318,849.45 across all attempts, not settled TPV |
| Provider calendar | 153 | 1 August–31 December; 104 business days, 17:00 cutoff, no verified opening or closing hours |
| Requests | 90 | 38 companies across 1 August–31 October; 89 requests fall inside the 90 days |

### Due principal

Select bills by printed due date. For normalized views, map bills and outcomes to the same canonical key before grouping. For the legacy report, retain `(company_id, bill_id)`. Left join one Clara settlement indicator per key. Keep unpaid bills.

| View | Clara / total centavos | Clara / total count | Share by value |
| --- | ---: | ---: | ---: |
| Standard cobrança only, normalized obligations (North Star) | 146,757,801 / 583,365,642 | 437 / 1,598 | **25.16%** |
| Total Observed Share, legacy bill IDs | 270,199,717 / 792,338,273 | 899 / 2,342 | 34.10% |
| All types, normalized obligations | 259,941,231 / 699,336,259 | 890 / 2,065 | 37.17% |

- Neither normalized view measures Eligible-Rail Share.
- Only standard boletos show payments at other banks. All-type shares describe visible obligations, not the full cross-bank wallet. Use standard boletos for the external comparison.
- Convert validated 44-digit barcodes to 47 digits for matching. Retain other types and unverified codes by ID only in all-type views.
- Count principal once per obligation and credit any confirmed Clara settlement once. The import contains 518 extra bill IDs, including 277 due in this window. No matches conflict on payee, installment, amount or due date. Withhold normalized results on any such conflict.
- Other banks settled 1,080 normalized standard boletos due in the window (R$4,109,328.16). All came only from DDA and show no Clara attempt. Another 81 (R$256,750.25) lack a known settlement. File users show 9.47% normalized standard boleto share versus 47.55% for other companies.

### Settlements and activity

Select unreversed Clara `PAID` rows by `settled_at_sp`, **without a due-date filter**. Join back to all bills by company and bill ID for principal and type. Count each paid ID once for TPV. Count distinct companies per week, not attempts.

- `settled_tpv_brl`: 275,100,831 centavos (R$2,751,008.31) across 916 IDs, averaging R$3,003.28. These include 17 due after October, outside the wallet numerator. Gross payments total R$2,756,048.68 including R$5,040.37 in charges.
- The boleto rail accounts for 581 settlements: 452 standard boletos and 129 utilities. Pix accounts for 335. Other banks separately show 1,083 settlements, including three due after October.

| `weekly_active_paying_companies` out of 40 | Weeks 1–6 from 3 August | Weeks 7–12 from 14 September | Week 13, 26–31 October (partial) | Full weeks at >= 32 |
| --- | --- | --- | ---: | ---: |
| All types | 1, 11, 6, 24, 25, 34 | 31, 33, 35, 35, 35, 35 | 37 | 6/12 |
| Standard boleto only | 0, 0, 1, 12, 14, 25 | 20, 22, 21, 24, 25, 24 | 24 | 0/12 |

Including the partial week, all types reach 32 in 7/13 weeks. Standard boletos alone never reach 32. Do not attribute historical Pix or utility activity to the MVP.

### Attempt proxy and missing evidence

The export records 1,065 Clara attempts: 916 `PAID`, 135 `REJECTED` and 14 `FAILED`. Order Clara rows by `attempted_at` across each obligation's history. Compare the earliest status with any eventual `PAID` status. Keep retries in the history, never as new first attempts. If tied first timestamps yield different outcomes, withhold the affected proxy until the source confirms order. Do not break ties by arbitrary IDs.

| Historical grouping | First row paid | Eventually paid |
| --- | ---: | ---: |
| Company + bill ID | 778/920 | 916/920 |
| Normalized, all types | 771/911 (84.63%) | 907/911 |
| Normalized, standard boleto | 335/446 (75.11%) | 443/446 (99.33%) |

First standard boleto misses comprise 80 `AFTER_CUTOFF`, 23 `AMOUNT_BELOW_UPDATED_VALUE`, 6 `PROVIDER_ERROR` and 2 `REJECTED_BY_APPROVER`. The export includes refusals before execution. Neither first-row nor eventual success proves eligible dispatch performance.

Return `INSUFFICIENT_DATA` for the following measures. Historical signals neither pass gates nor trigger rollback.

| Measure | Missing evidence and investigation leads |
| --- | --- |
| Eligible-Rail Share | No company Pix entitlement history on due dates. |
| Conversion and approval turnaround | No complete draft starts, submissions, approval pairs or verified business hours. |
| First-attempt success and cutoff accuracy | No verified dispatch sequence, boundary decisions or flag history. A cutoff rejection alone cannot establish rollover accuracy. |
| Duplicate payouts | Nine extra Clara `PAID` records across three companies total R$102,641.49. Reconcile ledger debits and reversals. Complaints from two firms alone do not confirm cross-bank duplicates. |
| Utility leakage | 145 historical 48-digit bills show 155 attempts and 129 payments (R$141,233.22). Imports do not establish operational acceptance. |
| Pricing and coverage | Historical quote replay matches 452/452 standard boleto settlements (R$ 0.00 delta). Confirm general pricing rules with the provider. Audit 11 scheduled `AFTER_CUTOFF` cases against dispatch logs. Investigate 363 due NF-e installments without bills (R$1,092,919.29); never impute boleto principal. Of 78 unlinked DDAs across all dates, 59 matured (R$206,409.35). |
| Actual float, yield, costs and contributions | No Treasury balance series, attribution, verified spread or complete cost ledger. Keep [incremental scenarios](pnl-model.md) separate. |

## Input (Leading) Metrics

**P0 production canary.** Reaching 3 → 10 → 40 firms by Day 14 is a [volume-dependent stretch, not a forecast](launch-plan.md#production-pilot). Record CIP/Núclea `sacado eletrônico` opt-in per CNPJ before DDA queue access, including guided dry-runs. Freeze each roster before exposure using the largest verified upcoming eligible queues among opt-ins. Never use this ranking to assign experiment arms.

**Stage sample.** Select each firm's first actual dispatch per canonical standard boleto across its full history before applying the [eligibility rules](#guardrail-metrics). Assign each eligible dispatch to the active P0 stage by original dispatch time and firm exposure. Count all qualifying production dispatches from stage entry through the decision. Apply late outcomes to their original dispatches. Never pool stages or count retries, historical imports, rehearsals, sandbox or injected traffic.

**Promotion.** Each stage, including 40 firms, needs >= 20 eligible standard first actual dispatches, not 20 firms. Require all outcomes to resolve, >= 95.0% unreversed `PAID`, zero duplicate payouts and R$ 0.00 per-item ledger drift. Hold below the floor or with any unresolved outcome, even on Day 14. For example, 19/19 holds; 19/20 with one definitive failure meets the volume and rate gates only. This floor applies neither to individual feature arms nor to the separate 50/200 mock samples.

**Live feature canaries, Weeks 3–5 at earliest.** Start only after the 40-firm stage clears. Preserve three full test weeks before expansion or Preview. Delay those decisions if necessary, not the original Days 1–90 measurement window. Never extend the pilot or start charging automatically.

Freeze disjoint firm IDs before feature exposure: Core 10, Liquidity 19, Governance 4, P0 only 7. Prevent cross-arm user exposure. Keep assignment, exposure, eligibility and outcome timestamps by opaque ID in restricted records. Show counts alongside rates. Exclude guided dry-runs and P0-only exposure from feature results. Record responses in a separate restricted rollout feedback log. Never edit the [seven historical exports](#pilot-baseline).

| Arm | Live evidence and denominator | Independent promotion gate |
| --- | --- | --- |
| Workflow Core | Active = distinct exposed firms with at least one eligible standard boleto due during exposure in the test window. Use **all active firms** for both ratios. Count each firm once for settling multi-date weekly runs in at least two distinct printed due weeks. Count a run only after every dated release settles. For each active firm, log confirmed Import CNAB prompt delivery and an explicit yes/no answer to “Do you require a file?” Count each firm once: any yes means yes; otherwise require an explicit no. A click alone proves neither delivery nor an answer. Missing delivery confirmation or a missing answer means unknown, never no. If any firm is unknown, return `INSUFFICIENT_DATA` and hold Core. Otherwise divide yes firms by all active firms. | >= 50% repeat completion **and** < 20% CNAB reliance |
| Liquidity | Divide [closed firm-date gaps](#liquidity-funding) fully funded by linked inbound self-funding Pix through cutoff by all closed gaps. Record Open Finance ITP interest only after insufficient-funds abandonment. Neither prompt clicks nor QR creation count as funding. | >= 35% of closed gaps |
| Governance | Group every dual-approval request by submission week during the test. Measure submission to final distinct approval and check mature requests below. Audit **every** decision and release against maker identity, both approvers and the firm’s configured value tiers (e.g., CFO sign-off at >= R$50,000). Block unsupported mandates within Governance. | Completed median <= 8 verified business hours, majority on time among mature requests and zero maker-checker bypasses |

**Core example:** Group by firm and Monday of the printed due week in São Paulo, not settlement week. Require at least two scheduled payment dates per qualifying weekly run. Splitting one week's bills into two settled multi-date batches earns one week, not repeat use. A settled multi-date run for another due week establishes repeat use. Retries never add weeks.

**CNAB example:** Of 10 active firms, 1 answers yes, 4 answer no and 5 stay silent. Return `INSUFFICIENT_DATA` and hold Core, just as if no firm received the prompt. With confirmed delivery and answers from all 10, 1 yes (10%) passes the CNAB gate; 2 (20%) fail.

**Governance evidence.** Count each request once across the full test window, not per signer or batch member. Take the completed approval median using verified business hours, averaging the middle two durations for even counts. Require at least one completed approval. Report pending ages, rejections and cancellations separately and audit every disposition.

**ASSUMPTION: Product must confirm this backlog safeguard before exposure.** Require more on-time approvals than misses. Approval through eight business hours is on time. Count late approvals, requests still pending at eight hours and cancellations for approver delay or unavailability as misses. Never count a miss twice. A later approval replaces its pending observation, not its original submission time. Exclude younger pending requests from the calculation and refresh their ages at each decision.

Exclude documented independent rejections and unrelated cancellations only if they preceded the deadline. Never erase a missed deadline through a later cancellation or rejection. Missing reasons, incomplete evidence or no completed approvals yield `INSUFFICIENT_DATA` and hold.

**Examples:** One two-hour approval and nine requests pending for 40 hours fail 1–9, even if all nine later cancel. One two-hour approval, two pending for 40 hours and three pending for one hour fail 1–2. The three recent requests do not improve the score.

Honor existing policies. For Liquidity firms with `none`, use final submission authorizing payment as the approval point. Add no Governance approvers or value-based restrictions in Core or Liquidity, including single-user and `none` accounts. Always enforce beneficiary, funding, authorization, registry and execution checks.

From Week 6 at earliest, automatically expand passing Core and Liquidity features within prior approvals only while live safety gates hold. Require recurring supplier payments to shift to Clara at positive measured [incremental unit contribution](#pilot-economics). Offer Governance only through [opt-in Pro Preview](#pro-preview-measurement) under its own gates and approvals. Hold failing or unmeasurable features independently. Disable exposure without reversing final payments. Keep CNAB and ITP prompts non-executing; never accept files or initiate debits through them.

### Liquidity funding

**Decision cohort.** Include every gap opened during Liquidity exposure once the payment date's inclusive provider cutoff has passed. Count by original firm and date, including abandonment misses. Keep future gaps pending outside both counts, even if funded early. Revisit them at each decision. Missing calendar evidence, incomplete required observations for closed gaps or no closed gaps mean `INSUFFICIENT_DATA`. Do not wait for observations not yet due.

**Example:** At the start of Day 36, one of two closed gaps has funding. A third opened on Day 34 for Day 40. Score 1/2 (50%), not 1/3. Include the third only after its Day 40 cutoff. An unfunded third gap then gives 1/3, below 35%. Recheck the gate on each close or correction; hold further expansion if it fails.

At each approval or reapproval, evaluate the firm's entire approved schedule across batches in ascending payment-date order. Include the newly authorized obligations. For `none`, use final submission. Take D−1 readings at 09:00 `America/Sao_Paulo` on the preceding calendar day, including weekends. This proposed observation time does not set dispatch hours. If approval comes later, including on payment day, use approval instead of a retrospective D−1 reading. Always check funding immediately before each release.

Use one consistent ledger snapshot per reading, in centavos. For each date, calculate:

1. `O`: outstanding scheduled principal and charges for that date. Exclude canceled items. Subtract matching active holds or posted debits exactly once. A debit replaces its hold. A released hold no longer covers a still-scheduled obligation.
2. `A`: sum of `O` for all earlier dates. `F` is free Clara balance, already net of holds and debits. Allocate `available = max(0, F − A)` to the current date before considering later dates. Do not subtract holds or debits from `F` again.
3. At approval or D−1, `O > available` opens one firm-date gap. Offer the Pix top-up. Retain the gap after funding or abandonment. A release check alone cannot open a gap.

Verify inbound Pix self-funding and link each qualifying ledger credit by unique ID to one open firm-date gap. Never reuse it across dates or gaps. Count only cleared credits after gap detection through the last pre-release funding check, no later than the payment date’s cutoff. For unreleased gaps, record the final funding check at cutoff. Use that date’s `provider_calendar.boleto_cutoff_time` inclusive in `America/Sao_Paulo`. The [historical 17:00 cutoff](#pilot-baseline) is not a default. Without calendar evidence, do not send.

**Peak need without linked Pix.** Let `C` be this gap's linked credits through the reading, net of reversals then known. Let `M` be the matching holds and debits subtracted from this date's obligations in step 1. Include earlier batches on this date, even after settlement. Never count both a hold and its replacement debit.

For measurement only, restore `M` to both demand and resources before removing `C`. This keeps linked funds already spent on the schedule in the calculation. Preserve unrelated movements and earlier dates' priority.

`shortfall = max(0, (O + M) − max(0, F + M − C − A))`

Take the largest shortfall across approval, D−1 when applicable and the final check. Reconcile each snapshot to the ledger. Never restore `M` to spendable funds or use this calculation to authorize a release.

Require unreversed linked credits covering that peak and `available >= O` at the final check. Verify matching coverage for earlier releases. Never add credits to `F` again. Recompute coverage after late reversals. Count documented abandonment without funding as a miss. Missing required readings, ledger coverage, allocation evidence or cutoff yield `INSUFFICIENT_DATA` and block promotion.

**Illustrative [Liquidity gate](#input-leading-metrics) cases:** Assume complete records and four distinct gaps.

| Gap | Readings and result |
| --- | --- |
| Rising need | R$100 short at approval, R$300 short at D−1. R$100 Pix fails even if an unrelated deposit closes the balance. |
| Embedded credit | R$500 scheduled against R$400. Linked R$100 Pix brings D−1 and final funds to R$500. Adjust both to R$400. The peak is R$100, not R$200. Count one success. |
| Reversal | A linked R$100 credit covers R$100, then reverses. Remove the success, not the gap. |
| Cutoff | R$100 clears just after cutoff for a R$100 gap. Count a miss. |

Only 1/4 (25%) passes funding, below 35%. If the fourth credit clears exactly at cutoff with full funds verified then, 2/4 (50%) meets the funding gate.

**Allocation checks, separate from those four gaps:**

- **Two batches on one date:** Two R$100 payments share R$100 free. One linked R$100 Pix closes the R$100 gap. After the first hold, `O` and `F` both equal R$100. After its debit replaces that hold, both still equal R$100. The peak remains R$100 and the gap counts as funded once.
- **Another approval on that date:** Start with two R$100 payments, no funds and then R$200 linked Pix. Approve a third R$100 payment before or after the first R$100 hold. In reais, `(O, F, M)` changes from `(300, 200, 0)` to `(200, 100, 100)`. Both give R$300 peak need with `C = 200` and `A = 0`. A later unrelated R$100 deposit provides enough cash but fails the Pix test. Another linked R$100 instead meets both tests.
- **Monday and Tuesday:** With R$500 free and R$500 due each day, only Tuesday opens a R$500 gap. Before Monday's hold, Tuesday has `F = A = R$500`. After the hold or debit, `F = A = R$0`. Either way, Tuesday has zero available.

### Existing workflow diagnostics

Keep these targets separate from live feature gates. A paying company differs from an active Core firm.

| Metric | Grain, calculation and source | Target |
| --- | --- | --- |
| `weekly_active_paying_companies` | Per pilot week, count distinct cohort companies with at least one unreversed Clara `PAID` bill by `settled_at_sp`. A paid batch member qualifies once, even in a partial batch. Show count and count / 40. | >= 32 of 40 |
| `bill_upload_to_submission_conversion_pct` | Group `ap_payment_draft_started` by start week. Divide distinct starts reaching `ap_payment_submitted` by every distinct `(company_id, draft_id)` start, times 100. Retain abandonments and cancellations. Count repeated uploads and batch submissions once per draft. | >= 80.0% |
| `median_approval_turnaround_hours` | Group `one_approver` requests by submission week. Median of request-level business hours to approval; average the middle pair for even counts. Show pending, rejected and canceled counts separately. | <= 8.0 business hours |

Start once when New Payment opens, before source selection. Keep the same `draft_id` across switches. Join `ap_bill_uploaded` and `ap_payment_submitted` to starts by company and draft, retaining unmatched starts. For submitted drafts, join the submission's company and bill IDs to `bills.source` at submission time. Without submission, use upload for a linked upload and otherwise retain unselected. Report actual upload presence separately. Missing source history blocks the affected breakdown, not the overall conversion rate.

**Conversion tests:** Open and immediately close the modal. Expect one unselected start and zero submissions. In another draft, type, switch to upload and submit. Expect one upload start in the final breakdown, no typed duplicate and one submission. Together the drafts yield 1/2, or 50%.

Pair `ap_payment_submitted` with `ap_payment_approved` by company and individual payment, or `ap_batch_approved` by company and batch. Collapse simultaneous member submissions to one start per batch. Validate against the policy snapshot. Ignore automatic approvals and member-level approval duplicates. Pending reassignment preserves the start. A new submission after cancellation starts another request.

For each business date, intersect `[submission, approval)` with `[business_open_time, business_close_time)` from `provider_calendar.csv` or verified provider hours. Sum positive overlap in seconds per request, then divide by 3,600. Skip non-business days. Missing dates, business hours or required timestamps yield `INSUFFICIENT_DATA`. Never use `approval_latency_ms` or the boleto cutoff as business hours.

**Illustrative example:** Three members share one approval. Two hours before close plus one hour after the next business opening contribute one three-hour observation.

### Pro Preview measurement

Keep pricing prompts off through Week 5 and until all three test weeks finish. Require the [full Governance gate](#input-leading-metrics) and every safety, evidence and approval clearance before inviting any firm. One approval in two hours against nine overdue requests blocks invitations. Disclose [future terms](prd.md#pro-preview-and-ga-pricing) before explicit opt-in. Never enroll firms automatically, including the four Governance firms. Audit mandatory approvals through decline, timeout and exit. Preview covers advanced governance, not full export. Keep the basic NF-e match badge free.

Use restricted production records keyed by opaque company ID. Timestamp eligibility, first delivered invitation, terms disclosure, response, opt-in and exit. Retain the terms version and subsequent changes without restarting exposure. Report cumulative counts and denominators weekly through Day 90 by original arm. Break down invitee outcomes by first invitation week. These measures add no promotion gates.

| Signal | Calculation |
| --- | --- |
| Reach and opt-in | Divide invited firms by all firms ever eligible through cutoff. Divide firms explicitly opting in after disclosure by all invited firms. Retain exits in uptake. Split remaining invitees into declines, timeouts and pending decisions. |
| Repeat use | Divide firms completing advanced approvals in at least two distinct pilot weeks by all opt-ins. Count each fully authorized request once at final approval during Preview. Exclude canary use, retries and duplicate batch members. Show firms with less than two weeks of observation separately. |
| Nonbinding preference | Divide each latest stated choice by all invitees: pay R$ 390/month, seek a balance waiver, seek a Card waiver, neither, or no response. Ask separately about moving balances to Clara. Show yes, no and no response over the same denominator. Neither answer authorizes billing. |
| Funding and balances | From invitation through cutoff, report firms with fresh external funding over all invitees and net BRL from unique posted credits after reversals. Exclude internal transfers. Separately average daily closing Clara Conta balances per firm from the next full day through cutoff. Compare with Treasury’s no-offer estimate for the same days. Sum signed differences across invitees, including nonfunders. Show coverage and separate existing balances from incremental estimates. Never count a balance-day twice across AP float and waiver economics. |
| Supplier switching | Split North Star principal by printed due date before, on and after each firm's first invitation date, regardless of response. Keep never-invited firms separate. Show Clara and total principal and their ratio per group. Reconcile sums to the unchanged 40-firm measure. Do not infer causality. |

**Invitation comparison, not an expansion gate.** For the frozen recurring pairs, also report confirmed Clara, external, registry-confirmed unpaid and unknown principal in each invitation period. Include decliners. For a like-for-like comparison, use equal completed calendar days immediately before and after the invitation, bounded by pilot coverage. Keep the invitation day separate. Apply the [paired routing comparison](#pilot-economics) with the invitation boundary instead of arm activation. Show unmatched pairs, incomplete coverage and missing comparison windows separately; never treat them as switches.

**Example:** With R$200 due in each period, Clara moves from R$100 to R$200. If the other bank's principal drops from R$100 to zero, the matched shift is R$100. If unpaid principal falls instead, the shift is zero. Both shares rise from 50% to 100%. Neither result proves an invitation effect.

**Billing audit.** Daily, reconcile all 40 firms against Payables invoices and collections for service on Days 1–90. Require R$ 0 per firm for every feature without waiver tests. Flag any fee before credits or refunds, including later backbilling. Preview participation, repeat use, preference and funding never count as paid conversions.

**GA only.** Keep Core free. After Day 90, require both multi-level governance and full automated accounting export of NF-e and payment receipts. Verify separate explicit acceptance of paid terms by an authorized customer before activation. Never charge for delay, silence or refusal. Block billing until Finance defines the Card activity window and reversal rules.

- Report acceptances over all firms receiving GA offers by first offer month. Show former Preview participants separately.
- Each month, split active Pro company-months into balance only, Card only, both or neither. Count each once.
- Use monthly average Clara Conta balance >= R$ 100,000 or active Clara Corporate Card spend. Automatically waive R$ 390 only while either qualifies.
- Reconcile R$ 0 waivers and R$ 390 invoices separately. Show unpaid invoices and reversals.
- Count each firm once at its first fully collected, unreversed Pro fee, even after earlier waivers. Divide payers through cutoff by all firms in each GA offer cohort.

### Pilot economics

**Interim expansion decision.** Evaluate Core and Liquidity separately after [three full test weeks](#input-leading-metrics), no earlier than Week 6. Use completed São Paulo calendar days of feature exposure through the day before each decision. Include every exposed firm, even without settlements. For an on-time full-arm launch on Day 15, the first window is Days 15–35. A delayed start shifts that window, not Day 90.

Before exposure, Finance and Treasury freeze the no-feature comparison for the same firms and dates. Keep P0 in both scenarios. Compare the following on identical firm-days, preserving negative differences:

1. Sum each day's actual minus expected AP prefunding at the reconciled 23:59 close. Multiply each daily difference by that day's realized annual net spread divided by 360, then sum. Never apply attribution twice.
2. Subtract actual minus expected variable costs incurred over those days, including failed work. Use the cost ledger below.
3. Divide by actual minus expected unique, unreversed Clara standard boleto settlements over those days. Count each canonical obligation once per company. Exclude shared costs, build and Pro revenue.

Require both a positive incremental settlement count and positive unrounded unit contribution. Hold on missing evidence, unresolved outcomes or an incomplete test window. Never fill future days or substitute modeled inputs. Recompute on corrections. The separate recurring-supplier switching and safety gates still apply.

**Recurring supplier switching.** ASSUMPTION: Product must confirm the 90-calendar-day baseline immediately preceding each arm and the strictly positive net principal threshold before exposure. Freeze company and verified supplier pairs with at least two distinct standard boletos due in that baseline. Use the [recurrence rule](opportunity-assessment.md#go-to-market-strategy) without a ticket ceiling. This test does not depend on Preview invitations.

Use printed due dates and count each canonical obligation once, excluding charges. Divide each pair's Clara and external principal separately by **all standard principal due for that pair in the baseline**, including unpaid bills. Use exact ratios. Only settlements before the firm's recorded activation establish its baseline routes. Correct late evidence of those settlements or their reversals. Report later payments of baseline bills separately; they never change the baseline or earn switching credit.

For the current comparison, select obligations due on the firm's completed exposure days. Exclude obligations already settled or irrevocably routed through any bank before that firm's recorded arm activation. Apply this exclusion to **both actual and expected principal**, not to the baseline or the [North Star](#north-star-metric). Verify timing against dated settlement and routing evidence.

Use reconciled, unreversed Clara settlements and registry-confirmed external settlements. Registry-confirmed open or unpaid items contribute zero to both routes but remain in principal due. Assess baseline status immediately before activation and current status at the decision timestamp. Never infer unpaid status from a missing attempt. Hold for missing coverage or conflicting routes. Recompute current outcomes after late settlements, reversals or corrections. Preserve original decisions and independent execution safety holds.

**ASSUMPTION: Product must approve this conservative switching proxy.** Multiply each pair's comparable current principal due by each baseline route fraction. On those same bills, calculate Clara gain (actual minus expected) and external decline (expected minus actual). Take the smaller signed change. This caps gains at the matching decline in other-bank payments and retains losses.

**Check for selection bias.** Repeat the calculation separately on the pair's full current due principal, including prepayments through either bank. Use the same baseline. Take the lower of the two signed results for that pair. This check can reduce credit but never create it. With no comparable bills, use zero for the comparable result. Sum pair scores without rounding. Require a strictly positive sum in each arm independently. No comparable volume means no promotion. Report both comparisons and unpaid principal separately. Neither comparison proves causality.

**Unchanged routing:** In both periods Clara settles R$100 and another bank settles R$100 early. Excluding the current external prepayment suggests a R$50 gain on the remaining R$100. The full R$200 comparison shows no change. Score zero.

**Early settlement:** A firm starts Core on Day 15. Clara paid a R$1,000 boleto on Day 14, due Day 16. Include it in the North Star and full-principal check only. Exclude it from both comparable amounts. If it is the only current bill, hold expansion.

**Collection versus switching:** R$100 paid at Clara and R$100 confirmed open give a 50% Clara baseline and 0% external. On R$200 now paid at Clara, the R$100 gain has no external decline. Score zero. Paying the open baseline bill after activation leaves that 50% unchanged. If late evidence instead shows Clara settled it before activation, correct the baseline to 100%.

**External displacement:** If the second baseline bill instead settled elsewhere before activation, each route has 50%. The same R$200 current Clara settlement gives R$100 Clara gain and R$100 external decline. Score +R$100.

**Example:** Two R$100 payments switch from exclusively external suppliers to Clara. One R$10,000 payment switches from a Clara-only supplier to another bank. Count rises by one; principal falls R$9,800. Hold even if unit contribution passes.

**Final reporting.** Use the full [90-day P&L](pnl-model.md) settlement window separately from the due cohort. Divide centavo sums by 100 for BRL. Do not extrapolate interim results or add them to these totals.

| Driver | Calculation and evidence |
| --- | --- |
| `settled_tpv_brl` | Sum original principal once per unique Clara bill with `settled_at_sp` in the window and current `PAID` status. Remove reversals. Divide by settled bill count for average ticket. Report settlement counts and percentages by rail. |
| `avg_float_balance_brl` | Reconcile each firm's daily 23:59 posted snapshot to its ledger. Sum Treasury-identified AP prefunding across companies each day, then average all 90 daily totals. Exclude unrelated balances. Compute implied float days as average AP float × 90 / settled TPV. |
| `float_yield_revenue_brl` | For each of 90 days, subtract Treasury's no-initiative AP balance estimate from actual AP balances. Multiply each signed daily difference by its realized annual net spread divided by 360. Sum without intermediate rounding. Apply attribution once. Exclude payment fees and card retention. Only constant-spread scenarios use average incremental balance × annual net spread × 90 / 360. |
| Actual `variable_rail_and_registry_cogs_brl` | Sum actual costs once per `cost_event_id` by incurred date, including unsuccessful work. Divide by settled count for actual unit COGS. Match costs to the ledger; never add log copies. |
| Incremental variable COGS | Report actual costs minus expected costs without the initiative. Show both inputs and their signed difference. Use the same company-days and Finance-approved comparison as incremental yield. Missing baseline costs are not zero. Compare only the difference to the incremental pilot scenario. |
| Incremental unit contribution | Divide incremental gross profit by additional unique standard settlements versus the same counterfactual. Require positive incremental count and contribution. Keep shared OpEx and build separate. |
| Contribution | Incremental gross profit equals incremental yield minus incremental variable COGS. Subtract recurring OpEx for operating contribution, then upfront build for Net Contribution. Include no pilot Pro revenue. Never double-count balance yield or credit card retention. |

**Variable-spread example:** R$10,000 above expected for 45 days at 10% earns R$125. R$10,000 below expected for 45 days at 6% subtracts R$75. The average difference is zero, but yield is R$50. After R$25 incremental variable costs, contribution is R$25.

**Cost reconciliation:** R$1,000 actual less R$900 expected costs gives R$100 incremental COGS. On R$200 incremental yield, incremental gross profit is R$100. With ten extra settlements, unit contribution is R$10.

**ASSUMPTION:** Model R$2.45 per DDA settlement and 8% annual net spread on a 360-day basis. Break-even needs 2.20 incremental float days for Core and 2.90 days for the full external mix. At constant mix, 47.2% exit share implies R$1.29M and 338 extra settlements per quarter, not ramp-period results. See [unit economics](pnl-model.md#unit-economics--breakeven).

Finance must supply a unique cost ledger with opaque `cost_event_id`, company, incurred timestamp, component, source reference and integer centavos. Include refused calls, timeouts, status lookups, retries, storage and support even without settlement events. Reuse the charge ID across records, not across distinct charges. Treat unverified amounts as unknown, not free.

## Guardrail Metrics

Apply the following checks per stage and continuously during execution. Separate standard performance from fault expectations. Enforce safety across both datasets. For live gates, group dispatch history across all canonical aliases. Require zero duplicate payouts, R$ 0.00 per-item ledger drift and >= 95.0% eligible first-attempt settlement success. Never pool sandbox and live samples.

| Metric | Observation and calculation | Target |
| --- | --- | --- |
| `first_attempt_settlement_success_rate_pct` | Order actual dispatches by time across all payments for each company + bill, including replacements. Select the first before filtering by window. Exclude user-canceled drafts and `ALREADY_PAID_ELSEWHERE`, never promote a retry. Divide first attempts currently `PAID` by all eligible first attempts, times 100. | >= 95.0% |
| `duplicate_payout_count` | Count each extra `DEBIT` entry once if an earlier debit shares company + bill or company + canonical boleto code. Inspect full history across keys, batches and individual payments. Reversals never erase incidents. | 0 |
| `utility_bill_leakage_count` | Count distinct accepted 48-digit payable operations at ingestion or dispatch from boundary audit records. Exclude read-only imports and correctly blocked attempts. | 0 |
| `cutoff_rollover_accuracy_pct` | Divide correct boleto decisions by all required observed decisions, times 100. Compare each boundary's recorded action and date with an independent calendar calculation. Missing observations block the score. | 100% |

**Provisional stage rate:** Keep unresolved `PROCESSING` attempts in the denominator, not the numerator. Show their count, age since dispatch and held centavos. Block promotion on any unresolved attempt. Poll status with the original key and flag ages above the provider SLA separately. Never resend unknown, settled or externally paid obligations.

**Rollback decision:** Group eligible standard first attempts by original dispatch time. Exclude provably unsent reservations. Compute 100 × unreversed `PAID` / resolved attempts. Keep definitive failures and subsequently reversed settlements in the denominator. Never credit a successful replacement to the original attempt. Independently of stage promotion, trigger rate rollback below 90.0% with >= 20 resolved eligible dispatches in any rolling 60 minutes. Apply [safety stops](#alert-thresholds) immediately without a volume floor.

**Additional production count stop.** Require Product and Risk sign-off before [P0](launch-plan.md#production-pilot). Never apply this rule to mock rehearsals. Across all exposed pilot firms, start at live enablement or the last signed incident restart. Identify each attempt by `(company_id, attempt_id)`. Order resolved eligible standard first actual dispatches by original dispatch instant, then `attempt_id`, then `company_id`, all ascending. Compare IDs bytewise in UTF-8. Skip unresolved attempts. At every position, examine that dispatch and up to 19 preceding resolved dispatches. No time expiry or stage reset applies.

Stop on the third definitive failure or reversal in any such window, even before 20 resolutions. Count each affected attempt once. On late resolution, insert the attempt in dispatch order. On reversal or correction, update its outcome in place. Recheck every affected window, not just the newest one. Retain earlier incident histories and evaluate their corrections within their original boundaries. Preserve stage samples across restart. Never clear an incident automatically.

For TASK-004 through TASK-009, persist restricted boundary audit records for acceptance and rejection, even without dispatch. Capture normalized rail classification without raw codes, decision timestamp, boundary, requested and effective dates, action, calendar version and flag snapshot. Count any accepted 48-digit utility at ingestion. Missing boundary evidence yields `INSUFFICIENT_DATA` and blocks promotion.

Check submission, approval, scheduled execution and every dispatch including retries. Immediately before each member send, recheck the master flag, rail restrictions, `provider_calendar`, cutoff and authorized terms. Start with the later of requested date and decision date. Roll non-business dates forward. On the decision date, accept equality with `boleto_cutoff_time`; roll later times to the next business day. Missing settlement dates require `CALENDAR_UNAVAILABLE` and no send. Track missing charge dates separately as `DUE_CALENDAR_UNAVAILABLE`; do not dispatch. Compare actual outcomes, not just `cutoff_rolled` on successful quotes.

If one boleto settles at cutoff, block the next member one second later. Preserve paid and uncertain items. Require `FAILED` with `AMOUNT_CHANGED` for the stale, provably unsent reservation and one `RELEASE` for its `HOLD`. Check `supersedes_payment_id`, fresh quote, OTP and distinct approval when policy requires it.

## Event Taxonomy

The existing mock events below do not establish live exposure, multi-date completion, prompt responses, funding or dual approval. Require independent live records for each gate. Prefix business keys with company_id. The envelope and member context below apply to every row.

| Event | Producer and trigger | Business key | Required properties |
| --- | --- | --- | --- |
| `ap_batch_created` | Builder saves weekly selection | batch_id | batch_id, week_start, item_count, requested_date |
| `ap_batch_approved` | Policy accepts automatically or distinct approver confirms OTP | batch_id + authorized_terms_hash | batch_id, approval_rule, approver_user_id, total_centavos, authorized_terms_hash |
| `ap_batch_dispatched` | Execution releases once after all holds | batch_idempotency_key | batch_id, batch_idempotency_key, item_count, total_centavos, effective_settlement_date |
| `ap_batch_completed` | Execution resolves all members | batch_id | batch_id, status, paid_count, failed_count, paid_centavos |
| `ap_dashboard_viewed` | Web opens Payments | event_id | user_role, active_tab, pending_count |
| `ap_payment_draft_started` | Web opens New Payment before source selection | draft_id | draft_id, entry_channel, source |
| `ap_bill_uploaded` | Upload handler records extraction result per file | cost_event_id | draft_id, cost_event_id, file_ext, file_size_bytes, extraction_status, ocr_cogs_centavos |
| `ap_bill_validation_rejected` | Validator blocks utility, invalid code or Pix | draft_id + boundary + event_id | draft_id, bill_type, rejection_code, boundary |
| `ap_registry_quote_fetched` | Registry mock returns quote and effective date | cost_event_id | draft_id, bill_id, cost_event_id, principal_centavos, fine_centavos, interest_centavos, requested_date, effective_settlement_date, cutoff_rolled, quote_cogs_centavos |
| `ap_payment_submitted` | Submission service accepts OTP once per payment or batch member | payment_id | draft_id, payment_id, bill_id, rail, principal_centavos, amount_centavos, requested_date, effective_settlement_date, is_scheduled, approval_rule |
| `ap_approval_policy_updated` | Admin changes policy or reassigns pending work | policy audit row | changed_by_user_id, old_rule, new_rule, approver_user_id, reassigned_payment_id |
| `ap_payment_approved` | Approver confirms Approve and Pay with OTP | payment_id | payment_id, approver_user_id, approval_latency_ms |
| `ap_payment_rejected` | Approver rejects with reason | payment_id | payment_id, approver_user_id, rejection_reason |
| `ap_payment_execution_attempted` | Execution dispatches after atomic hold | attempt_id | attempt_id, payment_id, bill_id, idempotency_key, cost_event_id, rail, attempt_number, pix_entitlement_verified_at_dispatch, requested_date, effective_settlement_date, clearing_cogs_centavos |
| `ap_payment_timeout_observed` | Rail reports dispatch timeout; processing continues | attempt_id | attempt_id, payment_id, bill_id, attempt_number, idempotency_key |
| `ap_payment_settled` | Ledger converts hold to debit on confirmed payment | attempt_id | attempt_id, payment_id, bill_id, attempt_number, rail, principal_centavos, amount_centavos, settled_at_sp |
| `ap_payment_failed` | Ledger releases hold on definitive failure | attempt_id | attempt_id, payment_id, bill_id, attempt_number, rail, rejection_code, external_paid_from |
| `ap_payment_reversed` | Ledger posts reversal | reversal_entry_id | payment_id, bill_id, reversal_entry_id, amount_centavos, reversal_reason |
| `ap_reconciliation_logged` | Reconciler appends an immutable log row | source log row | attempt_id, payment_id, idempotency_key, registry_quote_centavos, status, ledger_delta_centavos |
| `ap_account_balance_snapshot` | Balance job reads ledger at 23:59 local time | snapshot_date_sp | posted_balance_centavos, active_holds_centavos, available_balance_centavos, snapshot_date_sp |

## Properties

| Fields | Type and validation |
| --- | --- |
| Envelope | Require `event_id` (UUID), `occurred_at_sp` (offset ISO-8601 timestamp) and `company_id` (opaque string). Require `batch_id` for every member, including quotes, attempts and reconciliation. Use one submission timestamp for all members. |
| Other `*_id`, `*_key`, `authorized_terms_hash` | Opaque strings. Use stable non-replayable references for keys. Allow null approver for `none` and null `reassigned_payment_id` outside reassignment. |
| `*_centavos` | Exact signed integers. Allow null for unknown cost or an inapplicable historical Pix registry quote only. Keep the property present. |
| `*_count`, `attempt_number`, `file_size_bytes`, `approval_latency_ms` | Nonnegative integers; attempts start at 1. |
| `settled_at_sp`, `week_start`, `requested_date`, `effective_settlement_date`, `snapshot_date_sp` | Offset ISO-8601 timestamp for settlement; ISO local dates for the remaining fields. |
| `cutoff_rolled`, `is_scheduled`, `pix_entitlement_verified_at_dispatch` | Boolean. Keep the legacy Pix property false on every operational dispatch. Never infer authorization from historical values. |
| `source` | Emit event-only `source = unselected` on `ap_payment_draft_started` before choice. Never persist `unselected` as a bill source. |
| Remaining properties | Allowlisted enum strings per domain. Use `other_bank` for `external_paid_from` on external settlement, null otherwise. Map rejection and reversal reasons to safe categories before emission. |

Never export raw idempotency keys, personal data, raw reasons, OTPs, credentials, payment codes, documents, attachments or support notes. Keep canonical matching inside the restricted source. Reuse `event_id` on delivery retries. Bind audit and log emissions to their immutable source rows; retain distinct status observations. Quarantine conflicting repeats rather than choosing the latest arrival.

## Data Quality Checks

| Owner | Check before publishing or advancing |
| --- | --- |
| Data | Map companies, invoices, installments, bills, payments, provider_calendar and requests through the read-only adapter. Reconcile row counts and centavo totals including quarantine. Verify 40 company keys, tenant joins, enum coverage and unique principal. Historical policies grant no login. |
| Engineering | Match each source transition to its event and business key. Verify bill identity across replacement chains. Reject orphan rows, conflicting terminal outcomes and ambiguous first dispatch order. Never deduplicate away a second actual debit. |
| Payments on-call | Compare each payment's ledger to its latest reconciled outcome. Require one atomic `HOLD` per reserved item or none for the batch. Keep unknown holds active. Match one `DEBIT` on success, `RELEASE` on definitive non-settlement and one compensating `REVERSAL` after reversal. Check entry types and amounts independently; never net discrepancies across items. |
| Payments on-call | Rebuild posted balance from funding plus reversals minus debits. Subtract active holds for available balance. Compare both with snapshots and require zero per-item `ledger_delta_centavos` against `reconciliation_logs`. |
| Engineering | Join `payment_batches` to unique authorized members and their immutable quotes. Sum principal + applicable fine + accrued interest once per item. Use the original pricing rule, never today's calendar. Require identical authorized and dispatched totals. Keep `PROCESSING` until resolution. Compare paid centavos to member debits at completion. Require paid + failed = item count and `SETTLED` / `PARTIALLY_SETTLED` / `FAILED` for all / some / none paid. Track later reversals separately. |
| Engineering | Pre-032 quotes accrue from the printed date. Migration 032 counts only days after recorded `charge_from` at stored daily centavos. Preserve both legacy formats without assigning rates or repricing. For 10001 due 26 December 2026 and accepted on 29 December under 032, reconcile 200 fine and 3 interest. Keep the unknown hold until original-key confirmation, then debit 10204 once without resending. |
| Engineering | For new 033 quotes (`pricing_version = 2`), verify `charge_from` as the effective due date. Charge nothing beyond principal through that date. Afterward, count late days from `charge_from` but interest days from the printed date. Check the nominal fine and both rates even on time. With paired ppm rates, round the fine and aggregate interest separately using half-even centavos. With null rates, apply the fixed fine and multiply fixed daily centavos by interest days. Preserve explicit zeros. |
| Engineering | Resolve a pre-032 accepted timeout after upgrade using its original key. For 10001 due Friday 25 December 2026 and accepted Monday 28, preserve 200 fine and 9 interest. Expect one 10210 debit, not the new 10001 quote. Release the unsent Saturday sibling's 10207 hold once without dispatch. |
| Engineering | Record Stage 2 exit evidence for an 08:00 scheduled multi-boleto batch. Reconcile each member. After definitive `PROVIDER_INTERNAL_ERROR`, verify one original hold release and one successful 12:00 linked replacement. Race noon workers. Require one transaction to move `RETRY_SCHEDULED` to `FAILED` and claim the replacement with `supersedes_payment_id`, fresh `idempotency_key` and new `HOLD`. Check continuous lock coverage, one retry dispatch, one logical member, unchanged terms and total, and original first-attempt failure. Reject double releases and settled-member redispatch. |
| Payments on-call | Drill a mixed stop. Pause unreserved `PENDING_APPROVAL` and `SCHEDULED` work without debit. Verify one paid debit and one provably unsent `PROCESSING` → `FAILED` with `EXECUTION_PAUSED_BY_FLAG` and one `RELEASE`. Keep the unknown member's `HOLD` in `PROCESSING` until `GET /mock-registry/boletos/status/{idempotency_key}` resolves it. Reconcile to terminal status with zero stranded reservations or duplicate sends. |
| Finance + Treasury | Check daily snapshot completeness, source charge references and unique costs against vendor and support records. Reject duplicate cost IDs with conflicting amounts. |

## Dashboards

| Dashboard | Owner | Operator view and action |
| --- | --- | --- |
| Payment safety | Payments on-call | Refresh on each decision and outcome. Show stage, rolling counts, eligibility exclusions, holds, flags, cutoff discrepancies and ledger differences. Drill from batch to bill and attempt before retrying definitive eligible failures only. |
| Pilot adoption | Product + Data | Show trailing seven-day and cumulative standard shares with centavo sums, arm gates, weekly activation, conversion by source, approval duration and backlog. Split by segment and file use. Keep legacy views separate. Investigate gaps with categorized request themes. |
| Pilot economics | Finance + Treasury | Show daily float coverage, 90-day principal, ticket, rail mix, unit costs, yield and both contributions. Separate illustrative scenarios from observations. |
| Pro Preview | Product + Data + Finance | Show invitation cohorts, switching, uptake, repeat use, preferences, funding and incremental balances. Investigate any pilot fee immediately. Separate GA waivers and collections. |

## Alert Thresholds

Follow the [launch plan](launch-plan.md). Evaluate hourly windows by dispatch time `(t−60 minutes, t]` at every dispatch, expiry and outcome change. Recheck affected historical windows on corrections. Evaluate the independent [production count stop](#guardrail-metrics) on every resolution or change. Page Payments on-call on breach. Record the triggering attempt IDs, dispatch order, outcome change, detection time and stop confirmation.

| Trigger | Owner and action |
| --- | --- |
| < 90.0% success with >= 20 resolved eligible standard first attempts in any rolling 60 minutes | Payments on-call: automatically set `ap_payment_execution_enabled = false` within 5 minutes. |
| Production only: third definitive failure or reversal among up to 20 consecutive eligible resolutions in dispatch order | Automatically set `ap_payment_execution_enabled = false` and stop unsent work within 5 minutes of breach or new evidence revealing it. Test the independent manual fallback against the same deadline. |
| >= 1 duplicate, utility acceptance, supplier Pix acceptance or dispatch, other safety breach, cutoff accuracy < 100% or any nonzero ledger delta | Stop unsent work automatically within 5 minutes without a volume floor. Keep an independent manual stop. Verify master and `ap_scheduled_payments_enabled` at dispatch. Reject Pix on every AP path regardless of flags. Live inbound self-funding sits outside AP. |
| Stage success < 95.0%, unresolved attempts, missing gate evidence, failed guardrail or insufficient volume | Engineering freezes promotion, including 90.0% to below 95.0% and low-volume misses. Keep reconciling after a stop. Require terminal outcomes, zero delta, passing regressions and Product plus Engineering approval before restart. |
| Mock stage prerequisites only | Stage 0: flags off, zero sends. Stage 1: both policies and >= 50 eligible standard first attempts. Stage 2: >= 200 eligible standard first attempts plus every separate fault case correct. Stage 3: reconcile 13 weekly runs over 90 days and seven-file fixtures. Require >= 95.0% wherever execution applies. |
| Weekly active < 32, conversion < 80.0% or median > 8.0 business hours | Product + Data investigate adoption. Product Design blocks onboarding below 90% unassisted completion or above zero wrong-date approvals across 8 operators and 4 approvers. |
| Share below target or missing/nonpositive incremental unit contribution | Product, Finance and Treasury investigate conversion and measured unit economics before scale. Test shared OpEx recovery at general availability, not as a pilot veto. Keep [risk gates](opportunity-assessment.md) and [live approvals](intake-brief.md) separate. |

**Rolling-window tests:** Use eligible standard first attempts in one hour.

- 17 `PAID` + 3 `PROCESSING`: show provisional 85%, hold promotion and monitor timeouts. Only 17 outcomes qualify; do not trigger rate rollback.
- 17 `PAID` + 3 definitive `FAILED`: 17/20 equals 85%. Trigger automatic rollback within 5 minutes.
- Confirm all three pending payments late. Update each original `attempt_id` and dispatch window to yield 20/20. Never count confirmations as new attempts or promote retries.
- At 18/20, hold promotion without rate rollback. At 19/20, meet the rate target but still require all promotion gates.

**Illustrative [production count tests](#guardrail-metrics):** Space dispatches more than an hour apart. The hourly sample never qualifies.

- At 3 firms, two failures among five resolutions hold promotion. A third on dispatch six stops execution.
- At 10 firms, one failure in the previous stage’s last ten plus two in the next ten triggers rollback.
- With two failures in an older window, reverse a paid member after 20 newer successes. Recompute and stop immediately.
- **Tie exception:** Fail dispatches 1 and 10 among 19. Give the next two the same instant and `attempt_id` across firms A and B. Resolve B as paid first. A's failure then sorts twentieth and triggers the stop.
- **Reverse outcomes:** Resolve A as paid first. B fails at position 21, outside the first failure's window. No count stop. If B fails while A remains unresolved, B is temporarily twentieth. Stop immediately; later insertion of A cannot restart execution.
- Inject each breach with automation working and stalled. Verify denial within five minutes through automation and independent fallback respectively.

Follow [incident recovery](launch-plan.md#quantitative-rollback-triggers) for restart. Never delete or hide failed samples. Preserve the closed incident and record any new breach separately.

## Assumptions & Evidence Gaps

- ASSUMPTION: Apply the hourly resolved-attempt floor in rehearsal and production. Require separate Product and Risk approval for the production count stop.
- EVIDENCE GAP: Verify the provider timeout SLA before setting the overdue alert. Show unresolved attempts immediately.
- ASSUMPTION: Use consecutive seven-day pilot weeks from day one. Label the final partial week separately.
- ASSUMPTION: Attribute later submissions and approvals to their start cohorts through the report timestamp.
- EVIDENCE GAP: Verify exposure, funding readings, ledger allocations, explicit file requirements and final approval identities before scoring canaries.
- EVIDENCE GAP: Payment exports alone cannot recover abandoned drafts, submission times, full approval histories or missing provider hours.
- EVIDENCE GAP: Frozen events lack complete boundary observations, flag history, ledger entries and refusal costs. Require independent operational evidence.
- EVIDENCE GAP: Verify cost rates, Treasury attribution, balance history and spread. Do not extrapolate the supplied calendar beyond 31 December 2026.

*Last Updated: 2026-12-26*
