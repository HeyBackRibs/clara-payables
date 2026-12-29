# Local mobile demo: engineering contract

The [isolated launcher](../../README.md#local-mobile-api-demo) serves the [native client](../../README.md#run-the-native-demo) and the web workspace. Mobile supports sign-in, Home, Account history, operator-only simulated funding and ingestion, payment search, individual boleto capture, weekly runs, assigned single and batch decisions, and sign-out. The [demo scope](../../artifacts/mobile-demo/lean-spec.md) leaves the [current MVP design](current-mvp-design.md) unchanged.

## Client and local transport

Keep one `mobile/` app in this repository. Use [React Native with Expo](https://reactnative.dev/docs/environment-setup), strict TypeScript and Expo Router. Share screens, not the web DOM. Use TanStack Query for server views. Refresh on foreground and pull-to-refresh. Disable automatic retries and offline replay for mutations. Never display a successful payment optimistically.

Build locally with [Xcode and the Android SDK](https://docs.expo.dev/guides/local-app-development/). Use the configured Flask port on `127.0.0.1` from iOS Simulator and [the host alias `10.0.2.2`](https://developer.android.com/studio/run/emulator-networking-address) from Android Emulator. Keep the server bound to loopback. Restrict any local HTTP exception to that debug target; never disable transport security globally. No public tunnel, hosted API or physical-device network exposure.

## Boundary and session

Register a Flask blueprint at `/api/demo/v1` only with `MOBILE_DEMO_ENABLED` (default off) **and** an isolated demo launcher. Otherwise expose no mobile routes. The launcher must provision a dedicated local PostgreSQL database from synthetic fixtures, not accept an arbitrary database or load history. Run web and mobile against that same workspace, mock registry and existing workers. Keep events and test evidence there, out of pilot reports. Enabling the API grants neither `ap_payment_execution_enabled` nor `ap_scheduled_payments_enabled`. Preserve both global and company checks for each.

All paths below are relative to that prefix. Return no-store JSON, not redirects or HTML. Use ISO dates, offset timestamps and decimal strings for integer centavos. Keep existing web forms and URLs. Separate their Flask parsing/rendering from shared commands where handlers currently read `request.form`; do not call web pages, duplicate payment logic or bypass boundary audits.

- `GET /session` returns `{csrf_token, user}`. Before login, `user` is null and `presets` maps each role to the same synthetic email and password as [web sign-in](../../payables/templates/login.html). `POST /login {email,password,role}` verifies the active account and returns a new token plus `user` with `user_id`, `email`, `role` and `company_name`. Send that token on subsequent writes. `POST /logout {}` returns `{user:null}`. Never persist passwords on the phone.
- Reuse Flask’s signed HttpOnly, SameSite=Strict session cookie. Extend the existing CSRF check to require `X-CSRF-Token` on every API POST, including login and raw uploads. Reject client company overrides in headers, query or body. Recheck active company/user/email/role membership on every authenticated request, under the existing locks for writes. Derive actor and permissions server-side.
- Use a private cookie jar per client and demo origin, separate from browser sessions. Verify [native cookie handling](https://reactnative.dev/docs/network#known-issues-with-fetch-and-cookie-based-authentication) on both platforms. `POST /logout` clears the session. On logout, expiry or role switch clear cookies, CSRF, challenges and cached views. Discard late responses, bootstrap again and require fresh login. Do not log payment instructions, credentials or codes.

Send a JSON object with unique string fields, or `{}` for a parameterless POST. The only array is `bill_id` on weekly review. Use a separate cookie jar from web even on the same host. The two session types cannot authorize each other's routes. The API does not accept browser form tokens or caller-supplied identities.

## First handoff: web submission, mobile decision

A web operator reviews one single-date batch via `/weekly/review` and submits under `one_approver` with their own OTP. A different designated approver signs in on mobile. Reload on foreground, manual refresh and after decisions; no push. Web reload reads the same committed state.

| Interface | Contract |
|---|---|
| `GET /approvals` | Return `workspace_id`, `signer_user_id`, `signer_email` and `approvals` for the signed-in approver only. Check the signer before reading recovery storage or displaying tasks. Each pending batch appears once: `kind:"batch"`, `batch_id`, `requester_email`, `item_count`, `total_centavos`, `effective_settlement_date`. Standalone payments use `kind:"payment"`, `payment_id` and count 1. Never offer member-level approval. |
| `GET /batches/{id}` | Reuse `batches` permissions. Return status, requester, approver, rule, requested/effective dates, total, paid before reversals, flags, lock, invalidation and items. Include bill ID, supplier, document, printed and effective due dates, principal, fine, interest, total, status and rejection code from the reviewed snapshot and current outcomes. |
| `POST /batches/{id}/code {action:"approve"}` | Return signer- and intent-bound `challenge_id`, `mock_code` and `expires_at_sp`. **Use mock code** fills five digits only; require explicit confirmation. |
| `POST /batches/{id}/confirm {action:"approve",challenge_id,code}` | Verify the approver’s own challenge against current locked terms. Return refreshed detail, not a promise of settlement. |
| `POST /batches/{id}/reject {reason}` | Accept `INCORRECT_AMOUNT`, `WRONG_PAYEE`, `DUPLICATE` or `OTHER` without OTP. Return rejected detail. `/invalidate` (POST with `challenge_id`) abandons a challenge, not the batch. |

Use existing decision locks, receipts and reservation transactions. Only the winner holding committed claims invokes `dispatch.send`; a concurrent loser reloads status, never sends. Scheduled approval reserves nothing now. Reject self-approval, reassigned signers and attempts to edit locked fields. Preserve OTP failure evidence: expire after 120 seconds, lock after three failures for 15 minutes. Request a fresh challenge after expiry or invalidation.

`POST /batches/{id}/reconcile {}` checks original keys for the requester or designated approver. An admin may inspect details but cannot decide or reconcile from mobile.

### Weekly runs on mobile

- **Operator:** `GET /weekly?week_start=…` returns the week containing the chosen date (default: today in São Paulo), eligible bills, exclusions, flags, the current selection and saved review. `POST /weekly/review {request_id,week_start,bill_id,requested_date,prior_batch_id?,new_run?}` takes a Monday and a list of unique internal bill IDs. The receipt includes `action:"review"`, `applied:true`, `request_id`, `batch_id` and `week_start`. Reload the same week and check its batch ID. A stale or incomplete review cannot authorize a payment.
- **Requester only:** use `/batches/{id}/code` and `/confirm` with `action:"submit"` instead of `approve`. Abandon a draft code with `/invalidate`. Use `/retry {}` to open a fresh draft for eligible definitive failures. Review again before submitting. Narrow a retry by selecting fewer failed items, or send `new_run:"yes"` to start a separate run.
- **Cancellation:** the requester's `GET /batches/{id}` returns `cancel_scope` only for a cancelable batch. Echo it in `/cancel {cancel_scope}`. Under the batch lock, require the same state and reviewed terms or the same remaining noon retry IDs and amounts. If the scope changed, refresh and confirm again. The reference does not grant permission.
- New members created at submission take the submitting client’s origin. Existing drafts keep their original channel. Approval never changes the entry channel.

### Individual approval and recovery

Mobile approval details identify the authenticated viewer separately from the designated signer. The native decision screen requires the same approver ID, email and role even when the API allows a requester or admin to inspect a batch. Only `DECISION_NOT_STARTED` on a 401/403 before the decision handler can release a newly saved reference on access denial. A failed read after dispatch cannot.

For an assigned standalone payment, `GET /payments/{id}/approval` returns the submitted detail to the designated approver, including `requested_date`, `settlement_date`, current status, charges and `quote_id`. A legacy request without a reviewed quote can be rejected, not approved. `POST /payments/{id}/code` takes `{action:"approve",quote_id}`. Use the same confirmation, rejection, invalidation and reconciliation bodies as batches. Operators retain their own status-only read. Admins cannot use these mobile commands.

The phone checks the challenge against the review, stores only the target kind and ID before either decision and reloads the original resource on interruption. A pending read can precede a delayed commit. **Close** retains that reference; **Done** acknowledges a known outcome. Tasks offers **Recover decision** even when the inbox is empty. A different task cannot overwrite an unacknowledged decision. **Payments** opens the original payment or parent batch for its assigned approver.

### Other available routes

Home uses `POST /dashboard {}`. A single repeatable-read transaction returns `account` balances and the `payments` summary. Counts and totals cover the workspace. The list contains up to three rows ordered by printed due date, then payment ID, ascending. Never combine separate account and search responses to render Home.

- `GET /account`: posted, held and available centavos plus `entries` in descending ledger order. The opaque `workspace_id` survives sign-in and an application rebuild against the same database. A fresh demo database gets a different ID. This scopes local recovery, never access.
- `POST /payments/search {}`: `payments`, tab `counts`, `sent_centavos`, `pending_centavos` and `pending_count`. Rows include `is_scheduled`, nullable `effective_settlement_date` and `rejection_code`. Optional filters: `tab`, `q`, `status`, `rail`, `due_from`, `due_to`. Use `overview`, `pending` or `drafts`; workspace totals do not follow filters.
- Operator only: `POST /demo/ingest` and `POST /demo/fund` each take one UUIDv4 `request_id`. On success, return `request_id`, `action`, `applied:true` and either `draft_count` or `amount_centavos`. Identical replays return `already_applied:true` instead of a new result. `GET /requests/{request_id}` returns the owning operator's `request_id`, `action` and `applied:true`, not the original random amount. Read the ledger for the credit.

The native app retains the funding reference until the operator acknowledges the verified credit with **Done**. A 401 or 403 during a read, credit or receipt lookup blocks the workspace until session revalidation. Keep the request ID, not the displayed ledger or search text.

## Individual boleto submission

Payment search also returns `workspace_id` and the combined `schedule_enabled` permission. `--enable-scheduling` opts the fresh synthetic workspace into scheduling, independently of `--enable-execution`. Only the requesting operator may use these commands.

- `POST /drafts {request_id}` returns `draft_id`. `GET /requests/{request_id}` recovers the same reference with action `start`. `GET /drafts/{id}` resumes a saved draft.
- POST suffixes on `/drafts/{id}` use `capture` and `drafts`: `/lookup {payment_code}` or **Auto-fill** `{demo:"1",timing}`; `/upload` accepts raw `application/octet-stream` from Expo DocumentPicker with `X-File-Extension` (.pdf/.xml/.png/.jpg, maximum 10,000,000 bytes). This reads test metadata, not OCR. `/save` takes `payment_code`, `payee_name`, `payee_document`, `amount_centavos` as a decimal integer string, `due_date` and `expense_details`. It returns `payment_id`. `/discard` is for unsaved work and `/cancel` for saved drafts. `/quote {canonical_payment_code,timing,settlement_date?}` requests a fresh registry quote with timing `now` or `schedule`.
- `POST /payments/{id}/code {action:"submit",quote_id}` binds the challenge to current terms. `/confirm {action:"submit",challenge_id,code}` requires a separate tap. `/invalidate {challenge_id}` abandons the code. `GET /payments/{id}/approval` reads the original status, including an unsubmitted draft. `/reconcile {}` checks the original execution key without resending. `/cancel {}` uses the shared cancellation policy. These paths never operate on batch members.
- Individual outcomes include the persisted `schedule_paused` state. Opening an explicit payment row always targets that payment. A separate pending submission stays recoverable until its own acknowledgment.

## Native barcode capture

Only the unsaved operator form offers **Scan barcode**. Request camera access on demand, not at sign-in. Read Interleaved 2 of 5 locally; do not capture photos, audio or video files. Reject invalid check digits, currency, date factors and utility codes. Convert the 44 digits to a 47-digit cobrança line without changing the bank, amount, date factor or free field. Send only the line to the existing typed lookup and verify the response matches. The server still rejects raw barcodes. Never infer a due-date cycle or payee from the barcode. Manual entry remains available after denial, cancellation or camera failure.

`expo-camera` 58.0.15 calls the format `itf14` on both platforms. This is not a 14-digit filter. On iOS, `BarcodeScanner.setSettings` calls `BarcodeScannerUtils.augmentedBarcodeTypes` to add AVFoundation’s variable-length `interleaved2of5`. `BarcodeType.toBarcodeType` maps both native types back to `itf14`. Android uses ML Kit `FORMAT_ITF`. Recheck this mapping when upgrading Expo; the [sample](../../mobile/maestro/papelaria.svg) must yield a single lookup even if the decoder reports the same code more than once.

Settings, safety actions, reassignment, reset and the Finance CSV stay web-only.

## Denials, recovery and origin

Return `{error,message,review_required?}`: 400 malformed, 401 sign in again, 403 forbidden or invalid CSRF, 404 unavailable target, 409 stale/conflicting state, 423 OTP lock. Preserve specific registry and upload errors. Recheck prices and permissions at each decision; check funds and limits when reserving. Resolve dates from `provider_calendar` in `America/Sao_Paulo`, never from the device clock. Block when required settlement or grace evidence is missing. On drift require renewed review and authorization, even at identical totals.

Save opaque pending IDs in Expo SecureStore, scoped to origin, workspace and actor, before sending. For weekly review, also retain a fingerprint of the week, payment date, sorted selection, prior batch and separate-run choice. Never store the instructions themselves. Restore references only after verifying the actor. For `/drafts` creation, `/weekly/review`, `/demo/ingest` and `/demo/fund`, bind a UUIDv4 `request_id` to company, actor, operation and payload. Commit the receipt and result together. Return the original reference on identical retry and 409 on conflicting reuse. `GET /requests/{request_id}` returns only the owner's reference or outcome. A missing receipt does not prove failure. Never create a new key to resolve uncertainty.

Keep the review reference until the original week loads and the batch matches, or the operator acknowledges a superseded review. Reload that week after a background interruption. Retry reviews return `retry_eligible_ids` separately from the saved selection so the operator can reselect omitted failures without adding paid or uncertain items.

An interrupted submission does not block cancellation of another run. Track each cancellation by batch ID. When only noon retries can be canceled, show their count and amount, not the whole batch. **Done** can acknowledge an accepted submission while its cancellation remains uncertain. Reopen that batch in Payments to check its status. Acknowledging its result must not erase another batch’s recovery reference.

For an operator submission, keep the opaque challenge ID with the batch ID, never the five-digit code. **Abandon submission** invalidates that challenge under the batch lock and checks the original batch again. For an earlier reference with only a batch ID, the server must confirm that no submission code is active. Clear the reference only after this check on a draft or when the requester acknowledges a known outcome.

For decisions, persist the batch or payment ID, not the OTP. After timeout or restart authenticate and reload that resource, even if it left the queue. Never replay confirmation automatically. Never expose or accept registry keys. Preserve `PROCESSING` and holds on uncertainty; reconcile with original keys. Show scheduled, paused and `RETRY_SCHEDULED` work separately from success. Display member failures and reversals alongside `SETTLED`, `PARTIALLY_SETTLED` or `FAILED` totals.

[Migration 034](../../sql/034_mobile_entry.sql) accepts only `web` and `mobile` operational origins. Mobile ingestion starts mobile drafts and events. Saving retains that origin. A replacement payment inherits its predecessor's channel even if a new draft started elsewhere. Web submissions stay `web` when approved on mobile. Audit the actual signer separately. No changes to imported history.

## Proof before enabling the demo

Run domain checks and Flask HTTP contracts against disposable PostgreSQL. Race browser and native confirmations in independent sessions. Assert exact holds, debits, releases, decision receipts, events and reconciliation records, including denied and duplicate requests. Test access revocation, terms and cutoff changes between review and confirmation. Verify new mobile origins, web submissions approved on mobile, replacement lineage and unchanged historical imports. Test the disabled adapter and unchanged web sessions.

Use React Native Testing Library for role visibility, accessibility and interrupted requests. Run the [handoff cases](../../artifacts/mobile-demo/lean-spec.md#success--guardrail-metrics) with Playwright on web and Maestro on each native build. Compare the clients to persisted evidence, not just to each other.