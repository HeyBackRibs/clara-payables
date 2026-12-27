# Clara Payables — Pilot analysis

**My conclusion: Clara has an adoption problem at the workflow level, not primarily at the payment level.**

Customers are using Clara. They are successfully paying suppliers through it. But when it comes to managing their accounts payable operation as a whole, most of the money still goes through their existing bank.

**Other banks settled 1,080 standard boletos worth R$ 4,109,328.16 that fell due in the pilot window.** All appeared in DDA before their due week. None had a prior Clara attempt, even after matching 44- and 47-digit copies.

Clara is losing those payments before execution begins.

There are also two significant financial safety problems hidden in the data that I would address before accelerating adoption.

## 1. Executive summary

| Finding | Result |
|---|---:|
| Pilot companies | 40 |
| Companies that paid through Clara | 40 |
| Companies that also paid elsewhere | 40 |
| Legacy all-instrument share by bill ID | 34.10% |
| Normalized wallet share, all instruments (diagnostic) | 37.17% |
| North Star: unique standard boleto share | 25.16% |
| Boleto principal paid elsewhere | R$ 4,109,328 |
| First-attempt boleto success | 75.11% |
| Eventual boleto success after retries | 99.33% |
| Potential duplicate payments | 9 |
| Value of those additional settlements | R$ 102,641 |
| Late charges paid through Clara | R$ 5,040 |

The most interesting findings, in order:

1. **Companies that use payment files at another bank explain 73% of external boleto volume.**
2. **The opportunity is concentrated.** Ten companies account for more than half of that external volume.
3. **DDA already provides visibility into the opportunity.** Clara knows about these obligations well before customers pay them elsewhere.
4. **Cutoff and updated-amount problems explain almost 93% of unsuccessful first boleto attempts.**
5. **Duplicate payment exposure is substantially larger than the observed late charges.**
6. **Customer requests and actual financial behavior tell different stories.**

---

## 2. Understanding the dataset

I analyzed all seven CSVs and reconciled their relationships independently.

| File | Records | What it represents |
|---|---:|---|
| `companies.csv` | 40 | Customer profiles and approval configurations |
| `invoices.csv` | 2,481 | Supplier invoices |
| `installments.csv` | 4,016 | Individual financial obligations |
| `bills.csv` | 4,130 | Payment instruments received |
| `payments.csv` | 2,148 | Payment attempts and observed external settlements |
| `provider_calendar.csv` | 153 | Business days and payment cutoffs |
| `requests.csv` | 90 | Sales and Customer Happiness feedback |

### Analysis methodology

The files cover August 1–October 31, 2026. Use August 3–October 31 inclusive for the 90-day payment and wallet measures, in São Paulo time. The two earlier days change neither total. The feedback analysis uses all 90 notes, including one before August 3.

**Why 1,080 rather than 1,083?** The export records 1,083 external settlements. Three settled during the pilot but had a printed due date of November 1. Include them in settlement activity, not in the 1,080 obligations due in the window or their R$ 4.11M principal.

I used:

- **Due dates** to measure wallet share.
- **Settlement dates** to measure actual payment activity.
- **Original principal** to compare obligations across banks.
- **Actual paid amounts** to measure payment volume and late charges.
- **Canonical boleto identities** to prevent counting the same obligation twice.
- São Paulo time and the supplied provider calendar.

This distinction matters considerably. Simply summing the CSV columns would produce misleading results.

### The underlying data is structurally consistent

All 2,481 invoices reconcile exactly to their installments.

| Financial layer | Total |
|---|---:|
| Invoice value | R$ 12,684,545.35 |
| Installment value | R$ 12,684,545.35 |
| Raw bill value | R$ 12,831,794.71 |
| Deduplicated bill value | R$ 11,189,918.60 |

I found no broken nonempty parent references, incorrect company associations, or discrepancies between linked installment amounts and bill principal.

However, there are significant **coverage and identity problems**, which I'll address below.

---

## 3. How much of the customer's wallet does Clara actually own?

There are several legitimate ways to calculate this, and they answer different questions.

| Measurement | Clara's share |
|---|---:|
| Legacy report: one bill per company and bill ID | 34.10% |
| Normalized diagnostic: all instruments | 37.17% |
| Unique obligations excluding utilities | 35.91% |
| North Star: unique standard boletos only | 25.16% |
| Standard boletos with an observed settlement | 26.32% |
| Actual recorded settlement volume across all rails | 40.10% |

**Use 25.16% as the North Star baseline: the share of unique standard boleto principal due that Clara Conta settles.**

The normalized views combine matching 44- and 47-digit boleto codes within each company. Keep 34.10% by bill ID and 37.17% after matching as all-instrument diagnostics. Neither measures Eligible-Rail Share; the files lack Pix eligibility history by due date.

### Breakdown by payment instrument

Considering normalized obligations due from August 3 through October 31:

| Instrument | Obligations | Principal due | Clara-paid principal | Clara share |
|---|---:|---:|---:|---:|
| Boleto | 1,598 | R$ 5,833,656 | R$ 1,467,578 | 25.16% |
| Pix | 338 | R$ 1,019,180 | R$ 993,618 | 97.49% |
| Utility | 129 | R$ 140,526 | R$ 138,217 | 98.36% |
| **Total** | **2,065** | **R$ 6,993,363** | **R$ 2,599,412** | **37.17%** |

:::warning An important observability bias

The boleto registry reveals external boleto payments. The dataset contains no equivalent external payment records for Pix or utilities.

We cannot conclude that Clara genuinely owns 97% of customers' Pix spending. We can only say that it settled 97% of the Pix principal visible in these files.

Boletos provide the strongest evidence for comparing Clara against other banks.
:::

### Where did the boleto money go?

| Outcome | Boletos | Principal | Share |
|---|---:|---:|---:|
| Paid through Clara | 437 | R$ 1,467,578 | 25.16% |
| Paid elsewhere | 1,080 | R$ 4,109,328 | 70.44% |
| No observed settlement | 81 | R$ 256,750 | 4.40% |

This is the central business opportunity.

**R$ 4.1 million in identifiable supplier payments was visible to Clara but executed elsewhere during the pilot.**

That is addressable payment volume, not guaranteed incremental volume or revenue.

---

## 4. The strongest predictor of adoption: payment files

