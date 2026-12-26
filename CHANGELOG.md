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

**Fourth exam, sealed until the code was frozen.** It scored 43 of 60 on first attempt, with 35 of 36 on claims in the organizer's style and 8 of 24 on new hospital designs. It found one unsafe approval and eight false fraud flags.

- Deny cosmetic care under §5.2 however it is worded. One cosmetic nose operation had been proposed for payment.
- Start the medical story after the letterhead. "Satguru Hospital & Trauma Centre" had counted as an accident and waived the 30-day wait for a fever.
- Never flag an abbreviated name such as "Kr." for Kumar, or an age read as 173 or 1.
- Read gross and net columns, day-wise bills, section subtotals, `21-Nov-26` dates and "Page | of 2".
- Accept several room stays when each is within its limit.
- Find a bill table by its arithmetic. A column that adds up to the printed total is the bill.
- Keep a claim alive when one page breaks or a link is dead, and stop a claim that keeps crashing the service.
- Read a label and the cell beside it when a hospital prints no colons. "Patient · Mr. Thomas Chacko" above "Age and sex" had been read as a patient called "Age and sex", which raised a false fraud flag. Found by a fifth exam.
- Remove the model's opinion on the diagnosis. It was wrong on 19 of 40.
- Give the model a job it does well. It reads all 19 limits in the three policies and quotes each one, and code checks the quote. Before this it never ran on the client's claims.
- Send a claim to an officer when a rule's number is no longer printed in the policy, with the model on or off.
- Give the reader its own network address. After a desk crash it had stayed attached to a dead one.
- Cap how many decisions a desk can send to the core.
- Add a check that installs the whole stack from nothing, kills it mid-claim and carries on.
- Give officers named logins, India time, lakh grouping, plain reasons and a link to the earlier claim behind a duplicate.

