# PRD

## Summary

- Clara Accounts Payable Current MVP simulates one company workspace on Clara Conta with `operator`, `approver`, and `admin` roles.
- An operator selects one week's boletos, reviews updated amounts, and submits one batch. The approved batch goes out once, with a result for each boleto.
- The 40 selected companies form the future CSV pilot cohort, not local workspaces (source: stakeholder brief).
- This PRD specifies web screens, financial invariants, local mocks, and the provisional 7-CSV superset data contract.
- Every flow mirrors Clara web workflows ([Clara Contas a Pagar](https://www.clara.com/pt-br/produtos/contas-a-pagar), [Clara Help Center](https://ajuda.clara.com/hc/pt-br/articles/42531424668307-Como-fa%C3%A7o-um-pagamento-pela-Clara)) using English UI labels.
- Only `boleto de cobrança` is payable. Reject Pix and 48-digit utilities on every path, including individual payments. Execution defaults to off.
- Keep historical Pix flags, cohorts and fields for read-only analysis and denial tests only. They grant no permission.
- Money math uses integer centavos (`BRL`). Cut-offs evaluate in `America/Sao_Paulo` against `provider_calendar.csv`. Execution enforces atomic ledgers and idempotency.

## Goals

- **North Star Metric (90-Day Horizon)**: Grow `clara_payables_share_of_wallet_pct`.
  - EVIDENCE GAP: Baseline, percentage target, and total observed pilot principal await `bills.csv` and `payments.csv`.
  - **Canonical Formula**: `(SUM(bills.amount_centavos for 90-day cohort bills PAID via Clara Conta, excluding REVERSED) / SUM(bills.amount_centavos for all unique 90-day cohort bills)) * 100`.
  - Include `bills.due_date` in the rolling 90-day pilot window. Count immutable principal once per `(company_id, bill_id)`, including batch members.
  - Report Total Observed Share including external settlements. Report Eligible-Rail Share separately, applying eligibility at `bills.due_date` to both sums.
  - TARGET: Illustrative Base 90-day settled TPV >= R$ 8,574,000 covers recurring costs. Full recovery requires >= R$ 51,429,000 (`pnl-model.md`).
- **Leading Input Metrics**:
  - `weekly_active_paying_companies`: TARGET: >= 32 of 40 pilot companies settle >= 1 unique bill or batch per week.
  - `bill_upload_to_submission_conversion_pct`: TARGET: >= 80.0% of unique `draft_id` records reach `ap_payment_submitted`.
  - `median_approval_turnaround_hours`: TARGET: <= 8.0 business hours from submission to approval under `one_approver`. Count each batch once. Accumulate only business hours on `provider_calendar` business days in `America/Sao_Paulo`.
- **Guardrail Metrics**:
  - `first_attempt_settlement_success_rate_pct`: TARGET: >= 95.0% of eligible first execution attempts (excluding user-canceled drafts and `ALREADY_PAID_ELSEWHERE`) settle `PAID`.
  - `duplicate_payout_count`: TARGET: 0 duplicate debits across retries, timeouts, different-key duplicates, and concurrent clicks.
  - `utility_bill_leakage_count`: TARGET: 0 accepted 48-digit utility bills across payable ingestion and execution.
  - `cutoff_rollover_accuracy_pct`: TARGET: 100% exact `America/Sao_Paulo` business-day cut-off evaluation.
- **Data Architecture Goal**: Ingest 7 provisional pilot CSVs (`companies`, `invoices`, `installments`, `bills`, `payments`, `provider_calendar`, `requests`) via a dedicated header-mapping adapter with zero centavo loss.

## Non-Goals

- Live production money movement, live CIP boleto registry integration, live Banco Central Pix rails, or real email/SMS OTP delivery.
- Mobile application UI (provisional CSV schema keeps `entry_channel = mobile`).
- Automated DDA inbox UI and email invoice capture agent (provisional CSV schema keeps `source = dda`).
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
| REQ-017 | P0 | Support read-only historical ingestion for 40 companies from seven future CSVs (`companies`, `invoices`, `installments`, `bills`, `payments`, `provider_calendar`, `requests`). The header adapter MUST preserve composite tenant keys including `(company_id, bill_id)`, quarantine unknown enums, reconcile rows and centavos, and preserve unsupported policies. |
| REQ-018 | P1 | Seed one company workspace, three roles, sample invoices, installments, weekly boletos, utility and Pix rejection fixtures, and Brazilian holidays in `provider_calendar`. Trigger deterministic partial batches, registry refusals, lost responses, quote drift, concurrent retries, and insufficient funds. |
| REQ-019 | P0 | **Weekly Boleto Batch Payment Run**: Select unpaid, eligible `boleto de cobrança` bills due in one week. Reject 48-digit utilities and Pix. Quote every boleto for the target payment date and sum confirmed amounts. Bind membership, item terms, and total to one batch authorization. Require submission OTP under `none` or `one_approver`; the latter requires a distinct designated approver and fresh 5-digit OTP. Dispatch once under `batch_idempotency_key` plus each boleto's `idempotency_key` after atomic holds. Show each outcome and `SETTLED`, `PARTIALLY_SETTLED`, or `FAILED`. Record `batch_id` in `reconciliation_logs`. Retry only definitive eligible failures, never `PAID` items. |

### Provisional Relational Data Contract (Operational Ledger + 7-CSV Superset)

*(Marked provisional for external CSV column names until sample exports arrive in `./data/`; operational tables stay separate from read-only CSV staging.)*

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

All four stages use one mocked company. Live expansion across the 40-company pilot cohort requires separate `ONE-WAY DOOR` approval under `intake-brief.md`.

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
  - `first_attempt_settlement_success_rate_pct < 90.0%` over any 60-minute window with >= 20 eligible attempts.
  - `cutoff_rollover_accuracy_pct < 100%` or `ledger_entries` vs. `reconciliation_logs` delta != 0 centavos.
- **Re-Enablement Gate**: Reconcile all `PROCESSING` attempts to terminal state and confirm 0 centavos ledger delta. Pass regression tests and obtain Product plus Engineering sign-off.

## Instrumentation

### Primary, Leading, Guardrail & Money Metrics

- **North Star**: Report `clara_payables_share_of_wallet_pct` for unique bills due in the rolling 90-day pilot window. Return `INSUFFICIENT_DATA` for missing or zero denominators. Never infer cohort performance from one mock workspace.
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
- **Live boundary**: Confirm grace, accrual and tie behavior with the provider before live use. A historical match alone cannot establish issuer terms.
- **Date basis**: Use only `provider_calendar` in `America/Sao_Paulo` for both date rolls. Cutoff affects settlement, not the due date. Missing dates block settlement (`CALENDAR_UNAVAILABLE`) or calculation of late charges (`DUE_CALENDAR_UNAVAILABLE`). Keep the printed `due_date` for weekly selection and cohort reporting.
- **`provider_calendar` Store**: Authoritative Brazilian business-day and `boleto_cutoff_time` table in `America/Sao_Paulo` with fail-closed validation.
- **Feature Flag Store**: Authoritative runtime store evaluating default-deny company allowlists and kill-switch precedence.
- **Deterministic OTP Service**: Bind 5-digit codes to user, payment or batch, and authorized terms. Enforce 120-second expiry and 3-try lockout.

## Open Risks

- **CSV Schema Drift**: Future CSV headers in `./data/` differ from provisional columns. Mitigation: isolate ingestion inside a header-mapping adapter with quarantine and centavo reconciliation checks.
- **Cut-Off Discrepancy Across Public Docs**: Clara articles cite 07:00–22:00 and 06:00–20:00 windows. Mitigation: read `boleto_cutoff_time` solely from `provider_calendar` and fail closed on missing rows.
- **Single Approver Out-of-Office**: Payments stall under `one_approver` when the approver is unavailable. Mitigation: Admin executes audited pending reassignment (invalidating OTPs and blocking self-approval) or cancels and resubmits.
- **Pilot Float Economics Sensitivity**: Base generates +R$ 85,000 operating contribution but -R$ 15,000 net over 90 days (`pnl-model.md`). Check one driver at a time: >= 6.50 float days, >= 43.34% attribution, >= 3.47% annual spread. Keep unit COGS <= R$ 8.66. Verify Treasury assumptions against `ap_account_balance_snapshot` before live approval.

## Assumptions & Evidence Gaps

- ASSUMPTION: Mock upload extraction reads structured test metadata or embedded barcodes deterministically from uploaded files.
- ASSUMPTION: Local mock schedules run at `08:00 America/Sao_Paulo` with 1 retry at `12:00` for retryable errors. This is a mock rule, not an official Clara Help Center contract.
- ASSUMPTION: Local OTP codes expire after 120 seconds and lock after 3 failed tries per payment or batch.
- EVIDENCE GAP: Confirm business opening and closing times with the calendar provider before reporting approval latency.
- EVIDENCE GAP: Exact CSV headers, key cardinalities, rejection catalog, and sample rows await delivery of the 7 CSV files.
- EVIDENCE GAP: Verified baseline `clara_payables_share_of_wallet_pct`, `first_attempt_settlement_success_rate_pct`, and Treasury balance history await real pilot data.
- EVIDENCE GAP: Production CIP registry SLA, clearing fees, and settlement liability terms remain open `ONE-WAY DOOR` blockers before live execution.

*Last Updated: 2026-12-23*