This is, in my opinion, the most important finding in `companies.csv`.

Nineteen of the forty companies also pay by file at another bank.

Their behavior is dramatically different.

### Standard boleto performance

| Metric | Uses files elsewhere | Does not use files |
|---|---:|---:|
| Companies | 19 | 21 |
| Unique boletos due | 803 | 795 |
| Principal due | R$ 3,431,133 | R$ 2,402,524 |
| Paid through Clara | R$ 325,083 | R$ 1,142,495 |
| Paid elsewhere | R$ 3,002,909 | R$ 1,106,419 |
| Clara share by count | 8.22% | 46.67% |
| **Clara share by value** | **9.47%** | **47.55%** |
| Median company wallet share | 9.95% | 45.33% |

The two groups have almost exactly the same number of boleto obligations.

Yet customers who do not use payment files give Clara approximately **five times more wallet share**.

### Is this simply because larger companies use files?

No. The pattern persists within every company size.

| Company size | Uses files elsewhere | Does not use files |
|---|---:|---:|
| SMB | 19.88% | 38.66% |
| Mid-market | 9.24% | 46.26% |
| Enterprise | 9.23% | 49.42% |

It also persists when comparing companies with similar approval configurations.

| Approval rule | Uses files elsewhere | Does not use files |
|---|---:|---:|
| None | 10.25% | 49.13% |
| One approver | 15.76% | 43.37% |
| Two approvers | 0.41% | 5.99% |

The sample is small, particularly for two approvers, but the direction is remarkably consistent.

### The decisive comparison

What happens **after** those customers choose to attempt a boleto payment through Clara?

| First-attempt success | Rate |
|---|---:|
| Companies using files elsewhere | 74.63% |
| Companies not using files | 75.20% |

Almost identical. These rates compare the first recorded Clara attempt for each standard boleto, not only bills due during the window.

:::insight My interpretation

The file-paying cohort does not appear to be abandoning Clara because its payments fail more often.

It is choosing Clara much less frequently in the first place.

That distinction changes the product strategy. Improving payment reliability is necessary, but it is unlikely to recover most of the missing wallet share on its own.
:::

The dataset demonstrates an association, not causation. The file flag might also represent ERP integration, treasury policy, available balances, existing bank relationships or a more sophisticated finance operation.

We need to investigate those alternatives before concluding that importing CNAB files is the answer.

### Which firms make up Liquidity?

The 47.55% comparison covers all 21 non-file firms. For the Liquidity experiment, exclude the two with dual approval. That leaves **19 firms with zero or one approver** and 754 unique standard boletos due.

Clara settled **R$ 1,140,181.63 / R$ 2,363,937.27 = 48.23%** of their principal. Other banks settled R$ 1,071,616.11. The remaining R$ 152,139.53 has no observed settlement. The gap tells us how much went elsewhere, not whether those firms lacked cash at Clara.

---

## 5. Who should we target first?

I would not start by rolling a new feature out equally to all 40 companies.

### The highest-potential initial cohort

Select companies that:

- Already pay by file at another bank.
- Are mid-market or enterprise.
- Have no configured approval requirement.

That gives us **10 companies**.

| Metric | Initial target cohort |
|---|---:|
| Unique boletos due | 521 |
| Total principal | R$ 2,634,546 |
| Clara-paid principal | R$ 270,499 |
| External principal | R$ 2,291,605 |
| Current Clara share | 10.27% |
| Share of all external boleto volume | 55.77% |

This group represents just 25% of the pilot customers but more than half the external boleto opportunity.

The eight comparable companies that do not use payment files give Clara 49.00% of their boleto value.

That is a particularly interesting comparison because it removes some of the complexity associated with company size and approval rules.

### Why not just target the largest companies?

Enterprise customers are certainly important.

| Size | Companies | Boleto principal due | Clara share | Paid elsewhere |
|---|---:|---:|---:|---:|
| SMB | 15 | R$ 236,927 | 32.50% | R$ 146,551 |
| Mid-market | 17 | R$ 1,866,344 | 26.65% | R$ 1,281,122 |
| Enterprise | 8 | R$ 3,730,385 | 23.94% | R$ 2,681,655 |

But size alone is a considerably weaker differentiator than payment-file usage.

There is also concentration risk: the three largest external payers in the proposed ten-company group account for 61.58% of its external value.

I would measure both aggregate TPV and individual-company improvements, so that one large customer cannot make a weak pilot look successful.

---

## 6. Does the data support weekly batch payments?

**Strongly — but with an important qualification.**

I grouped externally paid boletos by company and printed due week.

| Weekly opportunity | All companies | File-paying companies | Initial 10 |
|---|---:|---:|---:|
| External boletos | 1,080 | 702 | 457 |
| Boletos in weeks with multiple obligations | 976 | 671 | 449 |
| Percentage that could be grouped | 90.37% | 95.58% | 98.25% |
| Value in those groups | R$ 3,886,749 | R$ 2,965,250 | R$ 2,277,775 |
| Potential multi-item weekly runs | 253 | 153 | 93 |

Every externally paid boleto was already visible before the beginning of its due week. The median lead time between receipt and due date was **24 days**.

Clara generally has enough information to help customers prepare these payments proactively.

### But there is a subtle product-design implication

Of the 93 potential multi-item weekly runs in the initial target cohort:

- **92 contained multiple effective due dates.**
- **92 contained payments actually settled on multiple days.**

This is critical.

The data supports customers wanting to **organize and approve their weekly obligations together** much more strongly than it supports paying every obligation on the same day.

A single-date batch may require customers to pay early, consuming working capital, or pay late, incurring charges.

My preferred experience would be:

```mermaid
flowchart TD
    A[Receive supplier obligations] --> B[Match invoices and deduplicate boletos]
    B --> C[Present this week's payment plan]
    C --> D[Review amounts and payment dates]
    D --> E[Approve once]
    E --> F[Monday payments]
    E --> G[Wednesday payments]
    E --> H[Friday payments]
    F --> I[Reconciled results]
    G --> I
    H --> I
```

This workflow is a hypothesis, not a change to the single-workspace mock. The mock cannot move real funds.

One submission follows existing policy. It adds no approval step for firms without an approval requirement.

Clara's case specifically asks for a batch that goes out once. I would deliver that requirement while testing whether customers ultimately need **one approval with multiple execution dates**.

