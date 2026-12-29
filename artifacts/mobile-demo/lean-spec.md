# Mobile demo: approve a weekly run from a phone

## Summary

**Demo only.** An operator submits one weekly run on the web. A different person approves it on iOS or Android. Both see the same result for each boleto.

Use one synthetic Atlas Comércio workspace, one simulated ledger and the existing mock registry. The [engineering contract](../../docs/engineering/mobile-demo.md) describes the local client and API. See [build and qualification](../../README.md#build-and-qualify-the-mobile-demo) for the simulator journeys.

This addition changes no [Current MVP requirements](../current-mvp/prd.md#requirements), pilot population, experiments, timeline, targets, pricing or financial assumptions. Never count rehearsals as pilot evidence.

## User Problem

A presenter can switch browser sessions today. That does not demonstrate a native approver leaving the app during confirmation and returning to a trustworthy result. Start with that handoff, before rebuilding payment entry on mobile.

## Requirements

### First demonstration: one decision for the whole batch

1. **Web · Operator.** Under `one_approver`, review the week's eligible boletos for one payment date. Submit with the operator's own five-digit code. No funds move yet.
2. **Phone · Approver.** Sign in separately. Open **Tasks** and refresh. Show one pending request per batch, not one approval per boleto. Show requester, count, effective date and total in the list.
3. **Review.** Open the request. Show the designated approver, requested and effective dates, submitted terms and total. List each supplier, document, printed due date, principal, fine, interest and amount. Never let the approver edit the selection or price.
4. **Decide.** Pin **Reject** and **Approve batch** below the scrollable details. Rejection requires a reason and ends the request without a debit. Approval opens a separate confirmation for the designated signer. **Use mock code** fills the challenge; only **Confirm** submits it. No swipe to pay.
5. **Both clients.** Refresh the same batch. Show its approved total, paid amount before reversals and individual outcomes. Explain refusals. Keep unresolved items visible after the task leaves the inbox. Open **Payments** to recover the result after restarting.

### Screen map for the companion

Use English labels and role-specific bottom tabs. Keep profile and sign-out outside the tabs. Mark all screens **Demo · Simulated funds**.

| Destination | Who sees it | Behavior |
| --- | --- | --- |
| Sign in | All | Select a demo role to prefill local credentials. Sign in explicitly. Never switch identity inside a pending decision. |
| Home | All | Mask available and posted balances and active holds by default. Reveal amounts and inspect transaction history. Only operators can **Fund account** with a simulated R$ 200–500 credit. Funding does not change the daily limit. |
| Payments | All | Search by supplier or document. Filter by status and due date. Open a payment or its parent batch. Show pending work, scheduled dates, results and reversals. Keep admin access read-only. |
| New Payment | Operator, from Payments | Type a 47-digit cobrança line, scan or enter a 44-digit barcode, choose a supported sample file or use **Auto-fill**. Save or cancel a draft. Review a dated quote before confirming **Pay now** or **Schedule**. |
| Weekly Run | Operator | Select a São Paulo week, inspect exclusions and choose eligible bills. Review one target date, every updated amount and the total. **Auto-ingest** on Payments adds 5–10 current-week drafts without submitting them. |
| Tasks | Approver | List assigned requests only. Apply the same review and separate confirmation to single payments. Use **Approve and Pay** for an immediate single payment. Describe scheduled release separately. |

Under `none`, the operator still confirms. Do not create an approval task. Keep policy settings, reassignment, lock resets, safety controls and the Finance export on web.

### What the public screens establish

| Reference | Observed pattern | Demo decision |
| --- | --- | --- |
| [iPhone, 3.14.0](https://apps.apple.com/br/app/clara-cart%C3%A3o-e-conta-pj/id1538820373) and [Google Play Brazil](https://play.google.com/store/apps/details?id=cc.clara.claracard&gl=BR&hl=pt_BR), December 2026 | Both describe approving and rejecting Clara Conta boletos in **Tarefas**. | Call the inbox **Tasks**. Do not infer that an approval undo can recall a settled payment. |
| [iOS sign-in](https://is1-ssl.mzstatic.com/image/thumb/PurpleSource221/v4/e5/1c/d2/e51cd2b1-7bca-8043-bdf1-759e92f9a075/9.jpg/320x480bb.jpg) and [Android sign-in](https://play-lh.googleusercontent.com/9FI8Tkahk2VVvwejtxHAgBZ73R-vkbmk6PKp1pC19L_6q23hGK0CSJMXDXMbmen6OhDfqNRKNrkgKS4H9N4i=w526-h900) | Stacked credentials and a blue primary action below sign-in providers. | Keep the form layout. Replace external sign-in choices with demo roles. |
| [Clara mobile guide](https://ajuda.clara.com/hc/pt-br/articles/54098820652691-Como-aprovar-ou-rejeitar-despesas-pelo-aplicativo-da-Clara) and [screen sequence](https://ajuda.clara.com/hc/article_attachments/54098820641683) | The **expense** flow groups tasks by date, opens details and fixes decision buttons at the bottom. | Adapt that hierarchy, not its expense permissions or swipe gesture. |
| [Payment review on web](https://ajuda.clara.com/hc/pt-br/articles/41962561308947-Como-aprovo-ou-reviso-pagamentos-na-Clara) | Review beneficiary, amount and approvers before deciding. | Use a full-screen detail instead of a desktop drawer. |

Use the [web palette and spacing](../../payables/static/tokens.css) with native text scaling and date pickers. Keep the total and action labels accessible above the keyboard. Announce status changes in text. Distinguish loading, no pending tasks, stale data and unavailable service.

## Edge Cases

- Refill an existing form without changing a chosen payment date. With no selection, use the provider's suggested date in Schedule mode only.
- Block Pix, TED, utilities and invalid codes. Never replace an unavailable quote with the face amount. Explain missing calendar evidence.
- Recheck terms, signer, cutoff, available funds and limits on the server. Require a new review and authorization for changed terms, even at equal totals. Never authorize from a cached screen.
- On interrupted confirmation, show **Checking status**, not **Failed**. If offline, show **Status unknown**. Reconnect and read the original request before offering any action. Never queue or resend payments offline.
- On partial failure, preserve paid items. Keep unknown items on hold. Only the original operator can open a fresh review for eligible definitive failures.

## Success & Guardrail Metrics

These are **local acceptance checks**, not new product KPIs. Repeat each case on both platforms with fresh fixtures. Use the [web regression](../../tests/e2e/test_batches.py) as the comparison.

At noon on 24 December 2026 in `America/Sao_Paulo`, use the [two seeded bills](../../payables/seed.py), one approver and both execution flags enabled. Start with R$ 200,00 available and no holds. Papelaria costs R$ 100,01 plus R$ 2,00 fine and R$ 0,09 interest. Embalagens costs R$ 97,90.

| Case | Required evidence after refresh |
| --- | --- |
| Confirm successfully, lose the response, reopen | One `SETTLED` batch. Exactly two debits: 10,210 and 9,790 centavos. Zero balance and zero holds. No second send for either bill. |
| Reject before release | Both items `REJECTED`. No holds or debits. R$ 200,00 available. |
| Papelaria times out, Embalagens settles | `PROCESSING`. R$ 102,10 posted and held; R$ 0,00 available. A later paid response on the original key completes the first case without resending. |
| Registry definitively refuses Papelaria at dispatch | `PARTIALLY_SETTLED`. Release R$ 102,10 only. Keep the single R$ 97,90 debit. |
| Old code after reassignment, expiry or term change | Deny the stale confirmation. Record the denial without a new hold, debit or send. |

## Rollout & Flag Plan

No customer rollout. `MOBILE_DEMO_ENABLED` defaults off. Enable it only for the isolated demo. Keep execution and scheduling permissions independent. Disable the adapter to return to web. This does not cancel scheduled work, reverse debits or stop recovery.

## Non-Goals

No real money, new payment rails, multi-date batches, new approval tiers, store distribution, push delivery or biometric authorization. No changes to historical records, production commitments or the 90-day plan.

## Assumptions & Evidence Gaps

- ASSUMPTION: Test iOS Simulator and Android Emulator separately. Each shares the local web backend.
- EVIDENCE GAP: Public materials do not establish the exact native weekly approval screen. Its grouping and confirmation sequence are demo design choices.
- EVIDENCE GAP: Simulator tests do not establish physical camera performance. Historical mobile use does not establish incremental adoption or return.

*Last Updated: 2026-12-28*
