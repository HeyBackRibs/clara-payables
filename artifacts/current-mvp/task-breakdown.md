# Task Breakdown

## Epic Overview

An operator reviews one week of `boleto de cobrança` bills in one local Clara Conta workspace. The team authorizes one updated total, dispatches each boleto once and reconciles each result. The [PRD](prd.md) defines the English screens, transitions, mock requests and event fields.

These tasks cover the mock only. It cannot move real funds. The [90-day proposal](../clara-session/exec-one-pager.md) sets separate gates for new features in the ongoing [production pilot](launch-plan.md#production-pilot). Local acceptance cannot establish live safety or authorize payments.

Keep the hourly and zero-floor stops in both environments. The [additional rolling count stop](instrumentation-spec.md#guardrail-metrics) applies only to production, not TASK-015 or TASK-017.

Before TASK-007 through TASK-015 begin, Engineering Lead must sign off on four [engineering design](../../docs/engineering/current-mvp-design.md) contracts. They cover payment, attempt and batch state machines; transaction boundaries and concurrency guarantees; dispatch ownership and crash recovery; event durability and reconciliation.

## Milestones & Vertical Slices

| Slice | Tasks | Demonstration |
| --- | --- | --- |
| A · Workspace | 001–003 | Sign in, inspect funds and keep historical companies outside the workspace. |
| B · Individual boleto | 004–007 | Capture a bill, verify its date and amount, authorize it and see one debit. |
| C · Weekly run (P0) | 008–011 | Approve one batch, inspect partial results and recover unpaid items without duplicate debits. |
| D · Scheduled and individual paths | 012–013 | Run a scheduled batch and verify individual Pix denial. |
| E · Release decisions | 014–017 | Reconcile reports, stop unsafe sends and rehearse the [launch plan](launch-plan.md). |

## Tasks & Stories

Each prerequisite names a task in this table. Use integer BRL centavos throughout, including formatting. All clocks use `America/Sao_Paulo`. Keep historical controls separate from deterministic acceptance and rehearsal fixtures.

| Task | Action · owner | Prerequisites | Requirements | Acceptance criteria |
| --- | --- | --- | --- | --- |
| TASK-001 | Seed and secure the workspace · Engineering | None | REQ-001, REQ-018 | Given one company, when users enter email, password and role at Login, then operator, approver and admin see only their company. Reject foreign company IDs on every read and write. Seed invoices, installments, weekly bills, utility and Pix exclusions, and Brazilian holidays. |
| TASK-002 | Reconcile historical imports · Data | TASK-001 | REQ-001, REQ-011, REQ-017 | Given 40 historical companies, when the adapter maps all seven exports, then reconcile rows and centavos to the historical controls below. Preserve composite keys across colliding bill IDs. Test unknown enum quarantine separately with fixtures. Keep utility, mobile, DDA and two_approvers history read-only. Reject unsupported policy writes with UNSUPPORTED_APPROVAL_POLICY. Grant no sessions or operational payments. |
| TASK-003 | Inspect funds and payments · Engineering | TASK-001 | REQ-002, REQ-003, REQ-007 | Given 20000 posted and 10210 held, when the user unmasks Available Balance, then Digital Account and Payments show R$ 97,90. Show Pay and append-only HOLD, RELEASE, DEBIT and REVERSAL rows with entry ID, payment ID, amount and timestamp. Sum PROCESSING plus SCHEDULED for Sent for Payment and PENDING_APPROVAL for Pending Approval. Verify Overview, Pending Approval and Drafts counts, payee name/document search and status, rail and due-date filters. Only admins can download the company reconciliation CSV in Digital Account. Deny direct access to other roles. Check São Paulo timestamps and integer centavos; exclude raw keys, payment codes and personal data. |
| TASK-004 | Capture one payable · Engineering | TASK-003 | REQ-004, REQ-005 | Given + New Payment, when an operator types or uploads the same formatted 47-digit boleto, then both sources resolve to one company obligation by canonical_payment_code. Keep draft_id and source, persist Save Draft and mark Cancel as CANCELED. Accept PDF/XML/PNG/JPG through 10 MB inclusive. Explain oversized, unsupported and extraction failures. Reject Pix with PIX_RAIL_DISABLED, 48 digits with UNSUPPORTED_UTILITY_BILL and other invalid lengths with INVALID_PAYMENT_CODE. |
| TASK-005 | Review a date-specific quote · Payments | TASK-004 | REQ-006, REQ-007, REQ-008, REQ-009 | Given a typed or uploaded boleto without verified charges, when reviewing Pay Now or a permitted Schedule Date, then call POST /mock-registry/boletos/quote. Save synthetic rates on first successful review: 20000 ppm fine (2%) and 330 ppm daily interest (0.033%). Round the one-time fine and total interest separately to centavos using half-even rounding. Never round daily before accrual. Preserve verified fixed centavos, including zeros. Show payee, principal, fine, interest, printed and effective due dates, settlement date, days late, interest days and Total Requested. At the calendar cutoff on a business day keep today. One second later or on a holiday, skip closed dates and re-quote the next business day. Missing settlement dates block with CALENDAR_UNAVAILABLE. Missing dates needed for late charges block with DUE_CALENDAR_UNAVAILABLE. Quote timeout creates no hold or debit. |
| TASK-006 | Authorize reviewed terms · Engineering | TASK-005 | REQ-010, REQ-011, REQ-012 | Given an Admin selects none or one_approver in Approval Settings, when the requester confirms a 5-digit OTP, then snapshot requester, rule and designated active company approver. Automatic approval needs no second code. Otherwise keep PENDING_APPROVAL until the designated non-requester reviews the drawer and confirms Approve and Pay with a separate OTP or selects Reject with a reason. Append policy and reassignment history. For absence, allow audited Admin reassignment to another eligible user or cancel and resubmit. Never allow self-approval. Apply the code tests below. |
| TASK-007 | Pay one boleto once · Payments | TASK-006 and the [ledger evidence prerequisite](#definition-of-ready--done) | REQ-005, REQ-006, REQ-013, REQ-014, REQ-015, REQ-016 | Given valid authorization, when Pay Now runs, then recheck execution, code, date, payee, rail and amount before sending. Reject Pix, invalid or utility codes again. Claim the bill and reserve funds atomically before POST /mock-registry/boletos/pay. Bind idempotency_key to the canonical payload hash. Return stored progress or result on replay and reject changed payloads. On PAID convert HOLD to one DEBIT. On PAID to REVERSED append exactly one compensating REVERSAL even after replay. Show each movement and log each outcome. |
| TASK-008 | Build the weekly selection · Engineering | TASK-006 | REQ-005, REQ-006, REQ-010, REQ-019 | Given Weekly Payment Run, when the operator selects a week, then show only eligible unpaid boletos with printed due dates that week and explain exclusions. Reject utilities and Pix regardless of flags. Save payment_batches membership and quote every member for the target date. Block Submit Batch on any missing quote or refusal. After correction or removal require Review again. Bind membership, item terms and total to one authorization. |
| TASK-009 | Release an approved batch · Payments | TASK-007, TASK-008 | REQ-005, REQ-007, REQ-008, REQ-012, REQ-013, REQ-014, REQ-015, REQ-016, REQ-019 | Given quotes of 10210 and 9790, when the operator submits under either policy, then require one submission OTP. Require separate designated approval only under one_approver. Recheck all quotes and the master before release. Reserve 20000 in two holds or nothing. Bind batch_idempotency_key and each member key to their payload hashes. Immediately before every member send, recheck the master flag, rail, provider_calendar, inclusive cutoff, quote and authorized terms. Reject Pix and utilities. Assert one release, one send per member and 20000 paid on full success. Apply the race tests below. |
| TASK-010 | Recover interrupted runs · Payments | TASK-009 | REQ-006, REQ-015, REQ-016, REQ-018, REQ-019 | Given a crash after reservation or lost pay response, when recovery starts, then retain durable holds and distinguish provably unsent work from uncertain sends. For uncertain items poll GET /mock-registry/boletos/status/{idempotency_key} with the original key only. Keep item and batch PROCESSING until resolution. A late PAID produces one debit even across repeated restarts. Show approved and paid totals, payee, amount, result and reason in Batch Detail. Derive SETTLED for all paid, PARTIALLY_SETTLED for mixed results and FAILED for none paid after resolution. |
| TASK-011 | Retry definitive failures only · Payments | TASK-010 | REQ-006, REQ-013, REQ-015, REQ-016, REQ-019 | Given one 10210 success and one definitive 9790 refusal, when the operator opens Retry Failed Items, then retain the debit, release 9790 and offer only confirmed unpaid retryable failures. Exclude PAID, external and unresolved items. Create a new run with fresh keys and supersedes_payment_id links. Re-quote, reauthorize and reserve again. Concurrent retries produce one replacement dispatch. Apply the refusal cases below. |
| TASK-012 | Run scheduled payments and batches · Payments | TASK-011 | REQ-008, REQ-009, REQ-014, REQ-015, REQ-019 | Given scheduling permission, when a scheduled run reaches 08:00, then recheck flags, calendar, authorization and quotes. Only a definitive PROVIDER_INTERNAL_ERROR permits one 12:00 retry. Immediately release that HOLD once and mark RETRY_SCHEDULED. At noon repeat checks and reuse authorization only for unchanged terms. In one database transaction, lock the original RETRY_SCHEDULED row, mark it FAILED and claim its PROCESSING replacement. Set supersedes_payment_id, assign a new idempotency_key and post a new HOLD in that transaction. Leave no unlocked gap under the partial unique constraint on (company_id, bill_id). Never release the original HOLD twice. Mark definitive exhaustion FAILED. With scheduling off, hide Schedule Date and pause existing schedules until operator reschedule or cancellation. |
| TASK-013 | Deny unsupported rails · Payments | TASK-007, TASK-012 | REQ-005, REQ-014 | Given any flag combination, including ap_pix_rail_enabled on, reject Pix with PIX_RAIL_DISABLED and utilities with UNSUPPORTED_UTILITY_BILL. Exercise individual and batch capture, review, confirmation, approval, scheduled execution and retry. Try a Pix key alongside a valid boleto. Require rejection evidence, no unauthorized hold or send, and pix_entitlement_verified_at_dispatch false on boleto dispatches. |
| TASK-014 | Reconcile adoption and economics · Product + Data | TASK-002, TASK-011 | REQ-003, REQ-017, REQ-019 | Given duplicate events, replacements, external settlements and reversals, when analysts replay the [instrumentation fixtures](instrumentation-spec.md), then Pilot adoption and Pilot economics match the checks below. Finance + Treasury reconcile daily snapshots and unique costs against the [P&L model](pnl-model.md). Separate operating contribution from full 90-day Net Contribution. |
| TASK-015 | Stop unsafe execution · Payments on-call | TASK-013 | REQ-014, REQ-015, REQ-016, REQ-018 | Given the rate trigger or any zero-floor trigger, when it first qualifies, then prove automatic denial and failed-controller manual fallback in separate deterministic tests. Apply the rollback matrix, timing and denial checks below to each trigger. Check the master before batch release and every individual, member, scheduled and retry send. Pause unreserved PENDING_APPROVAL and SCHEDULED work without debit. For each provably unsent reservation, transition PROCESSING to FAILED with rejection_code EXECUTION_PAUSED_BY_FLAG and post exactly one RELEASE. Never cancel PROCESSING items. Keep uncertain sends in PROCESSING with their HOLD until GET /mock-registry/boletos/status/{idempotency_key} resolves them. Require terminal outcomes, zero centavo delta, passing regressions and Product plus Engineering sign-off before re-enabling. |
| TASK-016 | Qualify the local run · Engineering Lead | TASK-014, TASK-015 | REQ-001, REQ-010, REQ-018, REQ-019 | Given Stage 0 with all rehearsal flags off, when the team tests all three roles, then verify isolation and zero rehearsal dispatches. Before Stage 1, Engineering Lead attaches passing isolated automated evidence for all four design contracts. Include the full TASK-015 rollback matrix with separate flag state and 300-second pass and 301-second fail cases. Test centavos, cutoff, OTP, concurrency, drift, timeouts and crash recovery. Require zero duplicate debits and zero centavo delta. Product Design tests 8 operators and 4 approvers on rollover, overdue quotes, OTP, Pix and utility rejection before Stage 1. Require at least 90% unassisted completion and zero wrong-date approvals. |
| TASK-017 | Rehearse weekly promotion · Product Lead | TASK-016 | REQ-017, REQ-018, REQ-019 | Given Stage 0 passes, when Stage 1 runs both policies, then reconcile every result across at least 50 eligible standard first attempts. Require at least 200 in Stage 2 plus correct outcomes for every separate fault case, scheduled batch and individual Pix denial check. Run both Stage 2 operational drills outside standard samples, separately from TASK-015 tests. Require independent proof of denial within 5 minutes of each first qualifying breach and recovery per the table below. In Stage 3 reconcile 13 weekly runs over 90 days against member events, batch totals, ledger, logs and seven CSV fixtures. Keep one workspace. |

**Historical controls · TASK-002 and TASK-014**

Reproduce the [pilot baseline](instrumentation-spec.md#pilot-baseline) separately from fixture runs. Use 3 August through 31 October 2026 inclusive for the 90-day window. Do not count historical records toward stage samples or trigger rollback from these aggregates.

Keep all seven historical exports read-only, including `requests.csv`. Record new feedback in a separate restricted rollout feedback log. The historical 17:00 cutoff is not a default. Use each date’s inclusive `provider_calendar` cutoff in `America/Sao_Paulo`. Block sends if required calendar data is missing.

| Task | Scope | Observed control |
| --- | --- | --- |
| 002 | Full import | The adapter accepted 13,058 rows and quarantined none. Of 40 companies, 19 use files. Approval policies: 26 none, 10 one_approver and 4 two_approvers. |
| 002 | Full financial files | 2,481 invoices and 4,016 installments each total R$12,684,545.35. The 4,130 bills total R$12,831,794.71. The 2,148 payment attempts total R$7,318,849.45, not settled TPV. |
| 002 | Calendar and requests | The 153 dates from 1 August through 31 December include 104 business days with a 17:00 cutoff. Of 90 requests from 38 companies over 1 August–31 October, 89 fall inside the window. |
| 014 | Legacy Total Observed Share diagnostic | Keep `(company_id, bill_id)` for `clara_payables_share_of_wallet_pct`: 270,199,717 / 792,338,273 centavos = 34.10% (899 of 2,342 IDs). |
| 014 | Canonical historical comparison | Collapse 277 in-window aliases out of 518 overall by company and validated canonical cobrança code. Keep other bill IDs distinct. Reconcile 259,941,231 / 699,336,259 centavos (37.17%) across types. Standard boletos alone yield 146,757,801 / 583,365,642 centavos (25.16%) across 1,598 obligations, the [proposed North Star baseline](prd.md#goals). Neither measures Eligible-Rail Share. |
| 014 | Clara settlements by settlement date | Reconcile `settled_tpv_brl` to R$2,751,008.31 principal across 916 paid IDs, including 17 due later. Charges add R$5,040.37. Split 452 standard boletos, 129 utilities and 335 Pix. |
| 014 | Weekly activity | Across all types, 6 of 12 full weeks reached 32 companies. Including 26–31 October gives 7 of 13. Standard boletos alone never reached 32. |
| 014 | Standard boleto attempt proxy | By canonical obligation, 335/446 settled first (75.11%) and 443/446 eventually (99.33%). Reconcile 80 cutoff, 23 amount, 6 provider and 2 approver failures. Neither ratio certifies dispatch performance. |

**Shared acceptance cases**

| Tasks | Given | When | Then |
| --- | --- | --- | --- |
| 006, 008, 009 | A code binds user, payment or batch ID and authorized_terms_hash | Another user presents it, 120 seconds elapse, terms or membership change, or Admin reassigns | Reject stale or mismatched codes. Lock the payment or batch after three failures for 15 minutes or until Admin reset. |
| 004–009 | Capture through dispatch | A boundary accepts or rejects a request | Persist the restricted decision record in the instrumentation hooks below, even without a payment ID or dispatch. |
| 005–012 | Synthetic terms on 10001 centavos due 25 or 26 December 2026 | Review for 28 and 29 December with the seeded calendar | Select both by printed date in the week of 21 December. On 28 December quote 10001 with zero late and interest days. On 29 December both are one day late with a 200 fine. For 25 December count four interest days, charge 13 interest and quote 10214. For 26 December count three interest days, charge 10 interest and quote 10211. Missing required due-date calendar rows block review with DUE_CALENDAR_UNAVAILABLE. Verify the same price at dispatch. |
| 005–012 | Verified fixed fine of 200 and daily interest of 3 on 10001 due 26 December 2026 | Settle on 29 December | Multiply 3 by three calendar days since the printed date. Quote 10210, not the synthetic 10211. With both fixed charges zero, quote 10001. Never infer rates from rounded amounts. |
| 005–012 | Synthetic terms on 1999 due 10 December 2026 | Settle on 24 December | Charge 40 fine and 9 interest over 14 days for 2048. |
| 005–012 | An unsent review under migration 032 or 033 | Pricing version, effective due date, settlement date, rates or fixed terms change | Invalidate the review even at equal totals. Require fresh review and authorization. Preserve immutable quotes and reconcile uncertain sends only by original key. |
| 005–012 | Immutable REQ-009 snapshot, including pricing version, grace, rates and fixed terms | Submission, approval, scheduled run, retry, each member send and first adapter acceptance | Recheck the master flag, reject Pix and utilities on every path and verify the full snapshot. Read provider_calendar again. Keep today through the inclusive business-day cutoff. Roll later or closed-day requests to the next business day. Block either gap per REQ-008. Invalidate stale authorization for all remaining sends. Preserve PAID debits and each uncertain HOLD until reconciliation. |
| 005–012 | A 10001-centavo Saturday boleto has Tuesday total 10211 | Daily interest changes from 330 to 331 ppm after dispatch starts but before adapter acceptance | Both totals remain 10211. Require AMOUNT_CHANGED, no acceptance or debit, one release per unsent hold and fresh authorization. |
| 005–012 | Boleto 1 settles at cutoff | Boleto 2 reaches dispatch one second past cutoff | Keep debit 1. Do not send boleto 2. Mark its provably unsent PROCESSING attempt FAILED with AMOUNT_CHANGED and post one RELEASE for its HOLD. For this and any stale unsent member, require supersedes_payment_id, a fresh quote, new OTP and fresh distinct approval where applicable. |
| 012, 017 | An 08:00 scheduled multi-boleto batch settles all but one member with definitive PROVIDER_INTERNAL_ERROR | Two noon workers compete for the same retry | Require recorded per-member reconciliation for Stage 2 exit. Prove the atomic claim transfer, one 12:00 replacement dispatch with fresh key and HOLD, unchanged terms and successful recovery. Count one logical member for the pair, keep the authorized total unchanged and attribute first-attempt failure to the original. Never resend settled members. |
| 007, 009, 011 | Concurrent individual and batch requests, including different keys | Requests share a company bill ID or canonical code | Lock both identities across paths for active and settled items. Replay identical batch requests without new sends. Reject changed payloads under old keys. |
| 007, 009 | A 20000 total and only 19999 available or remaining under the daily limit | Concurrent requests compete for funds | Check claims, aggregate balance and daily limit in one transaction. Return INSUFFICIENT_BALANCE or DAILY_LIMIT_EXCEEDED without partial holds or sends. Distinct bills cannot spend an existing hold. |
| 007–012 | Registry returns EXPIRED_OR_CANCELED_BOLETO, INVALID_PAYEE_DATA, AMOUNT_CHANGED or ALREADY_PAID_ELSEWHERE | Quote or pay fails definitively | Show the refusal. Fail execution attempts and release any hold without debit. For external payment record bill_external_settlements with paid_from = other_bank. Never retry ambiguous PROVIDER_INTERNAL_ERROR or REGISTRY_TIMEOUT by resending. |
| 007–013 | Any attempt or outcome | The operator reconciles the ledger | Append immutable reconciliation_logs with company, bill, payment, member batch_id, attempt ID and number, key, quote components, status, provider outcome, rejection, costs and timestamps. Preserve prior entries. |

**Report and decision checks**

| Task | Fixture or boundary | Expected decision |
| --- | --- | --- |
| 014 | Legacy report: bills due in the rolling 90-day window | Count principal once per company and bill. Divide Clara Conta PAID principal excluding REVERSED by all principal and multiply by 100. Include external payments in Total Observed Share. Filter both sums by due-date eligibility for Eligible-Rail Share. |
| 014 | Weekly settlement, draft and approval pairs | Compare distinct paying companies against 32 of 40 and unique draft submission conversion against 80%. Count each one_approver batch once. Sum business-window overlap only and compare the median against at most 8 business hours. Never substitute boleto cutoff for closing time. |
| 014 | One operator abandons the modal before choosing a source. Another switches from typed to upload and submits. | Count two distinct draft_id starts and one submission (50%). Join the submitted bill to its source at submission. Track upload presence by draft separately. Never drop the abandoned start or double-count the switch. |
| 014 | Daily 23:59 snapshots and repeated cost events | Use unique settled principal for settled_tpv_brl, daily balances for avg_float_balance_brl and verified attribution and spread for float_yield_revenue_brl. Sum variable_rail_and_registry_cogs_brl once per cost_event_id. Return INSUFFICIENT_DATA for missing required inputs or zero denominators. |
| 015, 017 | First execution per company and bill across replacements | Exclude user-canceled drafts and ALREADY_PAID_ELSEWHERE. Apply late status to the original attempt_id and dispatch window. Never substitute retry success. Separate injected faults from standard traffic without removing genuine failures. |
| 015, 017 | Mock promotion: 50 eligible standard first attempts in Stage 1 and 200 in Stage 2 at minimum | Pass the rate gate at 95.0% or higher. Hold below 95.0%, including 90.0%. Hold for missing evidence, any unresolved attempt, insufficient stage volume or any failed guardrail. |
| 015 | Rolling 60 minutes by original dispatch time | Require 20 resolved eligible standard first attempts. Divide unreversed PAID by all resolved first attempts. A reversal removes a success, not an attempt. Exclude unsent reservations. Disable the master within 5 minutes below 90.0% at or above that floor. At 17/19 hold without rate rollback. |
| 015 | 17 PAID + 3 PROCESSING versus 17 PAID + 3 definitive FAILED | With 17 resolved, block promotion and monitor timeouts without rate rollback. Show unresolved count, age and held centavos. Flag attempts beyond provider SLA separately. With 20 resolved at 85%, roll back within 5 minutes. |
| 015 | A boundary accepts a 48-digit utility without dispatch | Increment utility_bill_leakage_count and roll back within 5 minutes. Missing boundary evidence returns INSUFFICIENT_DATA and blocks promotion. |
| 015 | Rollback matrix: 17/20 paid in 60 minutes and each zero-floor trigger separately: duplicate_payout_count > 0, utility_bill_leakage_count > 0, any Pix acceptance, unauthorized dispatch, cutoff_rollover_accuracy_pct < 100% or ledger_delta_centavos != 0 | For each trigger, run A automatically and B with manual fallback independently. Test both a stalled evaluator with healthy heartbeat and a failed qualifying flag write in separate B runs. For each path assert 300 seconds passes and 301 seconds fails. |
| 015 | Independent watchdog | Compare committed source progress, including boundary audit decisions and rolling-window expiries, against the evaluator's processed watermark. Detect stalls even with a healthy heartbeat. Monitor heartbeat, writes, read-back and probes. Budget detection and paging to leave time for manual shutdown and verification within the original 300 seconds. |
| 015, 017 | Each run: fresh fixture with ap_payment_execution_enabled = true through breach_at_sp | Record the first qualifying source change or window expiry as breach_at_sp, never alert acknowledgment. |
| 015, 017 | Drill A: in Stage 2 inject one safety breach and a separate 17/20 rolling rate breach | Verify the controller disables ap_payment_execution_enabled automatically in each run. Require zero human actions through effective denial. |
| 015, 017 | Drill B: fail the controller at the qualifying breach, with no advance page. In Stage 2 stall evaluation at a separate rolling rate breach while heartbeat continues. | Verify the independent watchdog immediately pages Payments on-call on detection. Manually disable ap_payment_execution_enabled via the out-of-band kill switch. Require breach_at_sp <= watchdog_page_at_sp <= manual_action_at_sp <= effective_denial_at_sp. Reject early restart while the trigger remains active. |
| 015, 017 | Both paths: read back ap_payment_execution_enabled = false from the authoritative Feature Flag Store | Probe batch release, remaining member, individual, scheduled and retry paths with all other prerequisites satisfied. Require EXECUTION_PAUSED_BY_FLAG and no dispatch on each path. Record effective_denial_at_sp only after read-back and the last confirmed denial. Require 0 <= effective_denial_at_sp - breach_at_sp <= 300 seconds per run. |
| 015, 017 | Each run: one PAID, one provably unsent reservation, one unknown send and a separate unreserved schedule | Preserve one DEBIT. Verify PROCESSING to FAILED with EXECUTION_PAUSED_BY_FLAG and one RELEASE for the unsent member. Resolve the unknown via original-key status to definitive FAILED and release its HOLD once. Pause the schedule without debit. Close PARTIALLY_SETTLED with zero stranded holds, zero duplicate sends and zero new sends during denial. |
| 015 | Early restart after rate rollback | Block restart while the rolling trigger remains active. Payments on-call verifies expiry or late confirmed settlements restoring at least 90.0% before re-enabling ap_payment_execution_enabled. Never hide or delete failures. Distinguish new breaches from resolved incidents. |

## Dependencies & Critical Path

Critical path: 001 → 003 → 004 → 005 → 006 → (007 and 008) → 009 → 010 → 011 → 012 → 013 → 015 → 016 → 017. Run 002 alongside 003. Start 014 after 002 and 011; join its reports with 015 before qualification. Never fill pilot evidence gaps with local fixtures.

## Feature Flag & Instrumentation Hooks

Default all flags to false. Apply company allowlists and global controls where the [PRD](prd.md) requires them. Ship each hook with its slice.

| Slice and delivery tasks | Flags | Events |
| --- | --- | --- |
| A · TASK-001, TASK-003 | Initialize all three controls off | `ap_dashboard_viewed`, `ap_account_balance_snapshot` |
| B · TASK-004, TASK-005 | `ap_scheduled_payments_enabled` | `ap_payment_draft_started`, `ap_bill_uploaded`, `ap_bill_validation_rejected`, `ap_registry_quote_fetched` |
| B · TASK-006 | Inherit date permission | `ap_payment_submitted`, `ap_approval_policy_updated`, `ap_payment_approved`, `ap_payment_rejected` |
| B · TASK-007 | `ap_payment_execution_enabled` | `ap_payment_execution_attempted`, `ap_payment_settled`, `ap_payment_failed`, `ap_payment_reversed`, `ap_reconciliation_logged` |
| C · TASK-008, TASK-009 | `ap_payment_execution_enabled` | `ap_batch_created`, `ap_batch_approved`, `ap_batch_dispatched` |
| C · TASK-010, TASK-011 | `ap_payment_execution_enabled` | `ap_payment_timeout_observed`, `ap_batch_completed` |
| D · TASK-012, TASK-013 | `ap_payment_execution_enabled`, `ap_scheduled_payments_enabled`, `ap_pix_rail_enabled` (denial test only) | Reuse applicable boleto submission, approval, execution and outcome events. Record `ap_bill_validation_rejected` for denied rails. |
| E · TASK-014 through TASK-017 | `ap_payment_execution_enabled` | Verify all event properties and reconcile dashboards. |

Include a UUID event ID, company ID and local ISO-8601 timestamp on every event. Include batch ID on every member event, including quotes and reconciliation. Emit `ap_payment_submitted` once per member at the same batch timestamp.

In TASK-004 through TASK-009, persist restricted operational audit records at each capture, validation, authorization, selection and dispatch boundary. Record acceptance or rejection, normalized rail classification, decision timestamp, calendar version, requested and effective dates, and flag snapshot. Never store raw payment codes in these records. Mark unavailable fields explicitly for early refusals. TASK-015 checks coverage against boundary requests, not dispatches alone.

In TASK-004, emit `ap_payment_draft_started` when the New Payment modal opens. Use event-only source = unselected before the operator chooses typed or upload. TASK-014 counts every distinct draft_id start in the denominator. Join the company and bill IDs from `ap_payment_submitted` to bills.source at submission time. For unsubmitted drafts, use upload if `ap_bill_uploaded` matches company and draft; otherwise retain unselected.

## Requirement Traceability Matrix

| Requirement | Delivering tasks |
| --- | --- |
| REQ-001 | TASK-001, TASK-002, TASK-016 |
| REQ-002 | TASK-003 |
| REQ-003 | TASK-003, TASK-014 |
| REQ-004 | TASK-004 |
| REQ-005 | TASK-004, TASK-007, TASK-008, TASK-009, TASK-013 |
| REQ-006 | TASK-005, TASK-007, TASK-008, TASK-010, TASK-011 |
| REQ-007 | TASK-003, TASK-005, TASK-009 |
| REQ-008 | TASK-005, TASK-009, TASK-012 |
| REQ-009 | TASK-005, TASK-012 |
| REQ-010 | TASK-006, TASK-008, TASK-016 |
| REQ-011 | TASK-002, TASK-006 |
| REQ-012 | TASK-006, TASK-009 |
| REQ-013 | TASK-007, TASK-009, TASK-011 |
| REQ-014 | TASK-007, TASK-009, TASK-012, TASK-013, TASK-015 |
| REQ-015 | TASK-007, TASK-009, TASK-010, TASK-011, TASK-012, TASK-015 |
| REQ-016 | TASK-007, TASK-009, TASK-010, TASK-011, TASK-015 |
| REQ-017 | TASK-002, TASK-014, TASK-017 |
| REQ-018 | TASK-001, TASK-010, TASK-015, TASK-016, TASK-017 |
| REQ-019 | TASK-008, TASK-009, TASK-010, TASK-011, TASK-012, TASK-014, TASK-016, TASK-017 |

## Definition of Ready & Done

- **Ready:** The owner identifies the user outcome, prerequisites, mock responses, clock, exact expected amounts, flags and events.
- **Execution gate:** TASK-007 through TASK-015 require prior Engineering Lead sign-off on all four [engineering design](../../docs/engineering/current-mvp-design.md) contracts.
- **Ledger evidence prerequisite:** Before implementing TASK-007 or any payment execution, merge database enforcement and its regression tests into `main`. PostgreSQL must reject `DEBIT` and `RELEASE` while dispatch remains unresolved. Prove the original `HOLD` and available balance remain intact after each rejection. Then prove matching definitive evidence permits one equal `DEBIT` for payment or one equal `RELEASE` for non-payment. Test both paths against PostgreSQL. A diagnostic alone does not meet this gate.
- **Done:** Demonstrate the acceptance cases, including denied paths and every applicable PRD transition. Reject illegal transitions.
- Test every payment path with deterministic domain tests and in-process HTTP contracts against a real local database.
- Verify persisted outcomes, event fields, alerts, rollback and recovery. Never mock the business rule under test.

## Out of Scope

Exclude live payments, external OTP delivery, additional workspaces, mobile, DDA capture, email ingestion, TED, multi-tier approval and all Pix payments. The [intake gates](intake-brief.md) apply to new production features. This backlog authorizes no spending.

## Assumptions & Evidence Gaps

- ASSUMPTION: Local extraction reads test metadata or barcodes. The 08:00 run and 12:00 retry describe mock behavior only.
- EVIDENCE GAP: Nine additional PAID records across three companies total R$ 102,641.49. Match provider and ledger entries under TASK-002 and TASK-014. Preserve source IDs and verify debits and reversals.
- EVIDENCE GAP: In TASK-014, return `INSUFFICIENT_DATA` only for measures missing their own inputs. Keep verified historical totals and labeled proxies visible.
- EVIDENCE GAP: TASK-016 requires observed usability results under the [four risk checks](opportunity-assessment.md).

| Evidence needed | Owner and completion check |
| --- | --- |
| Eligibility | Data joins company Pix permissions on each due date for Eligible-Rail Share only. Keep 81 unknown standard boleto outcomes separate from 1,080 external settlements. Both count toward the proposed `standard_boleto_share_pct` denominator. |
| Conversion and turnaround | Product pairs draft starts with submissions and approvals with verified business hours. Never substitute cutoff for closing hours. |
| Dispatch and safety | Payments reconciles dispatches, flags, quotes, calendar decisions, boundary logs, outcomes and ledger entries. The 155 attempts on 145 historical utilities do not measure operational acceptance. |
| Actual economics | Finance and Treasury reconcile daily balances, attribution, spread and unique cost events. Keep [modeled break-even](pnl-model.md#unit-economics--breakeven) separate. |

**Commercial evidence for the proposed [production pilot](launch-plan.md#production-pilot) and GA only**

These checks do not change mock acceptance or authorize spending.

| Boundary | Evidence and expected decision |
| --- | --- |
| Days 1–90 | Finance reconciles R$ 0 for every Payables feature across all 40 firms, including all four two-approver firms. Apply no waiver tests, paid trials or retroactive charges. |
| Before production P0 | Require Product and Risk sign-off on the [additional live stop](instrumentation-spec.md#guardrail-metrics). Prove automatic denial and independent fallback within five minutes of the third definitive failure or reversal. Test rolling windows of up to 20 consecutive resolved eligible standard first dispatches across exposed firms and stages without time expiry. |
| Production P0 · Day 14 stretch | Expand from 3 → 10 → 40 firms. Freeze each roster before exposure using the highest verified upcoming payable volumes among eligible opt-ins. Keep experiment assignments independent. Require at least 20 eligible standard first actual dispatches per stage. Resolve all outcomes and pass all [production gates](launch-plan.md#production-pilot) before advancing. Never pool stage samples. The [historical proxy](instrumentation-spec.md#pilot-baseline) suggests about 74 days, not a dispatch forecast. |
| Experiment timing | Start no earlier than Week 3 and only after the 40-firm stage clears. Verify zero pricing prompts from Day 1 through three full weeks of testing. Delay expansion and Preview if volume slips. Keep measuring Days 1–90 without automatic extension or charging. |
| [Experiment scope](launch-plan.md#production-pilot) | Check disjoint rosters: 10 Core, 19 Liquidity and 4 Governance firms. The other seven firms receive P0 only. Add no Governance approvers or value-based restrictions in Core or Liquidity. Retain beneficiary, funding, authorization, registry and execution checks in every arm. |
| Liquidity | Count one gap per firm and payment date if approval or D−1 shows a shortfall. For `none`, use final submission as approval. Measure peak shortfall through the final pre-release check without the linked Pix credits. Require cleared, unreversed credits covering that peak by the inclusive provider cutoff to count a funded gap. Never reuse credits. Require full funds for release. Missing evidence blocks promotion. |
| After testing · Week 6 at the earliest | Check Core and Liquidity adoption and safety gates independently. Expand only with evidence that recurring supplier payments shift to Clara with positive measured incremental unit contribution. |
| Pro Preview | Block invitations before Week 6 or before three full test weeks are complete. Governance must pass all safety checks and the [full Governance gate, including request maturity](instrumentation-spec.md#input-leading-metrics). Then invite only eligible firms and record [future terms](prd.md#pro-preview-and-ga-pricing) disclosure before explicit opt-in. Enable advanced governance in Preview only after opt-in, even for the original four. |
| Decline, timeout or exit | Payments verifies that every mandatory authorization still applies. Reject dispatch without it. |
| [Switching and demand](instrumentation-spec.md#pro-preview-measurement) | Data compares supplier switching before and after each invitation, including declines. Show never-invited firms and the overall North Star without causal claims. Separate opt-ins, repeat use, stated fee versus waiver preference, consolidation intent, realized incremental balances and actual paid GA conversions. |
| GA after Day 90 | Keep Core and the basic NF-e match badge free. Require multi-level governance and full automated NF-e and payment receipt accounting export to launch together at GA. Require separate, explicit acceptance of paid terms from an authorized customer. Verify no automatic conversion or charge on delay, refusal or missing consent. |
| [Monthly Pro billing](pnl-model.md#revenue--value-drivers) | Block billing until Finance and Legal define the Clara Corporate Card activity window and reversal rules. For a consenting Pro company, verify R$ 0 at exactly R$ 100,000 monthly average Clara Conta balance. At R$ 99,999.99, verify R$ 390 without active Card spend and R$ 0 with it. Apply only one waiver if both qualify. Reassess each month. |

### Discovery only

This section covers evidence collection, not production expansion. The [PRD proposals](prd.md#proposed-changes-for-validation) do not change acceptance criteria. Keep migration 033 pricing, one batch date and one authorization.

| Related work | Evidence to collect before changing scope |
| --- | --- |
| Pricing (005) | Historical quote replay matches 452/452 standard boleto settlements (R$ 0.00 delta). Payments must still confirm general pricing rules with the provider. |
| Weekly selection (008) | In Week 1, Product guides 6–8 consenting Core firms through dry-runs on real upcoming DDA queues. Record CIP/Núclea `sacado eletrônico` opt-in per CNPJ before queue access. Ask why 92 of 93 multi-item company-weeks spanned multiple payment days. Test date edits and fresh consent with distinct operator and approver roles in rehearsal. |

*Last Updated: 2026-12-26*