---

## 7. DDA: Clara already has the inventory

DDA is probably the most underutilized asset visible in this dataset.

### Where boletos originated

| Representation of the obligation | Unique boletos due | Paid by Clara | Paid elsewhere |
|---|---:|---:|---:|
| DDA only | 1,199 | 55 | 1,080 |
| DDA + uploaded | 197 | 187 | 0 |
| DDA + typed | 80 | 76 | 0 |
| Uploaded only | 88 | 85 | 0 |
| Typed only | 34 | 34 | 0 |

All externally settled boletos in the dataset were DDA-only records.

And none had a Clara payment attempt.

Once a customer actively types or uploads a boleto, Clara is overwhelmingly likely to settle it.

| Customer interaction | Clara share by value |
|---|---:|
| DDA only | 4.63% |
| Typed or uploaded at least once | 96.49% |

We should be careful with causality here. Customers who type or upload a boleto have probably already decided to use Clara.

**The upload itself is not necessarily what convinced them to pay through Clara.**

### What this means for the product

I would investigate why finance teams receive a boleto through DDA but still process it elsewhere.

Possible explanations:

- They prepare their payment run in the ERP.
- They need consolidated approval.
- Their operational cash is held at another bank.
- They do not recognize or trust every DDA obligation.
- They cannot easily distinguish valid outstanding bills from previously settled ones.
- Their existing process requires reconciliation with the underlying invoice.

The opportunity is to turn DDA from a list of identified bills into a **trusted, actionable payment queue**.

That could be more valuable than asking customers to upload another file containing information Clara already possesses.

---

## 8. Payment reliability is worse than the final results suggest

Across all payment instruments, Clara recorded:

| Payment outcome | Attempts | Attempted amount |
|---|---:|---:|
| Paid | 916 | R$ 2,756,049 |
| Rejected | 135 | R$ 421,903 |
| Failed | 14 | R$ 24,218 |
| **Total** | **1,065** | **R$ 3,202,170** |

The unsuccessful attempted amounts are not lost TPV. Most were subsequently paid.

### First attempt versus eventual outcome

After grouping attempts by unique obligation:

| Instrument | First-attempt success | Eventual success |
|---|---:|---:|
| Standard boleto | 75.11% | 99.33% |
| Pix | 98.81% | 99.70% |
| Utility | 80.62% | 100.00% |
| **Overall** | **84.63%** | **99.56%** |

For standard boletos, 111 out of 446 first attempts were unsuccessful.

That means approximately **one in four boleto payments encounters friction**.

Of the 111 first attempts that failed or met rejection, **108 later settled** and three had no recorded settlement. The median time to settlement was **25.7 hours for those 108 recoveries**, versus **7.2 hours for the 335 first-attempt successes**.

For each firm and canonical standard boleto, start at the earliest Clara `attempted_at` and stop at the earliest confirmed Clara `settled_at`. Use elapsed hours, not business hours. Count an obligation once, including any waiting time between retries. Exclude the three without settlement from the time comparison, not the success denominator.

These 446 obligations come from the attempt history, including bills due after October. The comparison describes a delay customers experienced. It does not establish that retries caused the whole difference or that customers switched banks as a result.

A dashboard showing only the eventual success rate would hide most of the customer problem.

### Why boleto payments fail

Looking specifically at the first attempt for each standard boleto:

| Reason | First-attempt failures | Share of failures | Subsequently paid |
|---|---:|---:|---:|
| After cutoff | 80 | 72.07% | 79 |
| Amount below updated value | 23 | 20.72% | 23 |
| Provider error | 6 | 5.41% | 6 |
| Rejected by approver | 2 | 1.80% | 0 |
| **Total** | **111** | **100%** | **108** |

Cutoff and updated-amount errors explain **92.79%** of the initial boleto failures.

These are substantially more important than general provider instability.

### Mobile versus web

| Channel | First boleto attempts | First-attempt success |
|---|---:|---:|
| Web | 290 | 75.86% |
| Mobile | 156 | 73.72% |

Mobile accounts for approximately 35% of first boleto attempts. It deserves attention, but the observed difference in success rates is relatively small.

I would prioritize fixing the underlying payment rules across channels before investing heavily in a mobile redesign.

---

## 9. The cutoff problem is both predictable and expensive

The supplied August–December 2026 calendar lists a 17:00 São Paulo cutoff on each business day.

Among all 571 standard boleto attempts through Clara:

- 85 occurred after the cutoff.
- **None of those 85 succeeded.**
- 83 received `AFTER_CUTOFF`.
- Two received `AMOUNT_BELOW_UPDATED_VALUE`.

Eleven first-attempt cutoff rejections were marked as scheduled payments. That warrants investigation into what the scheduled timestamp represents and how scheduling decisions are made.

### Actual customer impact

I identified 29 standard boletos where:

1. The original attempt occurred on the effective due date.
2. It was rejected after cutoff.
3. The payment subsequently settled overdue.

Those payments represent:

| Metric | Result |
|---|---:|
| Affected companies | 18 |
| Original principal | R$ 96,288.13 |
| Subsequent late charges | R$ 1,984.99 |
| Share of all observed boleto late charges | 39.38% |

I would not promise that all these charges could have been prevented. Some customers may simply have initiated payment too late.

But Clara could have identified the risk before submission, explained the consequence, and proposed a valid settlement date and updated amount.

### What fixing the cutoff alone could change

If all 80 first-attempt cutoff rejections had settled on the first try, the historical proxy would rise from 335/446 to **415/446 = 93.05%**. This sensitivity holds every other outcome constant, including the 23 stale-amount rejections.

**This is not a ceiling on the 95% production gate.** The export counts first recorded attempts, even two approver rejections that never reached dispatch. Production counts eligible first actual dispatches. The files lack that evidence, so they cannot tell us whether the gate would pass. Test both rollover and updated quotes against live dispatch records.

---

## 10. The overdue payment data reveals another important detail

The historical data is remarkably consistent on boleto pricing:

- Every standard boleto has a 2% fine.
- Every standard boleto has 0.033% daily interest.
- Pix and utilities have zero recorded rates.

Of the 452 successful standard boleto payment records through Clara, 69 incurred charges.

