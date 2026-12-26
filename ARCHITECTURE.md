# How a recommendation becomes a decision

Discovery questions, the five-day plan, the pilot, risks, residency and rollback are in [docs/ROLLOUT.md](docs/ROLLOUT.md).

## Runtime

```mermaid
flowchart LR
    A[POST eval URLs] --> Q[(Job and events)]
    U[Officer upload] --> Q
    Q --> W[Single worker]
    W --> P[Even out light, turn upright, deskew]
    P --> O[Tesseract and RapidOCR read every page]
    O --> C[Compare: read alike, or by one reader alone]
    W --> S[SOAP Login and GetPolicy]
    C --> R[Reconcile evidence and compute lines]
    S --> R
    D[Local policy PDFs] --> R
    D --> L[Local clause reader]
    C --> L
    L -->|suggestion only| R
    R -->|doubt or accusation| V[Vision model reads the pages again]
    V -->|only what a page reader or arithmetic supports| R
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

The deployed process needs policy text, a hosted model or local model files, transient input documents and a persistent state volume. The offline evaluator has separate access to labels. Runtime code does not mount or read the answer set.

## Data model and boundaries

| Record | Identity and evidence |
|---|---|
| eval_jobs | Random ID and unique request fingerprint. Channel, claim and policy IDs, network flag and whether it is known, pending URL list, progress, attempts, timestamps and status. |
| result | Graded proposal. The desk never rewrites it. One case changes it after it was ready: a claim received earlier but read later turns out to hold the same invoice. The later claim then becomes a query with `duplicate_bill`, and the event is logged. |
| trace | Ordered files and pages, normalized image digests, OCR rows with vertical boxes and mean confidence, chosen observations, alternative bill reads, registry facts, exact factors and line allocation, policy snapshot with file hash and clause pages, reader state and timings. |
| bills | Normalized invoice identifiers for cross-claim matching in the same channel. Missing numbers use image digest and force review. |
| action | Single conditional write with decision, amount, adjustment, reason, time and unique request ID. The adjustment is a separate officer entry, not a rewrite of line evidence. |
| sync and receipt | Pending, Check status or Reconciled. Store both the submit acknowledgement and the status response. |
| hospitals | What an officer answered about a hospital's network, by normalized letterhead name. The evaluator's answers are kept apart. |
| events | Ordered per-job receipt, attempts, proposal, review and synchronization history. Application appends only. No tamper-proof guarantee. |
| State volume | Random job folder, numbered source JPEGs and local upload bytes. Signed URLs cleared after terminal processing. |

Four channels keep claims apart: `eval` for the test API, `desk` for officers' uploads, `history` for past claims and `trial` for the evaluator. The optional login `evaluator` reaches only `trial`, where it finds synthetic claims. Officers cannot open those, and their invoices never count against a real claim.

Two processes cannot take the same claim, because the row is claimed with one conditional update. If a claim is taken over after a crash, the late answer of the first process is dropped.

A fingerprint covers the code version, channel, claim, policy, network and ordered URLs or file hashes. A retry returns the same job, a failed job runs again, and a new release never replays an old answer. The first claim to present an invoice owns it, so resubmitting that claim is safe and a later claim with the same invoice is flagged with the earlier claim named. Bare numeric bill numbers are scoped to the hospital letterhead. `scripts.backfill` loads earlier claims so a new service is not blind to invoices that were already claimed. Continuation pages of one invoice are joined and repeated pages are counted once.

## Reading a page

1. **A label can sit anywhere in a row.** The next label ends its value, so two-column headers work. Spellings live in [vocabulary.py](app/vocabulary.py), apart from the parser.
2. **The last number in a bill row is the amount.** Serial, quantity and rate columns do not matter.
3. **Two independent readers see every page.** Tesseract and [RapidOCR](https://github.com/RapidAI/RapidOCR) (Apache-2.0, on the same machine, no network) find and read text in different ways. Both get the same straightened picture and both texts go through the same parser. [readings.py](app/readings.py) shows the officer the better reading and marks as `alone` every amount, name, date and number that the other reader did not print at the same height. A value read by one reader may raise a question. It never pays, rejects or accuses.
4. **The printed total is a checksum.** A forged total never adds up, so it survives as evidence. The same sum finds the table in a strange layout. The sum cannot see a digit that was misread alike in a row and in the total. The second reader does.
5. **Failing to read is never an accusation.** A page that misses its own "Carried forward" lost a row. Tax summary lines under rows that already reach the total are not charged again. A garbled name or age, a hole in the table or an unreadable row becomes a check for the officer, not a fraud flag.

## When the two readers differ

A claim with open questions or a fraud flag gets its pages read once more by a vision model before an officer sees it. The model only copies the page. Code then decides what to believe.

| What the model says | What code does |
|---|---|
| A value that one of the two page readers also printed | Believes it. It has now been read alike twice |
| A value that both page readers read differently from the model | Keeps what the two readers read |
| Bill lines that add up to a total a page reader also printed | Believes each amount that a page reader printed. An officer confirms any other |
| Lines that miss the printed total, with every amount seen twice | Flags a forged total |
| Another kind of expense beside an amount, or a room rate that is not printed | Leaves it to an officer |
| A date that another page of the claim also prints, or an operation that the bill names too | Believes it |
| A value only the model saw, such as handwriting | Shows it, and an officer confirms it. It never raises a fraud flag |

Whatever is still read by one reader only becomes a question that names it, such as "The bill amount for Pharmacy on page 2 is not clear enough to trust. Ask for a clearer photo of that page". A page that neither reader can make sense of is named too, because it may be a bill. A blank page is not.

OCR knows only English print. A page where it finds almost no words is probably handwritten or in Hindi, so the model gets two questions. It first copies every line in its own script, beside a [chart of the ten Hindi digits](app/hindi_digits.png), and then fills the fields from that copy alone. An officer confirms every such bill, even when it adds up, because one misread digit can change a row and the total alike. When it does not add up, the officer still sees the rows and is asked to check them. When the copied bill does not add up, the model copies the page once more in three larger, overlapping parts. That reading is used only when it adds up to the total seen the first time, so it can correct a digit and cannot invent a bill.

A forged total therefore cannot be tidied away by a helpful model. If the model is down, the first reading stands. The feature is off until a hosted model in an Indian region is configured. [Scores with and without it](EVIDENCE.md#with-and-without-the-hosted-model).

## Which clause does this treatment fall under?

Clause 3.2 makes five treatments wait 24 months, and clause 5.2 excludes cosmetic care, self-inflicted injury and care abroad. Hospitals rarely use the policy's words. They write "TKR", "Lichtenstein hernioplasty" or "NDVH". A word list alone would pay some of those claims by mistake, so two readers judge every treatment.

1. **Rules.** A word list with the common names and short forms gives the first answer, with or without a model.
2. **Hosted model.** It writes the treatment in plain English, names the item on the clause's list or says none, and answers yes or no for accident and exclusion. It must quote the policy and the hospital record. Code drops a quote that is not really there, and runs the word list over the model's plain English as a second net.
3. **Code compares them.** A waiting period rejects a claim only when both agree and the record does not call the treatment old or ruled out. If they differ, the claim becomes a query that shows the officer both quotes. The model cannot reject a claim alone, approve one or change an amount. Without a model, or when it cannot be reached, the word list decides alone, and it can reject.

A wrong model answer therefore costs an officer a look. It cannot cost the insurer or the patient money by itself. If the model cannot be reached, a claim inside the 24 months that the word list would pay goes to an officer. So does any claim whose record uses words that suggest clause 5.2, such as a cosmetic operation or poisoning. [Measured results](EVIDENCE.md#which-clause-a-treatment-falls-under).

## Explain the money

1. Reconcile names, dates and bill numbers. When discharge precedes admission, keep the flag, report the date that another page or the billed room days support, and show the officer what was printed. Use the sum of individual lines as total_billed. Compare separately with the printed total. Same-claim copies count once. Suspect evidence goes to query under §7.4 and never triggers automatic denial.
2. Get plan, DOB, first start and sum insured from GetPolicy. Compute completed age at admission. Cosmetic or self-inflicted care in the diagnosis or procedure is denied under §5.2, and named only in the history it goes to an officer. Check 30 days for illness and 24 calendar months for specified treatments. Exact boundaries qualify. Before 2027, same-day admissions go to review. Review missing or unfamiliar evidence.
3. Remove §5.1 items. Under §§4.1–4.2 apply min(1, daily limit / charged rate) only to room and linked services. Keep pharmacy, implants, diagnostics and consumables outside the cut. Round proportional lines half up to rupees. Labels CLM010 and CLM015 fit this order and rule out rounding only at the end.
4. Apply cataract cap under §4.3, then the sum-insured ceiling and §6.1 co-pay. For an adjusted subtotal S and final amount F, each running share is round(cumulative eligible × F / S). A line receives the difference from the preceding share. The differences telescope exactly to the final rupee total. Zero subtotal has zero allocation. The co-pay is a list of `percent, from_age, below_age`, so a policy may charge different ages differently. When a policy does not say whether the co-pay comes before or after a cap that applies, an officer decides. The same holds whenever both the sum insured and a co-pay change the payment. The desk then shows both amounts and proposes a query, and nothing reaches the core until an officer has chosen a decision, given a reason and pressed send.
5. Approve when only §5.1 items were removed and they are at most 5% of the bill. Any other positive proposal is partial. A supported zero is reject. An open check or fraud flag makes it a query. A query preserves a provisional estimate. Only a human can record an action.

| Plan | Room / ICU per day | Cataract per eye | Co-pay |
|---|---|---|---|
| SMART | 1% / 2% of sum insured | ₹40,000 | 10% starting at age 61 |
| FAMILY | ₹6,000 / ₹12,000 | ₹35,000 | None |
| SENIOR | ₹5,000 / ₹10,000 | ₹30,000 | 20% |

## Which rules apply

The client changes its rules from 1 January 2027. [rulebook.py](app/rulebook.py) lists each version with the date it starts, and the admission date picks one. The day we read a claim does not matter, so a claim that waits in the queue across New Year keeps its own rules, and nobody has to deploy at midnight.

| From | Day-care claims | Outside the network | Both co-pays together |
|---|---|---|---|
| The start | An officer checks same-date claims | No extra co-pay | |
| 1 Jan 2027 | Their own type, without a room limit | 15% | At most 30% |

The step order stays as above. For day care, step 3 leaves out the room limit. In step 4 the two co-pays are added and taken once, last. The next change of rules is one more entry in that list, or a new field when it is of a new kind.

The desk takes the network from the officer's upload, then from what an officer answered about the same hospital before. We were given no list of network hospitals. If neither is known, the claim shows both amounts and asks. The test hook always sends the network itself, and its senders cannot teach the desk anything about a hospital.

An admission date that cannot be read, or that differs between pages, always goes to an officer, so a doubtful date never picks the rules alone.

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
- Python fractions make rounding inspectable. The clause reader reads every limit out of the policy wording with an exact quote, and matches an expense no rule recognises to one the policy names. Code drops a quote that is not in the PDF, a number the quote does not contain and a unit that does not fit. The limits are read once per wording and saved.
- Two checks watch the policy. Plain code reads each number from the clause at the time of the claim, so a changed percentage or age is followed. A sentence it does not know sends the claim to an officer. The model catches what that cannot, such as two limits swapped, and says what the clause now means. Its disagreement is shown but does not stop claims, because one wrong reading would stop every claim on that plan.
- An expense no rule recognises gets three short questions. Which treatment? Which item printed in clause 4.2 or 5.1 is it? Are those two really the same thing? Code offers only names that stand in this policy. The line is settled when all three agree and all such lines together are at most 5% of the bill, so a wrong answer can move little money. The officer sees which policy item it was matched to. A room, a larger amount or any disagreement goes to an officer. [How often it is right](EVIDENCE.md#expenses-no-rule-knows).
- The 0.5B model's opinion on which waiting period fits a diagnosis was removed on 22 Dec. It disagreed with the rule on 19 of 40 diagnoses and was wrong each time. The job came back with a hosted 235B model, because [that one passed](EVIDENCE.md#which-clause-a-treatment-falls-under). It runs only when a hosted model is set.
- The local clause reader never receives patient identity. The hosted treatment check, second reading and chat work on the claim's own pages, so they need a model that runs in India. Chat sees one claim only. With a hosted model it must name the evidence it used, and code drops an answer whose numbers are not in that evidence. An answer about the decision or the payment must rest on facts that code worked out, because a page can print "approved in full". A question that names another claim is refused. Otherwise word matching finds the closest checked fact, clause or page row, or refuses.
- FastAPI, SQLite and an in-process worker simplify a solo pilot. One process only. Restart requeues processing rows. A second instance could reclaim an active job. Do not scale replicas without expiring leases, a concurrent invoice index, shared private storage and PostgreSQL transaction tests. Use [Playwright](https://github.com/microsoft/playwright) for browser checks outside the service.
- One Compose stack on [one server in Mumbai](docs/HOSTING.md). The one managed service that reads claim pages is the hosted model, Bedrock in Mumbai. An on-prem install can use the local model instead.
