# Clara saw the bills but missed the payments.

## Decision Needed

**R$ 4.11M elsewhere.** DDA showed all 1,080 boletos beforehand. No Clara attempts.

**North Star:** Clara Conta’s share of unique standard boleto principal due.

| Baseline | Week 6 · weekly | Day 90 · weekly | 90-day cumulative |
| --- | --- | --- | --- |
| 25.16% | 42–45% | 46–49% | 38–41% |

**R$ 1.47M / R$ 5.83M due.** File users: 9.47%; others: 47.55%. Both ~75% first-attempt success.

**Decision: Launch weekly multi-date DDA runs.** **R$ 0 for 90 days** across 40 firms, including four with dual approval.

## Context & Evidence

**1 · [Workflow](../current-mvp/opportunity-assessment.md#ranked-hypotheses).** File or dual-approval firms paid R$ 3.04M elsewhere. Core: multiple dates in 92/93 multi-bill weeks. Shares: 4.63% DDA-only, 0.85% dual-approval. No attempts on 59 matured unlinked DDAs (R$ 206k; 78 across all dates). 5/6 bills ≥R$ 50k went elsewhere.

**2 · [Liquidity](../current-mvp/opportunity-assessment.md#ranked-hypotheses).** Non-file, ≤1 approver: 48.23%. Funding constraint?

**3 · [Retention](../current-mvp/opportunity-assessment.md#ranked-hypotheses).** Cutoffs and underpayments: 103/111 first-attempt failures. Median settlement: 25.7h for 108 recoveries versus 7.2h for first-attempt successes.

## Recommendation & Reversibility

**[P0 · Weeks 1–2](../current-mvp/launch-plan.md#production-pilot).** Day 14 stretch: 3 → 10 → 40 firms. Stage one: ~19 days at top-three pace. Merge 518 44/47-digit pairs. Exclude external settlements via CIP. Flag NF-e matches. Past provider cutoff, requote for next business day. Missing calendar: hold. Replay: 452/452, R$ 0.00 delta.

**[Gates](../current-mvp/instrumentation-spec.md#input-leading-metrics):** ≥20 eligible first dispatches per stage, all resolved, ≥95.0% settled, zero duplicate payouts, R$ 0.00 ledger drift. Record CIP/Núclea sacado eletrônico opt-in per CNPJ before DDA access. **Week 1 dry-runs:** 6–8 Core firms.

**Weeks 3–5:** Disjoint after P0; seven P0-only firms.

| Test · paid elsewhere | Release | Promotion gate |
| --- | --- | --- |
| **Core · R$ 2.29M**<br>10 mid-market/enterprise file users, no approver | Set dates. Submit once. OTP per signer. Edits: synchronous CIP re-quote and re-consent. | ≥50% of active firms settle multi-date runs in ≥2 weeks. <20% require CNAB. |
| **Liquidity · R$ 1.07M**<br>19 non-file, ≤1 approver | Check cash at approval and D−1. Offer Pix QR top-ups. | Pix closes ≥35% of gaps by cutoff (inclusive). |
| **Governance · R$ 471k**<br>4 dual-approval firms | Two non-maker approvers. Optional CFO tier ≥R$ 50k here only. | Median ≤8 business hours. [On-time approvals must outnumber misses](../current-mvp/instrumentation-spec.md#input-leading-metrics). Zero bypasses. |

**[Week 6 expansion](../current-mvp/launch-plan.md#production-pilot):** Core and Liquidity each require adoption, safety and recurring supplier switching at positive measured incremental unit contribution.

**ONE-WAY DOOR:** Settlement is final. Auto-stop sends within five minutes. Timeout: hold funds, poll original keys, never resend.

## Options & Trade-Offs

- **[Pro Preview](../current-mvp/prd.md#pro-preview-and-ga-pricing):** Week 6 if Governance passes: disclose GA terms before opt-in. Track reuse and funding intent, not sales.
- **[Core stays free](../current-mvp/pnl-model.md#revenue--value-drivers).** At GA, Pro bundles multi-level approvals and automated NF-e and receipt accounting exports. Charge R$ 390/month only with fresh consent. Waive while monthly average Clara Conta balance ≥R$ 100k or Clara Corporate Card spend remains active.

**[Pilot](../current-mvp/pnl-model.md#unit-economics--breakeven):** R$ 2.45 COGS, 8% net/360. Break-even: Core 2.20 days, overall 2.90. Core: −R$ 1.34 at one day; R$ 5.35–14.26 over 7–15 days (69–85% margin).

**[Scale](../clara-payables-pilot-analysis.md#17-how-much-volume-could-we-realistically-move):** Shifting 40%/30%/10% of Core/Liquidity/Governance external spend implies 47.2% share (+R$ 1.29M/quarter, ~338 boletos). At GA, 18 paying Pro subscribers or 10 incremental R$ 100k balances cover R$ 20k quarterly OpEx before servicing.

**[Defer](../current-mvp/opportunity-assessment.md#go-to-market-strategy):** CNAB import, auto-approval, utilities, supplier Pix and Open Finance.

## Open Risks & Next Steps

**Controls:** Batch OTP. Indirect CIP/SILOC clearing via a liquidating bank (e.g., BTG Pactual). BCB IP e-money safeguards: prefund holds, no intraday overdraft. PLD/FT: match payee CNPJ to NF-e issuer.

**Blind spots:** Daily balances, net CDI spread, clearing tariffs. Did Clara reverse 9 repeat PAID entries (R$ 102.6k)? Why do 363 matured NF-e installments lack bills?

**Reconcile:** Cross-bank duplicate complaints, 11 scheduled AFTER_CUTOFF rejections, and 129 historical utilities.

Aug–Oct 2026 · R$ 2.76M settled. MVP: 33 merged PRs · 31,071 LOC (app, SQL, tests). Illustrative economics.

*Decided: 2026-12-26*