| Component | Amount |
|---|---:|
| Principal of charged payments | R$ 231,687.20 |
| Fines | R$ 4,633.75 |
| Interest | R$ 406.62 |
| **Additional charges** | **R$ 5,040.37** |

### Weekend and holiday behavior

There are 41 successful Clara boleto payments settled after their printed due date but within the next-business-day grace period. They incurred no charges.

Migration 033 uses `charge_from` as the grace boundary. Through that date, both charges and `interest_days` are zero.

`days_late` counts calendar days past grace. Only once late, `interest_days` counts calendar days from the printed `due_date` to settlement.

Apply `ROUND_HALF_EVEN` separately to the one-time fine and total interest in centavos. Never round daily interest before accumulation.

| Pricing convention | Exact matches |
|---|---:|
| Current mock: grace through the effective due date, then interest from the printed date | 452/452 |

:::important Historical replay: R$ 0.00 total absolute delta

The current mock matched **452/452** historical standard boleto settlements to the centavo.

This confirms parity for this sample, not a general provider rule. Confirm contractual terms with the registry provider.
:::

### Underpayment rejections

There are 24 attempts rejected for an amount below the updated value.

Every one used the original face amount.

| Metric | Amount |
|---|---:|
| Submitted principal | R$ 81,715.18 |
| Calculated missing charges at submission | R$ 1,825.64 |
| Subsequent actual settlement | R$ 83,574.11 |
| Additional interest between attempts | R$ 33.29 |

This is strong evidence for retrieving the updated amount before authorization, rather than expecting the customer to calculate it or discover it through a rejection.

---

## 11. The biggest safety concern: duplicate payments

This deserves separate attention from regular payment failures.

### Duplicate boleto representations

A Brazilian boleto may appear as a 44-digit barcode or its corresponding 47-digit linha digitável.

The dataset contains:

| Representation | Records |
|---|---:|
| DDA, 44 digits | 2,651 |
| Uploaded, 47 digits | 494 |
| Typed, 47 digits | 221 |
| **Total boleto records** | **3,366** |

After converting them to the same canonical identity, I found **2,848 distinct boleto obligations**.

That leaves 518 duplicate representations.

For every one of those pairs, the following matched:

- Company.
- Installment.
- Payee document.
- Principal.
- Due date.
- Fine and interest rates.

All 3,366 standard boleto records also passed the barcode checks I performed.

| Duplicate source | Pairs |
|---|---:|
| DDA + uploaded | 361 |
| DDA + typed | 157 |
| **Total** | **518** |

These repeated representations amount to R$ 1,641,876.11 in duplicated face value across the full dataset.

They affect 37 of the 40 companies.

### Duplicate records versus duplicate payments

The more serious finding is that **nine distinct boleto obligations have two separate successful Clara payment records each**.

| Metric | Result |
|---|---:|
| Potential duplicate payments | 9 |
| Companies affected | 3 |
| Additional settlement amount | R$ 102,641.49 |
| Second attempt initiated after the first had settled | 7 |
| Second attempt initiated before the first settlement completed | 2 |

No individual `bill_id` was successfully paid twice. The repeated payments occurred across different bill IDs representing the same financial obligation.

That distinction is extremely important.

An idempotency key attached only to an individual payment request would not necessarily prevent this problem.

:::warning Immediate investigation recommended

The data shows duplicate successful settlement records, not independently verified unrecovered losses.

We need the Clara Conta ledger, registry confirmations, reversals and refund records to determine what actually happened financially.

Until reconciled, I would treat R$ 102,641.49 as potential exposure, not confirmed loss.
:::

### Why this should precede aggressive batch adoption

Batch payments multiply the consequences of poor identity resolution.

The product needs to answer:

> Has this obligation already been paid, reserved, scheduled, submitted for approval or included in another batch?

That question must be answered across DDA, typed and uploaded representations, not merely within a single payment ID.

---

## 12. Approvals are a meaningful secondary opportunity

The 40 companies are configured as follows:

| Approval rule | Companies | Unique boletos due | Paid through Clara | Clara value share |
|---|---:|---:|---:|---:|
| None | 26 | 1,116 | 328 | 26.91% |
| One approver | 10 | 344 | 106 | 30.52% |
| Two approvers | 4 | 138 | 3 | 0.85% |

The two-approver group is particularly striking.

These four companies have R$ 487,846.72 in matured boleto principal, but only R$ 4,166.52 was paid through Clara.

R$ 471,269.98 was paid elsewhere.

This is consistent with an approval-policy mismatch being a significant adoption barrier.

However:

- The sample contains only four companies.
- Two of them also use files elsewhere.
- The external volumes overlap with the file-payment opportunity.
- The data contains no actual approval timestamps.

Test two-person approval only in Governance. Do not make it a prerequisite for weekly batches.

An interesting additional observation: 22 companies have only one recorded user, and all 40 companies together have 85 users. The configuration data alone cannot establish whether each account has the necessary active users to support its stated approval policy.

---

## 13. The invoice-to-payment reconciliation opportunity

The invoice data reveals another problem that would be easy to miss by focusing exclusively on payments.

### Invoice coverage

| Invoice coverage | Invoices |
|---|---:|
| Every installment has a corresponding bill | 1,911 |
| Some installments have bills | 316 |
| No installments have bills | 254 |
| **Total** | **2,481** |

Across the complete dataset, 627 installments have no corresponding payment instrument.

Their total value is **R$ 1,914,161.16**.

Restricting this to obligations already due:

| Installment coverage | Count | Value |
|---|---:|---:|
| Due installments | 2,240 | R$ 7,739,346 |
| With corresponding bill | 1,877 | R$ 6,646,427 |
| Without corresponding bill | 363 | R$ 1,092,919 |

Approximately 14.12% of matured invoice value has no linked payment instrument.

This does not establish that the customers forgot to pay. It may represent payments through other methods, missing source data or obligations that require investigation.

### The reverse problem also exists

There are 223 payment instruments without a linked installment:

- 78 DDA boletos across all dates.
- 145 utility bills.

Of those 78 unlinked DDA boletos, 59 had matured, totaling R$ 206,409.35. **None of the 59 has a recorded payment attempt.**

That is particularly relevant to the customer complaints about unrecognized DDA obligations.

It suggests a potential opportunity for:

