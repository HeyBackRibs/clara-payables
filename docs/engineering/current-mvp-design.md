# Current MVP engineering design

**Mandatory gate before PR #5 or any later execution code:** Engineering must review and accept all four contracts below against the [PRD](../../artifacts/current-mvp/prd.md), [task breakdown](../../artifacts/current-mvp/task-breakdown.md), [instrumentation spec](../../artifacts/current-mvp/instrumentation-spec.md) and [launch plan](../../artifacts/current-mvp/launch-plan.md). Resolve conflicts before implementation. The verification matrix defines evidence required before Stage 1; it does not report results.

One local mocked Clara Conta workspace supports `operator`, `approver` and `admin`. Scope every read, write and recovery job to `company_id`. The P0 flow authorizes one weekly `boleto de cobrança` batch and reports each result. Use local adapters only. The 40-company, seven-CSV historical cohort is read-only and grants no sessions or execution rights. This design authorizes neither live funds nor spending.

## Contract 1 — Payment, attempt and batch state machines

The diagram shares the pre-dispatch states of `payments.status` and `payment_batches.status`. After release, each payment follows the item branch; only the batch follows the aggregate branch.

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> CANCELED
    DRAFT --> PENDING_APPROVAL
    DRAFT --> SCHEDULED
    DRAFT --> PROCESSING
    PENDING_APPROVAL --> REJECTED
    PENDING_APPROVAL --> CANCELED
    PENDING_APPROVAL --> SCHEDULED
    PENDING_APPROVAL --> PROCESSING
    SCHEDULED --> CANCELED
    SCHEDULED --> PROCESSING
    PROCESSING --> PAID : item
    PROCESSING --> RETRY_SCHEDULED : item
    RETRY_SCHEDULED --> PROCESSING : logical item handoff
    RETRY_SCHEDULED --> CANCELED
    RETRY_SCHEDULED --> FAILED
    PAID --> REVERSED
    PROCESSING --> FAILED : item or batch
    PROCESSING --> SETTLED : batch
    PROCESSING --> PARTIALLY_SETTLED : batch
