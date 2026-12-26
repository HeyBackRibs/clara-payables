# Instrumentation Spec

## Overview

Measure the [weekly boleto run](prd.md) in one local Clara Conta workspace with operator, approver and admin roles. Keep standard runs, deliberate fault cases and read-only pilot imports in separate datasets. Assign fixtures before execution. Never remove unexpected failures or infer pilot adoption from simulations. No live payments or spending approvals follow from these results.

Use `America/Sao_Paulo` throughout. Record each report's source, coverage, window and as-of timestamp. Recompute affected windows after late outcomes and reversals. Preserve the original gate decisions. Use integer BRL centavos, exact ratios for comparisons and Decimal for display. Return `INSUFFICIENT_DATA` for missing inputs, incomplete coverage or zero denominators; never substitute zero.

## North Star Metric

Calculate `clara_payables_share_of_wallet_pct` daily across the 40 pilot companies. For closing date D, select `bills.due_date` from D−89 through D inclusive. Group by `(company_id, bill_id)` before joining outcomes. Count immutable `bills.amount_centavos` once, never quotes, penalties, retry amounts or batch totals.

| View | Denominator | Numerator | Result |
| --- | --- | --- | --- |
| Total Observed Share | All unique due principal, including unpaid, unsupported and other-bank bills | Same bills with a confirmed Clara Conta `PAID` settlement as of reporting, excluding `REVERSED` | 100 × numerator / denominator |
| Eligible-Rail Share | Restrict the same cohort to valid 47-digit cobrança and historical Pix with verified company entitlement on the printed due date | Apply the identical restriction to Clara principal | 100 × numerator / denominator |

Use effective-dated company entitlement records for read-only pilot analytics. Neither this history nor `ap_pix_rail_enabled` permits operational Pix. Exclude utilities from eligibility. Missing or ambiguous entitlement history blocks the affected view, not Total Observed Share. Keep external settlements in applicable denominators only. Use `bill_external_settlements` or verified export provenance; absence of a Clara settlement does not prove external payment.

**Illustrative example:** Clara pays 6,000 centavos of boleto principal. Another bank pays a 2,000-centavo boleto. A utility adds 2,000 centavos. Total Observed Share equals 60%; Eligible-Rail Share equals 75%. Reversing the Clara payment reduces both numerators to zero without changing either denominator.

## Input (Leading) Metrics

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

### Pilot economics

Use the [90-day P&L](pnl-model.md) settlement window separately from the due cohort. Divide centavo sums by 100 for BRL.

| Driver | Calculation and evidence |
| --- | --- |
| `settled_tpv_brl` | Sum original principal once per unique Clara bill with `settled_at_sp` in the window and current `PAID` status. Remove reversals. Divide by settled bill count for average ticket. Report settlement counts and percentages by rail. |
| `avg_float_balance_brl` | Reconcile daily 23:59 posted snapshots to the ledger. Sum Treasury-identified AP prefunding across companies each day, then average all 90 daily totals. Exclude unrelated balances. Compute implied float days as average AP float × 90 / settled TPV. |
| `float_yield_revenue_brl` | Multiply average AP float by Treasury's incremental fraction versus the no-AP counterfactual, annual net spread and 90 / 360. Apply attribution once. Exclude direct payment fees and card retention. |
| `variable_rail_and_registry_cogs_brl` | Sum one expense per `cost_event_id` by incurred date, including unsuccessful work. Divide by settled count for unit COGS. Match upload, quote and clearing costs to the cost ledger; never add log copies. |
| Contribution | Subtract variable costs from yield for gross profit. Subtract recurring OpEx for operating contribution, then upfront build for Net Contribution. Use Finance actuals separately from scenarios. |

Finance must supply a unique cost ledger with opaque `cost_event_id`, company, incurred timestamp, component, source reference and integer centavos. Include refused calls, timeouts, status lookups, retries, storage and support even without settlement events. Reuse the charge ID across records, not across distinct charges. Treat unverified amounts as unknown, not free.

## Guardrail Metrics

Apply the following checks per stage and continuously during execution. Separate standard performance from fault expectations. Enforce safety across both datasets.

| Metric | Observation and calculation | Target |
| --- | --- | --- |
| `first_attempt_settlement_success_rate_pct` | Order actual dispatches by time across all payments for each company + bill, including replacements. Select the first before filtering by window. Exclude user-canceled drafts and `ALREADY_PAID_ELSEWHERE`, never promote a retry. Divide first attempts currently `PAID` by all eligible first attempts, times 100. | >= 95.0% |
| `duplicate_payout_count` | Count each extra `DEBIT` entry once if an earlier debit shares company + bill or company + canonical boleto code. Inspect full history across keys, batches and individual payments. Reversals never erase incidents. | 0 |
| `utility_bill_leakage_count` | Count distinct accepted 48-digit payable operations at ingestion or dispatch from boundary audit records. Exclude read-only imports and correctly blocked attempts. | 0 |
| `cutoff_rollover_accuracy_pct` | Divide correct boleto decisions by all required observed decisions, times 100. Compare each boundary's recorded action and date with an independent calendar calculation. Missing observations block the score. | 100% |

**Provisional stage rate:** Keep unresolved `PROCESSING` attempts in the denominator, not the numerator. Show their count, age since dispatch and held centavos. Block promotion on any unresolved attempt. Poll status with the original key and flag ages above the provider SLA separately. Never resend unknown, settled or externally paid obligations.

**Rollback decision:** Group eligible standard first attempts by original dispatch time. Exclude provably unsent reservations. Compute 100 × unreversed `PAID` / resolved attempts. Keep definitive failures and subsequently reversed settlements in the denominator. Never credit a successful replacement to the original attempt. Apply the PRD's 90.0% rollback threshold separately from its 95.0% promotion threshold.

