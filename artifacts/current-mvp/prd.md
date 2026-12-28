# PRD

## Summary

- Clara Accounts Payable Current MVP simulates one company workspace on Clara Conta with `operator`, `approver`, and `admin` roles.
- An operator selects one week's boletos, reviews updated amounts, and submits one batch. The approved batch goes out once, with a result for each boleto.
- The [pilot baseline](instrumentation-spec.md#pilot-baseline) covers 40 historical companies. These records grant no web access.
- The seven CSVs describe pilot activity, not a production API. Keep historical evidence separate from operational tables.
- [Clara Contas a Pagar](https://www.clara.com/pt-br/produtos/contas-a-pagar) and the [Clara Help Center](https://ajuda.clara.com/hc/pt-br/articles/42531424668307-Como-fa%C3%A7o-um-pagamento-pela-Clara) inform navigation and payment entry. English labels, weekly release and simulated controls describe this mock only.
- Only `boleto de cobrança` is payable. Reject Pix and 48-digit utilities on every path, including individual payments. Execution defaults to off.
- Keep historical Pix flags, cohorts and fields for read-only analysis and denial tests only. They grant no permission.
- Money math uses integer centavos (`BRL`). Cut-offs evaluate in `America/Sao_Paulo` against `provider_calendar.csv`. Execution enforces atomic ledgers and idempotency.

## Goals

- **North Star Metric (90-Day Horizon)**: Grow `standard_boleto_share_pct` in the [proposed pilot](../clara-session/exec-one-pager.md).
  - **Canonical Formula**: 100 × unreversed standard boleto principal settled via Clara Conta ÷ all standard boleto principal due. Include external and unknown outcomes in the denominator. Count principal once per company and validated canonical boleto across 44- and 47-digit representations.
  - **[Pilot baseline](instrumentation-spec.md#pilot-baseline):** 146,757,801 / 583,365,642 centavos = 25.16%. This covers 1,598 obligations at 40 companies, 3 August–31 October 2026.
  - **TARGET:** Trailing seven-day share reaches 42–45% at Week 6 and 46–49% at Day 90. Target 38–41% cumulatively across Days 1–90, including rollout. Divide period totals rather than averaging weekly shares.
  - **Financial decision:** Test supplier switching and positive incremental unit contribution without charging pilot firms. Assess [shared operating costs at scale](pnl-model.md#unit-economics--breakeven) separately from pilot performance and build recovery.
- **Leading Input Metrics** (existing report targets, not feature promotion gates):
  - `weekly_active_paying_companies`: TARGET: >= 32 of 40 pilot companies settle >= 1 unique bill or batch per week.
  - `bill_upload_to_submission_conversion_pct`: TARGET: >= 80.0% of unique `draft_id` records reach `ap_payment_submitted`.
  - `median_approval_turnaround_hours`: TARGET: <= 8.0 business hours from submission to approval under `one_approver`. Count each batch once. Accumulate only business hours on `provider_calendar` business days in `America/Sao_Paulo`.
- **Guardrail Metrics**:
  - `first_attempt_settlement_success_rate_pct`: TARGET: >= 95.0% of eligible first execution attempts (excluding user-canceled drafts and `ALREADY_PAID_ELSEWHERE`) settle `PAID`.
  - `duplicate_payout_count`: TARGET: 0 duplicate debits across retries, timeouts, different-key duplicates, and concurrent clicks.
  - `utility_bill_leakage_count`: TARGET: 0 accepted 48-digit utility bills across payable ingestion and execution.
  - `cutoff_rollover_accuracy_pct`: TARGET: 100% exact `America/Sao_Paulo` business-day cut-off evaluation.
- **Data architecture goal:** Reconcile each of the seven supplied files to the [historical import controls](task-breakdown.md). Preserve every centavo and source identity.

## Non-Goals

These exclusions apply to the current mock. The [pilot proposal](#proposed-changes-for-validation) does not change its acceptance criteria.

- Live production money movement, live CIP boleto registry integration, live Banco Central Pix rails, or real email/SMS OTP delivery.
- Mobile UI remains outside the web MVP and pilot plan. The [local demo companion](../mobile-demo/lean-spec.md) is a separate simulation. Historical `entry_channel = mobile` stays read-only.
- Automated DDA inbox UI and email capture. Historical `source = dda` stays read-only.
- Multi-layer approval workflows with 2 to 5 tiers (MVP UI supports `none` or `one_approver`; historical `two_approvers` stays read-only).
- Pix payments (individual or batch), TED, Boleto API, supplier directory pages and 48-digit utility bill payments.

## Requirements

### Screen Map (English UI Mirroring Clara Web Navigation)

| Screen | Navigation Path | Key UI Elements |
| --- | --- | --- |
| **Login** | `/login` | Company workspace email, password, mock role selector (`operator`, `approver`, `admin`). |
| **Digital Account Overview** | Sidebar `Digital Account > Overview` | `Available Balance` (mask toggle + exact BRL), `Pay` shortcut, immutable `ledger_entries` debit/reversal table, admin-only Finance reconciliation CSV. |
| **Payments Dashboard** | Sidebar `Accounts Payable > Payments` | Header `Payments`, gear icon (`Approval Settings`), `+ New Payment`; KPIs (`Balance`, `Sent for Payment`, `Pending Approval`); tabs (`Overview`, `Pending Approval`, `Drafts`); search and filters. |
| **New Payment Modal** | CTA `+ New Payment` | Left dropzone (`.PDF, .XML, .PNG, .JPG`); Right form (`Payment Method`, `Identifier` + lookup, itemized quote, `Payment Date`: `Pay Now` / `Schedule Date`, `Expense Details`); footer (`Total Requested`, `Save Draft`, `Cancel`, `Review`). |
| **Weekly Payment Run / Batch Builder** | Sidebar `Accounts Payable > Weekly Payment Run` | Week selector, eligible boletos, exclusions, target payment date, itemized registry quotes, total, `Review`, `Submit Batch`. |
| **Batch Result & Per-Boleto Breakdown** | `Payments > Batch Detail` | Batch status, approved and paid totals, per-boleto payee, amount, result, refusal or failure reason, `Retry Failed Items`. |
| **OTP Confirmation Modal** | After `Review` or `Approve and Pay` | `Confirmation Code` 5-digit modal showing locked terms for each item and total, mock code helper, `Back and Edit`, `Confirm`. |
| **Approval Detail Drawer** | Click row in `Pending Approval` | Payee, CNPJ/CPF, rail, principal/fine/interest breakdown, target date, attachment preview, requester, `Approve and Pay`, `Reject`. |
| **Approval Settings** | Gear icon `> Approval Flows: Payments` | Policy selector (`Automatic Approval (None)` or `Require 1 Unique Approver`), designated approver picker, audit history, `Save`. |

### Canonical Requirements Registry (Frozen IDs)

| ID | Priority | Requirement |
| --- | --- | --- |
| REQ-001 | P0 | Authenticate `operator`, `approver`, and `admin` into one mocked Clara Conta company workspace. Every query and mutation MUST enforce `company_id` isolation. Historical CSV imports grant no workspace access. |
| REQ-002 | P0 | `Accounts Payable > Payments` MUST render 3 KPIs (`Balance` from ledger, `Sent for Payment` = sum of `PROCESSING` + `SCHEDULED`, `Pending Approval` = sum of `PENDING_APPROVAL`), 3 count-badged tabs (`Overview`, `Pending Approval`, `Drafts`), search (`payee_name`, `payee_document`), and filters (`status`, `rail`, `due_date`). |
| REQ-003 | P0 | `Digital Account > Overview` MUST show exact `available_balance_centavos` (`posted_balance_centavos - active_holds_centavos`) from `ledger_entries`, a `Pay` shortcut, and an append-only ledger table displaying every `HOLD`, `RELEASE`, `DEBIT`, and `REVERSAL` with `entry_id`, `payment_id`, `amount_centavos`, and `created_at_sp`. Only an admin may download the company's reconciliation CSV for Finance. Use integer centavos and `America/Sao_Paulo` timestamps. Exclude raw keys, payment codes and personal data. |
| REQ-004 | P0 | `+ New Payment` MUST assign a `draft_id`, persist unsent drafts (`DRAFT`), support `Save Draft` and `Cancel` (`CANCELED`), and accept typed input (`source = typed`) or `.PDF/.XML/.PNG/.JPG` uploads <= 10 MB (`source = upload`) with explicit extraction error feedback. |
| REQ-005 | P0 | Payable ingestion and dispatch MUST normalize digits into `canonical_payment_code`, deduplicate repeated typed/uploaded boletos onto one company-scoped obligation, accept only 47-digit `boleto de cobrança`, reject 48-digit utility/convenio codes (`UNSUPPORTED_UTILITY_BILL`) and bad lengths (`INVALID_PAYMENT_CODE`), and always reject Pix (`PIX_RAIL_DISABLED`) regardless of `ap_pix_rail_enabled`. |
| REQ-006 | P0 | The outside registry mock MUST quote each boleto for the effective settlement date via `POST /mock-registry/boletos/quote`. For settlement on or before the printed date, use that printed date as the no-charge boundary. Otherwise set `effective_due_date` to the first provider business day on or after the printed due date. Compute `days_late = max(0, calendar_days(settlement_date - effective_due_date))`. Through that boundary, charge nothing. Only when late, set `interest_days` to calendar days from the printed date, otherwise zero. Return `quote_centavos = principal_centavos + fine_centavos + interest_centavos` per Dependencies. Use `POST /mock-registry/boletos/pay` for payment and `GET /mock-registry/boletos/status/{idempotency_key}` for recovery. Simulate refusals and failures per boleto. |
| REQ-007 | P0 | All backend math, quotes, pre-dispatch balance holds, ledger entries, totals, and UI formatters MUST store and compute money in integer centavos (`BRL`) or `Decimal` with zero IEEE-754 float math. |
| REQ-008 | P0 | The calendar engine MUST evaluate `America/Sao_Paulo` against `provider_calendar` at submission, approval, scheduled run and retry dispatch. Permit same-day dispatch through the inclusive provider cutoff on business days. Otherwise roll to the next business day, re-quote and require fresh authorization. Never move the printed date or use the cutoff to calculate grace. Always block missing settlement evidence with `CALENDAR_UNAVAILABLE`. Require grace evidence only for settlement after the printed date; block missing dates with `DUE_CALENDAR_UNAVAILABLE`. |
| REQ-009 | P0 | The payment form MUST support `Pay Now` and `Schedule Date` (gated by `ap_scheduled_payments_enabled`). Roll closed dates per REQ-008. Bind each authorization to the immutable reviewed quote: bill ID, payee document, rail, principal, applied amounts and total, printed and effective due dates, settlement date, pricing version, exact rate pair and nominal fixed amounts. Compare the complete snapshot, even at equal totals. |
| REQ-010 | P0 | Submission and each required approval MUST verify a separate 5-digit OTP bound to the user, `payment_id` or `batch_id`, and `authorized_terms_hash`. Expire codes after 120 seconds. Lock the payment or batch after 3 failed attempts for 15 minutes or until Admin reset. Invalidate codes on any term edit, membership change, or approver reassignment. |
| REQ-011 | P0 | Company Admins MUST configure `Approval Flows: Payments` as `none` or `one_approver` (1 unique active company user) with immutable `approval_policy_audit_logs`; imported `two_approvers` companies MUST remain read-only (`UNSUPPORTED_APPROVAL_POLICY`) until Wave 2. |
| REQ-012 | P0 | Under `one_approver`, submitted payments MUST snapshot `requester_user_id`, `approval_rule_snapshot`, and `designated_approver_id`, stay `PENDING_APPROVAL` until that approver runs `Approve and Pay` (with OTP) or `Reject` (reason required), reject self-approval (`requester_user_id == approved_by_user_id`) with zero overrides, and handle out-of-office only via audited pending reassignment (invalidating OTPs and blocking requester) or cancel-and-resubmit. |
| REQ-013 | P0 | Bind unique `batch_idempotency_key` and per-boleto `idempotency_key` to canonical payload hashes. Identical replays MUST return stored progress or results; reject changed payloads under existing keys. Enforce active and settled locks on `(company_id, bill_id)` and `(company_id, canonical_payment_code)` across individual and batch paths. Never redispatch unresolved or `PAID` items. |
| REQ-014 | P0 | Check `ap_payment_execution_enabled` before batch release and every individual, member, or retry dispatch. If false, block new sends with `EXECUTION_PAUSED_BY_FLAG`, pause unsent work without debit, and reconcile in-flight items. No flag permits Pix or utility bills. Keep `pix_entitlement_verified_at_dispatch` false for boleto dispatches. |
| REQ-015 | P0 | Enforce item transitions: `DRAFT -> CANCELED/PENDING_APPROVAL/SCHEDULED/PROCESSING`, `PENDING_APPROVAL -> REJECTED/CANCELED/SCHEDULED/PROCESSING`, `SCHEDULED -> CANCELED/PROCESSING`, `PROCESSING -> PAID/RETRY_SCHEDULED/FAILED`, `RETRY_SCHEDULED -> PROCESSING/CANCELED/FAILED`, `PAID -> REVERSED`. Simulate `INSUFFICIENT_BALANCE`, `DAILY_LIMIT_EXCEEDED`, `CALENDAR_UNAVAILABLE`, and registry errors. Keep dispatched batches `PROCESSING` until every item resolves. Derive `SETTLED` for all paid, `PARTIALLY_SETTLED` for mixed outcomes, or `FAILED` for none paid. |
| REQ-016 | P0 | Before dispatch, one atomic transaction MUST claim all selected obligations, check aggregate available balance and daily limit, and post a durable `HOLD` per payment. Reserve all or none. Retain holds across crashes and unknown outcomes. Convert each confirmed `PAID` hold to one `DEBIT`; post `RELEASE` on definitive non-settlement and one `REVERSAL` on reversal. Append immutable `reconciliation_logs` for every attempt and outcome, including `batch_id` for members. |
| REQ-017 | P0 | Support read-only historical ingestion for 40 companies from the seven supplied CSVs (`companies`, `invoices`, `installments`, `bills`, `payments`, `provider_calendar`, `requests`). The header adapter MUST preserve composite tenant keys including `(company_id, bill_id)`, quarantine unknown enums, reconcile rows and centavos, and preserve unsupported policies. |
| REQ-018 | P1 | Seed one company workspace, three roles, sample invoices, installments, weekly boletos, utility and Pix rejection fixtures, and Brazilian holidays in `provider_calendar`. Trigger deterministic partial batches, registry refusals, lost responses, quote drift, concurrent retries, and insufficient funds. |
| REQ-019 | P0 | **Weekly Boleto Batch Payment Run**: Select unpaid, eligible `boleto de cobrança` bills due in one week. Reject 48-digit utilities and Pix. Quote every boleto for the target payment date and sum confirmed amounts. Bind membership, item terms, and total to one batch authorization. Require submission OTP under `none` or `one_approver`; the latter requires a distinct designated approver and fresh 5-digit OTP. Dispatch once under `batch_idempotency_key` plus each boleto's `idempotency_key` after atomic holds. Show each outcome and `SETTLED`, `PARTIALLY_SETTLED`, or `FAILED`. Record `batch_id` in `reconciliation_logs`. Retry only definitive eligible failures, never `PAID` items. |

### Historical CSV mapping and operational data contract

The [header adapter](../../payables/pilot_csv.py) maps the observed layout below. Validate each new snapshot independently. Convert BRL strings to integer centavos exactly. Treat offset-free payment timestamps as `America/Sao_Paulo` in this layout. Do not manufacture timestamps for date-only fields.

| Source file | Observed source fields and interpretation |
| --- | --- |
| `companies.csv` | `company_document`, `size_band`, `users`, `also_pays_by_file_at_other_bank`. Normalize `approval_rule` labels without granting permissions. |
| `invoices.csv` | `supplier_document`, `nfe_key`, `issued_at`, `total_brl`, `installments`. Do not infer an invoice number or payee name. |
| `installments.csv` | Resolve company through the accepted `invoice_id`. Reject ambiguous parents. Use `number`, `due_date` and `amount_brl`. |
| `bills.csv` | Preserve `bill_id`, nullable `installment_id`, `source`, `received_at`, printed `due_date`, `face_amount_brl`, `fine_percent` and `daily_interest_percent`. Keep `boleto_code` and `pix_key` restricted. Map `utility` to `utility_bill`. |
| `payments.csv` | Join by company and bill. Keep `payment_id`, `attempted_at`, `amount_brl`, `rail`, `status`, `rejection_code` and `settled_at`. Map `paid_from = clara` to `clara_conta`. Leave missing `entry` and `scheduled` null for external observations. |
| `provider_calendar.csv` | `date`, `business_day`, `boleto_cutoff`, `pix_available`, `time_zone`. The supplied business-day cutoff is 17:00. Availability is not entitlement. No business hours were supplied. |
| `requests.csv` | Normalize `source` to team, preserve the `created_at` date and restrict the Portuguese `note`. Do not treat `request_id` as a payment ID. |

The following application model includes operational fields that the exports cannot supply. Preserve source IDs in history even when two representations match. Never create a payable instruction from a historical row.

| Table | Keys & Constraints | Columns & Domain Invariants |
| --- | --- | --- |
| `companies` | PK `company_id` | `document_cnpj`, `segment`, `size`, `user_count`, `approval_rule` (`none` / `one_approver` / `two_approvers`), `approver_user_id`, `pays_by_file_other_bank` (`bool`), `daily_limit_centavos` (`int`), `balance_centavos` (`int`, derived/locked with `ledger_entries`). |
| `invoices` | PK `(company_id, invoice_id)` | `payee_document`, `payee_name`, `invoice_number`, `issue_date`, `total_centavos` (`int`). |
| `installments` | PK `(company_id, installment_id)`, FK `(company_id, invoice_id)` | `installment_number` (`int`), `due_date`, `amount_centavos` (`int`). |
| `bills` | PK `(company_id, bill_id)`, FK `(company_id, installment_id)` nullable, Partial UK `(company_id, canonical_payment_code)` for non-historical boletos | `type` (`boleto` / `utility_bill` / `pix`), `source` (`dda` / `upload` / `typed`), `payment_code`, `canonical_payment_code`, `due_date`, `amount_centavos` (`int`, immutable original principal), `fine_centavos`, `daily_interest_centavos`, optional paired integer `fine_ppm` and `daily_interest_ppm`, `payee_document`, `attachment_uri`, `is_historical_import` (`bool`). |
| `payment_batches` | PK `(company_id, batch_id)`, UK `batch_idempotency_key`, FK `company_id` | `week_start`, `effective_settlement_date`, `total_centavos`, `authorized_terms_hash`, `requester_user_id`, `approval_rule_snapshot`, `designated_approver_id`, `approved_by_user_id`, `submitted_at_sp`, `approved_at_sp`, `dispatched_at_sp`, `completed_at_sp`, `status`. Only boleto members; sum authorized quotes once per bill. |
| `payments` | PK `payment_id`, FK `(company_id, bill_id)`, nullable FK `(company_id, batch_id)`, UK `idempotency_key`, Partial UK `(company_id, bill_id)` where status in (`PROCESSING`, `RETRY_SCHEDULED`, `PAID`) | `draft_id`, `supersedes_payment_id` (nullable), `requester_user_id`, `approval_rule_snapshot`, `designated_approver_id`, `approved_by_user_id`, `approved_at_sp`, `authorized_terms_hash`, `pix_entitlement_verified_at_dispatch` (`bool`), `requested_date`, `effective_settlement_date`, `attempted_at_sp`, `amount_centavos` (`int`), `rail` (`boleto` / `pix`), `entry_channel` (`web` / `mobile`), `is_scheduled` (`bool`), `status`, `rejection_code`, `settled_at_sp`. |
| `ledger_entries` | PK `entry_id`, FK `company_id`, FK `payment_id`, UK `(payment_id, entry_type)` | `entry_type` (`HOLD` / `RELEASE` / `DEBIT` / `REVERSAL` / `FUNDING`), `amount_centavos` (`int`), `available_balance_after_centavos` (`int`), `created_at_sp` (append-only authoritative balance ledger). |
| `reconciliation_logs` | PK `log_id`, FK `payment_id`, FK `(company_id, bill_id)`, nullable FK `(company_id, batch_id)` matching payment | `attempt_id`, `idempotency_key`, `attempt_number`, `registry_quote_centavos`, `principal_centavos`, `fine_centavos`, `interest_centavos`, `status`, `rejection_code`, `provider_outcome`, `clearing_cogs_centavos`, `created_at_sp`, `settled_at_sp` (append-only). |
| `bill_external_settlements` | PK `external_settlement_id`, FK `(company_id, bill_id)` | `paid_from` (`other_bank`), `detected_source` (`registry_quote` / `csv_import`), `effective_at_sp`, `recorded_at_sp` (separates external settlement from failed Clara attempts). |
| `approval_policy_audit_logs` | PK `audit_id`, FK `company_id` | `changed_by_user_id`, `old_rule`, `new_rule`, `old_approver_id`, `new_approver_id`, `changed_at_sp` (append-only). |
| `provider_calendar` | PK `business_date` | `is_business_day` (`bool`), `business_open_time`, `business_close_time`, `boleto_cutoff_time` (`HH:MM:SS`), `timezone` (`America/Sao_Paulo`). |
| `requests` | PK `request_id`, FK `company_id` | `source_team` (`sales` / `customer_happiness`), `created_at_sp`, `note_pt_br`. |

## Edge Cases & Failure Modes

- **48-Digit Utility Bill**: Payable ingestion rejects any 48-digit convenio/utility code with `UNSUPPORTED_UTILITY_BILL`. Historical CSV imports store `utility_bill` read-only with `is_historical_import = true`.
- **Rail override**: Reject a Pix rail or key even alongside a valid reviewed boleto and with every flag on. Never authorize, reserve or dispatch the substituted payment.
- **Closed printed due date**: Keep 25 and 26 December 2026 in the week of 21 December. Settlement on the first open Monday, 28 December, costs principal only. Tuesday is one day late, with four and three interest days respectively.
- **Pre-Dispatch Cut-Off & Missing Calendar**: Revalidate `dispatch_at_sp <= boleto_cutoff_time` and quote before every new dispatch (including same-day late approvals and 12:00 retries). Past cut-off rolls to the next business day and requires fresh approval plus OTP. Block either calendar gap per REQ-008.
- **Quote or Term Drift (`AMOUNT_CHANGED`)**: Compare all REQ-009 terms before dispatch and atomically at first registry acceptance. Fence proven unsent attempts as `FAILED` and release each `HOLD` once. Require a linked replacement (`supersedes_payment_id`), fresh review, approval and OTP. Never release on uncertainty.
- **Duplicate Boleto Across Typed & Upload**: Normalizing `canonical_payment_code` resolves repeated typed or uploaded boletos onto one company bill. Active or settled locks block duplicate submission and dispatch.
- **Incomplete Quotes**: Block submission until every selected boleto has a valid quote. Show each refusal and require review after removal or correction. Recheck all quotes before release; any material change invalidates the batch authorization.
- **Partial Batch Failure**: If one boleto settles and another fails definitively, debit the first and release the second reservation. Show `PARTIALLY_SETTLED` with both results. Never reverse a successful payment to mask another failure.
- **Idempotent Batch Retry**: Replaying the same batch returns existing results. For a new run, select only confirmed unpaid, retryable failures. Link replacements with `supersedes_payment_id`, issue fresh keys, re-quote, reauthorize, and reserve again. Exclude `PAID`, externally settled, and unresolved bills.
- **Unknown Outcome**: A pay timeout or ambiguous error keeps the item and batch `PROCESSING` with its `HOLD` intact. Poll status using the original key without resending. A quote timeout alone creates no debit or hold.
- **Scheduled Retry**: A definitive `PROVIDER_INTERNAL_ERROR` at `08:00` permits one `12:00` retry after calendar, flag, and quote checks. Release the original hold and create a linked payment with a new key and hold. Reuse authorization only for unchanged terms. Exhaustion marks `FAILED`.
- **Already Paid Elsewhere**: On `ALREADY_PAID_ELSEWHERE`, release any hold without debit and record `bill_external_settlements` (`paid_from = other_bank`). Mark any execution attempt `FAILED`.
- **Pre-Dispatch Reservation & Concurrency**: Atomic pre-dispatch DB transaction claims the canonical bill and posts a durable `HOLD` against `available_balance_centavos` and daily limit. Concurrent distinct bills cannot overdraw funds while an earlier payment stays `PROCESSING`.
- **Self-Approval & Out-of-Office Reassignment**: Server enforces `requester_user_id != approved_by_user_id` with zero overrides. Pending out-of-office payments either cancel-and-resubmit or undergo audited Admin pending reassignment that invalidates OTPs and rejects the requester.

## Rollout & Rollback

All four simulated stages use one mocked company and never authorize real transfers. The [production pilot](launch-plan.md#production-pilot) already serves 40 companies. Keep existing payments running. Reaching 3 → 10 → 40 firms by Day 14 requires [exceptional queue volume](launch-plan.md#production-pilot). At the historical average, the stages would need about 54, 16 and 4 calendar days respectively.

Each production P0 stage needs at least 20 [eligible standard first actual dispatches](instrumentation-spec.md#input-leading-metrics) from that stage alone. Exclude retries, rehearsals, historical records and injected traffic. Resolve every outcome and require >= 95.0% settlement, zero duplicate payouts and R$ 0.00 ledger drift. Verify [feature-specific controls](intake-brief.md#blocking-questions-one-way-doors) before exposure. Hold promotion past Day 14 if any gate fails. This sample minimum does not apply to experiment arms or replace rehearsal thresholds. Start the three-week experiments only once the 40-firm stage passes. Delay expansion and Preview if necessary, without extending the 90-day measurement window.

**Production stop:** Before P0, Product and Risk must approve the [live rules](instrumentation-spec.md#guardrail-metrics), including the additional low-volume stop. Keep the hourly and immediate safety triggers. Count up to 20 consecutive resolved eligible standard first dispatches across stages. On the third definitive failure or reversal in that window, stop new sends automatically within five minutes.

### Feature Flags (Canonical Names — Default Deny Everywhere)

| Flag Name | Scope | Default | Precedence & Disabled Behavior |
| --- | --- | --- | --- |
| `ap_payment_execution_enabled` | Global + company allowlist | `false` | Master kill-switch overriding rail and schedule flags. Blocks new dispatches (`EXECUTION_PAUSED_BY_FLAG`); in-flight items reconcile to terminal state; `SCHEDULED` and `PENDING_APPROVAL` items pause without debit. |
| `ap_pix_rail_enabled` | Historical company field only | `false` | Reject Pix with `PIX_RAIL_DISABLED` whether true, false or missing. |
| `ap_scheduled_payments_enabled` | Global + company allowlist | `false` | Hides `Schedule Date` for new drafts; existing `SCHEDULED` payments stay paused and require operator reschedule or cancel. |

### Simulated Canary Stages & Promotion / Rollback Gates

- **Stage 0 — Deny by default**: Verify one workspace, three roles, flags off, and zero dispatches. Test centavos, cutoff, OTP, and tenant isolation.
- **Stage 1 — Weekly happy path**: Enable mock execution. Complete weekly batches under both policies and verify each debit, total, and result across >= 50 eligible attempts.
- **Stage 2 — Recovery**: Run scheduled batches, partial failures, lost responses, duplicate clicks, and retry scenarios. Verify individual and batch Pix denial even with the historical flag on. Require correct outcomes for every fault fixture and >= 200 eligible standard attempts.
- **Stage 3 — Pilot rehearsal**: Simulate 13 weekly runs over 90 days. Reconcile batch totals, item events, ledger entries, and seven-CSV mapping fixtures without provisioning additional workspaces.
- Require all guardrails for promotion. Evaluate injected failures separately from standard traffic; never drop actual first attempts from pilot metrics.
- **Hold / Investigate Band**: Freeze stage promotion whenever any guardrail fails, volume falls below stage minimum, or `90.0% <= first_attempt_settlement_success_rate_pct < 95.0%`.
- **Automatic Rollback Triggers (Flip `ap_payment_execution_enabled = false` within 5 minutes)**:
  - `duplicate_payout_count >= 1`.
  - `utility_bill_leakage_count >= 1` or any Pix acceptance or dispatch, regardless of flag values.
  - `first_attempt_settlement_success_rate_pct < 90.0%` in a rolling 60-minute window with >= 20 resolved eligible standard first attempts. This [rehearsal rule](instrumentation-spec.md#guardrail-metrics) needs Product confirmation before live use. An unresolved attempt blocks promotion but does not count toward the rollback floor.
  - `cutoff_rollover_accuracy_pct < 100%` or `ledger_entries` vs. `reconciliation_logs` delta != 0 centavos.
- **Re-Enablement Gate**: Reconcile all `PROCESSING` attempts to terminal state and confirm 0 centavos ledger delta. Payments on-call must verify [trigger clearance](launch-plan.md#stop-and-recovery-procedure) before restart. Pass regression tests and obtain Product plus Engineering sign-off.

## Instrumentation

### Primary, Leading, Guardrail & Money Metrics

- **Proposed North Star**: Measure `standard_boleto_share_pct` by due date in `America/Sao_Paulo` per [Goals](#goals). Never infer cohort performance from one mock workspace.
- **Legacy diagnostic**: Keep `clara_payables_share_of_wallet_pct` unchanged. Count principal once per `(company_id, bill_id)` across all types due in the rolling 90-day window. Divide unreversed Clara `PAID` principal by all principal due, including external settlements, and multiply by 100. Total Observed Share equals R$ 2,701,997.17 / R$ 7,923,382.73 = 34.10%. Matching boleto representations across the same mixed population gives 37.17%.
- **Eligible-Rail Share**: Apply due-date eligibility to both legacy sums. Missing historical Pix entitlement blocks this diagnostic, not the North Star. Return `INSUFFICIENT_DATA` for missing or zero denominators.
- **Leading / Input Metrics**: Count `weekly_active_paying_companies` by distinct `company_id` and `bill_upload_to_submission_conversion_pct` by `draft_id`.
- For `median_approval_turnaround_hours`, pair `ap_payment_submitted` with `ap_payment_approved` by payment or `ap_batch_approved` by batch. Exclude automatic approvals and duplicate members. Sum business-window overlap; missing calendar hours return `INSUFFICIENT_DATA`.
- **Guardrails**: `first_attempt_settlement_success_rate_pct` (excludes user-canceled drafts and `ALREADY_PAID_ELSEWHERE`), `duplicate_payout_count`, `utility_bill_leakage_count`, `cutoff_rollover_accuracy_pct`.
- **Money Metrics (`pnl-model.md`)**: `settled_tpv_brl`, `avg_float_balance_brl` (daily snapshots), `float_yield_revenue_brl` (Treasury spread), and `variable_rail_and_registry_cogs_brl`. Sum COGS once per unique `cost_event_id`.

### Canonical Event Taxonomy (Frozen Names)

Every event carries `event_id` UUID, `occurred_at_sp` ISO-8601 `America/Sao_Paulo`, and `company_id`. Include `batch_id` on every member event, including quotes, submissions and reconciliation. Emit `ap_payment_submitted` once per member with the same batch submission timestamp. Late reconciliation updates first-attempt status by `attempt_id` without duplicate counting.

| Event Name | Trigger | Required Domain Properties |
| --- | --- | --- |
| `ap_batch_created` | Operator saves weekly selection | `batch_id`, `week_start`, `item_count`, `requested_date` |
| `ap_batch_approved` | Automatic policy accepts submission or distinct approver confirms OTP | `batch_id`, `approval_rule`, `approver_user_id` (null for `none`), `total_centavos`, `authorized_terms_hash` |
| `ap_batch_dispatched` | Execution releases authorized batch once after all holds | `batch_id`, `batch_idempotency_key`, `item_count`, `total_centavos`, `effective_settlement_date` |
| `ap_batch_completed` | All member outcomes resolve | `batch_id`, `status`, `paid_count`, `failed_count`, `paid_centavos` |
| `ap_dashboard_viewed` | User opens `Accounts Payable > Payments` | `user_role`, `active_tab`, `pending_count` |
| `ap_payment_draft_started` | User clicks `+ New Payment` | `draft_id`, `entry_channel`, `source` |
| `ap_bill_uploaded` | Operator uploads PDF/XML/PNG/JPG file | `draft_id`, `cost_event_id`, `file_ext`, `file_size_bytes`, `extraction_status`, `ocr_cogs_centavos` |
| `ap_bill_validation_rejected` | Ingestion blocks utility bill, Pix, or bad code | `draft_id`, `bill_type`, `rejection_code`, `boundary` |
| `ap_registry_quote_fetched` | Mock registry returns quote and rollover date | `draft_id`, `bill_id`, `cost_event_id`, `principal_centavos`, `fine_centavos`, `interest_centavos`, `requested_date`, `effective_settlement_date`, `cutoff_rolled`, `quote_cogs_centavos` |
| `ap_payment_submitted` | Operator passes OTP and submits payment | `draft_id`, `payment_id`, `bill_id`, `rail`, `principal_centavos`, `amount_centavos`, `requested_date`, `effective_settlement_date`, `is_scheduled`, `approval_rule` |
| `ap_approval_policy_updated` | Admin updates policy or reassigns pending approver | `changed_by_user_id`, `old_rule`, `new_rule`, `approver_user_id`, `reassigned_payment_id` |
| `ap_payment_approved` | Approver passes OTP and clicks `Approve and Pay` | `payment_id`, `approver_user_id`, `approval_latency_ms` |
| `ap_payment_rejected` | Approver clicks `Reject` with reason | `payment_id`, `approver_user_id`, `rejection_reason` |
| `ap_payment_execution_attempted` | Atomic `HOLD` acquired and rail dispatched | `attempt_id`, `payment_id`, `bill_id`, `idempotency_key`, `cost_event_id`, `rail`, `attempt_number`, `pix_entitlement_verified_at_dispatch`, `requested_date`, `effective_settlement_date`, `clearing_cogs_centavos` |
| `ap_payment_timeout_observed` | Provider dispatch times out (non-terminal; stays `PROCESSING`) | `attempt_id`, `payment_id`, `bill_id`, `attempt_number`, `idempotency_key` |
| `ap_payment_settled` | Confirmed `PAID` converts `HOLD` to `DEBIT` | `attempt_id`, `payment_id`, `bill_id`, `attempt_number`, `rail`, `principal_centavos`, `amount_centavos`, `settled_at_sp` |
| `ap_payment_failed` | Definitive non-settlement releases `HOLD` (`FAILED`) | `attempt_id`, `payment_id`, `bill_id`, `attempt_number`, `rail`, `rejection_code`, `external_paid_from` |
| `ap_payment_reversed` | Settled payment posts compensating `REVERSAL` entry | `payment_id`, `bill_id`, `reversal_entry_id`, `amount_centavos`, `reversal_reason` |
| `ap_reconciliation_logged` | Append-only ledger reconciliation entry written | `attempt_id`, `payment_id`, `idempotency_key`, `registry_quote_centavos`, `status`, `ledger_delta_centavos` |
| `ap_account_balance_snapshot` | Daily `23:59 America/Sao_Paulo` Clara Conta balance job | `posted_balance_centavos`, `active_holds_centavos`, `available_balance_centavos`, `snapshot_date_sp` |

## Dependencies

The boleto registry is an outside service. For a payment date it returns the updated amount, refuses the request, or fails. The local mock simulates each outcome independently per boleto.

| Request | Input | Response |
| --- | --- | --- |
| `POST /mock-registry/boletos/quote` | `canonical_payment_code`, `settlement_date` | `payee_document`, `due_date`, `effective_due_date`, `settlement_date`, `pricing_version`, `principal_centavos`, `nominal_fine_centavos`, `fine_centavos`, `days_late`, `interest_days`, `daily_interest_centavos`, `fine_ppm`, `daily_interest_ppm`, `interest_centavos`, `quote_centavos` per REQ-006, or error code |
| `POST /mock-registry/boletos/pay` | `canonical_payment_code`, `payee_document`, `settlement_date`, `amount_centavos`, `idempotency_key` | Resolve the immutable REQ-009 quote by company and key. Compare live terms atomically at first acceptance. Return `idempotency_key`, `status` (`PAID`, `PROCESSING`, `FAILED`), `settled_at_sp` on success or `rejection_code` on refusal. Never reprice an accepted key. |
| `GET /mock-registry/boletos/status/{idempotency_key}` | Original per-boleto key | Same payment outcome without dispatch; unresolved results remain `PROCESSING` |

- **Deterministic refusals**: Return `ALREADY_PAID_ELSEWHERE`, `EXPIRED_OR_CANCELED_BOLETO`, `INVALID_PAYEE_DATA`, or `AMOUNT_CHANGED` without settlement. Reject a pay request if its authorized amount differs from the current quote.
- **Failures**: Simulate `REGISTRY_TIMEOUT` through a missing response or return `PROVIDER_INTERNAL_ERROR`. Only explicit definitive non-settlement permits another payment attempt.
- **Registry terms (REQ-006)**: On first successful review, store missing mock rates even for on-time payments. Use 20,000 parts per million (2%) once and 330 (0.033%) daily. Round the fine and aggregate interest separately to centavos, ties to even. Multiply principal by the exact daily rate and `interest_days` before rounding. The rounded daily amount is informational for percentage terms. Operators never supply charges.
- **Fixed terms**: With no percentage pair, preserve verified fixed centavos, including zeros. Multiply fixed daily centavos by `interest_days`. Never infer a percentage from a rounded historical amount. A verified pre-033 fine of 200 plus four days at 3 adds 212 centavos, not 213.
- **Pricing changes**: Save version, grace and exact terms with each quote. Require fresh review and authorization for changed unsent terms, even at an unchanged total. Never reprice accepted payments. Hold unknown outcomes until original-key reconciliation.
- **Live boundary**: Confirm grace, accrual and tie behavior with the provider before changing production terms. A historical match alone cannot establish issuer terms.
- **Date basis**: Use only `provider_calendar` in `America/Sao_Paulo` for both date rolls. Cutoff affects settlement, not the due date. Missing dates block settlement (`CALENDAR_UNAVAILABLE`) or calculation of late charges (`DUE_CALENDAR_UNAVAILABLE`). Keep the printed `due_date` for weekly selection and cohort reporting.
- **`provider_calendar` Store**: Authoritative Brazilian business-day and `boleto_cutoff_time` table in `America/Sao_Paulo` with fail-closed validation.
- **Feature Flag Store**: Authoritative runtime store evaluating default-deny company allowlists and kill-switch precedence.
- **Deterministic OTP Service**: Bind 5-digit codes to user, payment or batch, and authorized terms. Enforce 120-second expiry and 3-try lockout.

### Historical pricing parity for REQ-006 and REQ-008

`bills.csv` records a 2% fine and 0.033% daily interest for all 3,366 standard boleto records. [Historical replay](../../tests/replay_pricing.py) matches 452/452 successful Clara standard boleto settlements in `payments.csv` (R$ 0.00 absolute delta).

Migration 033 uses `charge_from` as the no-charge boundary. `days_late` counts days past that boundary. Only after grace expires does `interest_days` count calendar days from the printed `due_date`. Apply `ROUND_HALF_EVEN` once to each component: the one-time fine and total period interest. Keep verified fixed charges and explicit zeros.

| Synthetic acceptance example | Days late | Interest days | Current quote |
| --- | ---: | ---: | ---: |
| R$ 100.01 due Saturday 26 December, settled Monday 28 December 2026 | 0 | 0 | R$ 100.01 |
| Same bill, settled Tuesday 29 December | 1 | 3 | R$ 102.11 |
| R$ 19.99 due Thursday 10 December, settled Thursday 24 December 2026 | 14 | 14 | R$ 20.48 |

**Provider boundary:** Historical parity does not establish universal issuer terms. Verify dated provider quotes for grace, first late day, half-centavo ties and 14 days late before changing production terms.

## Proposed changes for validation

**Extend the existing production pilot.** The [plan](launch-plan.md#production-pilot) adds validated 44/47-digit matching across DDA, uploads and typed entries, external settlement checks and dated CIP quotes. Keep multi-date runs, inbound Pix self-funding and Governance in separate arms during Weeks 3–5. Never use Pix for supplier payments.

Test configurable approval tiers only in Governance, such as CFO sign-off at >= R$ 50,000. Add no approval tiers or value-based restrictions to Core or Liquidity, including single-user and `none` firms. Keep existing mandates and all beneficiary, funding, registry, authorization and execution checks for every firm. Hold missing or mismatched beneficiary links for independent verification. This check does not add a payment approver.

Check Liquidity funding gaps at approval and D−1. For `none`, use the operator’s final authorization at submission as the approval point.

**From Week 6:** Expand each Core or Liquidity feature only after it passes its [adoption and safety gates](launch-plan.md#production-pilot). Require evidence that recurring supplier payments shift to Clara with positive measured incremental unit contribution.

### Pro Preview and GA pricing

**Days 1–90:** All 40 firms pay R$ 0 for all Payables features, including the four with two approvers. No balance or Card activity requirement applies. Keep pricing prompts out of Weeks 1–5 so the experiment measures switching. The basic NF-e match badge stays free; it is not an accounting export.

**Week 6 at the earliest:** Wait three full test weeks before offering Pro Preview. Governance must pass all [launch safety checks](launch-plan.md#production-pilot) and the [full Governance gate, including request maturity](instrumentation-spec.md#input-leading-metrics). Before opt-in, disclose the free period, advanced approval features, GA-only export, future price and both waiver conditions. Require an explicit choice by an authorized company representative, including at the original four firms. Neither participation in the canary nor silence enrolls a firm.

**At GA after Day 90:** Offer Pro only when multi-level governance and full automated accounting exports for NF-e and payment receipts ship together. Obtain separate, explicit acceptance of the final [commercial terms](pnl-model.md#revenue--value-drivers) before activating Pro. Never bill for pilot use, convert automatically or charge if GA slips. Keep Core free.

**Monthly price:** R$ 390 per Pro company. Automatically waive the fee while either condition holds: monthly average Clara Conta balance >= R$ 100,000 or active Clara Corporate Card spend. Finance and Legal must define the Card activity window and reversal rules before billing.

**Policy continuity:** Declining, leaving or not renewing Pro Preview or Pro never removes a mandatory approval. Preserve existing mandates for pending and new payments. If no compliant path remains, stop release rather than bypass an approval.

**Measurement:** Split switching before and after each invitation, including firms that decline. Keep the full North Star denominator. Separate [Preview usage and stated payment or waiver preferences](instrumentation-spec.md#pro-preview-measurement) from actual incremental balances and collected GA fees.

### Payment-date proposal for REQ-019 and REQ-008

In the [ten Core firms](opportunity-assessment.md#target-market--user-segment), 92 of 93 multi-item company-weeks span multiple actual payment dates. This pattern does not establish demand for a new authorization model. Today's batch retains **one target date and one release**.

**Proposed requirement:** In the weekly DDA hub, the operator assigns dates and submits once. Group items and quotes by date with subtotals and a full total. A distinct approver can edit dates or approve the entire run in one click with OTP. Edits require synchronous CIP quotes and fresh consent. Bind OTP to members, payees, dates, amounts and subtotals. Release each dated group once and show each result. Never bring a later payment forward to rescue an earlier failure.

**Acceptance example:** Approve a Monday item and a Wednesday item together. Reserve and release only Monday's authorized group on Monday. Recheck permission, funds, limit, cutoff and registry price before Wednesday's release. If Wednesday's amount or date changes, send nothing from that group. Require fresh review and authorization for the changed unpaid work. Keep Monday's result intact. A timeout retains its hold and original key. Reconcile results at item, date and plan level. A stop blocks future releases but never blocks reconciliation.

**Decision test:** Record CIP/Núclea `sacado eletrônico` opt-in per CNPJ before exposing DDA queues. In Week 1, Product guides 6–8 Core firms through dry-runs on real upcoming DDA queues. Test distinct approver roles in rehearsal because Core firms lack configured approvers. Never allow self-approval. Check daily funding needs, changed terms and wrong-date approvals. Require Risk and Engineering approval for authorization scope, date-level reservations, durable keys, crash recovery and rollback before any build. Apply the [Core repeat-use and CNAB gates](instrumentation-spec.md#input-leading-metrics) to the canary. Multiple batches in the same printed due week never prove repeat use.

## Open Risks

- **CSV schema drift:** Validate future headers against this snapshot. Preserve quarantine and reconcile rows and centavos before measurement.
- **Historical safety signals:** Investigate nine extra paid records and 129 paid utility records. Neither supplies the ledger or boundary evidence needed for operational guardrail counts.
- **Cut-Off Discrepancy Across Public Docs**: Clara articles cite 07:00–22:00 and 06:00–20:00 windows. Mitigation: read `boleto_cutoff_time` solely from `provider_calendar` and fail closed on missing rows.
- **Single Approver Out-of-Office**: Payments stall under `one_approver` when the approver is unavailable. Mitigation: Admin executes audited pending reassignment (invalidating OTPs and blocking self-approval) or cancels and resubmits.
- **Pilot economics:** Verify incremental balances, net spread and actual costs against the [model](pnl-model.md). Do not assume that prefunding generates incremental revenue.

## Assumptions & Evidence Gaps

- ASSUMPTION: Mock upload extraction reads structured test metadata or embedded barcodes deterministically from uploaded files.
- ASSUMPTION: Local mock schedules run at `08:00 America/Sao_Paulo` with 1 retry at `12:00` for retryable errors. This is a mock rule, not an official Clara Help Center contract.
- ASSUMPTION: Local OTP codes expire after 120 seconds and lock after 3 failed tries per payment or batch.
- EVIDENCE GAP: Confirm business opening and closing times with the calendar provider before reporting approval latency.
- EVIDENCE GAP: Confirm rejection semantics, bill identity and contractual pricing with the provider. A historical match cannot replace approval.
- EVIDENCE GAP: The pilot lacks draft, approval and dispatch evidence, ledger entries, boundary decisions and Treasury history. Keep affected scores unavailable.
- EVIDENCE GAP: Verify the production CIP registry SLA, clearing fees and settlement liability before enabling new payment paths.

*Last Updated: 2026-12-26*
