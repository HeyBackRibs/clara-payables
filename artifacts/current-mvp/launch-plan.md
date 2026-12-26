# Launch Plan

## Summary

Rehearse one weekly `boleto de cobrança` batch in one local Clara Conta workspace. The operator submits updated quotes, the team authorizes one total, and each boleto gets one result. Use local adapters only. The 40 companies supply a future read-only CSV cohort, not logins. This plan authorizes neither spending nor live payments.

Follow the [PRD rollout gates](prd.md#rollout--rollback). Product Lead records each decision; Engineering Lead owns execution safety. Keep live exposure at zero after rehearsal.

Before execution work begins, Engineering Lead must sign off on four [engineering design](../../docs/engineering/current-mvp-design.md) contracts. They cover payment, attempt and batch state machines; transaction boundaries and concurrency guarantees; dispatch ownership and crash recovery; event durability and reconciliation.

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

Reject Pix and 48-digit utilities at ingestion and execution on every path. The historical Pix field is not a rollout control.

## Canary Ramp Phases

Use evidence, not elapsed time alone, to end each soak. Keep stage samples separate. Product Lead and Engineering Lead review the evidence before each promotion.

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

### Conditional live pilot — blocked

Keep **0 → 5 → 20 → 40 companies** outside the mock. Require all [four risk gates](opportunity-assessment.md#critical-success-factors--4-big-risks) and [ONE-WAY DOOR approvals](intake-brief.md#blocking-questions-one-way-doors) before leaving zero. Recheck guardrails and evidence before each expansion. Never substitute rehearsal results for real pilot data.

| Owner | Required evidence before live approval |
| --- | --- |
| Product Lead + Data | Validate all seven exports and actual first attempts. Compare both wallet shares and 90-day settled principal with the [Base case](pnl-model.md#unit-economics--breakeven). Investigate shortfalls through `requests.csv` before expansion. |
| Product Design + Engineering Lead | Attach passing usability and feasibility results, including crash recovery and zero duplicate debits or ledger differences. |
| Finance + Legal | Sign CIP vendor terms, service levels, clearing fees and settlement liability. Conditional Pix costs in the P&L do not authorize a Pix launch. |
| Treasury + Finance | Verify incremental balances, float days, attribution, net CDI spread and actual vendor costs. Recompute combined inputs and sign the live P&L. Require operating viability; block scale on negative 90-day Net Contribution. |
| Risk + Accounting + Engineering Lead | Sign production ledger, reconciliation, debit, reversal and crash-recovery procedures. |

Under illustrative Base assumptions, R$ 8,574,000 covers recurring costs and R$ 51,429,000 covers full recovery over 90 days. Neither threshold proves demand. Recalculate [sensitivity](pnl-model.md#sensitivity-analysis-what-breaks-the-model) when inputs change.

## Success Metrics

Use the [instrumentation definitions](instrumentation-spec.md). Evaluate safety throughout each run; apply rate gates once execution starts. Never treat zero Stage 0 dispatches as a success rate.

| Measure | Decision rule |
| --- | --- |
| `first_attempt_settlement_success_rate_pct` | Require >= 95.0% `PAID`. Count each company bill's first execution once across replacements. Exclude user-canceled drafts and `ALREADY_PAID_ELSEWHERE`. Keep actual failures. Correct late outcomes on the original `attempt_id`; never credit retries. |
| `duplicate_payout_count`, `utility_bill_leakage_count`, `cutoff_rollover_accuracy_pct` | Require 0, 0 and 100% respectively. Require zero unauthorized sends and zero centavo delta. |
| `clara_payables_share_of_wallet_pct` | Report Total Observed Share and Eligible-Rail Share separately for unique bills due within 90 days. Keep external settlements in the observed denominator. |
| `weekly_active_paying_companies`, `bill_upload_to_submission_conversion_pct` | Pilot targets: >= 32 of 40 settling weekly and >= 80.0% of unique started drafts reaching submission. |
| `median_approval_turnaround_hours` | Target <= 8 business hours under `one_approver`. Count each batch once. Use `provider_calendar.csv` or verified business hours in `America/Sao_Paulo`, never the boleto cutoff. |

## Quantitative Rollback Triggers

**Hold:** Product Lead freezes promotion for any failed gate, missing required evidence, insufficient stage volume or unresolved outcome. Hold below 95.0%, including exactly 90.0%, unless rollback applies. A rate below 90.0% alone cannot trigger rollback without the rolling sample. Compare unrounded rates.

**Rollback deadline:** Start each independent test or drill with `ap_payment_execution_enabled = true` through `breach_at_sp`. Record the first qualifying source change or window expiry, not detection or acknowledgment. Require automatic shutdown without human intervention in Drill A. For Drill B, stall evaluation at the breach or fail the first qualifying flag write. Reject any pre-breach page. Require `breach_at_sp <= watchdog_page_at_sp <= manual_action_at_sp <= effective_denial_at_sp`. Neither alerting nor manual fallback resets the clock.

**Denial proof:** Read back `ap_payment_execution_enabled = false` from the authoritative Feature Flag Store. Probe batch release, remaining member, individual, scheduled and retry sends with every other prerequisite satisfied. Require `EXECUTION_PAUSED_BY_FLAG` on each path and no dispatch. Record `effective_denial_at_sp` only after read-back and the last successful denial probe. Require `0 <= effective_denial_at_sp - breach_at_sp <= 300 seconds` in each run. Exactly 300 seconds passes; 301 seconds fails.

| Trigger | Minimum volume |
| --- | --- |
| First-attempt success < 90.0% in any rolling 60 minutes | >= 20 resolved eligible standard first attempts in that dispatch window |
| `duplicate_payout_count > 0`, `utility_bill_leakage_count > 0`, any Pix acceptance, unauthorized dispatch, `cutoff_rollover_accuracy_pct < 100%` or `ledger_delta_centavos != 0` | None; test each safety breach separately |

**Rate examples:** Divide unreversed `PAID` by resolved eligible first attempts. Keep reversed settlements in the denominator and exclude unsent reservations. With 17 `PAID` and 3 `PROCESSING`, block promotion and monitor timeouts without a rate rollback. With 17 `PAID` and 3 definitive `FAILED`, roll back within 5 minutes at 85% of 20. Apply late confirmations to the original `attempt_id` and dispatch window, never to a retry. Show unresolved count, age and held centavos. Alert separately when age exceeds the verified provider SLA.

### Stop and recovery procedure

1. Payments on-call records affected keys and timestamps. Verify denial on batch release, remaining members, individual sends, schedules and retries.
2. Pause unreserved `PENDING_APPROVAL` and `SCHEDULED` work without debit. Pause retries and retain their locks. Never drain the queue automatically on restart.
3. Engineering checks durable dispatch claims, including after crashes. For each provably unsent reserved member, apply `PROCESSING -> FAILED` with `rejection_code` `EXECUTION_PAUSED_BY_FLAG`. Post exactly one `RELEASE` for its `HOLD`. Never use `PROCESSING -> CANCELED` under REQ-015.
4. Keep unknown items and their batch `PROCESSING`. Retain each unknown item's `HOLD` and lock until status polling resolves the outcome. Poll `GET /mock-registry/boletos/status/{idempotency_key}` with the original boleto key. Never resend.
5. Convert each confirmed `PAID` hold into one `DEBIT`. Release each remaining hold once only upon definitive non-settlement. Record external settlements separately. Post one `REVERSAL` only for a confirmed reversal.
6. Append immutable `reconciliation_logs` with `batch_id` for members. Derive `SETTLED`, `PARTIALLY_SETTLED` or `FAILED` only after every member resolves. Preserve successful payments.
7. Engineering requires terminal outcomes for all `PROCESSING` attempts, zero centavo delta and passing regression tests. Payments on-call verifies trigger clearance before Product and Engineering sign for re-enablement. Repeat the affected stage without erasing failures.

**Restart gate:** After rate rollback, Payments on-call blocks `ap_payment_execution_enabled` while the rolling 60-minute trigger remains active. Record how the trigger cleared: window expiry or late confirmed settlements raising the resolved rate to >= 90.0%. Never delete or hide failed samples. Close the original incident separately and start a new five-minute clock for each new breach. Restart does not grant promotion.

**Restart:** The operator reviews paused work and reschedules or cancels schedules after schedule disablement. Recheck flags, approval, locks, balance, daily limits, quotes and calendar before release. Reserve all selected obligations atomically or none. Return stored progress for identical replays; reject changed payloads under old keys.

Use same-day dispatch through the inclusive business-day cutoff. Roll later or non-business dates forward and re-quote. Block missing settlement dates with `CALENDAR_UNAVAILABLE` and missing charge dates with `DUE_CALENDAR_UNAVAILABLE`. Invalidate unsent authorizations on membership, total or term changes. Include changes to effective due date, settlement date, rates, fixed charges or pricing version even at equal totals. Close provably unsent drifted attempts with `AMOUNT_CHANGED` and release each hold once. Require fresh submission OTP and any distinct approver's fresh OTP. Never allow self-approval.

After migration 033, require fresh review for unsent legacy quotes. Reconcile pre-032 and 032 sends against their original quotes and keys. Never reprice or resend uncertain payments.

Retry only definitive eligible failures. Exclude unknown, externally settled and previously paid bills. Link replacements with `supersedes_payment_id`, fresh keys, quotes, authorization and holds. Reuse unchanged authorization only for the scheduled retry below. Mark exhausted retries `FAILED`.

## Monitoring, Dashboards & SLO Alerts

| Dashboard | Owner | When and action |
| --- | --- | --- |
| Payment safety | Payments on-call | At every attempt, outcome and reconciliation, check rolling success, timeouts, holds, safety triggers and stop latency. Alert immediately on breach. |
| Rollback controller health | Payments on-call | Independently compare committed source progress, including boundary audit decisions and rolling-window expiries, with the evaluator's processed watermark. Page immediately on stalled progress even with a healthy heartbeat, missing heartbeat, failed flag write, failed read-back or failed denial probe. Budget detection and paging so manual shutdown, read-back and all probes finish within 300 seconds of the breach. |
| Pilot adoption | Product + Data | Review conversion, business-hour latency and active companies weekly. Compare both wallet shares at 90 days. Investigate missing inputs before interpretation. |
| Pilot economics | Finance + Treasury | Reconcile daily balance snapshots and unique cost records. Review `settled_tpv_brl`, `avg_float_balance_brl`, `float_yield_revenue_brl` and `variable_rail_and_registry_cogs_brl` at 90 days. |

Keep injected fixtures outside standard performance reports. Investigate every unexpected fault result. Report `INSUFFICIENT_DATA` for missing denominators, timestamps, boundary evidence or verified hours. Block promotion and never infer pilot metrics from mock activity.

Check restricted capture records from TASK-004 through TASK-009 for acceptance or rejection, normalized rail, decision timestamp, calendar version, requested and effective dates and flag snapshot. Exclude raw payment codes. Count every accepted 48-digit utility in `utility_bill_leakage_count` even without dispatch.

Test modal abandonment and typed-to-upload switching. Count each distinct `draft_id` once from `ap_payment_draft_started`, including event-only `source = unselected` at modal open. Join the company and bill IDs from `ap_payment_submitted` to `bills.source` at submission time. For unsubmitted drafts, use upload if `ap_bill_uploaded` matches company and draft; otherwise retain unselected.

## Comms Plan

| When | Sender → audience | Message |
| --- | --- | --- |
| Before each stage | Product Lead → rehearsal team | Confirm mock scope, planned flags, sample, owner and stop criteria. |
| At hold or rollback | Payments on-call → Engineering, Product, Risk and Accounting | Report trigger, time, exposure, paused work and unknowns. Instruct operators not to resend. |
| At recovery or stage close | Engineering Lead → rehearsal team | Share denial time, reconciled totals, open issues and signed restart or hold decision. |
| Only after separate live approval | Customer Happiness → participating admins | Explain funding, approval policy and first weekly run. Collect friction with Sales in `requests.csv`. |

## Go / No-Go Checklist

- [ ] Engineering Lead signs off on all four [engineering design](../../docs/engineering/current-mvp-design.md) contracts before execution work begins.
- [ ] Engineering Lead verifies local isolation, deny defaults and zero Stage 0 rehearsal dispatches.
- [ ] Before Stage 1, Engineering Lead attaches passing isolated automated evidence for all four contracts. Include both rollback paths for the rate and each safety trigger, with 300-second pass and 301-second fail cases.
- [ ] Product Design records both usability thresholds before Stage 1.
- [ ] Payments on-call attaches stage counts, guardrails and Stage 2 fault results.
- [ ] Stage 2 Drill A passes without human intervention for both safety and rate breaches. Verify denial within 5 minutes of each first qualifying breach and reconcile each batch.
- [ ] Stage 2 Drill B passes independently with controller failure at the breach. Verify watchdog paging, manual denial within 5 minutes of the first qualifying breach, batch recovery and blocked early restart.
- [ ] Product + Data verify complete event and ledger reconciliation before closing Stage 3.
- [ ] Product Lead records go, hold or rollback with Engineering. Missing evidence blocks the relevant decision.
- [ ] Keep live execution off pending every separate sign-off and real-data gate.

## Assumptions & Evidence Gaps

- ASSUMPTION: Product must confirm the resolved-attempt rollback rule before live use. The mock uses it to avoid counting in-flight sends as failures.
- EVIDENCE GAP: Payments on-call needs the provider timeout SLA to configure the overdue alert.
- ASSUMPTION: Proposed mock timing uses 08:00 dispatch and one 12:00 retry for definitive `PROVIDER_INTERNAL_ERROR` in `America/Sao_Paulo`.
- ASSUMPTION: The retry requires unchanged terms for authorization reuse, fresh checks, a linked payment, new key and new hold.
- EVIDENCE GAP: Usability scores, recovery results and measured stop times await rehearsal.
- EVIDENCE GAP: Seven exports, verified hours, attempt timestamps, baseline rates and wallet-share target remain outstanding.
- EVIDENCE GAP: Treasury history, cost rates, vendor terms, budget approval and production sign-offs remain open.

*Last Updated: 2026-12-23*