For TASK-004 through TASK-009, persist restricted boundary audit records for acceptance and rejection, even without dispatch. Capture normalized rail classification without raw codes, decision timestamp, boundary, requested and effective dates, action, calendar version and flag snapshot. Count any accepted 48-digit utility at ingestion. Missing boundary evidence yields `INSUFFICIENT_DATA` and blocks promotion.

Check submission, approval, scheduled execution and every dispatch including retries. Immediately before each member send, recheck the master flag, rail restrictions, `provider_calendar`, cutoff and authorized terms. Start with the later of requested date and decision date. Roll non-business dates forward. On the decision date, accept equality with `boleto_cutoff_time`; roll later times to the next business day. Missing settlement dates require `CALENDAR_UNAVAILABLE` and no send. Track missing charge dates separately as `DUE_CALENDAR_UNAVAILABLE`; do not dispatch. Compare actual outcomes, not just `cutoff_rolled` on successful quotes.

If one boleto settles at cutoff, block the next member one second later. Preserve paid and uncertain items. Require `FAILED` with `AMOUNT_CHANGED` for the stale, provably unsent reservation and one `RELEASE` for its `HOLD`. Check `supersedes_payment_id`, fresh quote, OTP and distinct approval when policy requires it.

## Event Taxonomy

Prefix business keys with company_id. The envelope and member context below apply to every row.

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
| Pilot adoption | Product + Data | Show weekly activation, conversion by source, approval duration and backlog, both rolling shares and their centavo sums. Split by segment and other-bank file use. Investigate gaps with categorized request themes. |
| Pilot economics | Finance + Treasury | Show daily float coverage, 90-day principal, ticket, rail mix, unit costs, yield and both contributions. Separate illustrative scenarios from observations. |

## Alert Thresholds

Follow the [launch plan](launch-plan.md). Evaluate rolling windows by dispatch time `(t−60 minutes, t]` at every dispatch, expiry and outcome change. Recheck affected historical windows on corrections.

| Trigger | Owner and action |
| --- | --- |
| < 90.0% success with >= 20 resolved eligible standard first attempts in any rolling 60 minutes | Payments on-call: automatically set `ap_payment_execution_enabled = false` within 5 minutes. |
| >= 1 duplicate, utility acceptance, any Pix acceptance or dispatch, other safety breach, cutoff accuracy < 100% or any nonzero ledger delta | Same automatic stop within 5 minutes, without a volume floor. Verify master and `ap_scheduled_payments_enabled` at dispatch. Reject Pix on all paths regardless of flags. |
| Stage success < 95.0%, unresolved attempts, missing gate evidence, failed guardrail or insufficient volume | Engineering freezes promotion, including 90.0% to below 95.0% and low-volume misses. Keep reconciling after a stop. Require terminal outcomes, zero delta, passing regressions and Product plus Engineering approval before restart. |
| Stage prerequisites | Stage 0: flags off, zero sends. Stage 1: both policies and >= 50 eligible standard first attempts. Stage 2: >= 200 eligible standard first attempts plus every separate fault case correct. Stage 3: reconcile 13 weekly runs over 90 days and seven-file fixtures. Require >= 95.0% wherever execution applies. |
| Weekly active < 32, conversion < 80.0% or median > 8.0 business hours | Product + Data investigate adoption. Product Design blocks onboarding below 90% unassisted completion or above zero wrong-date approvals across 8 operators and 4 approvers. |
| Illustrative Base TPV < R$ 8,574,000 recurring or < R$ 51,429,000 full recovery | Finance + Treasury review actual inputs. Flag operating losses and hold scale for negative 90-day Net Contribution. Apply [risk gates](opportunity-assessment.md) and [live approvals](intake-brief.md) separately. |

**Rolling-window tests:** Use eligible standard first attempts in one hour.

- 17 `PAID` + 3 `PROCESSING`: show provisional 85%, hold promotion and monitor timeouts. Only 17 outcomes qualify; do not trigger rate rollback.
- 17 `PAID` + 3 definitive `FAILED`: 17/20 equals 85%. Trigger automatic rollback within 5 minutes.
- Confirm all three pending payments late. Update each original `attempt_id` and dispatch window to yield 20/20. Never count confirmations as new attempts or promote retries.
- At 18/20, hold promotion without rate rollback. At 19/20, meet the rate target but still require all promotion gates.

**Restart test:** Block early re-enablement of `ap_payment_execution_enabled` while the rolling trigger remains active. Payments on-call must verify window expiry or late settlements raising the resolved rate to >= 90.0% before restart. Never delete or hide failed samples. Preserve the closed incident and record any new breach separately.

## Assumptions & Evidence Gaps

- ASSUMPTION: Apply the rolling sample floor to resolved attempts in rehearsal. Product must confirm this rule before live use.
- EVIDENCE GAP: Verify the provider timeout SLA before setting the overdue alert. Show unresolved attempts immediately.
- ASSUMPTION: Use consecutive seven-day pilot weeks from day one. Label the final partial week separately.
- ASSUMPTION: Attribute later submissions and approvals to their start cohorts through the report timestamp.
- EVIDENCE GAP: Pilot CSVs, historical eligibility, settlement provenance, attempt ordering, wallet baseline and percentage target remain unavailable.
- EVIDENCE GAP: Payment exports alone cannot recover abandoned drafts, submission times, full approval histories or missing provider hours.
- EVIDENCE GAP: Frozen events lack complete boundary observations, flag history, ledger entries and refusal costs. Require independent operational evidence.
- EVIDENCE GAP: Verify cost rates, Treasury attribution, balance history, spread and provider calendars before reporting affected results.

*Last Updated: 2026-12-23*
