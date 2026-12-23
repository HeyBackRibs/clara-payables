# PRD

## Summary

- Clara Accounts Payable Current MVP delivers a local web mock where 40 pilot companies settle supplier bills (`source`: stakeholder brief).
- This PRD specifies web screens, financial invariants, local mocks, and the provisional 7-CSV superset data contract.
- Every flow mirrors Clara web workflows ([Clara Contas a Pagar](https://www.clara.com/pt-br/produtos/contas-a-pagar), [Clara Help Center](https://ajuda.clara.com/hc/pt-br/articles/42531424668307-Como-fa%C3%A7o-um-pagamento-pela-Clara)) using English UI labels.
- Current MVP enables `boleto de cobrança` by default and rejects 48-digit utility bills at payable ingestion and execution.
- Authoritative feature flag `ap_pix_rail_enabled` gates Pix supplier transfers for allowlisted pilot partners.
- Money math uses integer centavos (`BRL`). Cut-offs evaluate in `America/Sao_Paulo` against `provider_calendar.csv`. Execution enforces atomic ledgers and idempotency.

## Goals

- **North Star Metric (12-Month Horizon)**: Grow `clara_payables_share_of_wallet_pct` to TARGET: 35.0% Base (`EVIDENCE GAP:` pending CSVs). Total Observed breakeven floor equals 32.15% (`pnl-model.md`).
  - **Canonical Formula**: `(SUM(bills.amount_centavos for cohort bills PAID via Clara Conta, excluding REVERSED) / SUM(bills.amount_centavos for all unique cohort bills)) * 100`. Cohort membership uses `bills.due_date` in the rolling 12-month window (`bills.amount_centavos` = immutable original principal).
  - Report Total Observed Share (all known bills including external settlements) and Eligible-Rail Share (evaluating Pix eligibility at `bills.due_date`).
- **Leading Input Metrics**:
  - `weekly_active_paying_companies`: TARGET: >= 32 of 40 pilot companies settle >= 1 unique bill per week.
  - `bill_upload_to_submission_conversion_pct`: TARGET: >= 80.0% of unique `draft_id` records reach `ap_payment_submitted`.
  - `median_approval_turnaround_hours`: TARGET: <= 4.0 hours from `ap_payment_submitted` to `ap_payment_approved`.
- **Guardrail Metrics**:
  - `first_attempt_settlement_success_rate_pct`: TARGET: >= 95.0% of eligible first execution attempts (excluding user-canceled drafts and `ALREADY_PAID_ELSEWHERE`) settle `PAID`.
  - `duplicate_payout_count`: TARGET: 0 duplicate debits across retries, timeouts, different-key duplicates, and concurrent clicks.
  - `utility_bill_leakage_count`: TARGET: 0 accepted 48-digit utility bills across payable ingestion and execution.
  - `cutoff_rollover_accuracy_pct`: TARGET: 100% exact `America/Sao_Paulo` business-day cut-off evaluation.
- **Data Architecture Goal**: Ingest 7 provisional pilot CSVs (`companies`, `invoices`, `installments`, `bills`, `payments`, `provider_calendar`, `requests`) via a dedicated header-mapping adapter with zero centavo loss.

## Non-Goals

- Live production money movement, live CIP boleto registry integration, live Banco Central Pix rails, or real email/SMS OTP delivery.
- Weekly batch payment runs (deferred to Wave 2 post-CSV improvement).
- Mobile application UI (provisional CSV schema keeps `entry_channel = mobile`).
- Automated DDA inbox UI and email invoice capture agent (provisional CSV schema keeps `source = dda`).
- Multi-layer approval workflows with 2 to 5 tiers (MVP UI supports `none` or `one_approver`; historical `two_approvers` stays read-only).
- Batch Pix CSV uploads (250 rows), TED transfers, Boleto API, supplier directory pages, and 48-digit utility bill execution.

## Requirements

### Screen Map (English UI Mirroring Clara Web Navigation)

| Screen | Navigation Path | Key UI Elements |
| --- | --- | --- |
| **Login** | `/login` | Company workspace email, password, mock role selector (`operator`, `approver`, `admin`). |
| **Digital Account Overview** | Sidebar `Digital Account > Overview` | `Available Balance` (mask toggle + exact BRL), `Pay` shortcut, immutable `ledger_entries` debit/reversal table. |
| **Payments Dashboard** | Sidebar `Accounts Payable > Payments` | Header `Payments`, gear icon (`Approval Settings`), `+ New Payment`; KPIs (`Balance`, `Sent for Payment`, `Pending Approval`); tabs (`Overview`, `Pending Approval`, `Drafts`); search and filters. |
| **New Payment Modal** | CTA `+ New Payment` | Left dropzone (`.PDF, .XML, .PNG, .JPG`); Right form (`Payment Method`, `Identifier` + lookup, itemized quote, `Payment Date`: `Pay Now` / `Schedule Date`, `Expense Details`); footer (`Total Requested`, `Save Draft`, `Cancel`, `Review`). |
| **OTP Confirmation Modal** | After `Review` or `Approve and Pay` | `Confirmation Code` 5-digit modal showing locked summary (payee, amount, settlement date), mock code helper, `Back and Edit`, `Confirm`. |
| **Approval Detail Drawer** | Click row in `Pending Approval` | Payee, CNPJ/CPF, rail, principal/fine/interest breakdown, target date, attachment preview, requester, `Approve and Pay`, `Reject`. |
| **Approval Settings** | Gear icon `> Approval Flows: Payments` | Policy selector (`Automatic Approval (None)` or `Require 1 Unique Approver`), designated approver picker, audit history, `Save`. |

### Canonical Requirements Registry (Frozen IDs)

| ID | Priority | Requirement |
| --- | --- | --- |
| REQ-001 | P0 | The system MUST authenticate users into one of 40 company workspaces by role (`operator`, `approver`, `admin`) and enforce tenant isolation via `(company_id)` across every query and mutation. |
| REQ-002 | P0 | `Accounts Payable > Payments` MUST render 3 KPIs (`Balance` from ledger, `Sent for Payment` = sum of `PROCESSING` + `SCHEDULED`, `Pending Approval` = sum of `PENDING_APPROVAL`), 3 count-badged tabs (`Overview`, `Pending Approval`, `Drafts`), search (`payee_name`, `payee_document`), and filters (`status`, `rail`, `due_date`). |
| REQ-003 | P0 | `Digital Account > Overview` MUST show exact `available_balance_centavos` (`posted_balance_centavos - active_holds_centavos`) from `ledger_entries`, a `Pay` shortcut, and an append-only ledger table displaying every `HOLD`, `RELEASE`, `DEBIT`, and `REVERSAL` with `entry_id`, `payment_id`, `amount_centavos`, and `created_at_sp`. |
| REQ-004 | P0 | `+ New Payment` MUST assign a `draft_id`, persist unsent drafts (`DRAFT`), support `Save Draft` and `Cancel` (`CANCELED`), and accept typed input (`source = typed`) or `.PDF/.XML/.PNG/.JPG` uploads <= 10 MB (`source = upload`) with explicit extraction error feedback. |
| REQ-005 | P0 | Payable ingestion and dispatch MUST normalize digits into `canonical_payment_code`, deduplicate repeated typed/uploaded boletos onto one company-scoped obligation, accept 47-digit `boleto de cobrança`, reject 48-digit utility/convenio codes (`UNSUPPORTED_UTILITY_BILL`) and bad lengths (`INVALID_PAYMENT_CODE`), and permit `pix` only when Feature Flag Store `ap_pix_rail_enabled = true` (`PIX_RAIL_DISABLED`). |
| REQ-006 | P0 | The mocked boleto registry MUST return exact quotes using `quote_centavos = principal_centavos + fine_centavos + (days_late * daily_interest_centavos)` where `days_late = max(0, calendar_days(settlement_date - due_date))` (fine applies only when `days_late > 0`), plus `payee_document` and external settlement flag `PAID_AT_OTHER_BANK`. |
| REQ-007 | P0 | All backend math, quotes, pre-dispatch balance holds, ledger entries, totals, and UI formatters MUST store and compute money in integer centavos (`BRL`) or `Decimal` with zero IEEE-754 float math. |
| REQ-008 | P0 | The calendar engine MUST evaluate `America/Sao_Paulo` against `provider_calendar` at submission, approval, scheduled run, and retry dispatch: `dispatch_at_sp <= boleto_cutoff_time` on `is_business_day = true` executes same day; `>` or non-business day rolls to next valid business day with re-quote and fresh authorization; missing calendar dates MUST fail closed (`CALENDAR_UNAVAILABLE`). |
| REQ-009 | P0 | The payment form MUST support `Pay Now` and `Schedule Date` (gated by `ap_scheduled_payments_enabled`), rolling non-business dates to the next valid business day and persisting immutable authorized terms (`bill_id`, `payee_document`, `rail`, `amount_centavos`, `settlement_date`). |
| REQ-010 | P0 | Submission and final approval MUST verify a 5-digit OTP bound to `(user_id, payment_id, authorized_terms_hash)` via local OTP mock with 120-second expiry, 3-attempt lockout per payment (15-minute cooldown or Admin reset), and invalidation on any term edit or approver reassignment. |
| REQ-011 | P0 | Company Admins MUST configure `Approval Flows: Payments` as `none` or `one_approver` (1 unique active company user) with immutable `approval_policy_audit_logs`; imported `two_approvers` companies MUST remain read-only (`UNSUPPORTED_APPROVAL_POLICY`) until Wave 2. |
| REQ-012 | P0 | Under `one_approver`, submitted payments MUST snapshot `requester_user_id`, `approval_rule_snapshot`, and `designated_approver_id`, stay `PENDING_APPROVAL` until that approver runs `Approve and Pay` (with OTP) or `Reject` (reason required), reject self-approval (`requester_user_id == approved_by_user_id`) with zero overrides, and handle out-of-office only via audited pending reassignment (invalidating OTPs and blocking requester) or cancel-and-resubmit. |
| REQ-013 | P0 | Execution MUST enforce unique `idempotency_key` (bound to canonical payload hash) plus unique active/settled locks per `(company_id, bill_id)` and `(company_id, canonical_payment_code)` for boletos so concurrent clicks, typed/uploaded duplicates, and retries never double-pay; unresolved `REGISTRY_TIMEOUT` MUST stay `PROCESSING` and reconcile provider status without redispatch until definitive outcome. |
| REQ-014 | P0 | Every new provider dispatch MUST check `ap_payment_execution_enabled = true` (master kill-switch) and record `pix_entitlement_verified_at_dispatch`; disabling execution blocks new dispatches (`EXECUTION_PAUSED_BY_FLAG`), holds `SCHEDULED`/`PENDING_APPROVAL` items without debit, and reconciles already-dispatched `PROCESSING` items to terminal state. |
| REQ-015 | P0 | The state machine MUST enforce permitted transitions (`DRAFT -> CANCELED/PENDING_APPROVAL/SCHEDULED/PROCESSING`, `PENDING_APPROVAL -> REJECTED/CANCELED/SCHEDULED/PROCESSING`, `SCHEDULED -> CANCELED/PROCESSING`, `PROCESSING -> PAID/RETRY_SCHEDULED/FAILED`, `RETRY_SCHEDULED -> PROCESSING/CANCELED/FAILED`, `PAID -> REVERSED`) and deterministically simulate `INSUFFICIENT_BALANCE`, `DAILY_LIMIT_EXCEEDED`, `INVALID_PAYEE_DATA`, `AMOUNT_CHANGED`, `ALREADY_PAID_ELSEWHERE`, `REGISTRY_TIMEOUT`, `PROVIDER_INTERNAL_ERROR`, and `CALENDAR_UNAVAILABLE`. |
| REQ-016 | P0 | Before every new provider dispatch, an atomic DB transaction MUST acquire a durable `HOLD` in `ledger_entries` reserving `balance_centavos` and daily limit across timeouts and crashes; confirmed `PAID` MUST convert `HOLD` into exactly one `DEBIT`, definitive non-settlement MUST post `RELEASE`, `REVERSED` MUST post one `REVERSAL`, and every attempt MUST append an immutable `reconciliation_logs` row. |
| REQ-017 | P0 | The provisional relational schema MUST support read-only historical import of 7 future CSVs (`companies`, `invoices`, `installments`, `bills`, `payments`, `provider_calendar`, `requests`) via a header-mapping adapter enforcing composite tenant keys `(company_id, bill_id)`, unknown-enum quarantine, and row/centavo reconciliation without downgrading unsupported policies. |
| REQ-018 | P1 | The local seed harness MUST generate 40 pilot companies, sample invoices/installments/bills (boletos, utility bills, Pix), Brazilian holidays in `provider_calendar`, and deterministic failure triggers (concurrency, lost response, quote drift, paid-elsewhere, insufficient balance). |

### Provisional Relational Data Contract (Operational Ledger + 7-CSV Superset)

*(Marked provisional for external CSV column names until sample exports arrive in `./data/`; operational tables stay separate from read-only CSV staging.)*

| Table | Keys & Constraints | Columns & Domain Invariants |
| --- | --- | --- |
| `companies` | PK `company_id` | `document_cnpj`, `segment`, `size`, `user_count`, `approval_rule` (`none` / `one_approver` / `two_approvers`), `approver_user_id`, `pays_by_file_other_bank` (`bool`), `daily_limit_centavos` (`int`), `balance_centavos` (`int`, derived/locked with `ledger_entries`). |
| `invoices` | PK `(company_id, invoice_id)` | `payee_document`, `payee_name`, `invoice_number`, `issue_date`, `total_centavos` (`int`). |
| `installments` | PK `(company_id, installment_id)`, FK `(company_id, invoice_id)` | `installment_number` (`int`), `due_date`, `amount_centavos` (`int`). |
| `bills` | PK `(company_id, bill_id)`, FK `(company_id, installment_id)` nullable, Partial UK `(company_id, canonical_payment_code)` for non-historical boletos | `type` (`boleto` / `utility_bill` / `pix`), `source` (`dda` / `upload` / `typed`), `payment_code`, `canonical_payment_code`, `due_date`, `amount_centavos` (`int`, immutable original principal), `fine_centavos` (`int`), `daily_interest_centavos` (`int`), `payee_document`, `attachment_uri`, `is_historical_import` (`bool`). |
| `payments` | PK `payment_id`, FK `(company_id, bill_id)`, UK `idempotency_key`, Partial UK `(company_id, bill_id)` where status in (`PROCESSING`, `RETRY_SCHEDULED`, `PAID`) | `draft_id`, `supersedes_payment_id` (nullable), `requester_user_id`, `approval_rule_snapshot`, `designated_approver_id`, `approved_by_user_id`, `approved_at_sp`, `authorized_terms_hash`, `pix_entitlement_verified_at_dispatch` (`bool`), `requested_date`, `effective_settlement_date`, `attempted_at_sp`, `amount_centavos` (`int`), `rail` (`boleto` / `pix`), `entry_channel` (`web` / `mobile`), `is_scheduled` (`bool`), `status`, `rejection_code`, `settled_at_sp`. |
| `ledger_entries` | PK `entry_id`, FK `company_id`, FK `payment_id`, UK `(payment_id, entry_type)` | `entry_type` (`HOLD` / `RELEASE` / `DEBIT` / `REVERSAL` / `FUNDING`), `amount_centavos` (`int`), `available_balance_after_centavos` (`int`), `created_at_sp` (append-only authoritative balance ledger). |
| `reconciliation_logs` | PK `attempt_id`, FK `payment_id`, FK `(company_id, bill_id)` | `idempotency_key`, `attempt_number`, `registry_quote_centavos`, `principal_centavos`, `fine_centavos`, `interest_centavos`, `status`, `rejection_code`, `provider_outcome`, `clearing_cogs_centavos`, `created_at_sp`, `settled_at_sp` (append-only). |
| `bill_external_settlements` | PK `external_settlement_id`, FK `(company_id, bill_id)` | `paid_from` (`other_bank`), `detected_source` (`registry_quote` / `csv_import`), `effective_at_sp`, `recorded_at_sp` (separates external settlement from failed Clara attempts). |
| `approval_policy_audit_logs` | PK `audit_id`, FK `company_id` | `changed_by_user_id`, `old_rule`, `new_rule`, `old_approver_id`, `new_approver_id`, `changed_at_sp` (append-only). |
| `provider_calendar` | PK `business_date` | `is_business_day` (`bool`), `boleto_cutoff_time` (`HH:MM:SS`), `timezone` (`America/Sao_Paulo`). |
| `requests` | PK `request_id`, FK `company_id` | `source_team` (`sales` / `customer_happiness`), `created_at_sp`, `note_pt_br`. |

## Edge Cases & Failure Modes

- **48-Digit Utility Bill**: Payable ingestion rejects any 48-digit convenio/utility code with `UNSUPPORTED_UTILITY_BILL`. Historical CSV imports store `utility_bill` read-only with `is_historical_import = true`.
- **Pix Flag Revoked Mid-Flight**: Feature Flag Store `ap_pix_rail_enabled` is sole Pix authority. Revocation blocks new or scheduled Pix dispatches (`PIX_RAIL_DISABLED`); previously dispatched in-flight settlements reconcile cleanly.
- **Pre-Dispatch Cut-Off & Missing Calendar**: Revalidate `dispatch_at_sp <= boleto_cutoff_time` and quote before every new dispatch (including same-day late approvals and 12:00 retries). Past cut-off rolls to next business day and requires fresh approval plus OTP; missing calendar dates fail closed (`CALENDAR_UNAVAILABLE`).
- **Quote or Term Drift (`AMOUNT_CHANGED`)**: Before dispatch, execution re-fetches quote and verifies `(bill_id, payee_document, rail, amount_centavos, settlement_date)`. Drift closes the stale attempt `FAILED` (`AMOUNT_CHANGED`), releases `HOLD`, and requires a linked newly authorized payment (`supersedes_payment_id`) with fresh approval and OTP.
- **Duplicate Boleto Across Typed & Upload**: Normalizing `canonical_payment_code` resolves repeated typed or uploaded boletos onto one company bill. Active or settled locks block duplicate submission and dispatch.
- **Retry & Unknown-Outcome Matrix (`ASSUMPTION:`)**: Unresolved `REGISTRY_TIMEOUT` stays `PROCESSING` with `HOLD` intact. Recovery reconciles provider status without redispatch. Definitive `PROVIDER_INTERNAL_ERROR` on `08:00` runs enters `RETRY_SCHEDULED` for one `12:00` retry after cut-off/quote checks. Exhaustion marks `FAILED`. Terminal errors release `HOLD` immediately.
- **Already Paid Elsewhere**: Registry returns `PAID_AT_OTHER_BANK`. Clara releases `HOLD` with zero debit, marks attempt `FAILED` (`ALREADY_PAID_ELSEWHERE`), and records `bill_external_settlements` (`paid_from = other_bank`).
- **Pre-Dispatch Reservation & Concurrency**: Atomic pre-dispatch DB transaction claims the canonical bill and posts a durable `HOLD` against `available_balance_centavos` and daily limit. Concurrent distinct bills cannot overdraw funds while an earlier payment stays `PROCESSING`.
- **Self-Approval & Out-of-Office Reassignment**: Server enforces `requester_user_id != approved_by_user_id` with zero overrides. Pending out-of-office payments either cancel-and-resubmit or undergo audited Admin pending reassignment that invalidates OTPs and rejects the requester.

## Rollout & Rollback

*(Scope: local simulated mock environment only. Live production money movement requires closing all open `ONE-WAY DOOR` gates in `intake-brief.md`.)*

### Feature Flags (Canonical Names — Default Deny Everywhere)

| Flag Name | Scope | Default | Precedence & Disabled Behavior |
| --- | --- | --- | --- |
| `ap_payment_execution_enabled` | Global + company allowlist | `false` | Master kill-switch overriding rail and schedule flags. Blocks new dispatches (`EXECUTION_PAUSED_BY_FLAG`); in-flight items reconcile to terminal state; `SCHEDULED` and `PENDING_APPROVAL` items pause without debit. |
| `ap_pix_rail_enabled` | Company allowlist (authoritative) | `false` | Rejects new, pending, and scheduled Pix with `PIX_RAIL_DISABLED` (fail closed if store unavailable). |
| `ap_scheduled_payments_enabled` | Global + company allowlist | `false` | Hides `Schedule Date` for new drafts; existing `SCHEDULED` payments stay paused and require operator reschedule or cancel. |

### Simulated Canary Stages & Promotion / Rollback Gates

- **Stage 0 (0 Companies — Test Gate)**: Pass 100% of unit and failure tests (centavos, holds, concurrency, timeout, cutoff, rails, OTP).
- **Stage 1 (5 Companies, 2 Pix Partners, 7 days)**: Enable flags for 5 companies and Pix for 2. Promote after >= 50 attempts pass all guardrails (>= 95.0% success, 0 leaks/duplicates, 100% cutoff).
- **Stage 2 (20 Companies, 5 Pix Partners, 7 days)**: Promote after >= 200 attempts pass all guardrails. Require >= 95.0% success, 0 duplicates, 0 utility leaks, and 100% cutoff.
- **Stage 3 (40 Companies, 10 Pix Partners)**: Enable all 40 seeded companies and run full 7-CSV telemetry verification.
- **Hold / Investigate Band**: Freeze stage promotion whenever any guardrail fails, volume falls below stage minimum, or `90.0% <= first_attempt_settlement_success_rate_pct < 95.0%`.
- **Automatic Rollback Triggers (Flip `ap_payment_execution_enabled = false` within 5 minutes)**:
  - `duplicate_payout_count >= 1`.
  - `utility_bill_leakage_count >= 1` or any unauthorized Pix dispatch where `pix_entitlement_verified_at_dispatch = false`.
  - `first_attempt_settlement_success_rate_pct < 90.0%` over any 60-minute window with >= 20 eligible attempts.
  - `cutoff_rollover_accuracy_pct < 100%` or `ledger_entries` vs. `reconciliation_logs` delta != 0 centavos.
- **Re-Enablement Gate**: Reconcile all `PROCESSING` attempts to terminal state and confirm 0 centavos ledger delta. Pass regression tests and obtain Product plus Engineering sign-off.

## Instrumentation

### Primary, Leading, Guardrail & Money Metrics

- **North Star**: `clara_payables_share_of_wallet_pct` (principal-to-principal, rolling 12-month window, deduplicated by `(company_id, bill_id)`, reporting Total Observed and Eligible-Rail Share; missing CSV denominators render `INSUFFICIENT_DATA`, never pass).
- **Leading / Input Metrics**: `weekly_active_paying_companies`, `bill_upload_to_submission_conversion_pct` (joined by `draft_id`), `median_approval_turnaround_hours`.
- **Guardrails**: `first_attempt_settlement_success_rate_pct` (excludes user-canceled drafts and `ALREADY_PAID_ELSEWHERE`), `duplicate_payout_count`, `utility_bill_leakage_count`, `cutoff_rollover_accuracy_pct`.
- **Money Metrics (`pnl-model.md`)**: `settled_tpv_brl`, `avg_float_balance_brl` (daily snapshots), `float_yield_revenue_brl` (Treasury spread), and `variable_rail_and_registry_cogs_brl`. Sum COGS once per unique `cost_event_id`.

### Canonical Event Taxonomy (Frozen Names)

*(Every event carries `event_id` UUID, `occurred_at_sp` ISO-8601 `America/Sao_Paulo`, and `company_id`. Late reconciliation updates first-attempt status keyed by `attempt_id` without duplicate counting.)*

| Event Name | Trigger | Required Domain Properties |
| --- | --- | --- |
| `ap_dashboard_viewed` | User opens `Accounts Payable > Payments` | `user_role`, `active_tab`, `pending_count` |
| `ap_payment_draft_started` | User clicks `+ New Payment` | `draft_id`, `entry_channel`, `source` |
| `ap_bill_uploaded` | Operator uploads PDF/XML/PNG/JPG file | `draft_id`, `cost_event_id`, `file_ext`, `file_size_bytes`, `extraction_status`, `ocr_cogs_centavos` |
| `ap_bill_validation_rejected` | Ingestion blocks utility bill, disabled Pix, or bad code | `draft_id`, `bill_type`, `rejection_code`, `boundary` |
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

- **Local Mock Boleto Registry**: Deterministic adapter implementing exact overdue quotes, `PAID_AT_OTHER_BANK`, and injectable errors behind a swappable `ONE-WAY DOOR` interface.
- **Local Mock Pix Adapter**: Deterministic adapter gated exclusively by Feature Flag Store `ap_pix_rail_enabled`.
- **`provider_calendar` Store**: Authoritative Brazilian business-day and `boleto_cutoff_time` table in `America/Sao_Paulo` with fail-closed validation.
- **Feature Flag Store**: Authoritative runtime store evaluating default-deny company allowlists and kill-switch precedence.
- **Deterministic OTP Service**: Local 5-digit verifier bound to `(user_id, payment_id, authorized_terms_hash)` with 120-second expiry and 3-try lockout.

## Open Risks

- **CSV Schema Drift**: Future CSV headers in `./data/` differ from provisional columns. Mitigation: isolate ingestion inside a header-mapping adapter with quarantine and centavo reconciliation checks.
- **Cut-Off Discrepancy Across Public Docs**: Clara articles cite 07:00–22:00 and 06:00–20:00 windows. Mitigation: read `boleto_cutoff_time` solely from `provider_calendar` and fail closed on missing rows.
- **Single Approver Out-of-Office**: Payments stall under `one_approver` when the approver is unavailable. Mitigation: Admin executes audited pending reassignment (invalidating OTPs and blocking self-approval) or cancels and resubmits.
- **Pilot Float Economics Sensitivity**: Contribution turns negative below 32.15% share, 14.15 float days, or 94.29% attribution (`pnl-model.md`). Mitigation: log daily balances via `ap_account_balance_snapshot` and verify Treasury spread.

## Assumptions & Evidence Gaps

- ASSUMPTION: Mock upload extraction reads structured test metadata or embedded barcodes deterministically from uploaded files.
- ASSUMPTION: Local mock schedules run at `08:00 America/Sao_Paulo` with 1 retry at `12:00` for retryable errors. This is a mock rule, not an official Clara Help Center contract.
- ASSUMPTION: Local OTP codes expire after 120 seconds and lock after 3 failed tries per payment.
- EVIDENCE GAP: Exact CSV headers, key cardinalities, rejection catalog, and sample rows await delivery of the 7 CSV files.
- EVIDENCE GAP: Verified baseline `clara_payables_share_of_wallet_pct`, `first_attempt_settlement_success_rate_pct`, and Treasury balance history await real pilot data.
- EVIDENCE GAP: Production CIP registry SLA, clearing fees, and settlement liability terms remain open `ONE-WAY DOOR` blockers before live execution.

*Last Updated: 2026-12-23*
