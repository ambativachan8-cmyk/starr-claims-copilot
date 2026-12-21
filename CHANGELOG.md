# Change log

## 21 December 2026 · Inpatient baseline

- Replaced the placeholder worker with local page reading, source coordinates, retries and a three-plan payment ledger.
- Added conflict checks, a local model with independently checked citations, officer actions and SOAP reconciliation.
- Checked the labels only in the evaluator after inference. Logged the six decision disagreements and the date conflict.
- Added a local HTTP probe, synthetic tests and Compose configuration.

## 22 December 2026 · Attack our own baseline

An independent claim set, written without sight of this code, scored the 21 December build at 25 of 48 decisions with 26 false fraud flags. The supplied pack had hidden this.

- Read labels and amounts by position-independent rules. Join two-page bills. Accept common Indian date and total formats.
- Correct shadow and sideways photos. Use the bill's own total to detect a misreading.
- Stop turning reading failures into fraud flags. CLM048 had been wrongly flagged because 31 was read as 3.
- Approve claims that lose only minor §5.1 items, as the supplied labels do.
- Name the earlier claim behind a duplicate invoice, and backfill earlier claims.
- Rerun failed requests and never replay an answer from older code. Follow verified redirects. Survive one corrupt file.
- Replace the single fixed clause question with two useful ones. The old prompt got 4 of 20 unseen expenses right, the new one 16 of 20 with the same model.
- Quote whole clauses. §2.1 had been cut at "Section".
- Read pages in parallel. Mean time per claim fell from 7.8 s to 2.8 s with saved policy lookups, including extra readings of difficult pages.

**Second and third exams.** Two further claim sets with new hospital layouts scored 16/40 and 13/40 on first attempt. [Results](EVIDENCE.md) lists them beside the scores after these fixes.

- Read boxed forms, white-on-black headings, values printed under their label, paise columns and sentences.
- Combine several readings line by line when no single reading is complete.
- Send a claim to an officer when a waiting-period condition appears outside the diagnosis. During development, one smudged label had turned a rejection into a payment.
- Treat falls and dislocations as accidents. One had been rejected under the 30-day illness wait.
- Call a date impossible only when it was read clearly.
- Let an officer accept an approval that leaves out minor §5.1 items. The desk had refused its own proposal.
- Answer questions about the line the officer names, not only the largest deduction.

## M7 · Pending

The Scale portal announces a new claim type and a co-pay rule for 23 Dec 2026 at 10 AM IST. No invented behavior has been shipped. Record the actual wording, access time, inputs, precedence, tests, before/after measures, release evidence and rollback here once available.
