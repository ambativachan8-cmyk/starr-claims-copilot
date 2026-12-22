# How a recommendation becomes a decision

## Discovery before pilot

The brief gives 40,000 claims per month, 10–40 pages each, a four-day turnaround and a session-based core. That implies about 1,333 cases and 13,300–53,300 pages per calendar day on a 30-day average. Peak rates, case complexity and officer capacity are unknown. Averages cannot determine safe staffing.

Observe five officers handling at least two cases each, including a disputed invoice. Time receipt, completeness checks, reading, policy lookup, rework, decision and core posting separately. Reconcile historic timestamps with the regulator's definition of turnaround. Interview claims operations about escalation, fraud operations about investigation costs, and IT about core write ownership, outage handling, hosting and permitted data flows.

Questions to settle before expanding scope

- When is a short payment still an approval? See [the approval line](#the-approval-line). Also confirm paise handling and day-care evidence.
- Which document proves an accident? The build reads the diagnosis and the history line on the discharge summary. How do we verify continuous coverage, prior utilization, admission versus illness onset, number of eyes and missing annexures?
- Which timestamp starts the SLA? What constitutes a valid override, who may release it, and which receipt closes the claim?
- Which origins serve hidden documents, how long are signed URLs valid, and which systems can the insurer certify as India-only?

## Runtime

```mermaid
flowchart LR
    A[POST eval URLs] --> Q[(Job and events)]
    U[Officer upload] --> Q
    Q --> W[Single worker]
    W --> P[Even out light, turn upright, deskew]
    P --> O[Tesseract, several pages at once]
    O -->|facts missing or bill does not add up| P
    W --> S[SOAP Login and GetPolicy]
    O --> R[Reconcile evidence and compute lines]
    S --> R
    D[Local policy PDFs] --> R
    D --> L[Local clause reader]
    O --> L
    L -->|suggestion only| R
    R -->|doubt or accusation| V[Vision model reads the pages again]
    V -->|only what OCR text and arithmetic support| R
    R --> Q
    Q --> G[GET status URL]
    Q --> H[Desk and highlighted pages]
    H --> X[Officer action and reason]
    X --> Q
    Q --> T[Explicit desk sync only]
    T --> B[Submit with persisted RequestId]
    B --> C[Compare core reference and amount]
    C --> Q
```

The deployed process needs policy text, local model files, transient input documents and a persistent state volume. The offline evaluator has separate access to labels. Runtime code does not mount or read the answer set.

## Data model and boundaries

| Record | Identity and evidence |
|---|---|
| eval_jobs | Random ID and unique request fingerprint. Channel, claim and policy IDs, network flag, pending URL list, progress, attempts, timestamps and status. |
| result | Stable graded proposal. The desk never rewrites it. |
| trace | Ordered files and pages, normalized image digests, OCR rows with vertical boxes and mean confidence, chosen observations, alternative bill reads, registry facts, exact factors and line allocation, policy snapshot with file hash and clause pages, reader state and timings. |
| bills | Normalized invoice identifiers for cross-claim matching in the same channel. Missing numbers use image digest and force review. |
| action | Single conditional write with decision, amount, adjustment, reason, time and unique request ID. The adjustment is a separate officer entry, not a rewrite of line evidence. |
| sync and receipt | Pending, Check status or Reconciled. Store both the submit acknowledgement and the status response. |
| events | Ordered per-job receipt, attempts, proposal, review and synchronization history. Application appends only. No tamper-proof guarantee. |
| State volume | Random job folder, numbered source JPEGs and local upload bytes. Signed URLs cleared after terminal processing. |

A fingerprint covers the code version, channel, claim, policy, network and ordered URLs or file hashes. A retry returns the same job, a failed job runs again, and a new release never replays an old answer. The first claim to present an invoice owns it, so resubmitting that claim is safe and a later claim with the same invoice is flagged with the earlier claim named. Bare numeric bill numbers are scoped to the hospital letterhead. `scripts.backfill` loads earlier claims so a new service is not blind to invoices that were already claimed. Continuation pages of one invoice are joined and repeated pages are counted once.

## Reading a page

1. **A label can sit anywhere in a row.** The next label ends its value, so two-column headers work. Spellings live in [vocabulary.py](app/vocabulary.py), apart from the parser.
2. **The last number in a bill row is the amount.** Serial, quantity and rate columns do not matter.
3. **The printed total is a checksum.** A bill that adds up was read correctly. One that does not is read again at other sizes. A forged total never adds up, so it survives as evidence. The same sum finds the table in a strange layout. When a column of numbers adds up to the total printed below it, those rows are the bill.
4. **Readings vote only when none is complete.** Each bill line takes the amount most readings agree on. The printed total still has to confirm the result.
5. **Failing to read is never an accusation.** A garbled name or age, a hole in the table or an unreadable row becomes a check for the officer, not a fraud flag.

## The second reading

A claim with open questions or a fraud flag gets its pages read again by a vision model before an officer sees it. The model only copies the page. Code then decides what to believe.

| What the model says | What code does |
|---|---|
| A value that is also in the OCR text | Believes it. Two independent readers saw it |
| Bill lines that add up to a total OCR also saw | Believes them |
| Lines that miss a total both readers saw, with every amount seen twice | Flags a forged total |
| A total that OCR did not see, or a different story from a bill OCR read completely | Keeps the first reading |
| Another name for a row OCR read, or an amount OCR read differently by ₹10 or more | Keeps the first reading if OCR read the whole bill. Otherwise an officer confirms it |
| A room rate that is not printed on the page | Ignores it |
| A value only the model saw, such as handwriting | Shows it, and an officer confirms it |

A forged total therefore cannot be tidied away by a helpful model. If the model is down, the first reading stands. The feature is off until a hosted model in an Indian region is configured. [Scores with and without it](EVIDENCE.md#with-and-without-the-hosted-model).

## Which clause does this treatment fall under?

Clause 3.2 makes five treatments wait 24 months, and clause 5.2 excludes cosmetic care, self-inflicted injury and care abroad. Hospitals rarely use the policy's words. They write "TKR", "Lichtenstein hernioplasty" or "NDVH". A word list alone would pay some of those claims by mistake, so two readers judge every treatment.

1. **Rules.** A word list with the common names and short forms gives the first answer, with or without a model.
2. **Hosted model.** It writes the treatment in plain English, names the item on the clause's list or says none, and answers yes or no for accident and exclusion. It must quote the policy and the hospital record. Code drops a quote that is not really there, and runs the word list over the model's plain English as a second net.
3. **Code compares them.** A waiting period rejects a claim only when both agree and the record does not call the treatment old or ruled out. If they differ, the claim becomes a query that shows the officer both quotes. The model cannot reject a claim alone, approve one or change an amount.

A wrong model answer therefore costs an officer a look. It cannot cost the insurer or the patient money by itself. If the model cannot be reached, a claim inside the 24 months goes to an officer. So does any claim whose record uses words that suggest clause 5.2, such as a cosmetic operation or poisoning. [Measured results](EVIDENCE.md#which-clause-a-treatment-falls-under).

## Explain the money

1. Reconcile names, dates and bill numbers. When discharge precedes admission, keep the flag, report the date that another page or the billed room days support, and show the officer what was printed. Use the sum of individual lines as total_billed. Compare separately with the printed total. Same-claim copies count once. Suspect evidence goes to query under §7.4 and never triggers automatic denial.
2. Get plan, DOB, first start and sum insured from GetPolicy. Compute completed age at admission. Cosmetic or self-inflicted care in the diagnosis or procedure is denied under §5.2, and named only in the history it goes to an officer. Check 30 days for illness and 24 calendar months for specified treatments. Exact boundaries qualify. Same-day admissions go to review. Review missing or unfamiliar evidence.
3. Remove §5.1 items. Under §§4.1–4.2 apply min(1, daily limit / charged rate) only to room and linked services. Keep pharmacy, implants, diagnostics and consumables outside the cut. Round proportional lines half up to rupees. Labels CLM010 and CLM015 fit this order and rule out rounding only at the end.
4. Apply cataract cap under §4.3, then the sum-insured ceiling and §6.1 co-pay. For an adjusted subtotal S and final amount F, each running share is round(cumulative eligible × F / S). A line receives the difference from the preceding share. The differences telescope exactly to the final rupee total. Zero subtotal has zero allocation.
5. Approve when only §5.1 items were removed and they are at most 5% of the bill. Any other positive proposal is partial. A supported zero is reject. An open check or fraud flag makes it a query. A query preserves a provisional estimate. Only a human can record an action.

| Plan | Room / ICU per day | Cataract per eye | Co-pay |
|---|---|---|---|
| SMART | 1% / 2% of sum insured | ₹40,000 | 10% starting at age 61 |
| FAMILY | ₹6,000 / ₹12,000 | ₹35,000 | None |
| SENIOR | ₹5,000 / ₹10,000 | ₹30,000 | 20% |

## The approval line

The written brief and the client's labels disagree, so this is a question for the client and not a fact we found.

| Reading of "approve" | Test against the 20 labels |
|---|---|
| Nothing deducted at all, as the brief says | Fails. Every payable claim in the pack has at least one §5.1 item, so approve could never occur. Six labelled approvals lose 0.22% to 1.54%. |
| Only §5.1 items deducted, any amount | Fails. CLM002 loses only §5.1 items and is labelled partial. |
| Certain kinds of §5.1 item, or few of them | Fails. We tried all 255 combinations of the eight item kinds and none fits. CLM017 is approved with three items and CLM002 is partial with three. |
| Plan, age or length of stay | Fails. Approvals and the partial overlap on each. |
| Small total loss from any cause | Fits all 20, and gives the same answer as our rule on all 60 claims. |
| §5.1 deductions are small | Fits all 20. The labels place the line between 1.54% and 9.12% of the bill, or between ₹2,050 and ₹3,000. |

So the labels support a size limit but not its value. The build uses 5% of the bill, about the middle of that range, in one constant (`MINOR_EXCLUSIONS`). The choice changes the word on the decision and never the rupees. Among the 40 unlabelled claims, a 2% line would change two decisions, CLM048 (2.27%) and CLM054 (3.84%). An approval that removes personal items says so and names the amount. Any room cut, sub-limit or co-pay is partial at every size.

The labels cannot tell our rule from "small total loss from any cause", because no claim in the pack has a small room cut. We chose the stricter one, since a reduced fee is not "pay in full". Only one labelled claim, CLM002, sits above the line without another cut, so the evidence is thin and the constant needs the client's answer.

The clauses we cite match the client's `policy_clauses` on all 20. We also cite §7.4 on the two tampered claims, which the client names in its reason text.

## Trade-offs and failure behavior

- Local OCR stays. On unfamiliar hospital layouts the text was mostly read correctly and our parser was at fault. Hand-written parsing is therefore the known limit, and it fails towards an officer. The local 0.5B model was tried as a bill reader and copied 0 of 9 easy bills correctly, at 10 s each. The [second reading](#the-second-reading) answers that limit with a larger hosted model, and [EVIDENCE.md](EVIDENCE.md) scores the same claims with and without it. Real handwriting is not claimed here.
- [Zeep](https://github.com/mvantellingen/python-zeep) normally binds a WSDL. The organizer returns prose even at /?wsdl. The adapter builds SOAP 1.1 elements, parses with defusedxml, retries transient faults and transport failures with backoff, refreshes before 25 calls or five minutes and reauthenticates on expiry. Permanent errors stop. A lost response reuses the same action ID. A mismatch requires human follow-up.
- Python fractions make rounding inspectable. The clause reader reads every limit out of the policy wording with an exact quote, and suggests a treatment for an expense no rule recognises. Code drops a quote that is not in the PDF, a number the quote does not contain and a unit that does not fit. The limits are read once per wording and saved.
- Two checks watch the policy. Plain code sends the claim to an officer when a rule's number is no longer printed in its clause. The model catches what that cannot, such as two limits swapped, and says what the clause now means. Its disagreement is shown but does not stop claims, because one wrong reading would stop every claim on that plan. An unknown expense always goes to an officer.
- The 0.5B model's opinion on which waiting period fits a diagnosis was removed on 22 Dec. It disagreed with the rule on 19 of 40 diagnoses and was wrong each time. The job came back with a hosted 235B model, because [that one passed](EVIDENCE.md#which-clause-a-treatment-falls-under). It runs only when a hosted model is set.
- The local clause reader never receives patient identity. The hosted treatment check, second reading and chat work on the claim's own pages, so they need a model that runs in India. Chat sees one claim only. With a hosted model it must name the evidence it used, and code drops an answer whose numbers are not in that evidence. Otherwise word matching finds the closest checked fact, clause or page row, or refuses.
- FastAPI, SQLite and an in-process worker simplify a solo pilot. One process only. Restart requeues processing rows. A second instance could reclaim an active job. Do not scale replicas without expiring leases, a concurrent invoice index, shared private storage and PostgreSQL transaction tests. Use [Playwright](https://github.com/microsoft/playwright) for browser checks outside the service.
- One Compose stack on one server in an Indian region. No managed platform sits between the claims and the client.

## Rollout and India-only controls

| Stage | Operation | Gate |
|---|---|---|
| Baseline | Five officers record at least 100 stratified cases from existing workflow. Include all plans, high values and fraud review. | Compliance confirms timing definitions, residency and authority. |
| Shadow | Five officers each compare 20 cases without sending writes. Independent reviewer adjudicates disagreements. | Target exact payable on at least 98 of 100 reviewed cases, field F1 ≥0.98, every deduction traceable, no critical missed fraud or unauthorized transfer. |
| Assisted | Start with 5% of eligible inbound volume, human review on every case, supervisor approval above the insurer's threshold. Recheck daily for a week. | Target median turnaround ≤3 days vs four, no worse p95 or complaint rate, under 5% false fraud referrals and zero duplicate core writes. |
| Expand | Increase by plan and hospital only after sign-off. Sample routine approvals and review all overrides and queries. | Stop expansion on accuracy drift, unreconciled writes, aged queue or material officer disagreement. |

These are proposed gates, not pilot results. Track turnaround from receipt through final officer decision separately from upload-to-ready time. Publish denominators, p50/p95 by plan and site, queue age, rework minutes, override reason, discrepancy amount, false referrals and unresolved core receipts. At ten busy hours/day the average is about 133 cases/hour. Load-test multiple 40-page claims and burst arrivals against the real CPU budget before sizing workers.

Use an India-region private network for application, disks, keys, inference, logs, backup and restore. Terminate TLS in-region. Disable request-body logs and signed URL logging. Permit only approved file origins plus the contracted Indian core, restrict DNS and outbound routes, and isolate document parsing with CPU/memory limits. Enable SSO, individual roles, short sessions, encrypted storage and a separately retained audit log before real use. Establish retention and deletion periods with compliance and test restore. For this synthetic build, state remains on the local machine until explicitly removed. No background deletion is implemented.

The supplied synthetic pack already resides under a OneDrive path. Sync geography, the organizer's CDN and sandbox origin are unverified. The demonstration uses the provided sandbox for synthetic records only. Do not claim end-to-end residency certification, upload real claims, or expose the test queue to anonymous users.

**Rollback.** Disable writes, stop intake, retain the queue, reconcile every pending RequestId, move new cases to existing manual intake, and notify claims operations. Revert the affected policy configuration and application revision together. Rerun reference and boundary tests and re-enable only after operations signs off.