- Invoice-to-boleto matching.
- Recognition and dismissal of unknown obligations.
- Supplier verification.
- Missing-payment-instruction alerts.
- Reconciliation of invoices, payments and receipts.

It also means that the observed bill wallet-share metric is incomplete. Including matured installments with no payment instrument produces a broader observable obligation universe of R$ 8,086,281.88, against which the known Clara-paid principal represents 32.15%.

I would use this as a sensitivity analysis, not replace the primary KPI until the missing obligations are investigated.

---

## 14. Adoption is improving, but transaction growth is misleading

### Monthly payment activity

Using actual settlement dates and recorded payment amounts:

| Month | Paying companies | Successful Clara payments | Clara volume | External volume |
|---|---:|---:|---:|---:|
| August | 35 | 85 | R$ 139,343 | R$ 408,346 |
| September | 40 | 344 | R$ 1,323,183 | R$ 1,796,972 |
| October | 40 | 487 | R$ 1,293,523 | R$ 1,911,361 |

August is not directly comparable with the following months because the invoice population was still building up and many obligations had not matured.

September to October is more informative.

- Successful Clara payments increased **41.57%**.
- Clara payment volume decreased **2.24%**.
- Average payment value fell from R$ 3,846.46 to R$ 2,656.10.
- External volume continued increasing.

There is a similar pattern for standard boletos: successful payment records increased from 183 to 242 while their recorded value declined slightly.

### Wallet share by due month

| Month | Overall Clara share | Boleto Clara share |
|---|---:|---:|
| August | 25.46% | 11.66% |
| September | 40.03% | 26.66% |
| October | 36.25% | 25.78% |

There is no clear evidence that Clara continued gaining boleto wallet share between September and October.

### Weekly activity

In the final four weeks of October:

| Week beginning | All Clara instruments | Excluding utilities | Standard boletos only |
|---|---:|---:|---:|
| October 5 | 35 | 33 | 24 |
| October 12 | 35 | 33 | 25 |
| October 19 | 35 | 35 | 24 |
| October 26 | 37 | 36 | 24 |

The overall target of 32 weekly paying companies was achieved during those four weeks, even excluding utilities.

But the boleto-only product is substantially below that level.

**[INFERENCE] Clara appears to be becoming a frequently used secondary payment account without yet becoming the customer's primary accounts payable platform.**

This is why I would avoid using payment count or weekly active companies alone as the North Star.

---

## 15. What customers are actually requesting

I classified all 90 Portuguese notes by their primary meaning.

There are 45 notes from Sales and 45 from Customer Happiness, covering 38 companies.

| Request theme | Notes | Companies | Sales | Happiness |
|---|---:|---:|---:|---:|
| Approval rules | 15 | 13 | 8 | 7 |
| Open Finance | 13 | 11 | 6 | 7 |
| Invoice and payment linkage | 10 | 9 | 6 | 4 |
| Duplicate payments | 8 | 8 | 4 | 4 |
| Weekly scheduling | 8 | 7 | 5 | 3 |
| DDA confusion | 7 | 6 | 4 | 3 |
| Overdue boleto issues | 6 | 6 | 2 | 4 |
| Delays and cutoff | 6 | 6 | 3 | 3 |
| Existing CNAB workflow | 6 | 5 | 2 | 4 |
| Batch upload | 6 | 6 | 3 | 3 |
| Utilities | 5 | 5 | 2 | 3 |
| **Total** | **90** | **38 unique** | **45** | **45** |

### Looking beyond individual feature requests

Several of these requests describe different parts of the same underlying problem.

#### A. Running payments efficiently

20 notes from 17 companies concern weekly scheduling, batch upload or existing CNAB workflows.

Finance teams want to prepare a week of payments together. Some already rely on bank files and want to keep that workflow.

#### B. Trusting and reconciling obligations

25 notes from 18 companies concern duplicate payments, DDA confusion or invoice linkage.

Teams need to recognize each charge, distinguish bills already paid elsewhere and connect invoices to receipts.

A product that makes it easier to pay hundreds of bills without helping customers recognize and reconcile them could actually increase perceived risk.

#### C. Approval flexibility

Of the 15 approval requests:

- Eight concern two approvers.
- Seven concern approval thresholds.

Some teams use another bank because their internal policy requires two approvers.

#### D. Open Finance

Open Finance is the second most frequent individual theme. But the underlying requests are not identical.

- Seven notes simply ask when it will become available.
- Six notes, from four companies, explicitly request paying directly from their main bank.

Interest in Open Finance is real. Evidence that it is the highest-impact solution is considerably weaker.

### An important limitation of these notes

After removing repeated introductory phrases, only 19 distinct underlying sentences remain.

There are also discrepancies between feedback and transaction data:

- None of the seven companies requesting two approvers currently has a two-approver configuration in the company file.
- Only one of the eight companies reporting duplicate payments overlaps with the three companies showing repeated successful settlements.
- Only one of the ten companies in my highest-potential target cohort explicitly requested weekly scheduling or batch upload.

That last point is especially important: **the financial opportunity is demonstrated, but the proposed solution is not yet validated with the highest-value customers.**

---

## 16. A significant contradiction in the supplied data

The business case describes a product that does not support 48-digit utility bills.

However, the historical files contain:

| Utility activity | Result |
|---|---:|
| Utility bills | 145 |
| Payment attempts | 155 |
| Successful payments | 129 |
| Successful payment volume | R$ 141,233.22 |
| Companies with successful utility payments | 40 |

All 129 successful records are classified as utility bills in `bills.csv`, use 48-digit codes, and appear under the boleto rail in `payments.csv`.

There are several possible explanations:

- Historical behavior differs from the stated product scope.
- A payment classification or reporting issue exists.
- The pilot includes an unintended payment path.
- The data was generated with different assumptions from the brief.

I would clarify this with Clara.

Until then, I would keep utility payments visible in historical analysis, exclude them from the eligible boleto opportunity, and maintain their rejection in our product.

The same distinction applies to historical Pix activity versus our current boleto-only implementation.

---

## 17. How much volume could we realistically move?

**Start with the money already going elsewhere.** Of R$ 5,833,656.42 in unique standard boleto principal due, Clara settled R$ 1,467,578.01. Other banks settled R$ 4,109,328.16. The unobserved R$ 256,750.25 stays in the denominator but outside the switching opportunity.

