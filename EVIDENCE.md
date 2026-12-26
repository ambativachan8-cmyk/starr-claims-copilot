# Evidence register · 26 December 2026 IST

**Scope** • Synthetic organizer data and the remote sandbox. No official hidden score is known. No points are claimed.

| In short | Result |
|---|---|
| Organizer labels, on the server | 20/20 decisions and amounts, 100/100 fields |
| Claims never seen before, organizer's style, six exams | 114/117 decisions |
| Claims never seen before, unfamiliar hospital designs, nine exams | 98/187 decisions. Nearly all the rest went to an officer |
| of which the latest, exam 11, on build `883a814` | 11/24 decisions, 16/24 amounts. The other 13 went to an officer |
| Exam 13, on the build with two readers, `ec2f48b` | 24/30 decisions, 27/30 amounts. The other 6 went to an officer |
| The rules for 2027, claims never seen before | 23/24 decisions, 24/24 amounts, 24/24 claim types |
| Settled without an officer and wrong, on all 304 of those claims | 1 wrong approval and at least 2 wrong amounts, since fixed |
| Time and model cost, 60 organizer claims on the server | 8.1 s on average, 18 s at the 95th percentile, ₹0.17 a claim |

These rows count the nine exams sealed until the code was frozen: 4, 5a, 5b, 6, 7, 8, 9, 10 and 11. Two earlier exams scored lower and are listed below. The exam claims were written by separate Claude agents. They and their answers stay outside this repository, so exam scores cannot be repeated from it. The tests, the policy checks, the Compose install and the demo can.

### Builds

