# Launch Plan

## Summary

**Commercial recommendation: GO for 90 days of improvements to the existing [production pilot](#production-pilot).** The 40 companies settled R$2,756,048.68 gross across rails. Keep current operations running under existing controls. The [decision memo](../clara-session/exec-one-pager.md) grants no new spending or payment authority.

**Current mock:** Rehearse one weekly `boleto de cobrança` batch in one local Clara Conta workspace. The operator submits updated quotes, the team authorizes one total, and each boleto gets one result. Local adapters cannot move real funds. The seven read-only exports cover 40 companies, not logins. The import accepted all 13,058 rows with zero quarantines.

Follow the [PRD rollout gates](prd.md#rollout--rollback). Product Lead records each decision; Engineering Lead owns execution safety. Closing rehearsal never enables live exposure.

Before mock execution work begins, Engineering Lead must sign off on four [engineering design](../../docs/engineering/current-mvp-design.md) contracts. They cover payment, attempt and batch state machines; transaction boundaries and concurrency guarantees; dispatch ownership and crash recovery; event durability and reconciliation.

## Feature Flag & Kill Switch

Payments on-call checks the Feature Flag Store for the mock company before batch release and every individual, member, scheduled or retry dispatch. Default both execution and scheduling to off globally and per company. Deny missing permissions.

| Control | On | Off |
| --- | --- | --- |
| `ap_payment_execution_enabled` | Allow mock sends subject to all other checks | Master kill switch overrides every combination. Return EXECUTION_PAUSED_BY_FLAG and continue reconciliation. |
| `ap_scheduled_payments_enabled` | Offer Schedule Date; require master at execution | Hide Schedule Date. Pause existing schedules until operator reschedule or cancellation. |
| `ap_pix_rail_enabled` (historical only) | Reject Pix with PIX_RAIL_DISABLED | Same denial, including when missing. |

| Master / Schedule / Historical Pix field | Permitted mock dispatch |
| --- | --- |
| Off / either / either | None |
| On / off / off | Immediate boleto only |
| On / on / off | Immediate and scheduled boleto |
| On / off / on | Immediate boleto only |
| On / on / on | Immediate and scheduled boleto only |

Reject Pix payables and 48-digit utilities at ingestion and execution on every path. The historical Pix field is not a rollout control. The proposed inbound Pix funding flow never pays a supplier.

## Canary Ramp Phases

Stages 0–3 cover only the isolated rehearsal. Use evidence, not elapsed time alone, to end each soak. Keep stage samples separate. Product Lead and Engineering Lead review the evidence before each rehearsal promotion.

**Hold promotion.** [Isolated rehearsal automation](../../README.md#rehearse-weekly-releases-isolated-fixtures) covers separate 50- and 200-attempt samples, cutoff replacement, three rollback drills and a 13-week close. It uses a controlled clock and simulated on-call actions. It cannot verify real paging, human response times, moderated usability or sign-off.

| Phase and owner | Soak and exercise | Exit evidence |
| --- | --- | --- |
| Stage 0 — Engineering Lead | Verify that [engineering design](../../docs/engineering/current-mvp-design.md) sign-off on all four contracts preceded execution work. Keep all flags off through isolation, calendar, centavo, OTP and denial checks. Exercise concurrent claims, lost responses, cutoff and crash recovery against seeded records without sending. | One company; operator, approver and admin only. Zero dispatches, duplicate debits and centavo delta. Require the usability gate below. |
| Stage 1 — Payments on-call | Enable master only. Run immediate weekly batches under both `none` and `one_approver` through >= 50 eligible standard first attempts. | Match every authorized quote, batch total, debit and item result. Check submission OTP and distinct approver OTP where required. Pass all guardrails. |
| Stage 2 — Engineering Lead | Enable scheduling. Collect >= 200 eligible standard first attempts. Separately run every [registry fault](prd.md#dependencies), partial batch, concurrent replay, quote drift, insufficient funds, retry and both rollback drills below. | Pass both drills independently, all guardrails and every expected fault outcome. Verify individual and batch Pix denial with the historical flag both on and off. |
| Stage 3 — Product + Data | Simulate 13 weekly runs over 90 days. Reconcile every batch, member event, ledger entry and all seven CSV mapping fixtures. | Match row counts, tenant keys and centavos; quarantine unknown enums. Pass all guardrails. Record results, turn all flags off and close the rehearsal. |

**Stage 0 exit / Stage 1 entry:** Engineering Lead attaches passing isolated automated tests for all four design contracts (TASK-016). Keep rehearsal flags off and dispatches at zero. Use separate fixtures and flag state for the [rollback matrix](#quantitative-rollback-triggers). Test automatic denial and failed-controller manual fallback independently for the rate trigger and each safety trigger. Verify that 300 seconds passes and 301 seconds fails for both paths. These tests do not replace Stage 2 operational drills.

**Usability before Stage 1:** Product Design moderates mock sessions with 8 operators and 4 approvers while sends remain disabled. Test overdue quotes, rollover dates, OTP and Pix and utility rejection. Require >= 90% unassisted completion and zero wrong-date approvals. Fix failures and repeat before enabling execution.

**Stage 2 scheduled batch exit:** Record execution and reconciliation for each member of an 08:00 multi-boleto batch in `America/Sao_Paulo`. Settle one member and inject a definitive `PROVIDER_INTERNAL_ERROR` for another. Release the failed attempt's `HOLD` once and move it to `RETRY_SCHEDULED`.

At 12:00, race two workers under unchanged terms. In one database transaction, move the original from `RETRY_SCHEDULED` to `FAILED` and claim its `PROCESSING` replacement. Set `supersedes_payment_id`, assign a fresh `idempotency_key` and post a new `HOLD` in that transaction. Preserve the `(company_id, bill_id)` lock without a gap or second release. Require one replacement dispatch and settlement, one logical member for that bill and no redispatch of settled members. Verify the original first-attempt failure and unchanged authorized total.

**Stage 2 cutoff exit:** Immediately before every member send, recheck the master and applicable flags, rail, `provider_calendar`, cutoff, quote and authorized terms. Reject Pix and utilities. Settle the first boleto exactly at cutoff. Check the next member one second later. Fail that provably unsent member with `AMOUNT_CHANGED` for rollover and post one `RELEASE`. Preserve paid and uncertain items. Require a linked replacement with a fresh quote, submission OTP and distinct approver OTP when applicable.

**Stage 2 rollback drills:** Start each run with the master on and a fresh mixed batch. Isolate drill traffic and evidence from standard stage samples. Apply the [rollback deadline](#quantitative-rollback-triggers) independently to every run.

- **Drill A — Automatic rollback without human intervention.** Inject one safety breach with no volume floor. In a separate run, simulate 17 unreversed `PAID` and 3 definitive `FAILED` among 20 resolved eligible standard first attempts in 60 minutes. For each breach, verify the controller turns `ap_payment_execution_enabled` off and denies sends within 5 minutes of the first qualifying breach. Require zero human operator actions through denial.
- **Drill B — Manual fallback when automation fails.** Inject a separate qualifying rolling rate breach with the master still on. Stall the evaluator at that breach while its heartbeat continues. Allow no advance page. Verify the independent watchdog detects stalled progress and immediately pages Payments on-call. Payments on-call turns `ap_payment_execution_enabled` off via the out-of-band kill switch. Verify denial within 5 minutes of the breach. Attempt an early restart and verify rejection while the rolling trigger remains active.

**Recovery in every run:** Preserve one `PAID` debit. Move one provably unsent member from `PROCESSING` to `FAILED` with `EXECUTION_PAUSED_BY_FLAG` and exactly one `RELEASE`. Retain the unknown member's hold until original-key status polling confirms definitive failure, then release it once. Pause a separate unreserved schedule without debit. Record denied sends, holds and final balances. Require `PARTIALLY_SETTLED`, zero stranded holds, zero duplicate sends and zero new sends after denial while the master remains off.

### Production pilot

**Scope:** Release new features within the existing pilot, not the sandbox. Before enabling each feature, complete checks for [each risk](opportunity-assessment.md#critical-success-factors--4-big-risks) and obtain applicable [ONE-WAY DOOR approvals](intake-brief.md#blocking-questions-one-way-doors). Keep mock, sandbox and production samples separate. Missing telemetry blocks expansion.

**Days 1–90:** Bill R$ 0 for all Payables features across all 40 firms, including the four two-approver firms. Require no waiver qualification. Never run a paid trial or bill retroactively. Keep Weeks 1–5 free of pricing prompts to isolate supplier switching. The basic NF-e match badge stays free; it does not export accounting records.

**P0 production canary — 3 → 10 → 40 firms.** Day 14 is a volume-dependent stretch, not a forecast. Each stage, including 40 firms, needs >= 20 eligible first actual standard boleto dispatches from that stage alone. Resolve every eligible dispatch and require >= 95.0% unreversed settlement success, zero duplicate payouts and R$ 0.00 ledger drift. Apply all other safety and permission gates. Hold promotion for insufficient volume or any unresolved outcome, even on Day 14.

**Volume check:** The [historical proxy](instrumentation-spec.md#attempt-proxy-and-missing-evidence) gives 446 / 40 firms / 90 calendar days ≈ 0.124 first attempts per firm-day. These are not verified dispatches. At that average, 20 / (0.124 × exposed firms) implies about 54, 16 and 4 days respectively, or 74 days total.

| Exposed firms | Stretch window | Required stage volume and average per calendar day |
| --- | --- | --- |
| 3 | Days 1–5 | >= 20 over 5 days; 4/day |
| 10 | Days 6–10 | >= 20 over 5 days; 4/day |
| 40 | Days 11–14 | >= 20 over 4 days; 5/day |

After opt-in and permissions, rank eligible firms by verified upcoming payable volume within each window. Retain exposed firms and add the highest-volume eligible opt-ins. Freeze each roster before exposure without changing experiment assignments. Check daily that business dates, cutoffs and settlement times allow all outcomes to resolve by stage close. Defer dates if queues or results fall short. Never accelerate payments to meet a sample.

Use the [full stage sample](instrumentation-spec.md#input-leading-metrics), not either [rolling stop window](#quantitative-rollback-triggers). Exclude retries, historical records, rehearsals, sandbox and injected traffic. The floor counts dispatches, not firms. It does not apply to individual experiment arms or replace the 50/200 mock thresholds. Enforce safety stops immediately at any volume.

**Schedule dependencies:** Start experiments no earlier than Week 3 and only after the 40-firm stage clears. Preserve three full test weeks without pricing prompts. Shift expansion and Preview together if testing slips. Keep the original Days 1–90 reporting window and targets. If time runs out, hold incomplete decisions and require separate approval for more testing. Never extend the pilot or start billing automatically.

**Week 1 — guided dry-runs.** Before any DDA queue access, record data permissions and CIP/Núclea `sacado eletrônico` opt-in for each CNPJ. Product guides 6–8 Core firms through their real upcoming DDA queues without sending payments. Exclude dry-runs from settlement evidence.

- Validate and merge 44/47-digit aliases across DDA, uploads and typed entries. Filter external settlements via CIP. Show NF-e match status.
- Use each date's inclusive `provider_calendar` cutoff in `America/Sao_Paulo`; [17:00 is historical](instrumentation-spec.md#pilot-baseline). Block sends without calendar coverage.
- Roll late or non-business dates to the next provider business day. Fetch synchronous CIP quotes for each effective date. Renew consent, submission OTP and required approvals for changed dates or terms, even at unchanged totals.
- Validate CIP and partner integrations in the sandbox. Use production outcomes for expansion decisions.

| Owner | Required evidence before enabling a new feature |
| --- | --- |
| Product Lead + Data | Freeze firm IDs, user exclusions, baseline routes, recurring suppliers, funding and approval policies. Verify dispatch, approval, conversion, business-hour and settlement telemetry. |
| Product Design + Engineering Lead | Attach usability, real OTP, isolation, crash-recovery and operational rollback evidence. Bind OTP to members, amounts and dates. Never permit self-approval or unattended approval. |
| Finance + Legal + Payments | Verify per-CNPJ opt-in, legal authority, signed vendor fees, service levels and settlement liability. Validate indirect CIP/SILOC access through a liquidating bank, its calendar and inclusive cutoff. BTG Pactual is an example only. |
| Risk + Accounting + Engineering Lead | Sign production ledger, reconciliation, reversal and recovery procedures. Confirm BCB payment institution (IP) safeguards for e-money. Require prefunded holds; prohibit intraday overdrafts. |
| Compliance + Operations | For PLD/FT, compare the CIP payee CNPJ with the NF-e issuer CNPJ. Hold mismatches and missing links for independent verification. Of 78 unlinked DDAs across all dates, 59 matured (R$206,409.35). |
| Treasury + Finance | Approve budget, exposure limits and live P&L assumptions. Verify actual vendor costs, company-day balances, incremental float attribution and net CDI spread. |

**Boundary audit:** Reconcile nine extra paid records (R$102,641.49) against debits and reversals. Investigate complaints from two firms without assuming cross-bank duplicates. Resolve 11 scheduled standard `AFTER_CUTOFF` cases and 129 historical utility settlements (R$141,233.22). Investigate 363 due NF-e installments without bills (R$1,092,919.29); never infer payable authority from an invoice.

**Quote evidence:** Historical replay matched 452/452 standard boleto settlements with R$ 0.00 delta. Confirm general pricing rules with the provider separately. Under migration 033, `charge_from` gates charges and `days_late` counts days past grace. Only once late, count `interest_days` from the printed `due_date`. Apply `ROUND_HALF_EVEN` separately to the one-time fine and total interest. Preserve verified fixed and zero terms.

**Independent live canaries — Weeks 3–5 at earliest.** Freeze the [pilot baseline](instrumentation-spec.md#pilot-baseline) partition before exposure. Keep firm IDs disjoint and prevent shared users from entering multiple arms. Seven firms receive P0 alone. Use the [instrumentation spec](instrumentation-spec.md#input-leading-metrics) for experiment populations, denominators and decision rules.

| Arm and historical external principal | Proposed intervention | Promotion gate |
| --- | --- | --- |
| Workflow Core — 10 mid-market or enterprise file payers without configured approvers; R$2,291,605.24 | Group weekly DDA by payment date. Operator assigns dates and submits once. Release each dated group once and show item results. Test demand with an Import CNAB button, not a parser. | >= 50% of active firms fully settle a multi-date run in each of >= 2 [distinct printed due weeks](instrumentation-spec.md#input-leading-metrics) (Monday start, São Paulo). Count each firm once. Require confirmed prompt delivery and an explicit yes or no from every active firm. Otherwise, mark CNAB reliance `INSUFFICIENT_DATA` and hold expansion. A click is not an answer. Require < 20% of active firms to say CNAB is essential. |
| Liquidity — 19 non-file firms with 0–1 approver; R$1,071,616.11; 48.23% Clara share | Count one gap per firm and payment date if free funds fall short at approval or D−1. Offer one-click inbound self-funding Pix QR. Show an Open Finance ITP interest prompt only after insufficient-funds abandonment. Never initiate an automatic debit. | Evaluate only gaps whose inclusive provider cutoff has passed. Require full coverage of >= 35% by that cutoff via linked, cleared, unreversed Pix credits. Apply [later corrections](instrumentation-spec.md#liquidity-funding) to that cohort. |
| Governance — 4 two-approver firms; R$471,269.98 | Invite the second approver in context. Require two distinct approvers besides the maker. Block if the firm lacks enough authorized users. Test configurable value tiers here only, such as CFO sign-off at >= R$50,000. | Require at least one full approval, a completed-approval median <= 8 verified business hours and zero maker-checker bypasses. Under the [maturity and cancellation rules](instrumentation-spec.md#input-leading-metrics), on-time approvals must outnumber misses. Exclude younger pending requests. Count late approvals, requests pending at the deadline and cancellations due to approver delay or unavailability as misses. Hold for missing cancellation evidence. Report cancellations and rejections separately. |

Core firms paid 457 standard boletos elsewhere. Of 93 multi-item company-weeks, 92 spanned multiple payment dates. Rehearse approver UX separately for firms without approvers. A distinct approver can edit dates or approve the full multi-date run in one click with OTP. Date edits force synchronous CIP re-quotes and fresh consent before approval. The mock retains one date per batch.

**Funding proof:** Measure the peak shortfall without those same credits across both checks and the final pre-release check. Never reuse credits. Require full funds at release. Missing evidence blocks promotion.

**Approval policies:** Honor each firm's existing policy. For Liquidity firms with `none`, use final submission authorizing payment as the approval point. Add no Governance approvers or value-based restrictions to Core or Liquidity, including single-user firms. Keep all beneficiary, funding, authorization, registry and execution checks mandatory.

**Expansion after testing:** Start no earlier than Week 6. Apply the [pilot economics](instrumentation-spec.md#pilot-economics) to Core and Liquidity separately. Expand only arms with a net positive shift of recurring-supplier principal to Clara and positive measured interim incremental unit contribution. Payment count alone does not qualify. Automatically roll out to all eligible accounts within the approved scope and limits. Require each feature's own live gate, all safety gates, complete evidence and valid approvals. Hold failing features; apply the master stop for any rollback trigger. Never automate legal waivers or incident restarts.

**Pro Preview:** Wait until Week 6 or later and complete three full test weeks. Invite eligible firms only after the [full Governance gate](instrumentation-spec.md#input-leading-metrics) and all safety, evidence and approval gates pass. Disclose the [future GA terms](prd.md#pro-preview-and-ga-pricing) before requesting explicit opt-in to advanced governance. Never enroll anyone automatically, including the original four. On decline, timeout or exit, preserve every mandatory approval for pending and new payments. Block release if the existing workflow cannot enforce the mandate.

**Day 90 decision:** Product Lead and Data review overall switching and [Pro Preview evidence](instrumentation-spec.md#pro-preview-measurement). Split supplier switching before and after each invitation, including nonresponders and decliners. Show never-invited firms separately without changing the North Star. Separate opt-ins, repeat use, paid versus waiver preferences and balance-consolidation intent from realized incremental balances. None counts as paid conversion. Finance verifies zero pilot charges and reviews contribution with Treasury. Product Lead records whether to pursue GA or hold, without authorizing spending or billing.

**General availability (GA) after Day 90:** Product and Engineering must ship multi-level governance and full automated accounting export of NF-e and payment receipts together. Reserve full export for GA. Finance and Legal must finalize card activity and reversal rules before billing. Require separate explicit acceptance of paid terms from an authorized customer representative. Never convert automatically. Charge nothing for delay, silence or refusal. Keep Core free and preserve mandatory approvals.

**GA pricing:** Pro costs R$ 390 per company per month. Automatically waive the fee only while either condition holds: monthly average Clara Conta balance >= R$ 100,000 or active Clara Corporate Card spend. Finance reports actual paid conversions separately from [waived subscriptions](pnl-model.md#revenue--value-drivers).

**Economics:** Test conversion and positive measured incremental unit contribution. Compare recurring suppliers and routing before and after exposure; disclose mix, funding and seasonality changes. Do not claim causality or count regrouped payments as gains. The [model](pnl-model.md#unit-economics--breakeven) assumes about R$40,000 to build and R$20,000 quarterly shared costs. Require shared-cost coverage at general availability, not during the pilot. At 47.2% exit share, R$1.29M and 338 incremental payments represent a constant-mix quarterly run rate, not the 90-day ramp.

## Success Metrics

Use the [instrumentation definitions](instrumentation-spec.md). Evaluate safety throughout each run; apply rate gates once execution starts. Never treat zero Stage 0 dispatches as a success rate.

**Historical evidence, August 3–October 31, 2026:** Use the [pilot baseline](instrumentation-spec.md#pilot-baseline) to investigate risk. These aggregates neither certify a gate nor trigger rollback.

- The 40 firms had 1,598 standard boletos due. Clara settled 146,757,801 of 583,365,642 centavos (25.16%).
- All-type diagnostics: 34.10% by company and bill ID; 37.17% after alias normalization. Neither measures Eligible-Rail Share.
- All types reached 32 active companies in 6 of 12 full weeks. Standard boletos never did. October 26–31 was a partial week.
- The standard boleto proxy shows 335/446 first payments succeeded (75.11%), versus 443/446 eventually (99.33%). Investigate 80 cutoff and 23 updated-amount failures first. Do not substitute eventual outcomes or historical quote parity for dispatch evidence.
- Nine extra `PAID` records across three companies do not prove duplicate debits. The 129 historical utility payments do not establish accepted operations. Keep both safety counts unknown pending reconciliation.

| Measure | Decision rule |
| --- | --- |
| `first_attempt_settlement_success_rate_pct` | Require >= 95.0% `PAID`. Count each company bill's first execution once across replacements. Exclude user-canceled drafts and `ALREADY_PAID_ELSEWHERE`. Keep actual failures. Correct late outcomes on the original `attempt_id`; never credit retries. |
| `duplicate_payout_count`, `utility_bill_leakage_count`, `cutoff_rollover_accuracy_pct` | Require 0, 0 and 100% respectively. Require zero unauthorized sends and zero centavo delta. |
| `standard_boleto_share_pct` (proposed North Star) | Divide unreversed Clara Conta principal by all standard principal due, including external and unknown outcomes. Count each company and validated canonical 44/47-digit boleto once. Target 42–45% at Week 6 and 46–49% at Day 90 on trailing seven-day due cohorts. Target 38–41% cumulatively across Days 1–90, weighted by principal. |
| `clara_payables_share_of_wallet_pct` (legacy diagnostic) | Retain the bill-ID report. Report Total Observed Share and Eligible-Rail Share separately for unique bills due within 90 days. Keep external settlements in the observed denominator. |
| `weekly_active_paying_companies`, `bill_upload_to_submission_conversion_pct` | Supporting targets at full exposure: >= 32 of 40 settling weekly and >= 80.0% of unique started drafts reaching submission. |
| `median_approval_turnaround_hours` | Target <= 8 business hours under `one_approver`. Count each batch once. Use `provider_calendar.csv` business days and verified business hours in `America/Sao_Paulo`, never the boleto cutoff. |

## Quantitative Rollback Triggers

**Hold:** Product Lead freezes promotion for any failed gate, missing required evidence, insufficient stage volume or unresolved outcome. Hold below 95.0%, including exactly 90.0%, unless rollback applies. Compare unrounded rates. The hourly rate trigger needs its full sample. Safety stops and the production count trigger operate independently.

**Automatic stop:** For every applicable [guardrail trigger](instrumentation-spec.md#guardrail-metrics), automatically stop unsent work within 5 minutes of breach. Keep an independent watchdog and manual kill switch under the same deadline. Apply the hourly and no-floor rules in rehearsal and production. Require Product + Risk sign-off on the additional production-only rule before P0.

**Rollback deadline:** Start each independent test or drill with `ap_payment_execution_enabled = true` through `breach_at_sp`. Record the first qualifying source change or window expiry, not detection or acknowledgment. Require automatic shutdown without human intervention in Drill A. Stage 2 Drill B requires a stalled evaluator with a continuing heartbeat. Test a failed first flag write separately in the isolated matrix. It cannot replace the stall drill. Reject any pre-breach page. Require `breach_at_sp <= watchdog_page_at_sp <= manual_action_at_sp <= effective_denial_at_sp`. Neither alerting nor manual fallback resets the clock.

**Denial proof:** Read back `ap_payment_execution_enabled = false` from the authoritative Feature Flag Store. Probe batch release, remaining member, individual, scheduled and retry sends with every other prerequisite satisfied. Require `EXECUTION_PAUSED_BY_FLAG` on each path and no dispatch. Record `effective_denial_at_sp` only after read-back and the last successful denial probe. Require `0 <= effective_denial_at_sp - breach_at_sp <= 300 seconds` in each run. Exactly 300 seconds passes; 301 seconds fails.

| Trigger | Minimum volume |
| --- | --- |
| First-attempt success < 90.0% in any rolling 60 minutes | >= 20 resolved eligible standard first attempts in that dispatch window |
| `duplicate_payout_count > 0`, `utility_bill_leakage_count > 0`, any Pix payable acceptance, unauthorized dispatch, `cutoff_rollover_accuracy_pct < 100%` or `ledger_delta_centavos != 0` | None; test each safety breach separately |
| Production only: third definitive failure or reversal in any rolling sequence of up to 20 consecutive resolved eligible first standard boleto dispatches | Stop on the third adverse outcome, even before 20 resolutions. No time expiry. |

**Live count:** Pool exposed pilot firms across stages since live enablement or the last signed incident restart. Never reset on promotion. Use the [cross-firm dispatch order and tie-breakers](instrumentation-spec.md#guardrail-metrics) for resolved dispatches. Exclude unresolved attempts. Recompute affected windows for late outcomes and corrections, retaining prior incident history.

**Before P0:** Test automatic denial and independent watchdog paging plus manual fallback separately against each live trigger. Include sparse cross-stage failures, late reversals and blocked early restart. Require the same denial proof for both paths. Keep these tests outside the mock and production samples.

**Rate examples:** Divide unreversed `PAID` by resolved eligible first attempts. Keep reversed settlements in the denominator and exclude unsent reservations. With 17 `PAID` and 3 `PROCESSING`, block promotion and monitor timeouts without a rate rollback. With 17 `PAID` and 3 definitive `FAILED`, roll back within 5 minutes at 85% of 20. Apply late confirmations to the original `attempt_id` and dispatch window, never to a retry. Show unresolved count, age and held centavos. Alert separately when age exceeds the verified provider SLA.

### Stop and recovery procedure

Settlement is final. Stop unsent work, not completed payments. Use the provider's original-key status inquiry for live uncertainty; the endpoint below serves only the mock.

1. Payments on-call records affected keys and timestamps. Verify denial on batch release, remaining members, individual sends, schedules and retries.
2. Pause unreserved `PENDING_APPROVAL` and `SCHEDULED` work without debit. Pause retries and retain their locks. Never drain the queue automatically on restart.
3. Engineering checks durable dispatch claims, including after crashes. For each provably unsent reserved member, apply `PROCESSING -> FAILED` with `rejection_code` `EXECUTION_PAUSED_BY_FLAG`. Post exactly one `RELEASE` for its `HOLD`. Never use `PROCESSING -> CANCELED` under REQ-015.
4. Keep unknown items and their batch `PROCESSING`. Retain each unknown item's `HOLD` and lock until status polling resolves the outcome. Poll `GET /mock-registry/boletos/status/{idempotency_key}` with the original boleto key. Never resend.
5. Convert each confirmed `PAID` hold into one `DEBIT`. Release each remaining hold once only upon definitive non-settlement. Record external settlements separately. Post one `REVERSAL` only for a confirmed reversal.
6. Append immutable `reconciliation_logs` with `batch_id` for members. Derive `SETTLED`, `PARTIALLY_SETTLED` or `FAILED` only after every member resolves. Preserve successful payments.
7. Engineering documents the root cause, fix and passing regression evidence. Require terminal outcomes for all `PROCESSING` attempts and zero centavo delta. Repeat the affected stage without erasing failures.

**Restart gate:** Payments on-call verifies safety clearance and blocks `ap_payment_execution_enabled` while the rolling 60-minute trigger remains active. Record hourly clearance by window expiry or late confirmed settlements raising the resolved rate to >= 90.0%. The live count never clears by waiting. Require documented incident resolution and verified remediation before Product and Engineering sign a manual restart. Only that signed recovery starts a new count window. Preserve all stage samples and correct prior outcomes. Treat newly qualifying breaches separately, each with its own five-minute deadline. Restart does not grant promotion.

**Restart:** The operator reviews paused work and reschedules or cancels schedules after schedule disablement. Recheck flags, approval, locks, balance, daily limits, quotes and calendar before release. Reserve all selected obligations atomically or none. Return stored progress for identical replays; reject changed payloads under old keys.

Use same-day dispatch through the inclusive business-day cutoff. Roll later or non-business dates forward and re-quote. Block missing settlement dates with `CALENDAR_UNAVAILABLE` and missing charge dates with `DUE_CALENDAR_UNAVAILABLE`. Invalidate unsent authorizations on membership, total or term changes. Include changes to effective due date, settlement date, rates, fixed charges or pricing version even at equal totals. Close provably unsent drifted attempts with `AMOUNT_CHANGED` and release each hold once. Require fresh submission OTP and any distinct approver's fresh OTP. Never allow self-approval.

After migration 033, require fresh review for unsent legacy quotes. Reconcile pre-032 and 032 sends against their original quotes and keys. Never reprice or resend uncertain payments.

Retry only definitive eligible failures. Exclude unknown, externally settled and previously paid bills. Link replacements with `supersedes_payment_id`, fresh keys, quotes, authorization and holds. Reuse unchanged authorization only for the scheduled retry below. Mark exhausted retries `FAILED`.

## Monitoring, Dashboards & SLO Alerts

| Dashboard | Owner | When and action |
| --- | --- | --- |
| Payment safety | Payments on-call | At every attempt, outcome and reconciliation, check rolling success, timeouts, holds, safety triggers and stop latency. Alert immediately on breach. |
| Rollback controller health | Payments on-call | Independently compare committed source progress, including boundary audit decisions and rolling-window expiries, with the evaluator's processed watermark. Page immediately on stalled progress even with a healthy heartbeat, missing heartbeat, failed flag write, failed read-back or failed denial probe. Budget detection and paging so manual shutdown, read-back and all probes finish within 300 seconds of the breach. |
| Pilot adoption | Product + Data | Review rolling standard share, arm gates, conversion, approval latency and active firms weekly. Report cumulative share and legacy diagnostics at Day 90. |
| Pilot economics | Finance + Treasury | Reconcile daily balance snapshots and unique cost records. Review `settled_tpv_brl`, `avg_float_balance_brl`, `float_yield_revenue_brl` and `variable_rail_and_registry_cogs_brl` at 90 days. |
| Pilot billing | Finance | Check invoices and account debits daily for R$ 0 in Payables fees per firm. Stop billing, correct any fee and notify affected firms immediately. |

Keep injected fixtures outside standard performance reports. Investigate every unexpected fault result. Report `INSUFFICIENT_DATA` for missing denominators, timestamps, boundary evidence or verified hours. Block promotion and never infer pilot metrics from mock activity.

Check restricted capture records from TASK-004 through TASK-009 for acceptance or rejection, normalized rail, decision timestamp, calendar version, requested and effective dates and flag snapshot. Exclude raw payment codes. Count every accepted 48-digit utility in `utility_bill_leakage_count` even without dispatch.

Test modal abandonment and typed-to-upload switching. Count each distinct `draft_id` once from `ap_payment_draft_started`, including event-only `source = unselected` at modal open. Join the company and bill IDs from `ap_payment_submitted` to `bills.source` at submission time. For unsubmitted drafts, use upload if `ap_bill_uploaded` matches company and draft; otherwise retain unselected.

## Comms Plan

| When | Sender → audience | Message |
| --- | --- | --- |
| Before each stage | Product Lead → rehearsal team | Confirm mock scope, planned flags, sample, owner and stop criteria. |
| At hold or rollback | Payments on-call → Engineering, Product, Risk and Accounting | Report trigger, time, exposure, paused work and unknowns. Instruct operators not to resend. |
| At recovery or stage close | Engineering Lead → rehearsal team | Share denial time, reconciled totals, open issues and signed restart or hold decision. |
| Before each live stage or delay | Product Lead → participating admins and Operations | Explain scope, revised dates, dated cutoffs and fresh consent for changed terms. |
| After each new feature clears its gates | Customer Happiness → participating admins | Explain funding, applicable approval policy and the new workflow. Record friction with Sales in a separate restricted rollout feedback log. Keep all seven historical exports read-only, including `requests.csv`. |
| After testing and Governance clearance, Week 6 at earliest | Product → eligible admins | Explain free Pro Preview, future price, both waiver routes, GA scope and separate paid consent before opt-in. |
| Day 90 | Product Lead → all 40 firms | Confirm no automatic conversion, continued free Core and existing approval requirements. |
| At GA after Day 90 | Finance + Legal → authorized customer representatives | Present final terms and request separate acceptance before any Pro charge. |

## Go / No-Go Checklist

- [ ] Engineering Lead signs off on all four [engineering design](../../docs/engineering/current-mvp-design.md) contracts before mock execution work begins.
- [ ] Engineering Lead verifies local isolation, deny defaults and zero Stage 0 rehearsal dispatches.
- [ ] Before Stage 1, Engineering Lead attaches passing isolated automated evidence for all four contracts. Include both rollback paths for the rate and each safety trigger, with 300-second pass and 301-second fail cases.
- [ ] Product Design records both usability thresholds before Stage 1.
- [ ] Payments on-call attaches stage counts, guardrails and Stage 2 fault results.
- [ ] Stage 2 Drill A passes without human intervention for both safety and rate breaches. Verify denial within 5 minutes of each first qualifying breach and reconcile each batch.
- [ ] Stage 2 Drill B passes independently with controller failure at the breach. Verify watchdog paging, manual denial within 5 minutes of the first qualifying breach, batch recovery and blocked early restart.
- [ ] Product + Data verify complete event and ledger reconciliation before closing Stage 3.
- [ ] Product Lead records go, hold or rollback with Engineering. Missing evidence blocks the relevant decision.
- [ ] Verify per-CNPJ opt-in before DDA access, including guided dry-runs.
- [ ] Before P0, Product and Risk sign the live count rule. Payments on-call verifies automatic and independent fallback stops.
- [ ] Verify each stage's [dispatch and resolution gates](#production-pilot) before advancing. Complete the final stage before starting experiments.
- [ ] Keep each new feature off until its approvals and evidence gates pass.
- [ ] Finance verifies R$ 0 in Payables charges per firm across Days 1–90.
- [ ] Engineering verifies mandatory approvals survive Preview decline, timeout and exit.
- [ ] Before billing, Finance verifies joint GA delivery, final waiver rules and separate authorized acceptance.

## Assumptions & Evidence Gaps

- ASSUMPTION: Product and Risk must approve the proposed production count stop before P0. It does not change mock rules.
- EVIDENCE GAP: Verify upcoming queues and resolution times before committing to [stage dates](#production-pilot).
- EVIDENCE GAP: Payments on-call needs the provider timeout SLA to configure the overdue alert.
- ASSUMPTION: Proposed mock timing uses 08:00 dispatch and one 12:00 retry for definitive `PROVIDER_INTERNAL_ERROR` in `America/Sao_Paulo`.
- ASSUMPTION: The retry requires unchanged terms for authorization reuse, fresh checks, a linked payment, new key and new hold.
- EVIDENCE GAP: Product Design needs moderated results. Payments on-call needs operational recovery records and measured stop times outside simulated drills.
- EVIDENCE GAP: Report `INSUFFICIENT_DATA` for Eligible-Rail Share, conversion, approval hours, eligible first-attempt success and safety metrics without verified inputs.
- EVIDENCE GAP: Verify Treasury history, cost rates, vendor terms, budget approval and production sign-offs for new features.
- EVIDENCE GAP: Define the Clara Corporate Card activity window and treatment of reversals before billing.

*Last Updated: 2026-12-26*
