# clara-payables

Local demo of one Clara Conta workspace and a separate historical CSV importer.
Pay Now uses a private mock registry and simulated funds only. Execution is off
by default. The demo uses the supplied August–December 2026 business days
and boleto cutoffs in `America/Sao_Paulo`. The 08:00–18:00 business hours
and 2027 calendar are simulated.

## Clara session materials

- [90-day plan](artifacts/clara-session/exec-one-pager.md) · [Print-ready HTML](artifacts/clara-session/Clara-Payables-Plan.html). Open the downloaded HTML locally and select **Print / PDF** for the single A4 page.
- [Pilot analysis](artifacts/clara-payables-pilot-analysis.md) · [Offline charts and tables](artifacts/clara-payables-pilot-analysis.html). This appendix summarizes aggregate findings, assumptions and the proposed experiments. It contains no source records or verbatim customer notes.
- [Product requirements](artifacts/current-mvp/prd.md) · [Measurement](artifacts/current-mvp/instrumentation-spec.md) · [Economics](artifacts/current-mvp/pnl-model.md) · [Rollout](artifacts/current-mvp/launch-plan.md).
- [Reviewed AI session history](docs/ai-sessions/index.html) · [Mobile development highlights](#ai-session-history). Download the directory to browse the conversation offline.
- [Where the AI got it wrong: PR #34](#where-the-ai-got-it-wrong-pr-34). Follow the original bug, the missed case and the fix.

The plan describes a proposed production rollout. It does not enable real payments or billing in the local demo. The presentation and appendix work offline without the private CSVs.

## Where the AI got it wrong: PR #34

In [PR #34](https://github.com/HeyBackRibs/clara-payables/pull/34), the AI fixed
overdue interest but broke **early payments**. In the regression test, the
mock refused a R$ 19,99 payment on 24 December 2026 with `409 DUE_CALENDAR_UNAVAILABLE`.
The boleto was due on 10 January 2027, beyond the test calendar's last day.
The settlement date was valid. The future grace date could not affect the price.

1. **Mistake — [f22d49d](https://github.com/HeyBackRibs/clara-payables/commit/f22d49d0bc1cca7af89e68e447b5aa0ffdc2f415).**
   Migration 033 replaced the existing calendar function and looked up the
   printed due date even when settlement came first.
2. **How we caught it — [5dc8b13](https://github.com/HeyBackRibs/clara-payables/commit/5dc8b1363a9537281616f51d4abca803ec85d58a).**
   [All 903 CI tests passed](https://github.com/HeyBackRibs/clara-payables/actions/runs/51998013007)
   and the [local replay](tests/replay_pricing.py) matched all 452 historical
   settlements. Neither covered a valid payment with a due date outside the
   calendar. [Reviewing that boundary before merge](docs/ai-sessions/2026-12-23T03-50-19-333Z_01a2a105-75c5-70c5-8a0f-508caad8b2f4.html#entry-323)
   exposed the regression. Running the two tests from the fix against this revision
   reproduces both failures:
   the individual quote returns 409 and the weekly run stays `SCHEDULED`.
3. **Fix — [e8b7643](https://github.com/HeyBackRibs/clara-payables/commit/e8b764308b98d035bad9e141634b4670275a8cf3).**
   Reuse [migration 032's boundary](sql/032_boleto_charge_date.sql). Check
   the settlement calendar, but require grace evidence only after the printed
   due date. Both regressions pass: repeat confirmation debits exactly 1,999
   centavos once, and rerunning the scheduler never pays either member twice.

Run the two regression tests with the local test database fixtures, without
pilot files. See [all PR #34 commits](https://github.com/HeyBackRibs/clara-payables/pull/34/commits)
for the subsequent review fixes.

```sh
uv run pytest -q \
  tests/batches/test_charge_payment.py::test_early_typed_boleto_pays_without_future_calendar \
  tests/batches/test_calendar_change.py::test_early_weekly_batch_settles_once_without_future_calendar
```

## Start the demo

For mobile, [open an installed iOS or Android app](#open-clara-demo-on-ios-or-android)
or [install it for the first time](#first-time-mobile-setup). The web-only
server below does not provide the mobile API.

Use `uv`, Python 3.12 and a running local PostgreSQL 16 server. From the project
root, create a new database dedicated to the demo, then initialize and serve it:

```sh
uv sync --python 3.12
createdb clara_payables
export DATABASE_URL=postgresql:///clara_payables
uv run python -m payables init
uv run python -m payables serve --port 8000
```

Open [Login](http://127.0.0.1:8000/login) and select an Atlas Comércio role
to fill in the email and local demo password (`clara-demo`). You can edit both
fields before submitting the form to sign in.

| Role | Email |
| --- | --- |
| operator | `operator@clara.test` |
| approver | `approver@clara.test` |
| admin | `admin@clara.test` |

### Local mobile API demo

For a separate web-to-phone rehearsal, use PostgreSQL 16 with local `CREATEDB`
permission. Select the local server with `PGHOST`, `PGPORT` and `PGUSER` if
needed. This command ignores `DATABASE_URL`, creates a new synthetic database,
prints its name for recovery and serves **both** clients on loopback:

```sh
MOBILE_DEMO_ENABLED=1 uv run python -m payables mobile-demo --port 8003
```

Execution and scheduling start off. To rehearse a simulated payment, add
`--enable-execution` at launch. It enables both execution switches only in
the fresh database. Add `--enable-scheduling` separately to offer **Schedule**
on web and mobile. Scheduling by itself cannot enable execution. No real
money moves. Use both flags to rehearse a scheduled payment; the existing
scheduler still needs to run against the printed database.

Open [the companion's web workspace](http://127.0.0.1:8003/login) as Operator.
Use **Auto-ingest**, review the current week and submit a batch with the mock
code. Sign in separately as Approver on the phone and open **Tasks**. Review
and decide the entire batch once. Refresh both clients to compare each
boleto’s outcome. [Handoff contract](docs/engineering/mobile-demo.md#first-handoff-web-submission-mobile-decision).

Stop the server to remove mobile access. Restarting `mobile-demo` creates a
different database; it never resumes or deletes the previous one. For an
interrupted run, keep the same PostgreSQL settings, set `DATABASE_URL` to
`dbname=` followed by the printed name, and use [recovery](#recover-after-an-interruption)
and ordinary `serve` on that workspace. Do not import pilot data there.
Ordinary `serve` never exposes the API, even with the environment flag set.

### Run the native demo

#### Open Clara Demo on iOS or Android

Already installed? No rebuild is needed. Reuse the running **mobile API**
(loopback port 8003) and **Metro** (port 8081). If either is stopped, start
only that service from the repository root in its own terminal:

- **API:** follow [Local mobile API demo](#local-mobile-api-demo). Each new
  `mobile-demo` run creates a fresh workspace, so keep the current server
  running to keep working with the same data.
- **Metro:** `npm start --prefix mobile`.

**iOS:** In Xcode 27.3, choose **Xcode → Open Developer Tool → [Device Hub](https://developer.apple.com/documentation/xcode/managing-your-simulated-and-physical-devices-in-device-hub)**
or open it from Terminal:

```sh
/usr/bin/open "$(xcode-select -p)/../Applications/DeviceHub.app"
```

Select the iPhone with Clara Demo installed (for example, **iPhone 17e**).
Boot it if needed, then tap **Clara Demo** or run:

```sh
xcrun simctl launch booted dev.clarapayables.demo
```

If several simulators are running, replace `booted` with the target UDID
from `xcrun simctl list devices booted`.

**Android:** Use the [Android SDK PATH setup](#first-time-mobile-setup)
in each terminal. If the existing emulator is stopped, start it in a
separate terminal:

```sh
emulator -avd Clara_API_36 -timezone America/Sao_Paulo
```

After boot, run `adb devices` and substitute the emulator's serial for
`emulator-5554` below. Forward Metro, then tap **Clara Demo** in the app
drawer or run the second command:

```sh
adb -s emulator-5554 reverse tcp:8081 tcp:8081
adb -s emulator-5554 shell am start -W -n dev.clarapayables.demo/.MainActivity
```

[Sign in and explore](#use-the-native-demo). If the app is missing on that
device, follow the first-time setup below.

#### First-time mobile setup

Start [the local mobile API](#local-mobile-api-demo) on port 8003, without
`--enable-execution` to keep simulated payment execution off. Funding is
independent of that flag. Keep the server bound to loopback. Use Node 24 LTS,
Xcode with an iOS simulator runtime and CocoaPods for iOS, or JDK 17 and
the Android SDK with a running virtual device for Android.

For a command-line Android setup on Apple silicon, use Google's
[command-line tools](https://developer.android.com/studio#command-tools)
in `~/Library/Android/sdk/cmdline-tools/latest`. The development build uses
SDK 37. With `JAVA_HOME` pointing at JDK 17, set these in each build shell:

```sh
export ANDROID_HOME="$HOME/Library/Android/sdk"
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH"
```

With Android CLI, install the packages and create the virtual phone **once**:

```sh
android sdk install platform-tools emulator platforms/android-37.0 build-tools/37.0.0 ndk/27.1.12297006 cmake/3.22.1 system-images/android-36/default/arm64-v8a
avdmanager create avd -n Clara_API_36 -k 'system-images;android-36;default;arm64-v8a' -d pixel_8
```

For Android, [start the emulator](#open-clara-demo-on-ios-or-android) in a
separate terminal. For either platform, run Metro from the repository:

```sh
cd mobile
npm ci
npm start
```

In another terminal, run `cd mobile` and `npm run ios` or `npm run android`
to build and install the app. Next time, [open the installed app](#open-clara-demo-on-ios-or-android).
The Expo development build uses `127.0.0.1` on iOS and the host alias
`10.0.2.2` on Android. Do not point the app at customer data or expose a
public tunnel. Native projects are generated locally; rebuild after changing
native dependencies or the network configuration.

#### Use the native demo

Select **Operator**, **Approver** or **Admin** and press **Sign in**. Tap the
eye to reveal amounts. Returning from the background hides them again.
**Sign out** before trying another role. Web and mobile share simulated
records, not login sessions. Pull down or tap **Refresh** to see changes.

- **Home** shows balances, workspace counts and the first three payments by due date.
- **Account** shows transaction history in São Paulo time. Only the Operator can
  **Fund account** with a simulated R$ 200–500 credit. This never changes the
  daily limit. If the response is lost, reopen Account as the same operator
  on the same server. **Check status** reads the saved receipt. **Retry same
  request** explicitly uses the original ID, never a second credit. Select
  **Done** to acknowledge the credit before starting another one.
- **Payments** lists all, pending or draft payments. Search by supplier or
  document, filter by status or inclusive due dates and tap a row for details.
  As Operator, **Auto-ingest** adds 5–10 unpaid sample drafts to the current
  São Paulo week. **Done** acknowledges the receipt. If interrupted, check
  the saved request or retry that same ID, not a second import.
  If an import finishes while you are editing a weekly run, **Refresh**
  shows the new drafts and discards unsaved edits. **Review** checks and
  saves your current selection instead.
- **Weekly** is for operators. Choose the week, check exclusions, select
  eligible boletos and set one payment date. **Review** saves the itemized
  quotes, not an authorization. If a quote is missing, remove or correct the
  affected item and review again. After an interruption, **Check status**
  looks up the original review. **Retry same request** requires the same week,
  selection, payment date and prior review. A recovered draft does not apply
  later edits. Future dates are previews unless scheduling
  is enabled. With execution enabled, use **View batch → Submit batch → Use
  mock code → Confirm**. Under the default policy the batch goes to Tasks;
  automatic approval can release it immediately. **Recover submission**
  reads an interrupted result without sending again. If the batch is still
  a draft, **Abandon submission** invalidates the old code before returning
  to Weekly. It cannot undo an accepted payment. From **Payments**,
  expand a member and choose **View batch** to check status, cancel eligible
  work or **Review failed items**. A retry needs fresh consent and excludes
  paid and uncertain items.
- **Tasks** appears only for the Approver. Open an assigned payment or batch
  and check the requester, dates, charges and total. **Reject** requires a
  reason and **Confirm rejection**. To approve, request your own code.
  **Use mock code** fills it; only **Confirm** submits the approval. **Back**
  abandons the code. A scheduled approval does not reserve funds now.
  After interruption, sign in as the same approver and choose **Recover
  decision** in Tasks. **Check status** never resends a payment. Select
  **Done** to acknowledge the result. Reopen it from **Payments** with
  **View status** or **View batch**, even after the task leaves the inbox.

**Individual boleto:** As Operator, open **Payments → New payment**. Type
a 47-digit cobrança line or 44-digit barcode and select **Check code**,
choose **Upload file** for a supported [test file](payables/static/sample-boleto.xml),
or use **Auto-fill**. Use **Save draft** to stop here. Expand your draft
in Payments and select **Open draft** to resume.

On a camera-equipped phone, press **Scan barcode**, allow camera access
and frame the full [synthetic Papelaria barcode](mobile/maestro/papelaria.svg).
If the camera is unavailable (including the iOS Simulator), enter the
44 digits printed under the bars. The app validates the barcode and checks
the converted line with the demo server. Verify the supplier and principal
(R$ 100,01 for Papelaria); fill in any missing details. A scan alone never
saves or submits a payment. Use synthetic samples only, not real bills.

On a fresh workspace, `maestro test mobile/maestro/barcode.yaml` checks
the manual fallback. For an optical smoke test on a camera-equipped test
device with access to the local demo and camera permission, present the
sample and run `maestro test -e CAMERA_SCAN=1 mobile/maestro/barcode.yaml`.
The optical branch taps **Scan barcode** without typing a code. Check for
one successful `/lookup` in the API log and no `/save` or `/confirm`.
The iOS Simulator does not supply camera frames. Do not expose the demo
API on a public network to test a camera.

Tap **Pay now** to save the draft and review the updated total for the next
eligible settlement date. To pay on a future date, check **Schedule for later**,
choose a São Paulo date and tap **Review schedule**. Both actions lock the
details and request a quote without submitting the payment.
Check the requested and effective dates and total before **Continue to
confirmation**. **Use mock code** only fills the field; select **Confirm**
to submit. Under the default policy, sign in separately as Approver on web
or use **Tasks** on the phone. With automatic approval and simulated execution enabled,
confirmation can debit the demo account.

If interrupted, reopen **Payments** as the same operator. **Resume draft**
or **Recover payment** checks the original request. Use **Check status**
on uncertain results, never a second submission. Only opaque references
are retained, not unsaved text or confirmation codes. Use **Done** to
acknowledge the outcome. Expand an owned submitted payment and select
**View status** to check, reconcile or cancel it when allowed.

### Build and qualify the mobile demo

For local **development builds** (not store releases), install the tools
above and run from the repository root. Use the same Mac architecture as
the simulators. `ios` and `android` also work individually instead of `all`.

```sh
npm ci --prefix mobile
./scripts/build-mobile-demo.sh all
xcrun simctl install booted mobile/build/ClaraDemo.app
adb -s emulator-5554 install -r mobile/build/ClaraDemo.apk
adb -s emulator-5554 reverse tcp:8081 tcp:8081
```

Replace the example serial with one from `adb devices`. If several iOS
simulators are running, replace `booted` with the target UDID from
`xcrun simctl list devices booted`. Rebuilding replaces only the selected
demo outputs. Keep Metro running on port 8081 (`npm start --prefix mobile`)
and [open the installed app](#open-clara-demo-on-ios-or-android).

**Qualification:** install [Maestro](https://docs.maestro.dev/) (tested with
2.14.0) on `PATH` and use the same `uv sync --locked --python 3.12`,
Chrome and PostgreSQL 16 prerequisites as the web tests. Stop the demo API
on port 8003 first, not Metro. Run one simulator at a time, never against a
personal device. Each case provisions a disposable workspace with a fixed
São Paulo clock. No existing workspace is opened or reset.

```sh
MAESTRO_DEVICE=emulator-5554 .venv/bin/pytest -q tests/e2e/mobile_demo.py
MAESTRO_DEVICE=YOUR_SIMULATOR_UDID .venv/bin/pytest -q tests/e2e/mobile_demo.py
```

This runs the account, manual barcode, payment, approval and weekly journeys,
then pairs a real browser operator with the native approver. It checks a lost
confirmation and restart, rejection, expiry, partial refusal and timeout
reconciliation against the ledger and registry. Set `CAMERA_SCAN=1` only
with a working test camera and the sample in frame. For the normal demo,
restart the [shared API](#local-mobile-api-demo) after qualification.

**Hosted CI** runs TypeScript and both Jest presets, bundles iOS, Android
and web, then exercises the exported client with Playwright. This does not
replace the two simulator runs. To repeat the bundle checks locally:

```sh
(cd mobile && npx --no-install expo export --platform all --output-dir dist)
MOBILE_WEB_EXPORT="$PWD/mobile/dist" .venv/bin/pytest -q tests/e2e/mobile_export.py
```

## Explore payments and the account

Sign in to open **Accounts Payable → Payments**. The eye reveals the summary
amounts. Search by payee or document, or use **Filters** for status, rail and
an inclusive due-date range. Counts follow the filters; the amounts at the top
always cover the full workspace. **Digital Account → Overview** shows the
posted balance, outstanding holds and transaction history. **Pay** returns to
Payments. You can rehearse approvals there without sending money.

As **Operator**, select **Auto-ingest** on Payments to add 5–10 unpaid
demo boletos for the current São Paulo week. Review them in **Drafts** or
**Weekly Payment Run**. To try just one, select **New Payment → Auto-fill**.
**Digital Account → Overview → Fund account** posts a random simulated
credit of R$ 200,00–500,00 to transaction history. Funding does not change
the daily limit, release holds or send payments.

For Finance, sign in as **Admin** and open **Digital Account → Overview →
Download reconciliation CSV**. The download includes each observation of
each attempt, not just its final status. Match by payment, batch, bill and
attempt IDs or the same SHA-256 key fingerprint used in reporting. Amounts
are integer centavos and timestamps carry the São Paulo offset. The export
distinguishes late days from interest days and shows the pricing version,
grace date and exact rates (parts per million) or fixed charges. For an
`AMOUNT_CHANGED` refusal, Finance sees replacement terms only when the log
identifies that exact quote. Otherwise the terms stay blank and the original
logged amounts remain visible. Empty fields mean unknown, not zero.
`OTHER` marks an unrecognized status,
outcome or rejection; `ref:` identifies a fingerprint of a nonstandard
legacy ID. The file excludes raw payment instructions, idempotency keys
and payee documents. Downloading it never
queries the registry, changes a payment or creates another log entry.

## Review a weekly payment run

Run `uv run python -m payables init` to apply pending migrations. As **Operator**,
open **Accounts Payable → Weekly Payment Run** and choose any date to see the
Monday–Sunday week containing it. Select unpaid boletos, choose a payment date
in São Paulo and select **Review**. This is a price preview, not a schedule.
You can review your own saved drafts without changing them. Existing payment
claims, paid bills, conflicting codes and other operators’ drafts are listed
separately with reasons. Historical imports, Pix and utilities are never selectable.

On a fresh demo, choose the week of 21 December 2026 and review both seeded
boletos for 24 December before or at that day's cutoff. The updated amounts
are R$ 102,10 and R$ 97,90, for **R$ 200,00**. A closed date or late request
uses the next provider business day. Missing calendar dates block review.

The latest review for each operator and week reopens with that week. Review
again after changing the selection or date. A new review replaces the previous
draft and fetches every selected quote again. A refusal or missing quote
prevents a batch total; correct or remove the item and review again. Review
alone never submits a batch, reserves funds or sends a payment.

## Submit a weekly batch

Use a disposable workspace and the [mock execution flags](#simulate-pay-now).
With either flag off, you can still review but cannot submit or release a
batch. A future date is a preview unless both scheduling flags are on when
you review. For immediate payment, select
today in São Paulo. Review a fresh selection, choose **Submit Batch**, check
every boleto and the total, and enter the five-digit mock code.

- With automatic approval, the operator's confirmation releases the batch.
- With one approver, no funds move until the designated approver opens a
  batch member in **Pending Approval**, chooses **Approve batch** and enters
  a separate code. The approver can instead reject the whole request. The
  requester can cancel before release. An admin can reassign pending work
  or reset a code lock. A changed selection or reassignment invalidates old codes.

Reopening the week checks availability without creating new quotes.
If the registry cannot quote a selected boleto, the saved total and
**Submit Batch** are hidden until the selection is available again.
**Submit Batch** checks all prices before issuing a code. If the registry
refuses a boleto or cannot quote it, review the selection again.
Each confirmation checks the current registry prices. Release requires the
entire balance and daily limit. If either falls short, no member is reserved
or sent. After release, open a batch member in **Overview** to see each
result. **Check status** resolves outstanding payments by their original keys
even if execution is paused. A timeout keeps funds on hold. A definitive
refusal releases only the affected funds. A changed price or date stops
the remaining unsent payments without undoing earlier debits.

### Retry failed items

As the original operator, open a batch in **Payments** and choose
**Retry Failed Items**. This creates a new review for today, not a send.
Only confirmed unpaid failures with released funds and no replacement are
eligible. Settled, reversed, externally paid, expired or canceled boletos
and unresolved attempts stay out. A new price is required for each item.

Review the selection, then submit and confirm again under the current policy.
The original debits and results remain unchanged. Each new attempt has a
fresh key and links to the failed payment. Reopening an unchanged retry returns
its saved draft. A changed day or newly confirmed failure refreshes prices.
Narrowing the selection keeps its source batch. If none of your selected
items are still eligible, choose again in Weekly Payment Run rather than
automatically adding anything you removed. To include other bills, select
**Start a separate run** before Review. A different open review for the week
is never overwritten by Retry Failed Items. After a submitted replacement
is rejected or canceled, use a regular weekly review with fresh consent.
The replacement owns the link to the failed attempt even if it never sent.

### Recover after an interruption

Run `uv run python -m payables recover` on startup and periodically (for
example, once a minute with your local scheduler). Each invocation makes
one pass and exits. A pass visits up to 25 payments and separately up to 25
batches awaiting completion. It rotates through both queues, continues after
individual database failures and exits nonzero if any failed. Inspect errors
and run again. Run it even when execution is disabled. **Check status**
in the payment or batch detail remains available for an immediate check.

Recovery never submits a payment. It checks the original key, keeps uncertain
funds on hold, and closes an expired unsent reservation only after the registry
has fenced that key. It also picks up reversals and completes interrupted
batches. The approved total stays fixed. Paid before reversals includes the
original debit; Digital Account shows the compensating credit separately.

## Capture a boleto

This exercise accepts **boleto de cobrança only**, including individual,
weekly, scheduled and retry payments. The historical Pix flag does not
enable a payment rail in this build. Pix keys and utility bills cannot
override a reviewed boleto, even when a valid code is presented. Historical
CSV rows remain read-only.

Run `uv run python -m payables init` to apply pending migrations before
starting the web server. Sign in as **Operator** and select **New Payment**.
Enter a 47-digit boleto (spaces, periods and hyphens are allowed) and choose
**Check code**, or drop a single supported file on the left. Try the
[sample XML](payables/static/sample-boleto.xml) for Papelaria Demo.

The demo checks the currency and all four check digits. Existing obligations
supply their saved details. For a new code, enter the payee name and CPF or
CNPJ. A CNPJ can include letters in the first twelve positions; the last
two characters must be digits. The code fills in the principal when present.
Enter the printed due date: the same factor can refer to two dates, 9,000
days apart, because the numbering restarted on 22 February 2025. Either
matching date is valid.
Copy any missing amount from the document. Check the payee, principal and
due date before choosing **Save Draft**. These details stay with the bill
even if you cancel the draft. You can change the expense details on a new
draft, but you cannot correct an existing bill by recapturing its code.
Open a saved draft from its payee name in **Drafts** to inspect or cancel
it. Canceling a saved draft leaves a canceled record in Overview. Only its
operator can manage it. Cancel unsent drafts before removing operator
access. Deactivation does not transfer ownership or free the boleto for
a second draft. Closing the editor never cancels a saved draft, even if a
connection error hid the save confirmation. The same boleto
cannot have two open drafts or be recaptured while awaiting approval,
authorized, scheduled, in progress or settled. An upgrade with duplicate live drafts must be
reconciled before applying the unique draft constraint.
When you upgrade, existing unsent standalone drafts without usable IDs
receive IDs so their operators can open and cancel them. Capture blocks
conflicting check digits and bills whose stored amount or due date
contradicts the code. It does not rewrite financial terms. Use a fresh
disposable database for the corrected dashboard sample.

Uploads are limited to **10 MB (10,000,000 bytes)**. The local extractor
reads one explicit test field, not OCR, arbitrary document text or a live
registry. Use synthetic files only. The file is not retained. For oversized
uploads without a declared size, `file_size_is_lower_bound` marks the
recorded `file_size_bytes` as a minimum, not an exact file size.

| Format | Test metadata |
| --- | --- |
| XML | `<boleto><payment_code>…</payment_code></boleto>` in UTF-8 |
| PDF | `%payment_code=…` on the line after the PDF 1.0–1.7 header. Use sequential generation-zero objects with single-line dictionaries and one classic cross-reference table. No streams or incremental updates. See the [test file builder](tests/test_boletos.py). |
| PNG | `tEXt` chunk with keyword `payment_code` |
| JPG | Baseline JPEG with one `COM` segment containing `payment_code=…` before the scan |

Replace `…` with the code. Pix, utility bills and malformed identifiers
cannot be saved. **Save Draft** alone does not request a quote.

## Review a boleto

Choose **Save & review** on a new boleto, or open your saved draft and
choose **Review**. This saves the draft before requesting the quote, so
you can retry if the registry refuses or times out. **Pay Now** previews
the next eligible settlement. It does not schedule, authorize or send
money. No funds are reserved. Every review fetches a new quote.

**Schedule Date** appears only when both the global and company
`ap_scheduled_payments_enabled` flags are on. Choose a future São Paulo
date. The [demo calendar](fixtures/provider_calendar.csv) covers 1 August
2026 through 31 December 2027. The simulated 2027 dates exclude weekends
and [ANBIMA national holidays](https://www.anbima.com.br/feriados/fer_nacionais/2027.asp)
and use a 17:00 São Paulo cutoff on open days.
Run `uv run python -m payables init` to extend either unmodified older demo
calendar, including the version ending 4 January 2027. `init` leaves
custom calendars intact, even if you loaded one before creating the
demo company. Verify existing rows as well as gaps against your provider:
the supplied 31 December 2026 row is **open until 17:00 São Paulo**, not closed.
On a business day, the cutoff is
inclusive. After it or on a closed day the quote uses the next business
day. The seeded sample XML carries fixed charges. Settling it on
24 December costs R$ 100,01 plus R$ 2,00 once and three days of
R$ 0,03 interest: **R$ 102,10**.

This is the [REQ-006](artifacts/current-mvp/prd.md#canonical-requirements-registry-frozen-ids)
mock formula, not a live bank tariff. At the first successful review of
a new typed or uploaded boleto, the mock registry supplies a one-time
fine of 2% and daily interest of 0.033% of principal. It stores those
exact rates, then rounds the fine and the **total** interest separately
to centavos, with exact ties going to even. For example, R$ 19,99 paid
14 days late costs R$ 20,48, not R$ 20,53. Existing verified fixed
charges, including zero, take precedence. A failed lookup never verifies
charges. Individual and weekly reviews show the contractual fine (a rate
or fixed amount) separately from the fine applied to that payment date.

The printed due date determines the weekly selection. If it falls on a
closed day, payment is on time through the first provider business day
after it. For example, a boleto due Friday 25 or Saturday 26 December
2026 incurs no charges on Monday 28. Tuesday 29 is one day late.
Only then does interest count from the **printed** date, including closed
days. With the mock percentages, R$ 100,01 costs **R$ 102,14** for the
Friday bill (four interest days) or **R$ 102,11** for Saturday (three).
Missing provider dates needed to establish lateness block the quote
(`DUE_CALENDAR_UNAVAILABLE`). A payment on or before the printed date
needs no future grace calendar. Its recorded no-charge boundary is the
printed date. Settlement still requires a valid provider business day.

Before upgrading, stop the web server and workers, back up the database
and run `uv run python -m payables init`. Restart all processes on the
same version. Migration 033 leaves historical quotes untouched. It never
infers percentages from old rounded amounts. For example, a verified
R$ 2,00 fine and R$ 0,03 daily charge on the Friday example yield
R$ 102,13, not the percentage-based R$ 102,14. Review unsent payments
again if the pricing version, grace date or terms change, even at the
same total. One stale boleto blocks all unsent members of its batch.
Keep the original quote and key for accepted payments, including
timeouts. Reconcile them without sending again. To stop new sends,
turn off execution and continue reconciling outstanding holds.

With the private `bills.csv`, `payments.csv` and `provider_calendar.csv`
in `data/`, run `uv run pytest -q -s tests/replay_pricing.py` to
compare each successful Clara cobrança settlement to the registry formula.
The replay uses a disposable database and prints aggregate differences only.

For failure testing, run this on a disposable database before reviewing
the sample draft:

```sql
INSERT INTO mock_quote_failures VALUES ('clara-demo', 'bill-1', 'REGISTRY_TIMEOUT');
```

After the timeout, remove the fault and select **Review** again:

```sql
DELETE FROM mock_quote_failures WHERE company_id = 'clara-demo' AND bill_id = 'bill-1';
```

Other responses are `PROVIDER_INTERNAL_ERROR`, `EXPIRED_OR_CANCELED_BOLETO`,
`INVALID_PAYEE_DATA`, `AMOUNT_CHANGED` and `ALREADY_PAID_ELSEWHERE`.
The last records a permanent external settlement, not a Clara payment.
Removing that fault does not make the boleto payable again.

## Rehearse a single boleto approval

Use the sample XML on a fresh workspace. The default policy is **Require
1 Unique Approver** (`one_approver`). Sign out between roles or use separate
browser profiles.

1. As **Operator**, review the quote and choose **Continue to confirmation**.
   Check the locked payee, amount and settlement date. Enter the five-digit
   mock code shown in the dialog and choose **Confirm**. The payment moves
   to **Pending Approval**.
2. As the designated **Approver**, open the payee in **Pending Approval**.
   Check the request, choose **Approve and Pay** and confirm with your own
   fresh code. Only the designated approver can decide; the requester
   cannot self-approve, and an admin cannot approve on someone else's behalf.
   To reject instead, select a **Rejection reason** and choose **Reject**.
   Rejection needs no code and ends that request.
3. Check **Overview**. With default flags, final confirmation leaves **Pay Now** payments
   **Authorized · paused** and scheduled payments **Scheduled**. Neither
   reserves funds, creates a payment attempt or dispatches money.

Both `ap_payment_execution_enabled` flags default to off. Enabling them does
not send a previously paused payment. Cancel and submit a fresh request instead.
To rehearse scheduling, enable both scheduling flags in the disposable
database before review and keep them on through final confirmation:

```sql
UPDATE global_flags SET ap_scheduled_payments_enabled = true;
UPDATE companies SET ap_scheduled_payments_enabled = true WHERE company_id = 'clara-demo';
```

### Run scheduled payments

In a disposable workspace enable both scheduling flags above and both
execution flags below before review. Choose **Schedule Date** on a single
payment, or a future **Payment date** in Weekly Payment Run. Check the
effective business date before confirming. Approval reserves nothing.

Run `uv run python -m payables schedule` once per minute with your local
scheduler. The command uses the provider calendar and São Paulo time.
It releases due payments during the **08:00** minute and only retries an
explicit `PROVIDER_INTERNAL_ERROR` from that send during the **12:00**
minute on the same business date. The retry has a new key and hold, uses
the same authorization only for unchanged terms, and never pays a successful
sibling again. Timeouts need **Check status** or `recover`, not a resend.

Switching off either permission pauses pending schedules and future retries,
including retries of accepted sends that have not yet resolved. A request
submitted with execution off stays paused even after approval. Turning flags
back on does not authorize catch-up payments. The requester can cancel and
submit a new review. Canceling a noon retry does not release funds again.

### Simulate Pay Now

On a **disposable** demo database only, enable both flags before requesting
a confirmation code. These flags enable **both** individual and weekly
immediate payments in the local mock. They do not enable scheduling or Pix.

```sql
BEGIN;
UPDATE global_flags SET ap_payment_execution_enabled = true;
UPDATE companies SET ap_payment_execution_enabled = true WHERE company_id = 'clara-demo';
COMMIT;
```

To stop all new sends, switch off the global flag alone. If changing both
flags in one transaction, always update `global_flags` before `companies`.

Follow the approval steps above. The last confirmation reserves the exact
reviewed total. Open the payee in **Overview** for the result and check
**Digital Account** for the hold and matching debit or release. A second
confirmation of the same request never sends again. A changed price or
settlement date requires a fresh review and authorization.

To simulate a lost response, set a fault **before** paying the sample XML:

```sql
INSERT INTO mock_payment_outcomes VALUES ('clara-demo', 'bill-1', 'REGISTRY_TIMEOUT');
```

The hold stays in place while **Processing**. Turn off the master switch to
stop new payments. A late confirmation still resolves the original attempt:

```sql
UPDATE global_flags SET ap_payment_execution_enabled = false;
INSERT INTO mock_payment_updates (idempotency_key, outcome)
SELECT idempotency_key, 'PAID' FROM payments
WHERE company_id = 'clara-demo' AND bill_id = 'bill-1' AND status = 'PROCESSING';
```

Open the payee and choose **Check status**. This checks the original key,
never resends. To simulate a reversal, repeat the insert with `REVERSED`
for the `PAID` payment and check again. An interrupted handoff with no
registry acceptance can be closed after its 30-second lease expires.

Other per-boleto responses are `PROCESSING`, `AMBIGUOUS_PROVIDER_ERROR`
(both unresolved), `PROVIDER_INTERNAL_ERROR` (definitive refusal),
`EXPIRED_OR_CANCELED_BOLETO`, `INVALID_PAYEE_DATA`, `AMOUNT_CHANGED` and
`ALREADY_PAID_ELSEWHERE`. Remove the fault before a fresh attempt. Changing
the fixture never changes an accepted payment. A payment at another bank,
a debit or a reversal permanently blocks reuse of that boleto.

### Change policy or retry a request

As **Admin**, open the **Approval settings** gear in Payments. Choose
**Automatic Approval (None)** (`none`) and **Save** to make the operator's
code the final confirmation. To restore manual approval, choose **Require
1 Unique Approver**, select an active approver and save. Changes apply to
new submissions only. **Approval history** records changes and reassignments.

To try a different policy on the same boleto, the requesting **Operator**
can open an unreserved pending, authorized or scheduled payment and choose
**Cancel payment**. After cancellation or rejection, capture the boleto
again, review a fresh quote and submit with a new code.

Each code is valid for 120 seconds for one user, action, payment and set of
terms. **Back and Edit**, closing the dialog, changes to terms or membership,
and reassignment invalidate the code. Three wrong attempts lock confirmation
for that payment for 15 minutes. Requesting another code does not clear
failures. To unlock early, use **Admin → Approval settings → Locked payments
→ Reset code lock**, then request a fresh code as the person confirming.

### Try a pending reassignment

The seed has only one approver. For this exercise only, add a backup in a
**disposable demo database** using the existing demo password hash:

```sql
INSERT INTO users (company_id, user_id, email, role, password_hash)
SELECT company_id, 'demo-004', 'backup@clara.test', 'approver', password_hash
FROM users
WHERE company_id = 'clara-demo' AND email = 'approver@clara.test';
```

With a request pending, sign in as **Admin**, open the payee in **Pending
Approval**, select the backup under **New approver** and choose **Reassign**.
This changes only that request and invalidates the previous approver's code.
At login select **Approver**, replace the email with `backup@clara.test` and
keep the demo password. Open the request and approve or reject it.

## Optional dashboard sample

A normal `init` creates no payments. For an optional, populated example, use
a fresh, disposable demo database initialized as above and run:

```sh
psql -X -v ON_ERROR_STOP=1 -d "$DATABASE_URL" -f fixtures/dashboard.sql
```

This adds seven synthetic payments, including one unsent reservation for
R$ 102,10 against R$ 200,00 of funding. Both views show R$ 97,90 available.
Execution stays disabled. Do not load this example into a working database.
The sample's pending requests predate quote capture. They can be rejected
or canceled, but cannot be approved without an original reviewed quote.
To approve one, cancel it as the requester and submit a fresh review.

Payments views record `ap_dashboard_viewed` locally. For daily balance
snapshots, schedule `uv run python -m payables snapshot` from this directory
with `DATABASE_URL` set, once per minute or at 23:59 in `America/Sao_Paulo`.
It records at most one `ap_account_balance_snapshot` per local day using
entries and hold resolutions through the captured timestamp. Outside that
minute or on a repeat run it reports `Snapshot skipped.` The web server
installs no timer.

## Recover an older workspace

If `init` reports missing objects in `public`, stop the service and back up the
database first. Use this repair only if `public.schema_migrations` records
exactly migrations 001–003 and the workspace tables are in the schema named
after the original PostgreSQL role. Connect as that role to the same local
database using `DATABASE_URL`, then run:

```sh
psql -X -v ON_ERROR_STOP=1 -d "$DATABASE_URL" -f scripts/recover-legacy-workspace.sql &&
    uv run python -m payables init
```

The script moves the workspace tables and `reject_mutation()` to `public` in
one transaction, leaving `history` and migration records untouched. If an
object is missing or conflicts, the move rolls back. Stop there and inspect
the schemas before retrying; do not clear the migration records.

## Import history (optional)

After `init`, run `uv run python -m payables import-history DIRECTORY` with
`DATABASE_URL` still set. Replace `DIRECTORY` with the folder containing
`companies.csv`, `invoices.csv`, `installments.csv`, `bills.csv`, `payments.csv`,
`provider_calendar.csv` and `requests.csv`. See [the column contract](payables/history.py)
for headers. Use integer BRL centavos for money fields (`100` means R$ 1,00).

Include all parent records in the same seven-file import. Exact matches to stored
records count as accepted. Missing, rejected or conflicting parents put their
descendants in quarantine without changing previously stored data.
An embedded NUL byte aborts the whole snapshot: PostgreSQL cannot store it in
text or quarantine JSON. Correct the source file before retrying.

The importer keeps read-only snapshots separate from the workspace, quarantines
invalid rows such as unknown enum values, and reports row counts and centavos
for reconciliation. Imports grant no login access and create no operational
payments. Never commit real credentials or pilot data.

### Internal pilot reporting

Use a **fresh, dedicated** local database for each read-only snapshot. Never
point the customer demo at it. `import-history` also accepts the provided
seven-file BRL layout. Naive times in that layout are Brasília local time;
the provisional `*_at_sp` format still requires an offset. Reconcile the
reported accepted and quarantined rows and centavos before using the figures.

```sh
uv run python -m payables init
uv run python -m payables import-history data --through 2026-10-31
uv run python -m payables pilot-report --through 2026-10-31 --html > /tmp/clara-pilot.html
```

Only declare `--through` on import if the source covers all 90 days ending
on that completed São Paulo day. Omitting it allows inspection but not
measurement. Reports require the same end date, a clean seven-file import
and matching stored row counts. Use a fresh database for a new snapshot.

Open the offline HTML locally or omit `--html` for JSON. Share follows bills due in that
window, with external settlements only in the denominator. Activity and
principal TPV follow settlement dates. `settled_tpv_brl` uses original principal
as defined by the [measurement contract](artifacts/current-mvp/instrumentation-spec.md#pilot-economics);
`gross_settled_volume_brl` uses the actual amount paid including charges.
Current outcomes reflect the loaded snapshot,
not a reconstruction of an earlier export. No raw requests or identifiers
belong in a report. Never commit pilot files, reports or supplemental inputs.

`INSUFFICIENT_DATA` means the input is missing, ambiguous or incomplete,
not zero. Do not infer Pix eligibility from payment history or an operational
flag. The read-only report needs 40 companies and no quarantine. Request
themes are non-exclusive keyword matches, not verified customer intent.

**Historical payment safety** compares the bill-ID metric with a second
view that counts a validated cobrança code once per company. It converts
44-digit barcodes only inside this comparison, checks the 47-digit line,
and withholds the comparison on conflicting payee, installment, amount or
due date. Other rails and unverified codes keep their original bill IDs.
Repeated `PAID` records are investigation leads, not proof of duplicate
ledger debits. No history row can trip the demo kill switch or authorize
a payment. Live capture still requires a valid 47-digit line.

Pass `--evidence path.json` only for independently verified, complete inputs
for that same snapshot. Supply only the sections available. Use integer
centavos and basis points, ISO dates and offset timestamps. Arrays use
`company_id` on each row:

- `entitlements`: `date` and boolean `enabled` for historical Pix on each due date.
- `events`: supply `event_id`, `company_id`, `occurred_at_sp`, `event_name`,
  `batch_id` for members, and [event properties](artifacts/current-mvp/instrumentation-spec.md#event-taxonomy)
  in `payload`. Supply complete histories, including starts before the window.
  `cancellations` records `payment_id` and `canceled_at_sp` before approval.
  Use verified records only: duplicate IDs must agree, even outside the period.
  Missing provider hours block turnaround, never replaced by the boleto cutoff.
  Only `one_approver` requests measure turnaround. A historical `two_approvers`
  submission can count towards conversion without authorizing that policy here.
  A submitted draft uses its bill source. Until submission the breakdown uses
  `upload` if a file was uploaded, otherwise `unselected`, even after a quote.
- `ledger`: `entry_id`, `payment_id` (null for funding), `entry_type`,
  `created_at_sp`, `amount_centavos`, including opening funding. `snapshots`:
  daily 23:59 `at_sp`, `posted_centavos`, `active_holds_centavos`,
  `available_centavos`, `prefund_centavos` attributable to payables.
- `costs`: one `cost_event_id`, `component`, `source_ref`, `incurred_at_sp`
  and `amount_centavos` per charge, including unsuccessful work. Include
  `attribution_bps`, `annual_spread_bps`, `recurring_centavos` and
  `build_centavos` at the top level for measured contributions. Do not
  substitute the [illustrative scenarios](artifacts/current-mvp/pnl-model.md).

In the **separate demo database**, run `uv run python -m payables publish`
until no events remain. Then use `pilot-report --through YYYY-MM-DD --workspace`
to inspect only the demo's draft funnel and approvals. Repeat publication after
interruption; delivery does not initiate payments. Missing deliveries or
quarantined events block the view. This is not evidence of pilot adoption.

## Payment safety and rollback

Before upgrading a populated workspace to migration 030, stop all writers,
reconcile in-flight payments and back up the database and original provider
calendar. `init` restores decision evidence only if the original calendar
version matches every consulted day. If it cannot verify the historical
calendar, it aborts the upgrade. Restore the exact original calendar from
backup and retry. If versions conflict or evidence is absent (including an
old missing-calendar refusal), preserve the old workspace and its logs for
reconciliation and initialize a **separate, empty demo database**. Do not
copy payment instructions, edit audit history or reset migration records.
Later calendar edits never re-score prior decisions.

In the local rehearsal database, start **two separate supervised processes**
before enabling any payment path. Both read committed sources, not analytics.
Run recovery separately even when execution is paused.

```sh
uv run python -m payables safety evaluate --continuous
uv run python -m payables safety watch --continuous
```

Each pass repeats after 15 seconds. Without `--continuous` each command runs
once. Route the watchdog's `paged: true` output and any process failure to
Payments on-call. A page is recorded in `safety_actions`; the demo does not
send notifications to an external service. A one-shot page or missed deadline
exits 1. Inspect **Admin → Payments → Payment safety** or run
`uv run python -m payables safety status`. Supply `--sla-seconds` only if the
provider has verified a timeout SLA. An unknown result keeps its hold.

The evaluator disables the global master for a safety breach or fewer than
90% successful first attempts among at least 20 resolved in a rolling hour.
A reversal removes a success, not a dispatch. The watchdog checks for an
unhandled breach, missing heartbeat, stalled source progress including
expiries, unreadable evidence or missing switch verification. A stalled
evaluator does not hold the master lock while scanning evidence. An intervening
stop or restart invalidates its snapshot. Fault cases must be assigned to
`safety_faults` before submitting the bill; they remain in safety checks.

If automation fails, use the independent switch immediately. It prompts for
the local admin password, never a payment code.

```sh
uv run python -m payables safety stop --email admin@clara.test
uv run python -m payables recover
```

Verify the master and every execution gate within **300 seconds of the
original breach**, not the alert. The controller and admin panel report only
when the committed master was verified off. That read-back does not prove
end-to-end denial. Each disposable drill runs real batch, member, individual,
schedule and retry operations, checks their persisted denials and uses the
last confirmation to score the deadline. The two scheduler probes use
independent provider clocks at 08:00 and 12:00; the incident clock measures
when each result was verified. Never probe with real payments.
Repeat recovery to reconcile late results and drain remaining
work. Do not resend, undo paid items, or release unknown holds.

After a recorded stop, direct master re-enablement is blocked. Require a
cleared trigger, complete evidence, terminal attempts, successful regressions,
and distinct Product and Engineering sign-off references. Admin attests to
the external sign-offs; this demo cannot authenticate external approvals.
Never restart to clear a safety incident that still has unresolved evidence.

```sh
uv run python -m payables safety restart --email admin@clara.test \
  --product "$PRODUCT_SIGNOFF" --engineering "$ENGINEERING_SIGNOFF" --regressions-passed
```

For a non-rate incident, investigate each finding and resolve its cause.
Run `safety status` and check the active incident. After remediation review,
add `--remediation "$FIX_REFERENCE" --clearance "$CLEARANCE_DIGEST"` to the
restart command, using the current `clearance_digest`. A new finding invalidates
the digest. The restart records the exact evidence covered by the references;
a new breach of the same kind still stops execution. No reference can waive a
ledger difference, an active rate breach, unresolved work or missing evidence.

A restart does not resume paused schedules or authorize promotion.

## Qualify the demo (Stage 0)

Keep all flags off in the rehearsal workspace. Run `./scripts/verify.sh --full`
against disposable databases and attach the successful Application CI run
for the exact commit. The [four design contracts](docs/engineering/current-mvp-design.md#pre-implementation-verification-matrix)
have separate evidence:

| Contract | Evidence in `tests/` |
| --- | --- |
| State and authorization | `test_auth.py`, `test_authorization*.py`, `batches/test_approval.py`, `batches/test_reversal.py` |
| Transactions and concurrency | `test_capture.py`, `test_execution_guards.py`, `batches/test_atomicity.py`, `batches/test_schedule.py` |
| Ownership and recovery | `test_execution.py`, `batches/test_interruptions.py`, `batches/test_sweep*.py`, `batches/test_outcomes.py` |
| Evidence and stops | `test_publisher.py`, `test_safety*.py`, `test_calendar_upgrade.py`, `batches/test_rollback_matrix.py` |

The defaults-off Playwright checks in `e2e/test_payments.py` and
`e2e/test_batches.py` cover the three roles, invalid rails, a wrong code,
overdue charges and a cutoff rollover without sending. Enabled tests and
the 42 rollback cases run separately. They do not enable the workspace or
replace the Stage 2 drills.

**Hold promotion without moderated results and Engineering Lead sign-off.**
Product Design observes eight operators and four approvers with execution
off. Ask each to identify the overdue total, check the rolled settlement
date, use the correct confirmation code and explain a rejected utility bill.
Score the whole journey once per participant. Any wrong-date approval takes
precedence over all other outcomes. Keep the anonymized CSV outside the repo:

- Header: `participant,role,outcome`. Use unique aliases such as `p01` (p + two digits).
- `role`: `operator` or `approver`. `outcome`: `wrong_date`, `incomplete`,
  `assisted` or `unassisted` (all tasks correct without help).
- Run `uv run python scripts/qualify_usability.py /path/to/observations.csv`.
  Require at least 11 of 12 unassisted and zero wrong-date approvals. Missing,
  duplicate or invalid evidence blocks promotion. The calculator cannot verify
  who took part or whether the release was approved.

## Rehearse weekly releases (isolated fixtures)

Run these checks from the project root with the same prerequisites as
[Checks](#checks). They create disposable databases, never use the running
workspace and never move real money.

```sh
uv run pytest -q -s tests/batches/test_rehearsal*.py
uv run pytest -q tests/batches/test_{schedule,schedule_guards,outcomes,atomicity,retries,review_guards}.py tests/test_execution.py
```

The first command reports the 50- and 200-attempt samples in separate
workspaces, a cutoff replacement, three timed rollback drills and a 13-week
close. Each close uses a synthetic provider calendar, one company and
reconciled account snapshots. The seven read-only import fixtures are
independent of the operational ledger. The second command exercises separate
failures, contention, denied rails and the scheduled 08:00/12:00 handoff.
Pix is always denied, including when its historical flag is on.

Admin → Payments → Payment safety and `safety status` show both sample
thresholds for the current database. Use a fresh database for each stage.
`PASS` requires at least 95% paid on the exact first-attempt counts, complete
evidence and no failed guardrail. A cleared rate incident still disqualifies
that sample. `HOLD` means no promotion. `ROLLBACK`
identifies a safety or rolling-rate breach. These read-only checks never
switch flags. The drill timings use a controlled clock and simulated on-call
actions, not a real pager. Keep promotion on hold without the separate
[human and operational approvals](artifacts/current-mvp/launch-plan.md).

## AI session history

Open the [offline session index](docs/ai-sessions/index.html) locally in a
browser. It contains the public build dialogue and tool names in São Paulo
time, not tool arguments, results, hidden context or raw session files.

The reviewed conversation covers the web demo and all nine mobile PRs.
Jump to the [React Native proposal](docs/ai-sessions/2026-12-23T03-50-19-333Z_01a2a105-75c5-70c5-8a0f-508caad8b2f4.html#entry-411),
[final qualification results](docs/ai-sessions/2026-12-23T03-50-19-333Z_01a2a105-75c5-70c5-8a0f-508caad8b2f4.html#entry-494)
or [Xcode 27.3 Device Hub correction](docs/ai-sessions/2026-12-23T03-50-19-333Z_01a2a105-75c5-70c5-8a0f-508caad8b2f4.html#entry-499).
For current commands, see [Open Clara Demo on iOS or Android](#open-clara-demo-on-ios-or-android).

`./scripts/omp-export-sessions.sh` publishes only the primary conversations
listed in `scripts/public-sessions.txt`. Each line starts with a reviewed
filename without `.jsonl`. An optional `@messageID` ends the snapshot at
that message. Subsequent space-separated message IDs are exclusions. Messages
containing source records or direct pilot identifiers are excluded. Earlier
figures in the dialogue reflect work in progress; use the plan and appendix
above for the final assumptions. Do not list worker sessions.
A missing local source keeps its archived page
only if the sanitizer and selection are unchanged. Restore the original
source to regenerate an outdated page. Removing a name retires that page on
refresh. To withdraw the last page, empty the list and run
`./scripts/omp-export-sessions.sh --retire-all`. Move any old embedded viewer
files to private storage before exporting.

Messages with credential markers are withheld in full. Inspect the pages
before sharing: pattern-based redaction cannot recognize every sensitive
detail. Never commit `.omp-sessions/` or pilot data.

## Checks

The full suite includes Playwright against a disposable PostgreSQL database
and a loopback server. Install Google Chrome, then run
`uv run pytest -q tests/e2e` to exercise the browser journeys alone.

**Application checks** is one job on one runner. It runs the full suite on
pushes to `main`. On pull requests it selects steps from the entire PR,
including both sides of renames. Every selected step must pass. All PRs
keep financial and static checks, payment preflight and session archive
checks. The smoke step requires a separate report for preflight and for
each archive module. Backend runs include those cases in the main report.

- Documentation alone needs no mobile installation or browser suite.
- Web changes run backend and browser tests. Changes to the web-to-phone
  handoff also test the web export, without native builds or Jest.
- Mobile changes install dependencies once, then run type checking, iOS
  Jest, Android Jest and Expo in sequence. Expo builds all platforms before
  the companion tests. Mobile API changes also run the backend.
- Shared code, SQL, CI, unknown paths or an unreadable diff run everything.

The required **HeadGate tests** job runs the suite selection and execution
regressions on every PR, independently of the application suites selected.

To run the application suite locally, put Node.js and the PostgreSQL 16
server and client binaries on `PATH`, then run:

```sh
uv sync --locked --python 3.12
./scripts/verify.sh --changed
./scripts/verify.sh --full
```

- **During development**, `--changed` scans local changes for financial
  invariants and runs the `preflight` payment tests, even on a clean checkout.
  Also run the tests for the specific feature you changed.
- **Before review**, `--full` scans all tracked application code and runs
  every application test. CI rejects missing or empty pytest reports and
  skipped tests for every pytest invocation. Optional `test:e2e` scripts
  and `scripts/verify-e2e.sh` run only in full validation, not in reduced CI.

Both modes run Ruff and JavaScript syntax checks. Tests run with a UTC host
to expose accidental use of local time instead of `America/Sao_Paulo`.
They create a temporary PostgreSQL cluster with a private Unix socket.
No running database, `DATABASE_URL` or credentials are needed.

Before merging, check **Application checks**, **HeadGate tests** and
`headgate/gate` separately. Passing application tests does not authorize
payment execution or replace [Stage 0 qualification](artifacts/current-mvp/launch-plan.md).