```

These are the only legal edges. Guard every update by the locked current state. An identical replay returns stored progress, not a new transition.

| From → to | Actor and guard | Committed effects | Forbidden |
| --- | --- | --- | --- |
| Both: `DRAFT` → `PENDING_APPROVAL` | Requester submits valid OTP under `one_approver` | Snapshot and submit members together; no funds move | Skip designated approval |
| Both: `DRAFT` or `PENDING_APPROVAL` → `SCHEDULED` or `PROCESSING` | Requester under `none` or distinct designated approver under `one_approver`; valid OTP and terms | Record approval; schedule without funds or reserve immediately in Tx-3 | Self-approval, partial release |
| Both: `DRAFT`, `PENDING_APPROVAL` or `SCHEDULED` → `CANCELED`; `PENDING_APPROVAL` → `REJECTED` | Authorized operator cancels unreserved work; designated approver rejects with reason | Close request and members, invalidate codes; record rejection per payment | `PROCESSING -> CANCELED` on either object |
| Both: `SCHEDULED` → `PROCESSING` | Scheduler at 08:00, all release checks pass | Tx-3 holds; batch release event once | Send from schedule without reservation |
| Item: `PROCESSING` → `PAID`, `FAILED` or `RETRY_SCHEDULED` | Dispatcher or reconciler has settlement, definitive failure, or eligible 08:00 failure respectively | Tx-5 debit or release and log outcome | Treat unknown as failure; retry `PAID` or `ALREADY_PAID_ELSEWHERE` |
| Item: `RETRY_SCHEDULED` → `PROCESSING`, `CANCELED` or `FAILED` | Scheduler transfers logical member at noon; operator cancels before transfer; scheduler closes stale or exhausted work | Tx-4 replacement or close without a second release | Redispatch original key or transfer twice |
| Item: `PAID` → `REVERSED` | Reconciler verifies reversal of that payment | One compensating posting and event | Reverse a settled sibling to mask partial failure |
| Batch: `PROCESSING` → `SETTLED`, `PARTIALLY_SETTLED` or `FAILED` | Finalizer sees all logical members resolved | Persist counts, paid sum, `completed_at_sp` and completion event once | Close on first failure or reopen a completed run |

**Attempt history.** Append observations to `reconciliation_logs` by `attempt_id`; never rewrite a row. The following engineering markers describe the attempt, not new payment statuses. Each append produces `ap_reconciliation_logged`.

| Previous observation | Allowed next observation | Evidence and effect |
| --- | --- | --- |
| None | `CLAIM_ACQUIRED` | Tx-3 or Tx-4 commits the hold |
| `CLAIM_ACQUIRED` | `DISPATCH_STARTED` or `DEFINITIVE_FAILED` | Owner takes send permission or proves no send and releases |
| `DISPATCH_STARTED` | `UNKNOWN_TIMEOUT`, `CONFIRMED_PAID` or `DEFINITIVE_FAILED` | Ambiguous dispatch retains funds; definitive evidence goes to Tx-5 |
| `UNKNOWN_TIMEOUT` | `UNKNOWN_TIMEOUT`, `CONFIRMED_PAID` or `DEFINITIVE_FAILED` | Distinct unresolved status observations or definitive original-key result |
| `CONFIRMED_PAID` or `DEFINITIVE_FAILED` | None | No second outcome, resend or regression. Log a later reversal separately against the settled payment. |

**Replacement identity.** A new payment points `supersedes_payment_id` to its immediate predecessor for the same company and bill. Keep prior IDs, keys, logs and outcomes. At noon the logical `RETRY_SCHEDULED -> PROCESSING` edge spans two rows: the original becomes `FAILED` and the successor enters `PROCESSING`. Keep the same batch and authorized total. For operator-initiated retries create a new run with fresh keys, quotes, OTPs, applicable approval and holds for definitive eligible unpaid failures only. Never include unresolved, externally settled or previously paid bills.

Count one current member per authorized `(company_id, batch_id, bill_id)` following only in-batch successors. Keep `PROCESSING` while any member is `PROCESSING` or `RETRY_SCHEDULED`. Once all resolve, count each confirmed settlement debit (`settled_at_sp IS NOT NULL`) in `paid_count`, even if the member reversed before a sibling finished. Count all other members as failed: all settled → `SETTLED`, some → `PARTIALLY_SETTLED`, none → `FAILED`. Store `paid_centavos = SUM(member DEBIT)` (zero if none). Keep completion immutable and report reversals separately.

## Contract 2 — Transaction boundaries and concurrency guarantees

Use `READ COMMITTED`. For decisions that read flags, including batch release and recovery, start with [`lock_flags`](../../payables/db.py): lock the `global_flags` singleton `FOR SHARE` before `companies(company_id)` `FOR UPDATE`. Writers changing both flags must also update the global row first. A global stop needs only the singleton.

After the company lock, take `FOR UPDATE` locks in this order: `bills` by bill ID → `payment_batches` by batch ID → `payments` by payment ID. Scope each set to the company and sort IDs within it. Re-read eligibility and totals after locking. The company lock serializes reservations, limit checks and ledger changes even for distinct bills. Never hold row locks over HTTP. Fetch quotes first, then compare the locked inputs and decision time to the quoted snapshot; discard stale results. Commit each mutation, audit, log and corresponding outbox records together. Commit denials as evidence without committing forbidden effects.

| Database constraint | Guarantee |
| --- | --- |
| `bills` PK `(company_id, bill_id)`; unique `(company_id, canonical_payment_code)` where `type = 'boleto' AND is_historical_import = false` | Require a non-null normalized code for operational boletos. Keep its binding immutable so both paths lock the same bill. |
| `payment_batches` PK `(company_id, batch_id)`, unique `batch_idempotency_key`; `payments` PK `payment_id`, unique `idempotency_key` | Enforce company-scoped bill and nullable batch foreign keys. Keep payload hashes with the keys. |
| `payments` unique `(company_id, bill_id)` where `status IN ('PROCESSING', 'RETRY_SCHEDULED', 'PAID')` | One active or settled claim across paths. Under the bill lock also reject external settlements, prior debits and competing successors. |
| `ledger_entries` unique `(payment_id, entry_type)` and `ledger_hold_resolution` | At most one hold and one resolution per payment. A debit or release requires the matching hold, definitive evidence and a terminal payment. |

### Tx-1 — Bill ingestion and boundary audit

1. Strip permitted formatting, preserve leading zeros and reject non-digits. Resolve typed and uploaded inputs against the company-scoped canonical key. Only valid 47-digit boletos may insert or reuse an operational boleto row; on a uniqueness race use the existing bill.
2. Reject 48 digits with `UNSUPPORTED_UTILITY_BILL` and other invalid lengths with `INVALID_PAYMENT_CODE`. Reject Pix (`PIX_RAIL_DISABLED`) on all paths regardless of `ap_pix_rail_enabled`, even with a valid boleto alongside a Pix key. Repeat rail validation through authorization, dispatch and adapter acceptance.
3. Insert restricted `boundary_audit_logs` for acceptance or rejection in the same transaction, including requests without a payment ID. Never create a payable on rejection. Apply this audit rule through every boundary in Tx-2 to Tx-4 and Contract 3.

**Registry terms (REQ-006).** At first successful review under the bill lock, the mock supplies missing typed or uploaded terms: a one-time fine of 2% and 0.033% daily interest. Store the exact pair as integer parts per million (20000 and 330), even on time. For percentage terms compute the fine and total interest independently, rounding half to even only at the final centavo per component. Do not multiply rounded daily cents. For verified fixed-centavo terms without percentages, use the fixed fine and multiply fixed daily cents by `interest_days`. Preserve explicit zeros. Never infer percentages, accept operator charges or change printed dates or historical imports.

**Upgrade boundary.** Pre-032 evidence used printed dates; 032 used the adjusted day for both grace and accrual. Migration 033 records pricing version 2, the grace date and exact terms in immutable quotes. Enforce version and arithmetic in PostgreSQL, including zero charges through grace and null applied amounts on refusal. Bind the reviewed snapshot to authorization. Invalidate unsent work after version, date or rate drift, even if totals agree. Check every unsent sibling before the first handoff. Require new review and consent; release only provably unsent holds once. Preserve accepted amounts, holds, claims and keys across upgrades. Poll uncertain outcomes without resending. Reconcile using the original quote, never today's rules.

### Tx-2 — Submission, approval, OTP and out-of-office reassignment

1. Lock all selected bills and targets in the common order. Apply Tx-3's key and payload checks for the requested action before consuming another OTP. Return stored progress for identical replays. Reject the entire distinct submission if any bill or `canonical_payment_code` has an active (`PROCESSING`, `RETRY_SCHEDULED`), settled (`PAID` or prior debit) or externally settled (`bill_external_settlements`) obligation across either path. Repeat at approval, even for scheduled work.
2. Recheck flags, dates and quotes at submission and approval. Require a complete reviewed selection of unique unpaid bills by printed due date for that week. Hash canonical `(bill_id, payee_document, rail, amount_centavos, settlement_date)` per item and bind the immutable REQ-009 snapshot via `review_quote_id`. Bind sorted membership, exact item terms and `total_centavos` into the batch `authorized_terms_hash`. Verify and consume a separate 5-digit OTP for each required action, bound to its signer, target, terms and review. Expire at 120 seconds. Commit failed counters even on refusal. The third failure atomically locks the target for 15 minutes or until Admin reset. Reissuing a code cannot bypass the lock.
3. Snapshot `requester_user_id`, `approval_rule_snapshot` and `designated_approver_id`. Under `none` accept submission without a second code. Under `one_approver` require the designated active company user and enforce `requester_user_id != approved_by_user_id` server-side without overrides. Reject historical `two_approvers` writes with `UNSUPPORTED_APPROVAL_POLICY`.
4. Invalidate outstanding codes atomically on term or membership edits and require review again. Do not mutate submitted terms in place. Admin may reassign pending work only to another eligible non-requester: update affected snapshots, invalidate codes and append `approval_policy_audit_logs` plus the policy event together. Preserve submission time. Otherwise cancel and resubmit. Audit ordinary policy changes without rewriting pending decisions.

For immediate execution combine final authorization and Tx-3 in one commit; never expose `PROCESSING` without its hold. Scheduled authorization commits separately.

### Tx-3 — Atomic pre-dispatch claim and all-or-none reservation

1. Lock in the common order. Compare `batch_idempotency_key` and each `idempotency_key` with their canonical payload hashes, including company, target and authorized terms. Identical requests return stored progress or results; mismatches return `IDEMPOTENCY_PAYLOAD_CONFLICT`. Never attach a new batch to an already claimed member.
2. Default all flags to false. Require global and company permission for `ap_payment_execution_enabled` before release; it overrides all other flags. Require `ap_scheduled_payments_enabled` globally and per company for scheduled work. No flag enables Pix or utilities. Pause unreserved pending work and schedules on stop. With scheduling disabled hide Schedule Date and require operator reschedule or cancellation.
3. Use `America/Sao_Paulo` and `provider_calendar` at every decision. Start at the later of requested and decision date. On a business day allow same-day `dispatch_at_sp <= boleto_cutoff_time`. After cutoff or on closed dates advance to the next business day. Missing settlement dates block with `CALENDAR_UNAVAILABLE`. Missing dates needed to establish lateness block with `DUE_CALENDAR_UNAVAILABLE`. Rollover requires re-quote and fresh authorization.
4. For every boleto call `POST /mock-registry/boletos/quote` for the effective date before locking. For settlement on or before the printed due date, freeze that printed date as `effective_due_date` without looking up future dates. For later settlement, use the first provider business day on or after the printed date, independent of cutoff. Use `days_late = max(0, settlement_date - effective_due_date)` in calendar days. If positive, apply the fine once and count `interest_days` from printed due date to settlement, including closed dates. Otherwise both charges and `interest_days` are zero. Sum principal, fine and accrued interest in integer centavos. Verify the live payee, rail, amount, bill, date and full `authorized_terms_hash`. Missing quotes, refusals or drift block release of the entire set. A quote timeout alone creates no hold or debit.
5. Check both bill and code identities, all active and settled locks, and the aggregate against `available_balance_centavos` and remaining `daily_limit_centavos` after same-day debits and outstanding reservations for that date. On `INSUFFICIENT_BALANCE` or `DAILY_LIMIT_EXCEEDED` commit no claims, holds or sends. Otherwise commit all claims, `PROCESSING` states, one `HOLD` and attempt log per payment, and one batch release event. Only then may the dispatcher run.

### Tx-4 — Atomic 12:00 scheduled retry lock handoff

Only a definitive `PROVIDER_INTERNAL_ERROR` on the 08:00 scheduled send permits one noon retry. Tx-5 already released that hold and set `RETRY_SCHEDULED`.

1. At 12:00 take the common locks, including the original `RETRY_SCHEDULED` row `FOR UPDATE`. A losing worker returns existing progress. Repeat Tx-3 checks including fresh quote, flags, calendar, unchanged terms, funds and limit. A stop pauses the retry with its lock intact. Drift closes stale work and requires new authorization.
2. In **one transaction**, change the original to `FAILED` without another `RELEASE`, insert the linked `PROCESSING` replacement with new `payment_id`, `idempotency_key` and `attempt_id`, and post its new `HOLD` and claim log. Preserve authorization only for unchanged terms. Roll back the entire transfer on conflict. No other writer can acquire the partial unique slot between updates.
3. Dispatch only the winning successor after commit. Do not emit another batch release. A definitive exhausted retry ends `FAILED`; ambiguity stays `PROCESSING`.

### Tx-5 — Terminal settlement, failure and reversal posting

Lock and match the payment, attempt, key and amount. A repeated identical result returns the stored outcome. Quarantine conflicting evidence. In one transaction, append the definitive observation, mark the payment `TERMINAL`, then post the resolution. The observation records the existing hold ID. Preserve unmatched observations for investigation; a later hold cannot authorize a posting against them. Never backdate a posting before its evidence.

- Confirmed `PAID`: consume `HOLD` with one equal `DEBIT`, no `RELEASE`. Set `settled_at_sp` once and retain it through reversal.
- Definitive non-settlement or proven unsent abort: close `HOLD` with one equal `RELEASE`, no debit. Set `FAILED` except for the eligible Tx-4 retry. Handle `EXPIRED_OR_CANCELED_BOLETO`, `INVALID_PAYEE_DATA`, `AMOUNT_CHANGED` and `ALREADY_PAID_ELSEWHERE` as refusals. For external payment also record `bill_external_settlements` with `paid_from = other_bank`, including detection at quote time without a hold.
- Confirmed `PAID -> REVERSED`: append one equal `REVERSAL` against the debit.

**Batch authorization invalidation.** At any material drift decision, including cutoff rollover, changed quote or terms, or a provider `AMOUNT_CHANGED` refusal in Tx-5, set `payment_batches.authorization_invalidated_at_sp` under the batch lock in the same transaction as the decision. Preserve the first timestamp. Reject further release, retry transfer and adapter acceptance under that authorization. Close pending `RETRY_SCHEDULED` members as `FAILED` without another release; do not schedule new retries. Apply Contract 3 to every outstanding reservation, even if its own terms did not change.

Commit ledger, payment and claim changes, immutable `reconciliation_logs` and `outbox_events` together. Log company, bill, payment, member `batch_id`, attempt ID and number, key, quote components, status, provider outcome, rejection, costs and timestamps. Finalize eligible batches under the same locks.

## Contract 3 — Dispatch ownership and crash recovery

Persist `attempt_id`, `dispatch_state`, `dispatch_owner_id` and `dispatch_lease_expires_at_sp` on `payments`. Tx-3 or Tx-4 creates `RESERVED_UNSENT`. Only the matching live owner may conditionally advance it to `DISPATCHING`. Commit that transition and `DISPATCH_STARTED` **before** `POST /mock-registry/boletos/pay`. A stale worker that loses the conditional update must not send. Disable transport retries. A definitive response goes directly to `TERMINAL` through Tx-5; uncertainty follows `DISPATCHING -> DISPATCH_SENT_UNKNOWN -> TERMINAL`. Lease expiry never grants another send.

Immediately before **each** transition to `DISPATCHING`, repeat the release checks for that member: master, schedule permission, rail and code, calendar, inclusive cutoff, fresh quote and authorized terms. Keep the legacy `pix_entitlement_verified_at_dispatch` field false for boleto sends. Historical Pix data is read-only and never grants permission.

**Atomic acceptance fence.** The local boleto adapter owns a durable ledger keyed by `idempotency_key`. Only one decision can win for an absent key: `ACCEPTED` or `FENCED_UNSENT`. At every handoff, the adapter takes the common locks in its own local transaction. Serialize acceptance with flag writes and batch invalidation. Recheck the master, current time, owner and `payment_batches.authorization_invalidated_at_sp IS NULL` for batch members before accepting. Record `ACCEPTED`, actual dispatch time and the durable mock request atomically; never execute a duplicate. A handoff that detects drift commits Tx-5 invalidation instead of accepting.

On lease expiry in `DISPATCHING`, recovery asks the adapter to atomically fence the key, not merely look it up. If absent, insert `FENCED_UNSENT`. Return that durable proof on every repeat and permanently reject delayed owners with `DISPATCH_FENCED_UNSENT`. Tx-5 then posts `PROCESSING -> FAILED` and one `RELEASE`. If `ACCEPTED` won, reject fencing, return accepted status and retain the `HOLD` pending original-key reconciliation. Without a definitive answer retain the hold and retry the fence, never the send.

For a local `RESERVED_UNSENT` abort, record `FENCED_UNSENT` on the original key before releasing the hold. Absence of an adapter row is not proof. If `ACCEPTED` won, retain the hold and reconcile instead.

After invalidation, fence locked `RESERVED_UNSENT` members and every `DISPATCHING` key, including live owners. For each provably unsent reservation apply `PROCESSING -> FAILED` (`AMOUNT_CHANGED`) with one `RELEASE`. Preserve settled debits and reconcile accepted or uncertain sends without releasing on drift alone. Resume this cleanup after interruption from the persisted invalidation. Require linked replacements for unpaid work with fresh quotes, submission OTP and distinct approval OTP where required.

| Interruption or boundary | Recovery action |
| --- | --- |
| Owner crashes in `RESERVED_UNSENT` | After lease expiry, lock and conditionally close only a still-unsent claim. `PROCESSING -> FAILED`; release once. A late owner cannot advance it. |
| Kill switch mid-batch | Block release and every new send. Fail provably unsent reservations with `EXECUTION_PAUSED_BY_FLAG` and one `RELEASE` each. Preserve debits, pause unreserved work and reconcile uncertain sends. |
| Boleto 1 settles at cutoff; boleto 2 reaches dispatch one second later | Keep debit 1. Commit batch invalidation and apply the unsent cleanup above to boleto 2 and all remaining members. |
| `DISPATCHING` lease expires, or a timeout or ambiguous error leaves acceptance uncertain | Apply the atomic fence. Keep unresolved keys recoverable until the adapter proves acceptance or non-dispatch. |
| Accepted request in `DISPATCHING` or `DISPATCH_SENT_UNKNOWN`, including provider `PROCESSING`, `REGISTRY_TIMEOUT` or ambiguous `PROVIDER_INTERNAL_ERROR` | Keep item and batch `PROCESSING`, lock and `HOLD` intact. Poll `GET /mock-registry/boletos/status/{idempotency_key}` with the original key only. Never resend. Missing evidence or elapsed time is not proof of failure. |
| Provider `PAID` before local commit, or crash after commit before acknowledgment | Recover by original-key status. Apply Tx-5 once or return the committed result. No second debit, release or terminal event. |
| Finalizer interrupted | Sweeper locks the batch and members in common order, applies Contract 1 to current logical members and conditionally completes only a still-`PROCESSING` batch with all outcomes resolved. |

## Contract 4 — Event durability, rollback controls and reconciliation

### Transactional outbox and restricted evidence

Persist `outbox_events` with each source change, including rejection decisions. For read-only observations persist the observation and event together. Use a UUID `event_id`, `company_id`, offset ISO-8601 `occurred_at_sp` and `batch_id` on every member event, including quote and reconciliation. Use the [event taxonomy](../../artifacts/current-mvp/instrumentation-spec.md#event-taxonomy) for exact properties and company-prefixed business keys. Publish at least once after commit, marking delivery only after acknowledgment. Reuse the stored ID and payload on retry. Consumers atomically deduplicate by ID and event-specific business key, quarantine conflicting repeats and preserve distinct immutable log observations.

| Source decision | Events |
| --- | --- |
| Open dashboard or draft, process file, reject validation, obtain quote | `ap_dashboard_viewed`, `ap_payment_draft_started` (event-only `source = unselected`), `ap_bill_uploaded`, `ap_bill_validation_rejected`, `ap_registry_quote_fetched` |
| Accept submission once per member at one shared timestamp; audit policy or reassignment; approve or reject payment | `ap_payment_submitted`, `ap_approval_policy_updated`, `ap_payment_approved`, `ap_payment_rejected` |
| Save selection, authorize under either policy, commit all holds, complete once | `ap_batch_created`, `ap_batch_approved`, `ap_batch_dispatched`, `ap_batch_completed` |
| Actual dispatch after hold, then observed timeout if applicable | `ap_payment_execution_attempted`, `ap_payment_timeout_observed` once per attempt and event type. Recover missing dispatch evidence from the durable mock receipt, never from reservation alone. |
| Debit, definitive failure with release, reversal, each source log append, daily 23:59 balance | `ap_payment_settled`, `ap_payment_failed`, `ap_payment_reversed`, `ap_reconciliation_logged`, `ap_account_balance_snapshot` |

Match `boundary_audit_logs` to all capture, validation, selection, authorization and dispatch requests, not just sends. Record boundary, decision timestamp, normalized rail classification, acceptance or rejection, action, requested and effective dates, calendar version and flag snapshot. Mark unavailable values explicitly. Keep canonical matching restricted. No raw codes, PII, OTPs, credentials, documents, attachments or unredacted free text in audit or analytics payloads. Use opaque, non-replayable key references and categorized reasons.

Only a company admin can download the Finance reconciliation CSV from Digital Account → Overview. Enforce access on the server, scope rows to the current company and use integer centavos and `America/Sao_Paulo` timestamps. Never include raw keys, payment codes or personal data. Keep this read-only export separate from pilot CSV imports.

Sum Finance's cost ledger once per unique `cost_event_id` on the incurred date, including unsuccessful calls, retries, status lookups and non-dispatch costs. Reuse IDs for copies, never distinct charges. Do not add log or event copies. Quarantine conflicting amounts; unknown is not zero.

### Reconciliation and gate inputs

Use exact integers for money and ratio comparisons, `Decimal` for display, never binary floating point.

- `posted_balance_centavos = sum(FUNDING) + sum(REVERSAL) - sum(DEBIT)`. Active holds have neither debit nor release. `available_balance_centavos = posted_balance_centavos - active_holds_centavos`. Match both to daily snapshots.
- For each payment compare observed and expected counts and centavos **by entry type** against the latest reconciled outcome. Require `ledger_delta_centavos == 0` per item with no netting across types or siblings. Inspect full debit history by bill and code, even after reversals.
- Require authorized total = dispatched total = sum of unique authorized quotes. At completion require `paid_count + failed_count = item_count`. Check `paid_count` against logical members with `settled_at_sp IS NOT NULL` and `paid_centavos = SUM(member DEBIT)`, regardless of reversal timing. Never count the noon replacement twice. Report reversals separately; subtract `REVERSED` from reversal-adjusted metrics, including original bill principal from the Share of Wallet numerator.
- Select the first actual dispatch per company and bill across all replacements **before** windowing. Exclude user-canceled drafts, unsent reservations and `ALREADY_PAID_ELSEWHERE`. Keep genuine failures. Apply late results and reversals to the original `attempt_id` and dispatch window, not the retry. Recompute affected windows and preserve original decisions and as-of evidence.

### Automatic stop and independent fallback

Evaluate committed source evidence independently of analytics delivery at every dispatch, expiry, boundary decision and outcome change. Record the **first qualifying breach** as `breach_at_sp`, not the alert, acknowledgment or next evaluator run. For each isolated proof, keep `ap_payment_execution_enabled = true` at breach. Both paths must set it to false and verify authoritative read-back plus `EXECUTION_PAUSED_BY_FLAG` on otherwise-eligible batch release, remaining member, individual, scheduled and retry probes. Use the last required verification as `effective_denial_at_sp`. Require `0 <= effective_denial_at_sp - breach_at_sp <= 300s`.

- **Rate:** in any rolling `(t−60 minutes, t]` by original dispatch time, let `R` be resolved eligible standard first attempts and `P` unreversed `PAID`. Trigger when `R >= 20` and `100 * P < 90 * R`. Reversals remain in `R`. Show unresolved counts, ages and held centavos separately. Include unresolved attempts in the provisional promotion denominator and block promotion while any remain. Hold below 95.0%, on missing evidence (`INSUFFICIENT_DATA`) or failed gates.
- **Safety:** trigger without a volume floor for any duplicate payout, accepted utility, any Pix acceptance, unauthorized dispatch, `cutoff_rollover_accuracy_pct < 100%` or nonzero ledger delta. Include injected cases for safety, not standard rate samples.
- **Automatic path:** the evaluator writes the authoritative master directly without human intervention. Verify read-back and denial at release and all send paths. Keep reconciliation running.
- **Fallback:** an independent watchdog compares committed source progress, including boundary audit decisions and rolling-window expiries, to the evaluator's processed watermark. Page Payments on-call on a missing heartbeat, stalled watermark even with healthy heartbeats, or failed master write/read-back. Budget detection and paging to leave time for manual action and verification within the original 300s. A restricted out-of-band Admin CLI or UI writes the master directly without the evaluator or publisher. Record actor and require `breach_at_sp <= watchdog_page_at_sp <= manual_action_at_sp <= effective_denial_at_sp`. Failure detection never resets the clock.
- **Restart:** block re-enablement while the rolling trigger remains active. Payments on-call verifies expiry or late confirmations restoring at least 90.0%, clearance of safety breaches, terminal in-flight outcomes and zero delta. Require passing regressions and Product plus Engineering sign-off. Review paused work; never drain automatically. Preserve incident history and time each new breach separately.

## Pre-implementation verification matrix

Require deterministic domain tests and in-process adapter contracts against a real local database before Stage 1. Use a controlled clock and isolated fixtures; keep Stage 0 flags off with zero sends.

| Contract | Required automated evidence |
| --- | --- |
| 1 · State machines | Enumerate legal and forbidden edges, including self-approval, cancellation after claim and terminal replays. Resolve all/some/no paid, pending retry, late reversal and mixed-stop batches without changing siblings. Settle and reverse member 1 before member 2 settles: require one immutable `SETTLED` completion, two paid, both debits included, but only member 2 in adjusted paid metrics. |
| 2 · Rails and pricing | Reject Pix and utilities on individual, batch, scheduled and retry paths even with all flags true. With mock percentages, 10001 due 25 or 26 December 2026 costs 10001 on Monday 28. Tuesday 29 is one day late: four interest days give 10214 for Friday; three give 10211 for Saturday. Keep the original week and verified zero terms. Missing settlement dates block with `CALENDAR_UNAVAILABLE`; missing dates needed to establish lateness block with `DUE_CALENDAR_UNAVAILABLE`. An early payment needs no future grace calendar. |
| 2 · Exact rounding | For 1999 over 14 interest days expect 40 fine, 9 interest and 2048 total. For 50000 at 330 ppm over one, two and three days, round 16.5, 33 and 49.5 to 16, 33 and 50. Require 51016, 51033 and 51050 respectively. Fine ties: 157425 over six days gives 3148 fine and 160885 total; 244975 over fifteen gives 4900 fine and 251088 total. |
| 3 · Equal-total drift | Between dispatch and first acceptance, change the Saturday example from 330 to 331 ppm. Resolve the authorized quote by company and key. Compare the full snapshot inside the acceptance transaction under bill and calendar locks. Despite unchanged 10211 total, fence as AMOUNT_CHANGED, release once and never debit. |
| 2 · Transactions | Race typed/upload and batch/individual claims, OTP failures and two noon workers. Verify one successor, continuous lock coverage and one release. Test 120-second expiry, 15-minute lock, reassignment, changed payloads and 20000 requested against 19999 balance or limit with zero holds. An individual `PROCESSING` claim must block batch submission for the same bill or code and vice versa. Repeat for retry, paid and external claims. Replay the identical submission without another OTP. |
| 3 · Recovery | Interrupt each claim state, provider success before commit and completion. Crash before acceptance, fence on expiry and resume the delayed owner: require `DISPATCH_FENCED_UNSENT`, zero sends and one release. Race acceptance against recovery in both orders. If acceptance wins, retain the hold until reconciliation. Test cutoff equality and +1 second, missing calendar, flag revocation and repeated status polls. With member 1 `PAID` and provider refusal `AMOUNT_CHANGED` for member 2, block unchanged unsent member 3 even after dispatch permission. Keep debit 1, release 2 and 3 once each and never send 3. Assert no resend, stranded resolved hold or duplicate posting. |
| 4 · Evidence and controls | Deny non-admin CSV requests and verify tenant isolation, redaction, timestamps and centavos against source records. Crash publisher before acknowledgment; verify all 20 schemas, deduplication, conflicting copies, privacy, costs and exact ledger totals. Test 17/19, 17/20, 18/20, 19/20, unresolved and late outcomes. For rate and each zero-floor trigger independently prove unattended denial and watchdog alert plus manual denial. Fail the controller at the qualifying breach without advance notice. Include a stalled evaluator watermark with healthy heartbeats. Verify causal order, read-back and every eligible probe on the applicable path. Measure both from first breach: 300s passes, 301s fails. Reject early restart. |