The table below holds the due mix constant and varies the share of external principal that moves to Clara. It is a sensitivity analysis, **not a forecast**.

| External volume converted | Incremental Clara TPV | New boleto wallet share |
|---|---:|---:|
| 0% — baseline | R$ 0 | 25.16% |
| 5% | R$ 205,466 | 28.68% |
| 10% | R$ 410,933 | 32.20% |
| 20% | R$ 821,866 | 39.25% |
| 30% | R$ 1,232,798 | 46.29% |
| 50% | R$ 2,054,664 | 60.38% |

### What would have to change by Week 6 and Day 90?

Assign each firm once. Start with the four dual-approval firms, then split the rest by file use and size. The first two numeric columns describe the pilot. The last two show **assumed shares of each group’s external principal that switch to Clara**, not product adoption rates.

| Group | Firms | Paid elsewhere | Week 6 example | Day 90 exit example |
|---|---:|---:|---:|---:|
| Workflow Core | 10 | R$ 2,291,605.24 | 35% | 40% |
| Liquidity | 19 | R$ 1,071,616.11 | 20% | 30% |
| Governance | 4 | R$ 471,269.98 | 10% | 10% |
| P0 only | 7 | R$ 274,836.83 | 0% | 0% |

Multiply each external amount by its assumed switching rate. Add those gains to Clara’s original principal and divide by the original due principal. The four groups sum to all 40 firms and R$ 4,109,328.16. The scenarios use a comparable quarter’s volume to illustrate the mix, not the amount expected in one week.

- **Week 6:** R$ 1,063,512.05 more principal implies **43.39%** share, within the 42–45% weekly target.
- **Day 90:** R$ 1,285,253.93 more implies **47.19%**, within the 46–49% exit target.
- **If sustained:** The financial model rounds 47.19% to 47.2% before sizing the next quarter. That gives R$ 1,285,907.82 more principal, or about 338 settlements at the external mean ticket of R$ 3,804.93.
- **During the first 90 days:** The 38–41% cumulative target implies R$ 749,211.43–924,221.12 more principal at historical volume. Do not add the exit scenario to the ramp.

### Can a free pilot contribute economically?

All 40 firms pay **R$ 0 for Payables for all 90 days**, including the four with dual approval. No minimum balance or Card activity applies. Subscription revenue is zero in every pilot scenario. The test is whether incremental balances earn more than the extra cost of serving the payments.

Assume R$ 2.45 variable cost per additional DDA boleto and an 8% annual net spread on a 360-day basis. Multiply the ticket by the spread and incremental funding days, divide by 360 and subtract R$ 2.45. Count only funds Clara would not otherwise have held.

| Ticket basis | Mean ticket | Break-even days | One day | Seven days | Fifteen days |
|---|---:|---:|---:|---:|---:|
| Core external | R$ 5,014.45 | 2.20 | −R$ 1.34 | R$ 5.35 | R$ 14.26 |
| All external | R$ 3,804.93 | 2.90 | −R$ 1.60 | R$ 3.47 | R$ 10.23 |

A Pix top-up can help a supplier get paid without generating much yield. With one incremental funding day, both ticket sizes lose money. At seven days, both contribute. This is why we need company-day balances and actual clearing, registry and support costs, not just higher payment volume.

**Pilot sensitivity:** At 39.5% cumulative share and seven extra funding days, the model adds R$ 836,716.28 in principal. The assumed R$ 1,301.56 in yield less R$ 538.76 in variable costs leaves **R$ 762.80** before shared costs. That is a scenario, not observed profit or a subscription forecast.

**General availability (GA) is a separate cost decision.** The assumed R$ 20,000 quarterly platform expense excludes the R$ 40,000 one-time build estimate. Two illustrative ways to cover recurring expenses before additional servicing costs are:

- **Fees:** 18 paying Pro companies × R$ 390 × three months = R$ 21,060. Seventeen would leave R$ 110 uncovered.
- **Balances:** Ten companies each retaining an additional R$ 100,000 for 90 days generate R$ 20,000 at the assumed spread. Existing balances can qualify for a waiver without generating incremental yield.

These are alternatives, not pilot targets. Never count a waived subscription as cash revenue or the same balance-day as both payment funding and waiver income. Assume no Card upside until measured.

---

## 18. My product recommendation

> **Give finance teams one weekly DDA run. Let them keep each supplier’s payment date, authorize the schedule once under existing policy, and reconcile each result.**

The production pilot already settled R$ 2,756,048.68 gross across all rails. Keep those operations running. The following changes apply to production, not the single-company simulator.

### Weeks 1–2: make the queue safe to pay

Merge the 44/47-digit copies across DDA, uploads and typed entries. Filter external settlements through CIP. Show a free NF-e match badge. Hold missing or mismatched links for independent verification in every arm. Use the provider calendar for each date in São Paulo. Accept the exact cutoff; after it or on a closed day, roll to the next provider business day. Block payment if required calendar evidence is missing. Fetch the updated quote for each payment date and renew consent if terms change.

Before showing any DDA queue, record CIP/Núclea *sacado eletrônico* opt-in per CNPJ. In Week 1, Product guides 6–8 Core firms through their actual upcoming queues without sending. These dry-runs do not count toward settlement performance.

**Stretch target: 3 → 10 → 40 firms by Day 14.** Each stage needs at least 20 eligible first production dispatches of standard boletos from that stage alone. Resolve all outcomes, achieve ≥95.0% unreversed settlement success, and require zero duplicate payouts and R$ 0.00 ledger drift. Hold expansion if volume, evidence or safety falls short, even on Day 14.

Can we reach 40 firms that quickly? The historical proxy was 446 first attempts across 40 firms in 90 days. At that average, 20 attempts take about 54, 16 and 4 calendar days at the three stages (20 × 40 × 90 ÷ 446 ÷ firms). That is about 74 days, not 14. Attempts are not verified eligible dispatches.

Even the three busiest firms accounted for only 96 of the 446 first attempts. At that pace, stage one alone takes 20 × 90 ÷ 96 = 18.75 days. The busiest ten accounted for 284, implying another 6.34 days before the full-pilot stage. These are historical comparisons, not a forecast or an assignment of firms.

