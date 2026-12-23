# Launch Plan

## Summary

Rehearse one weekly `boleto de cobrança` batch in one local Clara Conta workspace. The operator submits updated quotes, the team authorizes one total, and each boleto gets one result. Use local adapters only. The 40 companies supply a future read-only CSV cohort, not logins. This plan authorizes neither spending nor live payments.

Follow the [PRD rollout gates](prd.md#rollout--rollback). Product Lead records each decision; Engineering Lead owns execution safety. Keep live exposure at zero after rehearsal.

## Feature Flag & Kill Switch

Payments on-call checks the Feature Flag Store for the mock company before batch release and every individual, member, scheduled or retry dispatch. Default all three flags to off. Deny missing permissions.

| Control | On | Off |
| --- | --- | --- |
| `ap_payment_execution_enabled` | Allow mock sends subject to all other checks | Master kill switch overrides every combination. Return EXECUTION_PAUSED_BY_FLAG and continue reconciliation. |
| `ap_scheduled_payments_enabled` | Offer Schedule Date; require master at execution | Hide Schedule Date. Pause existing schedules until operator reschedule or cancellation. |
| `ap_pix_rail_enabled` | Authorize individual partner Pix only; record entitlement at dispatch | Reject new, pending and scheduled Pix with PIX_RAIL_DISABLED. Fail closed on store outage. |

| Master / Schedule / Pix | Permitted mock dispatch |
| --- | --- |
| Off / either / either | None |
| On / off / off | Immediate boleto only |
| On / on / off | Immediate and scheduled boleto |
| On / off / on | Immediate boleto and separate immediate individual Pix |
| On / on / on | Immediate and scheduled boleto; separate individual Pix, immediate or scheduled |

Reject Pix at batch ingestion and execution even with partner entitlement. Reject 48-digit utilities at ingestion and execution on every path.

## Canary Ramp Phases

Use evidence, not elapsed time alone, to end each soak. Keep stage samples separate. Product Lead and Engineering Lead review the evidence before each promotion.

| Phase and owner | Soak and exercise | Exit evidence |
| --- | --- | --- |
| Stage 0 — Engineering Lead | Keep all flags off through isolation, calendar, centavo, OTP and denial checks. Exercise concurrent claims, lost responses, cutoff and crash recovery against seeded records without sending. | One company; operator, approver and admin only. Zero dispatches, duplicate debits and centavo delta. Require the usability gate below. |
| Stage 1 — Payments on-call | Enable master only. Run immediate weekly batches under both `none` and `one_approver` through >= 50 eligible standard first attempts. | Match every authorized quote, batch total, debit and item result. Check submission OTP and distinct approver OTP where required. Pass all guardrails. |
| Stage 2 — Engineering Lead | Enable scheduling. Collect >= 200 eligible standard first attempts. Separately run every [registry fault](prd.md#dependencies), partial batch, concurrent replay, quote drift, insufficient funds, retry and stop drill. | Pass all guardrails and every expected fault outcome. Verify individual Pix enablement and revocation separately, then turn Pix off. |
| Stage 3 — Product + Data | Simulate 13 weekly runs over 90 days. Reconcile every batch, member event, ledger entry and all seven CSV mapping fixtures. | Match row counts, tenant keys and centavos; quarantine unknown enums. Pass all guardrails. Record results, turn all flags off and close the rehearsal. |

**Usability before Stage 1:** Product Design moderates mock sessions with 8 operators and 4 approvers while sends remain disabled. Test overdue quotes, rollover dates, OTP and utility rejection. Require >= 90% unassisted completion and zero wrong-date approvals. Fix failures and repeat before enabling execution.

**Stage 2 scheduled batch exit:** Record execution and reconciliation for each member of an 08:00 multi-boleto batch in `America/Sao_Paulo`. Settle one member and inject a definitive `PROVIDER_INTERNAL_ERROR` for another. Release the failed attempt's `HOLD` once and move it to `RETRY_SCHEDULED`.

At 12:00, race two workers under unchanged terms. In one database transaction, move the original from `RETRY_SCHEDULED` to `FAILED` and claim its `PROCESSING` replacement. Set `supersedes_payment_id`, assign a fresh `idempotency_key` and post a new `HOLD` in that transaction. Preserve the `(company_id, bill_id)` lock without a gap or second release. Require one replacement dispatch and settlement, one logical member for that bill and no redispatch of settled members. Verify the original first-attempt failure and unchanged authorized total.

**Stage 2 cutoff exit:** Immediately before every member send, recheck the master and applicable flags, rail, `provider_calendar`, cutoff, quote and authorized terms. Reject Pix and utilities. Settle the first boleto exactly at cutoff. Check the next member one second later. Fail that provably unsent member with `AMOUNT_CHANGED` for rollover and post one `RELEASE`. Preserve paid and uncertain items. Require a linked replacement with a fresh quote, submission OTP and distinct approver OTP when applicable.

**Stage 2 stop drill:** Payments on-call isolates a mixed batch from standard samples and triggers the stop procedure below. Leave a separate unreserved schedule pending. Record trigger time, effective denial time, rejected sends, retained holds and final balances. Prove one `PAID` debit, one provably unsent `FAILED` member with one `RELEASE` and one unknown outcome that status polling resolves. Require a terminal batch, zero stranded holds, zero duplicate sends and zero new sends during denial. Test that an active rolling rate trigger blocks early restart.

### Conditional live pilot — blocked

Keep **0 → 5 → 20 → 40 companies** outside the mock. Require all [four risk gates](opportunity-assessment.md#critical-success-factors--4-big-risks) and [ONE-WAY DOOR approvals](intake-brief.md#blocking-questions-one-way-doors) before leaving zero. Recheck guardrails and evidence before each expansion. Never substitute rehearsal results for real pilot data.

| Owner | Required evidence before live approval |
| --- | --- |
| Product Lead + Data | Validate all seven exports and actual first attempts. Compare both wallet shares and 90-day settled principal with the [Base case](pnl-model.md#unit-economics--breakeven). Investigate shortfalls through `requests.csv` before expansion. |
| Product Design + Engineering Lead | Attach passing usability and feasibility results, including crash recovery and zero duplicate debits or ledger differences. |
| Finance + Legal | Sign CIP and Pix vendor terms, service levels, clearing fees and settlement liability. |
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

**Automatic rollback:** Start the five-minute clock at the first qualifying breach, not at acknowledgment. Automatically turn the master off within 5 minutes. Payments on-call verifies effective denial and intervenes manually within the same deadline if automation fails.

| Trigger | Minimum volume |
| --- | --- |
| First-attempt success < 90.0% in any rolling 60 minutes | >= 20 resolved eligible standard first attempts in that dispatch window |
| Any safety breach: duplicate payout, utility acceptance, batch Pix acceptance, unauthorized dispatch, cutoff accuracy < 100% or nonzero ledger versus reconciliation delta | None; one breach suffices |

**Rate examples:** Divide unreversed `PAID` by resolved eligible first attempts. Keep reversed settlements in the denominator and exclude unsent reservations. With 17 `PAID` and 3 `PROCESSING`, block promotion and monitor timeouts without a rate rollback. With 17 `PAID` and 3 definitive `FAILED`, roll back within 5 minutes at 85% of 20. Apply late confirmations to the original `attempt_id` and dispatch window, never to a retry. Show unresolved count, age and held centavos. Alert separately when age exceeds the verified provider SLA.

### Stop and recovery procedure

1. Payments on-call records affected keys and timestamps. Verify denial on batch release, remaining members, individual sends, schedules and retries.
2. Pause unreserved `PENDING_APPROVAL` and `SCHEDULED` work without debit. Pause retries and retain their locks. Never drain the queue automatically on restart.
3. Engineering checks durable dispatch claims, including after crashes. For each provably unsent reserved member, apply `PROCESSING -> FAILED` with `rejection_code` `EXECUTION_PAUSED_BY_FLAG`. Post exactly one `RELEASE` for its `HOLD`. Never use `PROCESSING -> CANCELED` under REQ-015.
4. Keep unknown items and their batch `PROCESSING`. Retain each unknown item's `HOLD` and lock until status polling resolves the outcome. Poll `GET /mock-registry/boletos/status/{idempotency_key}` with the original boleto key. Never resend. Reconcile in-flight individual Pix through its separate mock.
5. Convert each confirmed `PAID` hold into one `DEBIT`. Release each remaining hold once only upon definitive non-settlement. Record external settlements separately. Post one `REVERSAL` only for a confirmed reversal.
6. Append immutable `reconciliation_logs` with `batch_id` for members. Derive `SETTLED`, `PARTIALLY_SETTLED` or `FAILED` only after every member resolves. Preserve successful payments.
7. Engineering requires terminal outcomes for all `PROCESSING` attempts, zero centavo delta and passing regression tests. Payments on-call verifies trigger clearance before Product and Engineering sign for re-enablement. Repeat the affected stage without erasing failures.

**Restart gate:** After rate rollback, Payments on-call blocks `ap_payment_execution_enabled` while the rolling 60-minute trigger remains active. Record how the trigger cleared: window expiry or late confirmed settlements raising the resolved rate to >= 90.0%. Never delete or hide failed samples. Close the original incident separately and start a new five-minute clock for each new breach. Restart does not grant promotion.

**Restart:** The operator reviews paused work and reschedules or cancels schedules after schedule disablement. Recheck flags, approval, locks, balance, daily limits, quotes and calendar before release. Reserve all selected obligations atomically or none. Return stored progress for identical replays; reject changed payloads under old keys.

Use same-day dispatch through the inclusive business-day cutoff. Roll later or non-business dates forward and re-quote. Block missing dates with `CALENDAR_UNAVAILABLE`. Invalidate stale batch authorization on membership, total or term changes. Close drifted attempts with `AMOUNT_CHANGED` and release confirmed unsent holds. Require fresh submission OTP and any distinct approver's fresh OTP. Never allow self-approval.

Retry only definitive eligible failures. Exclude unknown, externally settled and previously paid bills. Link replacements with `supersedes_payment_id`, fresh keys, quotes, authorization and holds. Reuse unchanged authorization only for the scheduled retry below. Mark exhausted retries `FAILED`.

## Monitoring, Dashboards & SLO Alerts

| Dashboard | Owner | When and action |
| --- | --- | --- |
| Payment safety | Payments on-call | At every attempt, outcome and reconciliation, check rolling success, timeouts, holds, safety triggers and stop latency. Alert immediately on breach. |
| Pilot adoption | Product + Data | Review conversion, business-hour latency and active companies weekly. Compare both wallet shares at 90 days. Investigate missing inputs before interpretation. |
| Pilot economics | Finance + Treasury | Reconcile daily balance snapshots and unique cost records. Review `settled_tpv_brl`, `avg_float_balance_brl`, `float_yield_revenue_brl` and `variable_rail_and_registry_cogs_brl` at 90 days. |

Keep injected fixtures outside standard performance reports. Investigate every unexpected fault result. Report `INSUFFICIENT_DATA` for missing denominators, timestamps, boundary evidence or verified hours. Block promotion and never infer pilot metrics from mock activity.

Check restricted capture records from TASK-004 through TASK-009 for acceptance or rejection, normalized rail, decision timestamp, calendar version, requested and effective dates and flag snapshot. Exclude raw payment codes. Count every accepted 48-digit utility in `utility_bill_leakage_count` even without dispatch.

Test modal abandonment and typed-to-upload switching. Count each distinct `draft_id` once from `ap_payment_draft_started`, including event-only `source = unselected` at modal open. Derive final typed or upload segments from linked `ap_bill_uploaded` or `ap_payment_submitted` records.

## Comms Plan

| When | Sender → audience | Message |
| --- | --- | --- |
| Before each stage | Product Lead → rehearsal team | Confirm mock scope, planned flags, sample, owner and stop criteria. |
| At hold or rollback | Payments on-call → Engineering, Product, Risk and Accounting | Report trigger, time, exposure, paused work and unknowns. Instruct operators not to resend. |
| At recovery or stage close | Engineering Lead → rehearsal team | Share denial time, reconciled totals, open issues and signed restart or hold decision. |
| Only after separate live approval | Customer Happiness → participating admins | Explain funding, approval policy and first weekly run. Collect friction with Sales in `requests.csv`. |

## Go / No-Go Checklist

- [ ] Engineering Lead verifies local isolation, deny defaults and passing Stage 0 evidence.
- [ ] Product Design records both usability thresholds before Stage 1.
- [ ] Payments on-call attaches stage counts and guardrails, plus fault results and stop evidence for Stage 2.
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
