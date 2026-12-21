# Evidence register · 22 December 2026 IST

**Scope** • Native Windows service on one laptop, synthetic organizer data and the remote sandbox. Not hosted, so nothing here proves the live link. No official hidden score is known. No points are claimed.

## What we measured

| Set | Who wrote it | Decisions | Payable exact | False fraud flags | Missed fraud flags |
|---|---|---:|---:|---:|---:|
| Organizer labels | Organizer | 20/20 | 20/20 | 0 | 0 |
| Exam 1, first build | Agent without sight of the code | 25/48 | | 26 | |
| Exam 2, **first attempt** | Same agent | **16/40** | **12/40** | 2 | 3 |
| Exam 3, **first attempt** | Same agent, new layouts again | **13/40** | **16/40** | 0 | 4 |
| Exam 1, after fixes | | 48/48 | 46/48 | 0 | 0 |
| Exam 2, after fixes | | 36/40 | 37/40 | 0 | 0 |
| Exam 3, after fixes | | 27/40 | 34/40 | 0 | 2 |

Only the bold rows estimate behaviour on layouts we have never seen. The rows after fixes are regression results, because those claims guided the fixes. On first attempt the 21 December build scored 10/40 and 8/40 on exams 2 and 3.

**What the exams show**

- Claims laid out like the organizer's pack transfer better than new layouts. In exam 2, 12 of 16 such claims were decided correctly on first attempt. In exam 3 it was 8 of 16, and the misses came from five expense names we did not know.
- An unfamiliar hospital layout usually ends as a query for the officer. In exam 3, all 27 wrong decisions were queries. No wrong payment, rejection or accusation was proposed.
- Exam 2 exposed one dangerous first-attempt error. A shoulder dislocated in a fall was treated as an illness and rejected under the 30-day wait. Accident wording now covers falls and dislocations.
- While fixing exam 2 we introduced a second one. A smudged "Procedure" label hid a knee replacement, and a claim that should be rejected was proposed for payment. A 24-month condition named elsewhere in the discharge summary now sends the claim to an officer.
- After the fixes, no exam claim gets a confident wrong decision or amount through the full pipeline. BLD011 contains a corrupt file, which the scoring script skips and the pipeline sends to query. The table counts it as wrong.
- Exam 3 bills with a shaded side panel still go to query. We stopped tuning there, because more patches would fit this exam and not the next hospital.

**What the organizer labels do not show.** They guided the 5% approval threshold and the rounding rule, so 20/20 is a regression result. The written brief says approve means pay in full, yet six labelled approvals lose 0.2% to 1.5%. The client must confirm the threshold.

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

## Time and cost

| Step, 60 claims, saved policy lookups | Mean seconds | p95 seconds |
|---|---:|---:|
| Page reading and extraction | 2.31 | 6.98 |
| Local clause reader | 0.46 | 0.52 |
| Rules and checks | 0.004 | 0.006 |
| End to end | 2.78 | 7.50 |

- Live sandbox lookup has a median of 5.2 s and a maximum of 13.5 s. It runs beside page reading. Two claims sent over HTTP during a 60-claim backfill finished in 11.6 s and 9.3 s.
- Metered fees are ₹0 per claim, because OCR and the model run locally. Hosting is not bought, so its cost is unknown. At rollout add monthly hosting divided by completed claims, plus review time × wage.
- One laptop, one run at a time. This is not a capacity test.

## Rubric

| Row | Observed evidence | Open risk |
|---|---|---|
| M1 · 8 | [Architecture](ARCHITECTURE.md) defines a five-officer pilot, thresholds, outage response and rollback. | No real pilot or certified data path. |
| M2 · 18 | All 60 claims processed. PDF and image upload, five page kinds, joined two-page bills, progress and retries. [Tests](tests/test_robustness.py). | Unfamiliar layouts often need an officer. No 40-page load test. |
| M3 · 20 | 20/20 exact amounts. Every line carries a reason and a clause quoted from the policy PDF. | Approval threshold needs confirmation. |
| M4 · 10 | All four flags correct on the organizer labels. A new claim reusing an earlier invoice was flagged over HTTP with the earlier claim named. | Edits that keep the totals and dates consistent are not detected. |
| M5 · 12 | Browser check on 22 Dec of the queue, ledger, citations, line questions and a saved acceptance, with no console errors. Source highlighting was checked in the browser on 21 Dec. | Public judge login and individual officer accounts. |
| M6 · 10 | Live Login and GetPolicy for all 60 members. One authorized synthetic decision on 21 Dec, replayed with the same RequestId and read back. [Tests](tests/test_core.py) force timeout, expiry, busy and permanent faults. | A push started from the desk has only been tested with a stand-in core. |
| M7 · 12 | Waiting for the change. | Unlocks 23 Dec, 10 AM IST. |
| G1 / G2 · 10 | [Evaluator](scripts/evaluate.py), per-step timing, event log and 45 tests. | No tamper-proof log store. |
| Bonus · up to 30 | Claim-scoped questions work in the browser. Compose configuration validated. | Containers never run. Hindi handwriting not built. |

## How to repeat this

The README has the commands. The scorer runs the production analysis in pack order, checks that every ledger adds up and every citation exists, and opens the labels only afterwards. A wrong field counts as one false positive and one false negative. p95 is nearest rank. The exam claims are synthetic and stay outside this repository.

## Release gate

1. Approve the public repository and the India-region host.
2. Set the HTTPS origin, private credentials and storage. Load earlier claims with `scripts.backfill`.
3. From another network, send a fresh claim to the public address. Check the poll URL, the evidence, an override and a restart.
4. Ship M7 with before and after tests, then refresh this page.
5. The entrant explains the code unaided and approves the submission. Both links lock.