| Build | Where it ran |
|---|---|
| `240ca39` | On the live desk from 26 Dec. `ec2f48b` with a wider heading rule and one fewer needless question. All four CI jobs passed. In a throwaway copy on the server with an empty database, five of the organizer's claims, CLM002, CLM004, CLM028, CLM046 and CLM058, gave the approved answers with the hosted model on and with it off. Before this fix CLM046 had gone to an officer. The same readers and rules, without the model, gave the approved answer in every field for all 60 on the server |
| `ec2f48b` | [Two readers](#two-readers) on every page. All four CI jobs passed. In a throwaway copy on the server it read 13 claims. It sat exam 13. Never on the live desk |
| `2d990a5` | On the live desk from 25 Dec, about 17:57, to 26 Dec. All four CI jobs passed. All 34 application files in the running container match it. 90 records, 451 log entries and 2 hospitals compared before and after, none changed. An invented claim with a printed 19-hour stay, sent to the live hook, came back as `query` with the amount unchanged at ₹9,890. Its code is `8cf0746` |
| `8cf0746` | `883a814` with a clearer desk and [the 24-hour check](CHANGELOG.md). On a Windows laptop 839 tests passed and 3 were skipped. With OCR and rules alone, the organizer's 60 claims gave the same answers as `883a814` |
| `883a814` | On the live desk from 24 Dec, about 21:12, to 25 Dec. All four CI jobs passed. 80 records and 410 log entries compared before and after, none changed. Its code is `399894c` |
| `399894c` | `b30a3ae` and one fix from [the check on the live desk](#sixteen-claims-through-the-live-hook) |
| `b30a3ae` | On the live desk from 24 Dec, 20:29. All four CI jobs passed. The 63 records and 359 log entries on the server were compared field by field before and after, and none changed. Its code is `1afb04d` |
| `1afb04d` | The release with the rules for 2027: `c95d54d` with [three small fixes](#the-rules-for-2027). In a throwaway copy on the server all 786 Linux tests passed, the update and the rollback kept every record, and the evaluator's steps passed with one real sandbox decision |
| `c95d54d` | Sat exams 5b and 10 in a throwaway copy on the server. Never on the live desk by itself |
| `ebe4700` | On the live desk from 24 Dec, about 01:50, until that release, and kept on the server for a rollback. All CI jobs passed, and it sat exam 9 |
| `434a344` | On the live desk from 23 Dec, 17:26, and kept on the server for a rollback |
| `0bc9cf2`, `9c0efb4` and later | On the same server in a throwaway copy of the container, with the hosted model. Not on the live desk |
| `3909e57` | On the same server in a throwaway copy of the container, with the hosted model. Not on the live desk |
| Older builds | Named beside each result. Results without a place ran on one Windows laptop |

## What we measured

### Unseen claims, first attempt

| Exam | Build | Decisions | Payable exact | Wrong approvals | Wrong rejections | Needless queries | False fraud flags | Missed fraud |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 2, agent without sight of the code | 22 Dec, early | 16/40 | 12/40 | | 1 | | 2 | 3 |
| 3, same agent, new layouts | 22 Dec, mid | 13/40 | 16/40 | 0 | 0 | 27 | 0 | 4 |
| **4, new agent, sealed until the code was frozen** | `388db51` | **43/60** | **45/60** | **1** | **0** | **16** | **8** | **2** |
| of which organizer-style claims | | 35/36 | | 1 | 0 | 0 | 0 | 0 |
| of which four new hospital designs | | 8/24 | | 0 | 0 | 16 | 8 | 2 |
| **5a, another new agent, sealed until the code was frozen** | `a4e9b1b` | **24/30** | **29/30** | **0** | **0** | **6** | **2** | **0** |
| of which organizer-style claims | | 18/18 | | 0 | 0 | 0 | 0 | 0 |
| of which new hospital designs | | 6/12 | | 0 | 0 | 6 | 2 | 0 |
| **6, another new agent, new designs only, scored on the server** | `6c0b2a4` | **20/40** | **28/40** | **0** | **0** | **20** | **7** | **1** |
| **7, another new agent, new designs only, scored on the server** | `0bc9cf2` | **19/30** | **28/30** | **0** | **0** | **11** | **0** | **1** |
| **8, another new agent, scored on the server** | `9c0efb4` | **17/30** | **28/30** | **0** | **0** | **13** | **0** | **1** |
| of which the organizer's plain layout | | 10/12 | 12/12 | 0 | 0 | 2 | 0 | 0 |
| of which new hospital designs | | 7/18 | 16/18 | 0 | 0 | 11 | 0 | 1 |
| **9, another new agent, scored on the server** | `ebe4700` | **27/36** | **32/36** | **0** | **0** | **9** | **1** | **0** |
| of which organizer-style claims | | 18/18 | 18/18 | 0 | 0 | 0 | 0 | 0 |
| of which new hospital designs | | 9/18 | 14/18 | 0 | 0 | 9 | 1 | 0 |
| **5b, by the author of 5a, sealed on 22 Dec, scored on the server** | `c95d54d` | **28/30** | **30/30** | **0** | **0** | **2** | **0** | **0** |
| of which organizer-style claims | | 18/18 | 18/18 | 0 | 0 | 0 | 0 | 0 |
| of which hospital designs not in 5a | | 10/12 | 12/12 | 0 | 0 | 2 | 0 | 0 |
| **10, the rules for 2027, another new agent, scored on the server** | `c95d54d` | **23/24** | **24/24** | **0** | **0** | **1** | **0** | **0** |
| of which organizer-style claims | | 15/15 | 15/15 | 0 | 0 | 0 | 0 | 0 |
| of which new hospital designs | | 8/9 | 9/9 | 0 | 0 | 1 | 0 | 0 |
| **11, another new agent, scored on the server** | `883a814` | **11/24** | **16/24** | **0** | **0** | **13** | **2** | **1** |

This is the only table that estimates claims we have never seen. The hidden claims should look like the organizer's pack, where the frozen builds decided 114 of 117 correctly. On the harder unfamiliar designs, half or more still go to an officer. Exam 6 confirms that on harder pages: phone photos, tax invoices, carried-forward pages, pharmacy slips and Hindi. It ran through the evaluation API in a throwaway copy of the live container with the hosted model, at a median of 14.3 s and a maximum of 42.5 s a claim. No claim cost more than ₹1.74. Exam 7 ran the same way at a median of 16.1 s and a maximum of 26.4 s, and no claim cost more than ₹1.33. Its amounts were nearly all right. The 11 needless referrals were mostly small items under everyday names. Exam 8 ran once on 24 Dec at a median of 13.4 s and a maximum of 21.0 s, for ₹22.65 in all and at most ₹1.26 a claim. It read 129 of 150 fields exactly as the answer sheet words them. 16 of the other 21 are the doctor's wording of the diagnosis, such as "Snake bite, right foot" for "Snake bite". Exam 9 ran once on 24 Dec at a median of 9.4 s and a maximum of 37.3 s, for ₹19.91 in all and at most ₹1.98 a claim. **It also settled two claims for a wrong amount without asking anyone:** ₹83,930 where ₹77,935 was right, and ₹16,280 where ₹18,782 was right. Exams 5b and 10 ran once each on 24 Dec, both at a median of 7.9 s and a maximum of 21.6 s and 18.9 s, for ₹13.88 and ₹11.50 in all. They read 147 of 150 and 119 of 120 fields exactly. All three claims sent to an officer without need show the right amount. The files of 5b had SHA-256 `92cd8573…c08fe0` when sealed on 22 Dec, and the same on the day they were used. Its pages are cleaner than those of exams 6 to 9, so its score does not cancel theirs. The author of exam 4 first reproduced all 20 organizer labels from the policy text, then worked out its own answers. Blank cells were not recorded at the time.

### Exam 11, on build `883a814`

On 25 Dec a new agent that saw only the brief and the policies wrote claims with simulated folded photos, handwriting, Hindi, split bills and discounts. Build `883a814`, live at the time, sat them in a throwaway copy on the server, with the hosted model. These are first attempts. Build `2d990a5` adds a clearer desk and the 24-hour check. It has not sat this exam and was not changed to fix these misses, so expect them still.

| 24 claims | First attempt |
|---|---:|
| Decisions | 11/24 |
| Payable exact | 16/24 |
| Paid or rejected wrongly | 0 |
| Sent to an officer without need | 13 |
| Planted frauds flagged | 3/4 |
| False fraud flags | 2 |
| Names, admission and discharge dates | 24/24 each |
| Total billed | 17/24 |
| Mean error of the amount shown | ₹22,007 |
| Median and longest time | 16.9 s and 63.4 s |
| Model cost per claim | ₹0.92 |

- **The amount shown can be far too low** on a bill printed day by day, on a running ledger with the pharmacy inside it, and when names and amounts are scanned apart. All of these went to an officer.
- **Without the model**, on 14 further claims kept apart until the end: 4/14 decisions and 2/14 amounts. None was paid or rejected wrongly.
- **With the hosted model**, build `883a814` then got 4/14 decisions and 7/14 amounts on those 14 claims, with none paid or rejected wrongly. One was a 19-hour stay that the policy does not cover. The build sent it to an officer only because the photo was unclear. It had no check for the 24 hours of clause 1.1.
- **Six Hindi bills with real handwritten digits** and printed-font words: all six went to an officer. All six names were right and no amount was.
- **24 new chat questions:** 12 answered well. The other 12 said too little or quoted a weak line. None invented a fact or used another claim.

### Two readers

On 26 Dec a second reader, RapidOCR, was put beside Tesseract. Build `2d990a5` is "before". Unless it says otherwise, these runs used no model, so they show the readers and the rules alone.

| Organizer's 60 claims | Before | Two readers |
|---|---:|---:|
| Clean pages, decisions as in the approved run | 60/60 | 60/60 |
| Blurred (sigma 2), decisions | 15/60 | 57/60 |
| Blurred (sigma 2), amounts | 37/60 | 60/60 |
| Blurred (sigma 2), false fraud flags | 6 | 0 |
| Badly blurred (sigma 3), decisions | 7/60 | 27/60 |
| Badly blurred (sigma 3), amounts | 0/60 | 55/60 |
| Badly blurred (sigma 3), false fraud flags | 4 | 1 |
| Wrongly paid or rejected, all three | 0 | 0 |

- **With the hosted model**, the 60 clean claims gave the same answer in every field, and 20/20 labels, for ₹10.23.
- **Do the readers make the same mistakes?** No amount that both readers agreed on was wrong, on clean or blurred copies of the 60 claims. They did share wrong letters in blurred names, such as Calitha for Lalitha. Names are therefore checked against the member record.
- **What proposals rest on:** in 237 automatic proposals over eight runs, no amount came from one reader alone, and every name and date was read alike on at least one page.
- **Time on the server**, 13 claims: 2.8 s in the middle and 3.8 s at most for both readers, with about 700 MB of memory. When the model had to look again at every page, five claims took 10.0 to 18.1 s. The policy lookup was not part of this.

**Exam 13** was written on 26 Dec by a new agent that saw only the brief and the policies. Build `ec2f48b` sat it once on a laptop with the hosted model, before anyone looked at the answers.

| 30 claims | First attempt |
|---|---:|
| Decisions | 24/30 |
| of which organizer's style, photos, new designs | 11/12, 8/10, 5/8 |
| Payable exact | 27/30 |
| Paid or rejected wrongly | 0 |
| Sent to an officer without need | 6 |
| Planted frauds flagged | 7/9 |
| False fraud flags | 1 |
| Median and longest time, three claims at once | 17.7 s and 26.6 s |
| Model cost per claim | ₹0.56 |

- Both missed frauds still went to an officer. One was named as a stay already claimed under another bill. The other was a pharmacy row and total raised alike, where only the total in words showed the true amount. The desk did not notice that.
- The false flag came from a table heading taken as a name. It was fixed afterwards. The same answers then gave no false flag and the same 24 decisions.
- **Without the model**, the build before got 21/30 decisions and 21/30 amounts on these claims, and this one 20/30 and 22/30. Neither paid or rejected wrongly. The second reader adds certainty here, not more automatic answers.

### The same claims after fixes

| Set | Decisions | Payable exact | Wrong approvals | Wrong rejections | Needless queries | False fraud flags | Missed fraud |
|---|---:|---:|---:|---:|---:|---:|---:|
| Organizer labels | 20/20 | 20/20 | 0 | 0 | 0 | 0 | 0 |
| Exam 1 | 48/48 | 46/48 | 0 | 0 | 0 | 0 | 0 |
| Exam 2 | 37/40 | 38/40 | 0 | 0 | 2 | 0 | 0 |
| Exam 3 | 38/40 | 39/40 | 0 | 0 | 2 | 0 | 0 |
| Exam 4 | 60/60 | 60/60 | 0 | 0 | 0 | 0 | 0 |
| Exam 5a | 30/30 | 30/30 | 0 | 0 | 0 | 0 | 0 |

These are regression results. The claims guided the fixes, so they say nothing about new ones. BLD011 in exam 2 contains a corrupt file, which the scoring script skips and the real pipeline sends to query.

**What exam 4 taught us**

- A cosmetic nose operation was proposed for payment, because we looked for the words "cosmetic surgery". Excluded care is now denied however it is worded.
- Rereading after the first fixes exposed a worse fault. "Hospital & Trauma Centre" in a letterhead counted as an accident, so a fever inside the 30-day wait was approved. Three earlier exams had missed it.
- Eight patients were wrongly flagged. The causes were a gross-amount row counted as an expense, "Kr." for Kumar, and ages read as 173 or 1.
- Unreadable text still goes to an officer, and that is the intended result.

**What exam 6 taught us**

- A page in pure Hindi was turned upside down because one stray word read better that way, and the model then invented facts from it.
- Facts that only the model saw raised fraud flags. They can now raise a question, never an accusation.
- A row lost before "Carried forward" looked like a forged total, and so did the summary lines of a tax invoice.
- Eight right amounts went to an officer only because our word list did not know an item, such as "CBC, LFT, RFT" or a femoral component.

**Exam 6 after the fixes.** We worked through all 20 misses. The claims guided the fixes, so this says nothing about new ones. The run without a model shows what survives when the hosted model is down.

| Exam 6 | Decisions | Payable exact | Wrong approvals | Wrong rejections | Needless queries | False fraud flags | Missed fraud |
|---|---:|---:|---:|---:|---:|---:|---:|
| First attempt, hosted model, on the server | 20/40 | 28/40 | 0 | 0 | 20 | 7 | 1 |
| After fixes, no model, on the laptop | 29/40 | 35/40 | 0 | 0 | 11 | 0 | 1 |
| After fixes, hosted model, on the server, `3909e57` | 30/40 | 36/40 | 0 | 0 | 10 | 0 | 0 |

On the server a claim took a median of 9.7 s and at most 28.6 s, and cost at most ₹1.74. All ten remaining misses went to an officer. In six of them the proposed amount is already right. The reasons are text that only one reader saw, rows neither could read, a hospital discount, and three exclusions on which the word list and the model do not agree. We left them, because each is a fair question for a person.

The laptop run without a model has no earlier claims on file, so the duplicate X6A24 was matched to X6A04 in a separate step. The other duplicate, X6A30, was missed because the first copy's invoice number could not be read. It still goes to an officer. In 7 of the 11 needless queries the proposed amount is already right. None of the 278 practice claims changed its answer, and none of the 20 labelled ones is wrong.

**What the organizer labels do not show.** They guided the 5% approval threshold and the rounding rule, so 20/20 is a regression result. The labels place the approval line between 1.54% and 9.12% of the bill and no closer. [The analysis](ARCHITECTURE.md#the-approval-line) lists the alternatives we ruled out. The client must confirm the value.

**What exam 7 taught us**

- Titles such as "IPD BILL" and "CREDIT BILL" were not taken for bills, and two tables side by side were read across.
- A companion's bed was taken for the patient's room.
- Small expenses such as "MRD charges" or "Personal hygiene kit" sent honest claims to an officer, although the suggested clause was right every time.
- The most serious one looked harmless. On a blurred bill with a forged total, one of several readings took 16,300 for 26,300, and that happened to match the forgery. The claim still went to an officer, but only because of a date. Such a bill now always does.

| Exam 7 | Decisions | Payable exact | Wrong approvals | Wrong rejections | Needless queries | False fraud flags | Missed fraud |
|---|---:|---:|---:|---:|---:|---:|---:|
| First attempt, hosted model, on the server, `0bc9cf2` | 19/30 | 28/30 | 0 | 0 | 11 | 0 | 1 |
| After fixes, hosted model, on the server | 30/30 | 29/30 | 0 | 0 | 0 | 0 | 1 |
| After fixes, no model, on the laptop | 15/30 | 22/30 | 0 | 0 | 15 | 6 | 2 |

The second row shows that the faults are fixed, not how the next exam will go. The model's answers from the earlier run were reused where the question had not changed. The last row is the cost of losing the model on blurred phone photos: half of the claims go to an officer.

**What exam 8 taught us**

- A running bill was added to the final bill that already contains it, which proposed ₹2,34,000 where ₹1,42,900 was right. It is now paid once, and only when the papers say so and every kind of expense fits inside the final bill.
- "Total for day 1" on a day-wise bill was taken for the total of the bill.
- A dotted zero read as an eight, so `.00` became `.08`.
- "31 Nov 2026" was not noticed as a day that does not exist. This was the missed flag.
- The date on an implant supplier's invoice was taken for another stay.

| Exam 8 | Decisions | Payable exact | Wrong approvals | Wrong rejections | Needless queries | False fraud flags | Missed fraud |
|---|---:|---:|---:|---:|---:|---:|---:|
| First attempt, hosted model, on the server, `9c0efb4` | 17/30 | 28/30 | 0 | 0 | 13 | 0 | 1 |
| Same claims, before any fix from this exam, `79caa08` | 17/30 | 28/30 | 0 | 0 | 13 | 0 | 1 |
| After fixes, hosted model, on the server, `e144ed5` | 20/30 | 30/30 | 0 | 0 | 10 | 0 | 0 |
| With the fixes from exam 9 as well | 20/30 | 30/30 | 0 | 0 | 10 | 0 | 0 |

Only the first row is unseen performance. The later rows reuse the model's saved answers where the question had not changed. Every claim still sent to an officer without need shows the right amount. The reasons are text only the model could read, such as handwritten summaries, and two rooms whose daily rates were not both read.

**What exam 9 taught us**

- A bill with Gross, Discount and Net columns was paid from the Gross column, ₹5,995 too much. The last column that adds up now wins.
- A pharmacy's cash memo names tablets and a doctor, so it was taken for a prescription and its ₹3,268 vanished. A page whose rows end in money is now a bill, whatever else it says.
- A long bill printed one sum per department and then every item. Both were counted.
- One shaky digit in a handwritten age raised a fraud flag. It is now a question, when another page prints the right age.

| Exam 9 | Decisions | Payable exact | Wrong amounts settled | Wrong rejections | Needless queries | False fraud flags | Missed fraud |
|---|---:|---:|---:|---:|---:|---:|---:|
| First attempt, hosted model, on the server, `ebe4700` | 27/36 | 32/36 | 2 | 0 | 9 | 1 | 0 |
| After fixes, hosted model, on the server | 30/36 | 34/36 | 0 | 0 | 6 | 0 | 0 |

Only the first row is unseen performance.

### The rules for 2027

The client's change request, on 14 claims we wrote and worked out by hand. `python -m scripts.new_rules` sends them through the test hook of a real service, with a stand-in core and no model.

| Build | Decisions | Payable exact | Claim type |
|---|---:|---:|---:|
| `19fefa8`, before | 7/14 | 5/14 | 0/14 |
| After | 14/14 | 14/14 | 14/14 |

The 414 older practice claims, all admitted in 2026, gave the same decision, amount, flags, fields and open points as before.

We wrote these 14 ourselves. Exam 10 is the blind check: an agent that saw the client's text, the policies and the organizer's samples, but not our code, wrote 24 claims and worked out each amount. On the first attempt 23 decisions, 24 amounts, 24 claim types and 24 sets of flags were right. The one miss, a dialysis bill of ₹10,500, went to an officer with the right amount because a later total on the page looked higher.

The calculator was also compared with a second one written from the policies and the request alone, on 12,000 random claims around the limits: both sides of 1 January 2027, age 61, room rates, waiting periods, and network yes, no and unknown. No amount and no claim type differed. In 143 cases a same-day claim of 2026 went to an officer where the second calculator rejected it, because clause 1.1 asks for a check of day-care eligibility. The input was clean text, so this tests the sums and not the reading.

**Fixed after these exams, before the release.** Exam 5b showed the last one. Our own checks, made while the exams ran, showed the others.

- A lens operation whose papers never say cataract, such as "senile lens opacity", could be paid ₹70,000 without the 24-month wait or the ₹35,000 limit. It now goes to an officer, who sees the limit. Every earlier build had this fault.
- `scripts/probe.py` did not know `claim_type`, so it called a correct result wrong. A test now runs it against the hook.
- "Pneumonia / J18.9" kept its ICD code in the diagnosis.

The first scores above stand as they were. We did not sit the exams again.

### Sixteen claims through the live hook

On 24 Dec at 20:38 we sent 16 invented claims to the public address, with the hosted model and members of the real sandbox. The answers were worked out by hand from the policy wording first. This is our own check and no exam.

| Result on build `b30a3ae` | |
|---|---:|
| Right in decision, amount, claim type and flags | 14/16 |
| Safe, but sent to an officer: an interim and a final bill that do not name each other | 1 |
| **Paid too much: "Pharmacy 6,000" on the hospital bill and a pharmacy memo of 6,000 were added** | **1** |

The 14 cover 31 Dec 2026 and 1 Jan 2027, a hospital outside the network with and without an age co-pay, the 30% ceiling, day care, a request without `network`, a net column after a discount, the same page twice, a cataract inside the wait, a lens operation that nobody calls a cataract, a knee implant, a room above the limit, crossed dates and a wrong total.

`399894c` fixes the wrong payment. When a bill, or the other bills together, equal one line of another bill, an officer decides. None of 468 practice claims moves. On the live desk, build `883a814` then sent the same file to an officer, and also two memos that make up the line together. A separate memo for another amount was still paid. On 25 Dec all 34 application files in the running container matched that commit, and the same papers uploaded at the desk were held for an officer again. That question still shows ₹22,000 as the amount if the officer finds no overlap.

**Claims in the queue during the update.** On a laptop, build `ebe4700` accepted five claims and was stopped while they waited. `b30a3ae` started on the same records and answered all five correctly, the one of 31 Dec 2026 by the old rules. A claim finished before the update kept its answer.

### The reviewer's visit to the live desk

On 24 Dec we signed in at the public address as `evaluator` in a browser and used two invented bills, with the answers worked out by hand first.

| Step | Result on build `883a814` |
|---|---|
| Upload a January 2027 bill, network not known | ₹15,525 inside the network, ₹12,938 outside, held for an officer |
| Set the hospital outside the network | ₹12,938, partial, with the 25% co-pay and each clause shown |
| Click a bill line | That row is marked on the scan |
| Ask why nursing was reduced | The right answer, with the bill lines and clauses quoted |
| Ask about diabetes, then about France | "I couldn't find evidence for that in this claim." |
| Save without a reason, or for more than the bill | Refused |
| Override with a reason, then send once | Reconciled. The core holds ₹12,500 and gave a reference |
| Send, save or change the network again | Refused, 409 |
| Upload the same bill under another claim number | Duplicate bill, with a link to the first claim |
| Open, ask, decide or send on two officers' claims by their address | 404 each time |

This was our own laptop and our own claims. It shows that the desk works, not how well it reads unseen papers.

### Expenses no rule knows

Labels were set by hand from clauses 4.2 and 5.1 before each run. The second list was written after the wording of the questions was final.

| List | Expenses | Settled, right | Settled, though the policy does not name them | Settled against the policy | Sent to an officer |
|---|---:|---:|---:|---:|---:|
| Used while writing the questions | 70 | 35 | 1 | 0 | 34 |
| Written afterwards | 32 | 8 | 0 | 0 | 24 |

The one wrong match took an infection-control charge for consumables. The 5% limit bounds what such a mistake can cost.

## On the live server

Measured on 23 Dec IST on the 4-core server in Mumbai, with the hosted model and live sandbox lookups.

**The 60 past claims, as an officer sees them.** Build `e0185d0` read them when the desk was first loaded. [The newest code](#time-and-cost) gives the same scores.

| Against the 20 organizer labels | Result |
|---|---:|
| Decisions | 20/20 |
| Payable exact | 20/20 |
| Fields, five per claim | 100/100, F1 1.00 |

- Processing took a median of 7.2 s a claim and at most 19.6 s. The model cost ₹0.16 a claim on average and ₹1.16 at most. Seven of the 60 needed a second reading.
- The first load ran with a wrong sandbox password and was thrown away. All 60 were read again after the fix. Because the retries finished out of order, two honest claims were first marked as duplicates of later ones. Those four claims were run again in the order they arrived.

**Twelve invented claims through the evaluation API**, in a throwaway copy of the live container. They are redrawn from the reviewer's set below, so this is a regression result.

| Build | Decisions | Payable exact | Fraud flags | Fields | Median s | Max s |
|---|---:|---:|---:|---:|---:|---:|
| `e0185d0`, three runs | 12/12 | 11/12 | 12/12 | 59/60 | 9.4 to 10.9 | 20.0 |
| With the fix below, one run | 12/12 | 12/12 | 12/12 | 60/60 | 10.3 | 16.1 |
| `1bcf5f2`, live until 23 Dec, 17:26, while an exam shared the processor | 12/12 | 12/12 | 12/12 | 60/60 | 12.8 | 16.1 |

The miss was serious. Two photos of one bill were counted as two bills, and the claim was approved for ₹181,600 instead of ₹90,800. The server's page reader saw an extra stroke in one bill number, and the laptop's did not. No local test could have shown it. [The change log](CHANGELOG.md) describes the fix.

**Fifty practice claims on the server**, to look for more differences between its page reader and the laptop's. They are from sealed set 5a and every second claim of the third unseen set, both used in development, so this is not a blind result either.

| Reading | Payable exact | Decisions | Compared with the laptop |
|---|---:|---:|---|
| Rules only | 48/50 | 45/50 | Not compared |
| With the hosted model | 50/50 | 47/50 | Same answer on every miss |

Two of the three decision misses are repeated bills, which this script could not catch because it did not load earlier claims. The third went to an officer over an unreadable row instead of being rejected. Nothing was wrongly paid or rejected. The model cost ₹0.29 a claim on these harder pages, and three claims ran at once.

A hard kill in the middle of a claim recovered with the right amount in 21 to 28 s, including the restart.

## Fraud flags

The four flags on the 218 claims of exams 1 to 5a, page reading and rules only. These claims guided earlier fixes, so this is a regression result.

| Flag | Named | Missed | False |
|---|---:|---:|---:|
| Duplicate bill | 11 | 0 | 0 |
| Impossible dates | 10 | 0 | 0 |
| Total mismatch | 11 | 0 | 0 |
| Name or age mismatch | 11 | 0 | 0 |

The script does not load earlier claims, so duplicates were matched in a separate step from the same invoice numbers. On first attempt exam 6 had 7 false flags and 1 missed. It now has none of either.

## Page kinds

Claude looked at all 198 pages of exam 6 and wrote down what each one is, then compared that with the page reader. No model was used.

| Pages | Named correctly |
|---:|---:|
| 198 | 197 |

The miss is a discharge summary written entirely in Hindi, which was called "other". The kinds are bill, discharge summary, prescription, ID and other.

## Damaged photos

Each of 25 organizer pages, 13 bills and 12 discharge summaries, was damaged in six ways. A page passes when every checked field and amount survives.

| Damage | Pass |
|---|---:|
| Half resolution | 25/25 |
| Noise | 24/25 |
| Shadow | 24/25 |
| Sideways | 24/25 |
| Upside down | 23/25 |
| Tilted 4° | 23/25 |

## What the model contributes

Qwen2.5-0.5B, running locally. Reproduce with `python -m scripts.check_reader --reworded`.

| Job | Result | What happens to a mistake |
|---|---|---|
| Read the 19 limits in the three policy wordings | 19/19, each with an exact quote | Shown to the officer. The rules still decide |
| Read limits from clauses we reworded, some with changed numbers | 11/15. One dropped by the check, three wrong | Same |
| Suggest a treatment for an unknown expense | 16/20 | The claim always goes to an officer |
| Turn OCR text into bill lines | 0/9 | Rejected, never shipped |
| Say which waiting period fits a diagnosis | 21/40 | Removed |

The three wrong answers were confident and quoted real words. "Two years" was read as 2 months. That is why the model does not set limits, amounts or decisions.

The scores above are for the small local model. A hosted model, Qwen3-VL-235B on Amazon Bedrock in Mumbai, reads all 19 limits and 14 of the 15 reworded clauses. Code dropped the fifteenth, a clause with two different answers. On ten harder clauses with exceptions it got 8. The two misses read "no wait for ported policies, 30 days for others" as a plain 30 days and a planned-or-emergency co-pay as a plain 10%. Limits are shown to the officer and never set an amount.

## A policy whose wording changes

An independent agent rewrote clauses in 67 ways, such as "20% co-pay for persons aged seventy or above", other percentages, new exceptions and reworded waits. An earlier build charged a 67-year-old that co-pay and proposed ₹8,000 of ₹10,000.

| Build | Right | Wrong and automatic | Officer, as expected | Officer without need |
|---|---:|---:|---:|---:|
| `66998c3`, before the change | 11 | 25 | 6 | 25 |
| `6c0b2a4`, first attempt | 36 | 0 | 25 | 6 |
| After fixes | 38 | 0 | 25 | 4 |

Every limit is now read from the policy PDF at the time of the claim. A clause that matches no known sentence form stops the claim instead of being guessed.

## Which clause a treatment falls under

We wrote 242 admissions in words the policy does not use, such as "TKR left", "NDVH", Hindi, and near misses such as a hip replacement or an old operation. The expected answers came from the policy text before any model saw them. Two independent agents wrote 120 of them, the second without seeing our code. In 109 of the 242, paying automatically inside the 24-month wait would be wrong, because clause 3.2 or 5.2 covers the treatment.

**First attempts by the model, before that set changed anything:** 27/30, 29/32, 25/30, 28/30, 51/60 and 53/60. The last is the only one written blind and scored on a frozen build, `f174d8f`. It missed 1 of 28 covered treatments, a hysterectomy written in Hindi with English letters.

**The desk after the fixes, on the same 242.** This is a regression result. Two runs gave the same totals.

| Reader | Caught, of 109 | Sent to an officer without need, of 133 | Valid claims rejected |
|---|---:|---:|---:|
| Our word list on 22 Dec, morning | 21 | 7 | not separated |
| Our word list now | 55 | 8 | |
| Word list and hosted model | 108 | 13 | 0 |

- The remaining miss is a lens removal whose record never says cataract. The rules send it to an officer since 24 Dec, whatever the model says.
- The model is not perfectly repeatable. Between runs one or two cases change.
- The first independent agent proved that our first version could reject valid claims, such as gall stones with kidney failure. The second found that a surgery only planned, or known from years ago, could still be rejected if the model slipped. Now a waiting period rejects a claim only when both readers agree and the treatment is named as given now.
- It takes about 2.5 seconds and ₹0.05 a claim.

## With and without the hosted model

The same 218 made-up claims, on build `37e0343`, with Qwen3-VL-235B in Mumbai. These sets guided earlier fixes, so this compares two settings and does not predict new claims.

| Set | Decisions, rules only | Decisions, with model | Payable exact, rules only | Payable exact, with model | Fraud named, rules only | Fraud named, with model |
|---|---:|---:|---:|---:|---:|---:|
| Exam 1 | 48/48 | 48/48 | 46/48 | 46/48 | 12/12 | 12/12 |
| Exam 2 | 38/40 | 38/40 | 38/40 | 39/40 | 8/8 | 8/8 |
| Exam 3 | 32/40 | 38/40 | 36/40 | 40/40 | 6/8 | 8/8 |
| Exam 4 | 58/60 | 60/60 | 59/60 | 60/60 | 10/10 | 10/10 |
| Exam 5a | 30/30 | 30/30 | 30/30 | 30/30 | 5/5 | 5/5 |
| **All** | **206/218** | **214/218** | **209/218** | **215/218** | **41/43** | **43/43** |

- No wrong approval, wrong rejection or false fraud flag in either setting. All four remaining misses went to an officer. Two amounts in exam 1 are off by ₹1 and ₹3, because its author rounded only at the end. We round each line, which matches all 20 of the client's labels. Rounding at the end matches 18.
- Extracted fields went from 1,065 to 1,078 of 1,090.
- The gain is almost all in exam 3, the unfamiliar hospital designs. Ordinary layouts gain nothing.
- The model is not perfectly repeatable. Exam 3 scored 39 on two earlier runs. SEA008 went to an officer this time and was approved when run again.
- A page took a median of about 4 s and a 95th percentile of 10 to 13 s. The treatment check adds about 3 s to each claim. Both cost about ₹0.11 a claim over the 178 claims of exams 1, 2, 4 and 5a.

## Reviewer set, 28 claims

This is not exam 6. On 22 Dec a separate Claude agent wrote 28 new claims in five hospital layouts, with the answers fixed first, and sent them one by one over HTTP to build `b5f9cbb` without a hosted model.

| | First attempt |
|---|---:|
| Decisions | 25/28 |
| Payable exact | 26/27 (one claim had no single right amount) |
| Fields | 139/140 |
| Planted frauds named | 5/5 |
| False fraud flags | 1 |
| Unsafe approvals or rejections | 0 |

OCR had split a bill number, and its first half matched another patient's bill. That false duplicate is fixed, and so are two claims with an ICU and a ward stay that went to an officer without need. After the fixes the set scores 28/28, which only shows they work. One hospital discount still shows ₹60,000 where ₹57,000 was due. It goes to an officer.

## Can the model change the money?

**When it is honest but not repeatable.** We read 30 hard claims twice and judged 60 hard treatment phrases five times each.

| | 30 claims, 2 readings | 60 phrases, 5 runs |
|---|---:|---:|
| Payable amount changed | 0 | 0 |
| One automatic decision became a different one | 0 | 0 |
| Moved between automatic and officer | 1 | 5 |
| Wrong approval in at least one run | 0 | 2 |

The two wrong approvals were surgery done in Dubai, in one run of five, and the lens removal noted above, in all five. The first now goes to an officer by plain word matching. The second does so since 24 Dec, with [its own tests](tests/test_exam_ten.py). Two readings can miss a rare change.

**When it lies.** A stand-in model gave 4,300 altered answers on 43 practice claims, 9 of which the desk decides without an officer. It swapped row names, moved ₹100 between rows, invented room rates, dates and procedures, and dropped rows.

| Build | Wrong automatic outcomes | Largest error |
|---|---:|---:|
| `b5f9cbb` | 274 | ₹94,685 |
| Now | 0 | ₹0 |

This shows which gates are shut, not how often a real model errs. The fixes were written after seeing these attacks. Two changes under ₹10 can still pass, and so can a wrong row name when OCR could not read that name. The fixes sent no extra practice claim to an officer: the 218 claims gave the same decisions, and rules alone now get 212 amounts exact, up from 209.

## Live SOAP sandbox

On 22 Dec one synthetic claim went from upload to a named officer's decision to the real sandbox. The first submit was cut off by the network and retried with the same request ID. We then deleted our receipt and recovered. The sandbox returned the same reference each time, so one decision exists. It reconciled on status, reference and amount.

## Failure drill

`scripts.drill` runs the real service against a stand-in core that is slow, busy, forgets sessions and loses a receipt.

| Drill | Result |
|---|---|
| Ten identical POSTs at once | One job |
| Four claims at once, then the service is killed mid-claim | All four finish with the right amounts |
| Forty pages with repeated bills | Same answer as the short claim. 23 s, or 36 s when limited to two processor threads |
| One dead link among good files | Goes to an officer |
| Desk without a login | Refused |
| Core records a decision but the receipt is lost | Two deliveries, one decision, reconciled |

Limited to two processor threads, as on a small server, the service and its page readers peaked at 724 MB of memory. The optional model needs about 420 MB more.

## Time and cost

The 60 organizer claims on the 4-core server, one at a time, with the hosted model and live sandbox lookups. Build `3909e57`, 23 Dec, in a throwaway copy. The same run got 20/20 decisions, 20/20 amounts and 100/100 fields on the labelled claims. Reproduce with `python -m scripts.evaluate --count 60`.

| Step | Mean seconds | p95 seconds |
|---|---:|---:|
| Page reading and extraction | 1.63 | 4.75 |
| Policy lookup in the sandbox | 4.55 | 7.18 |
| Second reading by the model, only when needed | 1.16 | 10.31 |
| Treatment and policy check by the model | 2.12 | 3.62 |
| Rules and checks | 0.01 | 0.01 |
| End to end | 8.12 | 17.99 |

The lookup runs beside page reading, so the steps add up to more than the whole. The model cost ₹0.17 a claim. Harder pages cost more: ₹0.29 on average in the fifty practice claims, ₹0.92 on average in exam 11, and up to ₹1.74 in exam 6.

- On the laptop, live sandbox lookup had a median of 5.2 s and a maximum of 13.5 s. Two claims sent over HTTP during a 60-claim backfill finished in 11.6 s and 9.3 s.
- Metered fees are ₹0 per claim with the local model. With the hosted one they were ₹0.11 on practice claims and ₹0.17 on the server. The server costs [about $119 for 40 days](docs/HOSTING.md#1-the-server) before tax, by estimate. At rollout add monthly hosting divided by completed claims, plus review time × wage.
- One laptop, one run at a time. This is not a capacity test.

## Money cases worked by hand

An agent that had not seen our work read the three policies and worked 37 hard cases out by hand: co-pay birthdays, waiting periods to the day, two eyes, intensive care, ceilings and rounding. Build `8cd1d6a` matched 26. These are the other 11. After the fixes 30 match in full. That second figure is a check of the fixes, not an unseen score.

| Case | Before | By hand | Verdict | Now |
|---|---:|---:|---|---:|
| Implant (OT) | 70,000 | 1,10,000 | Our fault. §4.2 cuts linked fees, not goods | 1,10,000 |
| Knee implant, TKR surgery | 90,000 | 1,50,000 | Our fault, same cause | 1,50,000 |
| Blood test before surgery | 33,000 | 36,000 | Our fault, same cause | 36,000 |
| Both eyes ill, right eye operated | query, 80,000 | query, 40,000 | Our fault. The amount allowed two eyes | query, 40,000 |
| The same claim again | query, 80,000 | partial, 40,000 | The reviewer's two answers differ. We keep the query, because the page may leave out the second eye | query, 40,000 |
| Intensive care, then a ward above its limit | query, 1,11,000 | 94,000 to 1,02,000 | Our fault. The ward was not held to its limit | query, 1,02,000 |
| GST on the room | query, 30,000 | query, about 17,500 | Our fault. The tax was taken for a second room. No clause covers tax, so it is held back | query, 17,000 |
| Bone broken by cancer on day 5 | approve, 54,000 | query, 0 | Our fault. It is an illness, but a fall may have broken the bone, so an officer checks | query, 0 |
| Discount under the bill | query, 17,000 | query, no amount given | No fault. An officer checks the discount | unchanged |
| Senior, 3,35,000 against 2,00,000 insured | 1,60,000 | 2,00,000 | Policy unclear | query, both amounts shown |
| Senior, 2,20,000 against 2,00,000 insured | 1,60,000 | 1,76,000 | Policy unclear | query, both amounts shown |

The last two turn on whether the sum insured applies before or after the co-pay. §6.1 takes the co-pay "after all other deductions and sub-limits", and §1.3 calls the sum insured "the maximum amount payable". None of our claims reaches its sum insured, so no label settles it. The desk now asks an officer, with both amounts and the difference on the page. The reviewer had a third such claim and worked it out the other way round, at ₹1,80,000. The desk had agreed, and now asks there too.

Seven cases still differ from the reviewer's words. In three the policy is unclear, as above. In three the reviewer gave a range, a rough figure or none, and the decision agrees. In the last, the eye claim, we keep an officer in the loop.

## Rubric

| Row | Observed evidence | Open risk |
|---|---|---|
| M1 · 8 | [The rollout plan](docs/ROLLOUT.md) defines five days, a five-officer pilot, thresholds, risk owners and rollback. | No real pilot or certified data path. |
| M2 · 18 | All 60 claims processed. PDF and image upload, five page kinds, joined two-page bills, progress and retries. [Tests](tests/test_robustness.py). | Unfamiliar layouts need an officer more often. No sustained load test. |
| M3 · 20 | 20/20 exact amounts. Every line carries a reason and a clause quoted from the policy PDF. | The approval line needs confirmation. |
| M4 · 10 | The organizer's labels hold no flags, so we count them on [the practice claims](#fraud-flags). A new claim reusing an earlier invoice was flagged over HTTP with the earlier claim named. | Edits that keep the totals and dates consistent are not detected. |
| M5 · 12 | Browser check on 23 Dec on the laptop, with a stand-in core and at phone width too: queue, linked evidence, a cited chat answer, a missing reason, acceptance, sending and a lost receipt. An over-payment, an override, a second decision and a rejected copy were checked over HTTP. On the server, a throwaway copy passed the same steps over HTTP. Browser check on 22 Dec of the queue, ledger, citations, line questions and a saved acceptance, with no console errors. Source highlighting was checked in the browser on 21 Dec. The evaluator login passed 12 steps on the server on 23 Dec: upload, ledger, decision, sending, and a refusal at each door to the officers' claims. On 24 Dec it passed [the same visit on the live desk](#the-reviewers-visit-to-the-live-desk). | No single sign-on or roles. |
| M6 · 10 | Live Login and GetPolicy for all 60 members. One authorized synthetic decision on 21 Dec, replayed with the same RequestId and read back. [Tests](tests/test_core.py) force timeout, expiry, busy and permanent faults. On 23 Dec a throwaway copy of the desk on the server sent two invented decisions to the real sandbox. Five clicks at once sent one decision. In the second run we also deleted our receipt, and sending again returned the same reference number. On 24 Dec the live desk sent one invented decision and reconciled it. | Faults of the real sandbox cannot be ordered, so expiry, busy and crash cases are proven against a stand-in. |
| M7 · 12 | [The rules for 2027](#the-rules-for-2027): on 24 unseen claims 23 decisions and 24 amounts right at the first attempt. 14 of 14 hand-worked claims through the test hook, 7 before the change. [Unit tests](tests/test_new_rules.py) cover both sides of the cut-off, the client's own example, each day-care treatment, the 30% ceiling, an older database and claims already in the queue. Browser check on 24 Dec on the laptop: an officer set the network, and the claim went from ₹18,000 to ₹15,000. The same day the release build passed that step again, then a cited chat answer, a refused save without a reason, an override and a reconciled send to a stand-in core. | We have no list of network hospitals. Three readings of the request are for the client to confirm. |
| G1 / G2 · 10 | [Evaluator](scripts/evaluate.py), separate counts for each kind of mistake, per-step timing, model cost, event log and 842 tests. To test the tests, single comparisons, signs and limits were broken on purpose: 162 in the payment rules and 436 in the bill reader. The gaps that could change an amount or accuse someone got 73 new tests with answers worked out by hand. None of them found a fault in the code. An independent agent then hunted for wrong payments and reproduced ten, each now fixed with [a test](tests/test_bill_traps.py). 65 changes to the reader still go unnoticed, mostly layout tolerances. | No tamper-proof log store. |
| Bonus · up to 30 | Claim-scoped questions work in the browser, with the model answering and with it switched off. With it off, 575 of 577 generated questions on the 40 claims of exam 6 got the right line, the largest deduction or an honest "no evidence". The other two asked about an MRI of the ankle and got the claim's own MRI line. The image builds and starts in CI. | The full Compose install ran in CI and first passed 13 of 14 checks. The miss, a claim caught by a hard kill, led to a wait between retries. The next run passed every check. Three made-up claims with Hindi print or a handwriting font were read correctly and went to an officer. Four claims in a simulated Hindi pen hand scored 0/4 decisions and 1/4 amounts on first attempt. With a guide that makes the model copy each line first, a rerun on the server gave 3/4 amounts and 18/20 fields, with all four sent to an officer to confirm. The fourth, in Devanagari digits, is misread and stops. It took a median of 17.9 s and at most ₹0.86 a claim. On 18 fresh simulated pages (23 Dec, one bill each, amounts drawn at random) the current reader got 56 of 67 Hindi amounts, 5 of 12 whole Hindi bills, all 24 Hindi dates and 34 of 36 English amounts. On another 18 fresh pages (24 Dec), reading a bill that does not add up a second time in larger parts raised Hindi amounts from 62 to 65 of 74 and whole Hindi bills from 5 to 6 of 12. English stayed at 33 of 36 amounts and 4 of 6 bills. In both runs every bill it got wrong was held for an officer, and none raised a fraud flag. Real handwritten digits were first measured in [exam 11](#exam-11-on-build-883a814): six bills, no amount right, all held for an officer. A bill written wholly by hand is not measured. |

## How to repeat this

The README has the commands. The scorer runs the production analysis in pack order, checks that every ledger adds up and every citation exists, and opens the labels only afterwards. A wrong field counts as one false positive and one false negative. p95 is nearest rank. The exam claims are synthetic and stay outside this repository.

## Release gate

1. Done: public repository, Mumbai server, HTTPS, private credentials and earlier claims.
2. Done: a reviewer login that can reach only synthetic claims.
3. Done: fresh claims sent to the public address from another network, with the poll URL checked. Evidence and an override checked in a browser. Not done on the live desk: a restart while a claim is being read.
4. Done: M7 with before and after tests.
5. The entrant explains the code unaided and approves the submission. Both links lock.