**Second reading and hosted model.** Built and tested with stand-in replies, then [scored with a real model](EVIDENCE.md#with-and-without-the-hosted-model).

- Read a doubtful claim's pages again with a vision model before asking an officer or raising a flag. Code keeps only what the OCR text and the bill's own arithmetic support.
- Accept any OpenAI-compatible model, and show what each claim cost in rupees.
- Answer officers' own questions from one claim, and drop an answer whose numbers are not in the evidence it names.
- Fix the Compose check. Its first run failed because it gave the desk an empty password, which our own Compose file refuses. The full install had not been proven, although an earlier note here implied it.
- Remove an old page-reading experiment.
- Wait before each retry, so a claim survives a server or file host that needs time to come back. New claims go first. The first full Compose run in CI found this.
- Open the review page for a bill that charges both a ward and an ICU. It had crashed for the officer although the API answered.
- Search the policy, ledger and fraud checks when no model can answer an officer's question. "What is the room limit?" had returned an unrelated bill row.
- Tell a piece of a date apart from a skipped bill row, so a forged total beside a side panel is named.
- Check every treatment against the waiting-period and exclusion clauses with a hosted model. Our word list had caught 21 of 109 treatments written in other words, such as "TKR" for knee replacement. With the model the desk catches 108.
- Reject for a waiting period only when the rules and the model agree. An independent review showed the first version rejecting valid claims, such as gall stones with kidney failure.
- Never reject for a surgery that is only planned, ruled out or years old. A second independent review found this gap.
- Send a claim inside the 24-month wait to an officer when the hosted model cannot be reached. The outage had been a small note on the page.
- Treat one odd model reply as "unsure". It had switched the reader off for the whole claim.
- Borrow an AWS role for an hour at a time on a Google Cloud server, so no cloud key is stored.
- Refuse links whose IPv6 address hides a private IPv4 address.
- Read Hindi bills whose rows add up to a total OCR can see but not name. An officer confirms the amounts.
- Read 3-11-26 as 3 November, not 11 March, and translate Hindi treatments into English words.
- Install without a local model when a hosted one is used. The setup script had always downloaded and started both, stopped before loading history if the model check failed, and never saved the model's price.
- Borrow the AWS role again when Bedrock refuses the key. One early refusal had switched the model off until the hour ran out.
- Pause after a failed AWS call, so a silent server delays one page and not every page.
- Skip a silent model for a minute after two calls with no answer. Each waiting claim had sat through the same timeouts.
- Tell the officer when the second reading of doubtful pages got no answer.
- Prove the production setup in CI with a pretend Google, AWS and model. The local model is now a separate on-prem check.

**Attack on the money.** Two independent reviews tried to make the desk pay a wrong amount, one with a dishonest stand-in model and one with doctored bills. None of these faults had appeared in our claim sets.

- Never let the model rename a bill row OCR read, set a room rate that is not printed, or change an amount by ₹10 or more, without an officer. A swapped "Nursing" and "Pharmacy" had changed the payment.
- Send a procedure or an age that only the model saw to an officer. An invented fracture had waived the 30-day wait.
- Check quantity × rate on every bill row that prints both, and notice a rebate or a lower net amount after the total.
- Ask which eye was operated when a cataract claim goes over the cap for one eye.
- Keep the co-pay in the provisional amount when the diagnosis cannot be read.
- Let an officer approve the amount without its §5.1 items after a query. The desk had accepted only the full bill.
- Send words that suggest §5.2, such as "abdominoplasty" or "rat poison", to an officer without needing the model.

**An outside review with 28 new claims.** First attempt 25 of 28 decisions, 26 of 27 amounts, one false fraud flag, no unsafe approval.

- Join a bill number that OCR split, as in "KIMS-IP-88 136". Its first half matched another patient's bill and raised a false duplicate flag.
- Read the daily rate printed in brackets for each stay, so an ICU and a ward that are both within limits need no officer.
- Stop retrying a link the file host refuses. One dead link had kept a claim waiting through every retry.
- Try the next address of a file host when one address is down.
- Load the certificate store once instead of for every file.
- Show officers a page that explains a slip in the form. It had been raw JSON. Show fraud flags in the queue.

## 23 December 2026 · Live in Mumbai

The desk has run at <https://starr.34-93-14-134.sslip.io> since 22 December, on one Google Cloud server. [Hosting](docs/HOSTING.md) lists what was proven there and what was not.

- Borrow the AWS role with the server's real Google identity. Bedrock answered with the one allowed model and refused another.

**Testing the live server found a double payment.** An invented claim held two photos of one bill. The server read the number on one of them as `SMMH/327/I1P` instead of `SMMH/327/IP`, counted two bills and approved ₹181,600 where ₹90,800 was due. The laptop had read both correctly.

- Two bills in one claim with the same total and as many rows are now one bill. If their numbers truly differ, an officer decides.
- A bill number that differs only by look-alike characters, such as O and 0, now counts as the same bill across claims.
- Stop calling the hosted model after ₹150 in a day or ₹1,100 in all and let the rules carry on. The evaluation address is public, so a stranger could have spent the credit.
- Run a claim again when the same request comes back after a core outage. The old answer, a query for ₹0, used to be repeated.
- Stop dead or malformed links from holding up the only worker or losing the other files.
- Let an officer record the outcome of a query once the hospital replies. Every other decision stays final.
- Say why a claim failed, list it as waiting, and show a page when the login is cancelled.
- Say "no evidence" when most words of a question appear nowhere in the claim.
- Stop the installer when the sandbox refuses its login. Without it every claim goes to an officer.
- Move the pilot into a [rollout plan](docs/ROLLOUT.md) with five days, owners and risks.

**Built after that release.** Went live on 23 December as build `1bcf5f2`.

- Read every limit, percentage, age and wait from the policy PDF, and stop on wording the rules do not know. A co-pay that starts at 70 had been charged to a 67-year-old.
- Run a claim again when the policy PDF changes. The old answer used to be replayed.
- Never raise a fraud flag from a date, age or birth date that only the model saw.
- Compare a page with its own "Carried forward", and read it again when a row is missing.
- Do not charge "Taxable value" and "GST" lines twice. Read slips that print the amount first.
- Pay two invoices that happen to share a total. Two photos of one bill are still paid once.
- Keep a Hindi page upright, and make the model copy such pages line by line first.
- Know implants, drug groups and short test names. Eight right amounts had gone to an officer without need.
- Answer about the expense the officer names. "Attendant charge" had returned nursing charges.

**A strict security and reliability review** reproduced 16 faults. Thirteen are fixed.

- Read phone photos with an embedded second picture, photos above 25 megapixels and multi-page TIFF files. They had been refused.
- Draw PDFs in a separate process with a time limit. A 737-byte file had frozen the whole desk.
- Send one final decision per claim to the core, even when it was uploaded twice, and hold the write limit against simultaneous clicks.
- End a claim that makes no progress for ten minutes, a download after 30 seconds, and reclaim a claim whose outcome could not be saved.
- Treat a maintenance page from the core, or a reply without a reference, as a fault.
- Hide officers' uploads from the public API, limit request sizes and keep signed links out of the log.
- The last three were fixed on 23 December. After a core outage, the claim that arrived later is named as the duplicate. Papers that do not match a policyholder no longer use up an invoice number. Ten wrong passwords from one address stop further tries for 15 minutes.

## 23 December 2026 · Learning from every miss in exam 6

- Read ledger bills by their running balance. When each balance is the one before it plus the charge, every row has proved itself.
- Read white print on a dark side panel, "4 x 5,000" in small type under an item, and doctors' short forms such as "Dx", "Imp" and "Rx done".
- Read labels printed in Hindi and English. The spoiled Hindi half had hidden the total, the age and one patient's name.
- Read "4x7,500" without spaces. The room rent for four days had been taken as one day's rent, which cut the proposed payment to less than half.
- Judge a name by how clearly the name itself was read, not its whole row. A smudged Hindi word beside a clear name could turn a bill made out to another person into a mere note.
- Prefer the reading of a page whose rows add up to its total. Two honest tax invoices had been called forged after a worse reading was chosen.
- Repair one misread digit when the right figure is printed on the same row and makes the bill balance.
- Count Lichtenstein's operation as an inguinal hernia, which has a 24-month wait. The doctor's note need not say "hernia".
- Pay for blood tests before an operation in full. "Pre-operative" had tied them to the room limit.
- Say that the claim has no evidence when an officer asks why an expense was cut that is not on the bill. The chat had answered with the largest deduction instead.
- Tell browsers to use HTTPS only on a public desk.

**A hunt for wrong payments.** An independent agent ran the desk on bills made to deceive it and reproduced ten faults. All ten are fixed.

- A discount printed inside a row could be undone to make a forged total add up.
- "1 x 5,000" printed beside a different amount is now a question.
- Two rooms on a day-wise bill were averaged, which hid the one above the limit.
- Two rooms without a daily rate were averaged too, and "3 days" in the room's name was ignored.
- When an officer paid a claim, only copies that arrived later were flagged. Now every undecided copy is.
- A claim held for a wrong name kept no invoice number. If an officer paid it anyway, its copy could be paid as well.
- Invoices 1001 and 1101 with equal totals were taken for two photos of one bill.
- A higher total further down the bill was ignored.
- Refunds, discounts and a misread ledger row were called forgery. They are now a question.
- "Insured / Patient:" was read as a patient called Insured, which accused an honest patient.

**The officer's desk**

- Answer "How is the payable amount calculated?" and "Why was 14,200 deducted?". Say there is no evidence when the named test was never billed.
- Return to the decision after saving it. The page had jumped to the top.
- `python -m scripts.demo` opens a desk with invented claims, for anyone without the claims pack.

**More wrong payments, found by hand and with random claims.** All were reproduced before they were fixed.

- A birthday or a policy start on 29 February moved an age or a waiting period by one day.
- More room days than the stay were paid when the rent was within the limit, with one room or with two.
- "Fracture in 2010" in the history waived the 30-day wait for a new illness.
- The cataract cap was applied to pneumonia because a cataract was also noted.
- The rest of a policy clause that ran on to the next page was ignored. So was a deductible printed in section 7.
- Follow plain rewordings of the known clauses, such as "aged seventy or above", "20 per cent", age bands and one co-pay for each age group. Any added condition still goes to an officer.
- Check the payment rules against a second, simpler calculator on 700 made-up claims in every test run.

**Handwriting**

- Copy a handwritten page beside a chart of Hindi digits, then fill the form from the copy. The model had read many a Hindi 1 as a 9.
- Show the officer the rows of a handwritten bill that does not add up. The desk had shown nothing.
- Stop calling a handwritten bill forged because of stray marks that OCR took for amounts.

**The service**

- Add an optional login for an evaluator, which reaches only synthetic trial claims.
- Fix two workers taking one claim, a late worker overwriting a newer answer, and a hanging core blocking the queue.
- Flag a copy that an officer paid while the first claim was still being read. Do not blame a failed claim that is sent again with new links.
- Send a claim to an officer when the core record is incomplete. It had failed.
- Refuse chat questions about another claim, and never repeat a decision that is only printed on a page.
- Say in words what the core holds, and fold its raw reply away.

**A seventh exam.** It scored 19 of 30 decisions and 28 of 30 amounts on first attempt, with nothing wrongly approved or rejected.

- Know more bill titles, read two tables side by side, and do not charge a group heading and its items twice.
- Settle a small expense the rules do not know when the model matches it to an item printed in the policy and a second question confirms the match. It had always gone to an officer.
- Never let one rare misread digit prove a forged total. Most readings must agree with the amount, and the second reader's objection now reaches an officer.
- Accept a discount printed in its own row when the row proves it.
- Treat a companion's bed as an attendant charge, not as the patient's room.
- Answer both parts of a question such as "Why was nursing reduced, and did the patient have surgery?". The desk had answered the first and said nothing about the second.
- Tell the chat the plan's room limit. Asked for it, the hosted model had given the billed rate, and an answer about a limit now needs evidence about one.
- Say that a claim does not show something, never that it did not happen, and never answer a question about the patient with a policy clause.
- Say "Plan limit not read" when a policy hides its room limit. The page had shown a placeholder of ₹100 crore a day.
- Split the payment rules, the bill row reader and the worker into named steps. All 348 practice claims gave identical results.

**An independent review.** An agent that had not seen our work worked 37 hard claims out by hand and compared them with the rules.

- Pay an implant or a test in full when its row also names the theatre or the operation, as in "Implant (OT)". It had been reduced with the room, without asking anyone.
- Hold each room to its own limit when a stay in several rooms goes to an officer. The amount shown had been the full bill.
- Do not take "GST on room" for a second room.
- Show one cataract limit when the procedure names one eye. An officer still checks.
- Ask an officer when the order of the sum insured and the co-pay changes the payment, and show both amounts and the difference. The desk had settled it alone.
- Ask an officer before refusing a bone broken by disease in the first month.
- Say that an advance or a discount is not subtracted from the amount shown.
- Stop treating a fracture caused by disease as an accident.
- Look again at a handwritten bill that does not add up, in larger parts. The new reading counts only when it adds up to the total seen before.
- Remove the PostgreSQL driver, which nothing used, and a second way to run the desk locally.

## 24 December 2026 · An eighth exam

It scored 17 of 30 decisions and 28 of 30 amounts on first attempt, with nothing wrongly approved or rejected. [Results](EVIDENCE.md) keeps that score apart from the later ones.

- Pay an interim bill once when the final bill contains it. The desk had added the two.
- Do not take the total of one day for the total of the bill.
- Read `.08` as `.00` when it is the only fraction on the whole bill.
- Flag a day that no calendar has, such as 31 Nov, when it is printed twice.
- Do not take the date on a supplier's invoice for another stay.
- Do not ask an officer to confirm "medical management" as an operation.

## 24 December 2026 · A ninth exam, on the live build

It scored 27 of 36 decisions and 32 of 36 amounts on first attempt, and 18 of 18 on claims in the organizer's style. Two claims were settled for a wrong amount without an officer. [Results](EVIDENCE.md) keeps that score apart from the later ones.

- Pay the last column of a bill that prints Gross, Discount and Net.
- Read a pharmacy cash memo, and any page whose rows end in money, as a bill.
- Count a bill once when page 1 sums up the items on the next pages.
- Leave out an interim bill when the final bill says that it includes every amount of it.
- Ask about one shaky digit in an age instead of raising a fraud flag.
- Accept two names for one illness, such as "Fibroid uterus" and "Multiple fibroids of uterus".
- Open a claim on its bill, and show the first open question in the queue.

## 24 December 2026 · M7, the client's rules for 2027

**Why.** Starr Health approved two changes for its new policy year. The full request appeared on the portal on 24 December. It was not there at 01:28, and we copied it at 14:17. Finished on 24 December 2026. [Results](EVIDENCE.md#builds) names the build that is live.

**What changed**

- Pick the rules by admission date. Claims admitted from 1 January 2027 follow the new rules, and earlier ones keep today's. [rulebook.py](app/rulebook.py) holds one entry per version.
- Add day-care claims. A claim is day care when the discharge summary says so, or when admission and discharge share a date. The room limit and its proportionate cut do not apply. Non-payable items, waiting periods, the cataract limit and co-pays still do.
- Add a 15% co-pay at a hospital outside the network, after all other deductions and on top of the plan's own co-pay, held to 30% in all.
- Add `claim_type` to the test hook result. Nothing else in it changed.
- Show the claim type in the queue, on the claim and in the reason. Cite both new rules beside the policy clauses.
- Let the officer say whether a hospital is in the network when nobody knows. The claim is then worked out again, and the desk remembers the answer for that hospital.
- Read `05/01/27` as 2027. It had been read as 1927, so the new rules would never have started for such a bill.

**Before and after.** 14 new claims worked out by hand, run through the test hook: 7 decisions and 5 amounts right before, 14 and 14 after. Repeat it with `python -m scripts.new_rules`. The 414 older practice claims gave the same answers. On 24 unseen claims, written by an agent that did not see this code, 23 decisions and all 24 amounts were right at the first attempt. [Results](EVIDENCE.md#the-rules-for-2027).

**Claims already in the queue**

- The admission date decides, not the day we read the claim. A 2026 claim that waits until February keeps the rules of 2026.
- Results saved earlier are never rewritten. They are served as `inpatient`, which is what they were.
- The database gains one column and one table when the desk starts. The older build still works with both, so going back is safe.
- An undecided proposal for a 2027 claim that an older build worked out carries a warning to upload it again.

**Our reading, for the client to confirm**

- A same-date claim whose papers name no treatment on the list, such as dengue, goes to an officer. The request calls it day care, but lists what day care pays for.
- A summary that says day care for a stay of more than one night goes to an officer when the room limit would have changed the amount.
- The 30% ceiling is for the two co-pays added together. It would not lower a plan that asks more by itself. No plan does today.

**Found while the blind exams ran**

- Send a lens operation to an officer when its papers never say cataract. "Senile lens opacity" with a new lens had been paid in full inside the 24-month wait, and above the cataract limit after it.
- Accept `claim_type` in `scripts/probe.py`. It had called every correct result wrong.
- Leave an ICD code after a slash, as in "Pneumonia / J18.9", out of the diagnosis.

**Found on the live desk the same evening**

- Send a claim to an officer when one bill equals a line of another. "Pharmacy 6,000" on the hospital bill and a pharmacy memo of 6,000 had both been paid. [The check](EVIDENCE.md#sixteen-claims-through-the-live-hook) that found it.

## 25 December 2026 · Clearer desk and the 24-hour rule

- Send a claim to an officer, citing clause 1.1, when clearly printed admission and discharge times show less than 24 hours. A printed 19-hour stay had been paid. The amount stays, and nothing is rejected for this. A missing or unclear time changes nothing. Day-care claims under the 2027 rules and cataract surgery are left out.
- Show "Amount not confirmed" on the desk when a bill was not fully read or does not add up, with the amount read so far below it. The API result is the same.
- Show the median and the slowest 10% from receipt to final decision on the queue page, with the claims still open and the override rate. A saved query is not a final decision.

## 26 December 2026 · Two independent readers

A digit misread alike in a row and in the total passed the sum check. Now a second reader, RapidOCR, reads every page beside Tesseract, on the same machine.

- Only what both readers read alike may be paid, reject or accuse. Any other amount, name, date or bill number becomes a question that names the field and the page, unless the vision model settles it with one of the two readers.
- Name a bill total that is not printed, and a page that neither reader can make sense of. Such a page had been passed over.
- Undo most of the blur of a shaky photo before Tesseract reads it.
- Remove what this makes unnecessary: rereading at five sizes, votes between those readings, repaired digits and rows, separate reading of corners and side panels, and most uses of the OCR's own confidence.
- Ask about a patient whose name only resembles the member's. Sunita is not Anita, and Mohan Rao is not Mohan Menon. Spellings of one name still pass.
- Read "2100 hrs", "9 PM" and a time before a weekday, so those stays under 24 hours are seen too.
- Do not lift the 2027 room limit for "Day care: N/A" or the letterhead of a day-care centre.
- Ask an officer when a stay comes again under another bill number.
- Find a copied bill with a bare number when a line stands above the letterhead.
- Show the officer's amount and decision at the top of a claim and in the queue once the decision is final.
- Compare what each reader understood as well as the text: the kind of room, its rate and days, the times of a stay, discounts and day care.
- Count a pharmacy slip that repeats one row of the bill once, and never add an advance-payment receipt to the bill.
- Keep the reader that knows the treatment. "Hysterectowy" beside "Hysterectomy" had missed the 24-month wait.
- Never take the heading of a table, or a bill row beside it, for a patient's name. The wider form of this was found by exam 13 and fixed after it.
- Ask nothing when both readers name the same known operation and differ by one letter. On Linux Tesseract read "with IOL" as "with OL", which sent two of the organizer's cataract claims to the model or an officer for nothing.