For a 5/5/4-day plan, the stages need an average of 4, 4 and 5 eligible first dispatches per day, with all outcomes resolved by each decision. Check upcoming queues among consenting firms first. If volume falls short, delay the experiments until the 40-firm stage passes. Keep three full weeks of testing before expansion or Preview. Do not move the 90-day reporting window. A delay puts the share targets at risk.

For example, 19 successes out of 19 are insufficient. With 19 successes and one definitive failure, the stage meets the volume and rate tests only. Do not pool stages, count retries, import historical outcomes or substitute mock traffic. This is not a 20-firm requirement or a separate sample minimum for each experiment.

### Weeks 3–5: test the reasons for switching separately

Assign each firm to one group and prevent shared users from entering multiple experiments. The seven remaining file users receive P0 only. Keep pricing prompts out of Weeks 1–5 so the initial switching test does not include a sales offer.

| Experiment | What changes | Evidence to expand |
|---|---|---|
| Core · 10 | Mid-market and enterprise file users without approvers assign dates in DDA and submit once. Ask whether a CNAB import is essential. | ≥50% of active firms fully settle a multi-date run in each of at least two distinct printed due weeks. Require confirmed prompt delivery and an explicit yes or no from every active firm. Otherwise, mark CNAB reliance `INSUFFICIENT_DATA` and hold expansion. A click is not an answer. Require <20% of active firms to say CNAB is essential. |
| Liquidity · 19 | For non-file firms with zero or one approver, compare scheduled payments with free funds at approval and D−1. Offer one-click Pix QR self-funding. | Linked, unreversed Pix credits cover ≥35% of company-date gaps by cutoff. Require full funding and cover the largest shortfall calculated without those credits. Count each credit once. |
| Governance · 4 | Test configurable tiers only in dual-approval firms, such as CFO sign-off at ≥R$ 50k. Require two distinct approvers independent of the maker. | Require at least one full approval, a median time to final approval of ≤8 verified business hours for completed approvals and zero maker-checker bypasses. More than half of completed approvals and misses combined must receive final approval within that deadline. Count requests pending for ≥8 verified business hours and cancellations due to approver delay or unavailability as misses. Exclude younger pending requests. Hold if cancellation evidence is missing. Report canceled and rejected requests separately. |

An active Core firm has at least one eligible standard boleto due during exposure. Count each active firm once in each Core test. Count a multi-date run only when all dated releases settle. Use the printed due date to group runs by week, starting Monday in São Paulo. Two batches in the same due week count as one qualifying week. Re-quote any edited date synchronously and require fresh consent. A timeout retains its hold and original key; do not resend.

For firms without an approver, the operator’s final submission authorizes payment. Do not introduce another signer or a high-value block in Core or Liquidity. Preserve existing mandates if a firm declines or exits Pro Preview. If the workflow cannot enforce a required approval, do not release the payment.

### Week 6 onward: expand proven features, not billing

Expand Core and Liquidity independently only when each passes its own gate and all safety checks. Require evidence that recurring supplier payments shift to Clara at **positive measured incremental unit contribution**. Count a switch only when confirmed principal paid to the same suppliers through other banks falls correspondingly. Collecting previously unpaid bills does not count as switching. Hold a failing or unmeasurable feature. Do not treat payments merely regrouped into a batch as new volume.

**Pro Preview** opens no earlier than Week 6, only if Governance passes its approval and safety gates. Disclose the future offer before asking eligible firms to opt in to advanced governance. No automatic enrollment, even for the original four. The pilot includes basic NF-e matching, not automated accounting exports.

**After Day 90, at GA:** Keep Core and the match badge free. Offer Pro only when multi-level governance and full automated accounting exports for NF-e and payment receipts ship together. Require fresh, explicit acceptance from an authorized representative. Preview enrollment, silence or a delayed launch never triggers a charge. Never bill retroactively.

Pro costs **R$ 390 per company per month**. Automatically waive the fee only while the monthly average Clara Conta balance is at least R$ 100,000 or the firm has active Clara Corporate Card spend. Confirm the Card activity window and reversal rules before billing.

### What stays out of scope

Defer CNAB parsing until firms demonstrate reliance. Test Open Finance interest only after insufficient-funds abandonment. Neither prompt moves money. Do not launch automatic approval, automatic interbank debit, utility payments or supplier Pix. Inbound Pix funds Clara Conta; it does not pay suppliers.

Open Finance could reduce funding friction without increasing retained balances. First distinguish ERP constraints, liquidity, supplier trust and approval policy. The historical exports show where payments went, not which constraint caused the choice.

---

## 19. What I would measure in the next 90 days

### North Star and targets

**Share of unique standard boleto principal due that Clara Conta settles, net of reversals.** Count each validated canonical boleto once per company, by printed due date. Keep externally settled, unpaid and unknown outcomes in the denominator. Exclude charges, retries, utilities and Pix.

Start the 90-day clock on Day 1 of the production canary. Against **25.16%** in the historical pilot, target **42–45% at Week 6** and **46–49% at Day 90**. Each is a trailing seven-day share. For the **38–41% cumulative target**, divide principal sums over Days 1–90. Never average weekly percentages.

Keep all 40 firms in the primary measure. Show results by original arm and file use, alongside median firm share and concentration. Compare recurring suppliers with each firm’s prior bank routing. A shift in invoice mix, seasonality or one large supplier can move aggregate share without broad adoption.

### What counts as evidence?

| Question | Measure | Interpretation |
|---|---|---|
| Did firms move payments? | Split due principal before, on and after each firm’s first delivered Preview invitation. Include decliners and nonresponders. Report never-invited firms separately. | Reconcile all groups to the same North Star. Future waivers can influence behavior before anyone pays. The split does not prove causality. |
| Did they adopt Preview? | Report invited firms over eligible firms, then explicit opt-ins over all invitees. Report exits separately. | Count firms, not users or clicks. Show counts with rates, especially for the four Governance firms. |
| Did they keep using it? | Divide firms completing advanced approvals in at least two distinct Preview weeks by all opt-ins. | Exclude earlier canary use and duplicate batch members. Flag firms with less than two weeks of exposure. |
| Which terms appeal to them? | Ask all invitees about paid Pro, a balance waiver, a Card waiver or neither. Record nonresponse separately. Ask whether they intend to move cash. | Neither a preference nor free enrollment proves willingness to pay R$ 390. Record nonbinding intent without creating a subscription. |
| Did cash actually move? | Verify posted external funding net of reversals. Compare daily closing balances with Treasury’s estimate without the offer, including firms that added nothing. | Separate temporary funding, existing balances and estimated incremental balance-days. Do not infer float from payment volume. |
| Did anyone pay for Pro? | During the pilot, reconcile R$ 0 in fees for every firm. At GA, divide unique firms with a first fully collected, unreversed fee by all firms in each offer cohort. | Report waivers, unpaid invoices and prior Preview participation separately. Count each paying firm once, not once per invoice. |

**At Day 90**, decide whether the full bundle merits launch. Review supplier switching, repeat use, verified incremental balances, realized net spread and actual costs. Keep willingness to pay open until the GA offer generates paid conversions.

### Operational guardrails

The 75.11% first-attempt rate and nine repeated PAID records are historical proxies. Without eligible dispatch records, ledger entries and boundary logs, we cannot certify first-attempt success, duplicate payouts, utility leakage or cutoff accuracy. The last week, October 26–31, is partial. Across all instruments, six of twelve complete weeks reached 32/40. Standard boletos alone never did; 24 companies paid one in the last week.

| Metric | Historical observation | Recommended target |
|---|---:|---:|
| First-attempt boleto success (historical proxy) | 75.11% | ≥95.0% |
| Potential repeated settlements (investigate) | 9 | 0 duplicate debits |
| Weekly active paying companies, all instruments, latest partial week | 37/40 | ≥32/40 |
| First-attempt cutoff rejections | 80 | 0 preventable |
| First-attempt incorrect-amount rejections | 23 | 0 preventable |
| Unauthorized payments | Not measurable | 0 |
| Median approval turnaround | Not measurable | ≤8 business hours |
| Upload-to-submission conversion | Not measurable | ≥80% |
| Ledger discrepancy | Not measurable | R$ 0.00 |

**Promotion and rollback are separate decisions.** Keep the hourly stop below 90.0% success among at least 20 resolved eligible first dispatches in any rolling 60 minutes. The pilot averaged only about five first attempts per calendar day. Before P0, require Product and Risk approval for an additional production stop: a third definitive failure or reversal among up to 20 consecutive resolved eligible first dispatches, even across stages or days. Unresolved payments block promotion but do not count as failures.

Duplicate debits, unauthorized sends, unsupported rails, incorrect cutoff decisions and ledger drift need no minimum sample. Automatically stop new sends within five minutes of a breach. Verify an independent manual fallback against the same deadline. A stop cannot recall a settled payment. Reconcile uncertain outcomes with the original key.

Also record how customers move from viewing a DDA item to selecting, submitting, authorizing and settling it. Capture reasons for dismissal, preparation time, batch size, repeat runs and the balance at approval and release. The historical export starts too late to explain why a firm never submitted a particular boleto.

---

## 20. What I would ask the customers next

### Weeks 1–5: observe the work before showing a price

Start with real upcoming queues in the 6–8 consenting Core firms. Ask operators to show their most recent payment run, not to predict which features they would use. Follow up with Liquidity and Governance participants in their own groups.

1. **Workflow:** “Show me last week’s payment file. Who created it, which fields mattered, and which step would fail without it?” Distinguish a required ERP export from a preference for one weekly review.
2. **Timing:** “Which suppliers needed different dates? What would make one authorization for that schedule unacceptable?” Check whether a date change requires fresh approval.
3. **Trust:** “You saw this boleto in DDA and paid it elsewhere. What did you verify before releasing it?” Look for missing invoices, unfamiliar beneficiaries or prior settlements.
4. **Liquidity:** “Where was the cash at approval and the day before payment? When would you have moved it?” Compare the answer with actual funding records where available.
5. **Authority:** “Who could authorize this amount? What happened the last time a required signer was unavailable?” Separate value limits from a blanket two-approver rule.

### From Week 6: ask about the disclosed offer separately

Ask only after Governance passes and the firm receives the Preview invitation. Include firms that decline, not just enthusiastic users.

- “Which parts of the approval workflow did you use twice? What accounting work still happens outside Clara?”
- “If the full export shipped with governance, would you pay R$ 390 per month, seek a balance or Card waiver, or stay on free Core? Why?”
- “Would the waiver change where you keep operating cash? How much would be new to Clara, and for how long?”

Record the answers as intent. Check balance behavior separately. Only a subsequent GA purchase with a collected fee establishes paid conversion.

---

## My final assessment

I think the most defensible narrative for this business case is:

**Clara has achieved customer activation, but not operational consolidation.**

Every company has paid through Clara. Every company has also paid elsewhere. The highest-value customers are disproportionately retaining their existing bank workflows.

The opportunity is not simply to make individual payments faster. It is to make Clara the place where finance teams can confidently manage their entire payment run.

The dataset gives us a particularly strong starting point:

- A clearly identifiable customer segment.
- A measurable external payment opportunity.
- Sufficient advance visibility through DDA.
- Predictable execution problems.
- Concrete evidence of reconciliation and duplicate-payment risk.

**I would lead with a safe, reconciled weekly payment workflow, validate it with the highest-potential customers, and measure whether it actually moves external wallet share into Clara Conta.**

That is a stronger proposition than launching the most frequently requested feature.

---

*This analysis uses the seven historical exports. Sections 17–20 separate those observations from proposed experiments and modeled economics. The exports cannot confirm customer intent, duplicate losses, contractual pricing rules or incremental profitability.*

## Pricing follow-ups

**Current mock quotes** use a 2% one-time fine and 0.033% daily interest in these examples.

| Scenario | Interest days | Current mock |
|---|---:|---:|
| R$ 100,01 due Saturday, paid Tuesday | 3 | R$ 102,11 |
| R$ 19,99 due December 10, paid December 24 | 14 | R$ 20,48 |

For the Saturday due date, Monday is the grace day. Tuesday is one day late but accrues three days of interest.

With verified fixed terms, use the fixed fine and multiply daily centavos by `interest_days`. Preserve explicit zeros.

Require fresh review and authorization for unsent legacy quotes. Reconcile uncertain pre-032 and 032 sends against their original quotes and keys. Never reprice or resend them.

---

- **452/452** historical standard boleto settlements matched, with R$ 0.00 total absolute delta.

Replay parity does not establish the provider’s contractual pricing rules.
