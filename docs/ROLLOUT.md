# From discovery to a five-officer pilot

This is a plan. No pilot has run and no real claim has been used. Every threshold is a proposal.

## 1. What we must learn first

The brief gives 40,000 claims a month, 10–40 pages each, a four-day turnaround and a session-based
core. That averages 1,333 claims and 13,300–53,300 pages a day. Peaks, case complexity and officer
capacity are unknown, and an average cannot decide staffing.

Watch five officers handle at least two claims each, including a disputed invoice. Time receipt,
completeness check, reading, policy lookup, rework, decision and core posting separately. Then ask:

| Question | Ask | What the answer could change |
|---|---|---|
| When is a short payment still an approval? How are paise handled? What proves day care? | Claims operations | The [approval line](../ARCHITECTURE.md#the-approval-line), rounding and same-day stays |
| Does the sum insured limit a claim before or after the co-pay? | Policy administration | A senior's ₹2,20,000 claim against ₹2,00,000 insured pays ₹1,60,000 or ₹1,76,000. An officer chooses until this is answered |
| Which document proves an accident? We read the diagnosis and the history line on the discharge summary | Medical team | Which claims skip the 30-day wait |
| How do we check continuous cover, earlier use of the sum insured, admission against start of illness, number of eyes and missing annexures? | Policy administration | New core lookups. Earlier use of the sum insured is not deducted today |
| Which timestamp starts the regulator's clock, and which receipt closes the claim? | Compliance | How turnaround is measured |
| What is a valid override, who may release it, and how are claims escalated? | Claims operations | Every login has the same rights today. Supervisor release would have to be built |
| Who may write to the core, and what happens when it is down? | IT | Whether sending is ever switched on |
| What does a fraud investigation cost? | Fraud operations | How many false referrals are acceptable |
| Where do files come from, how long do signed links last, and which systems can be certified India-only? | IT, compliance | Intake, and whether real claims may be used |

## 2. Five-day plan

| Day | Goal | Who | Exit check |
|---|---|---|---|
| 1 | Watch the work, settle the questions, start the baseline | Claims lead, officers, engineer | Clock, approval line and override rule written down. Compliance says in writing whether real claims may be used |
| 2 | Finish the baseline. Install with one login per officer, evaluation API off, sending off and earlier claims loaded | Engineer, IT, officers | 100 baseline claims recorded. Each officer's name shows in the activity log. A test restore works |
| 3 | Shadow. Officers decide in the present process **first**, then open the desk | Officers, independent reviewer | 50 claims compared, every difference explained |
| 4 | Shadow again. Fix faults and rerun every test | Officers, reviewer, engineer | 100 claims compared. Rollback rehearsed |
| 5 | Go or no-go. If go, assisted work starts on a few claims, sending still off | Claims head, compliance, fraud lead, IT | The shadow gate below is met and signed. If not, shadow continues |

Without compliance's agreement, days 3 and 4 use synthetic claims and day 5 cannot be a "go".

## 3. The pilot

| Stage | What happens | Gate to move on |
|---|---|---|
| Baseline, days 1–2 | Five officers record at least 100 claims from the present process: all plans, high values, fraud reviews | Compliance confirms timing definitions, residency and authority |
| Shadow, days 3–4 | Each officer compares 20 claims. Nothing is sent. The reviewer settles differences | Exact payable on 98 of 100, field F1 at least 0.98, every deduction traceable, no critical fraud missed, no unauthorised transfer |
| Assisted, at least a week | 5% of eligible claims, about 67 a day. An officer decides each one. A supervisor approves above the insurer's limit, outside the desk. Checked daily | Median turnaround 3 days or less against four, p95 and complaints no worse, false fraud referrals under 5%, no duplicate core writes |
| Expand | One plan or hospital at a time after sign-off. Sample routine approvals, review every override and query | Stop on falling accuracy, unreconciled writes, an ageing queue or serious officer disagreement |

**Which claims.** Inpatient, on the SMART, FAMILY or SENIOR plan, up to 50 pages, from hospitals seen in
shadow. [Unfamiliar layouts](../EVIDENCE.md#unseen-claims-first-attempt) are the known weak spot, so a new
hospital starts in shadow.

**How long.** After a week the slowest claims are still open, which flatters the median. Judge turnaround
only on days whose claims have all closed, and extend the pilot until there are enough.

| Call | Proposed trigger |
|---|---|
| Go | Every gate for the stage is met |
| Pause new claims | Fewer than 98 of the last 100 checked amounts exact, false fraud referrals at 5% or more, a core write unreconciled after one working day, or claims waiting longer than in the present process |
| Roll back | One wrong payment or wrong rejection that reached a customer because of the desk, one duplicate core write, or any claim data outside approved systems |

## 4. Metrics

Turnaround runs from the insurer's receipt to the final officer decision. Machine time is reported
separately. Publish counts beside percentages, and p50 and p95 by plan and hospital.

| Metric | Definition | Source | Target |
|---|---|---|---|
| Turnaround | Receipt to final decision. A saved "query" is not final | Receipt from the insurer's intake record, joined on claim ID. Decision time from the saved action | Median 3 days or less, p95 no worse |
| Machine time | Upload to proposal, with waiting shown apart | Event log for the waits, `times` in the trace for each step | Watch the trend |
| Exact payable, field F1 | Proposal against the reviewer, to the rupee, and on the five fields | Stored result, reviewer's sheet | 98 of 100, and 0.98 |
| Traceable deductions | Reduced lines with a clause and a source row | Trace | All |
| Overrides | Share changed, by reason and rupee difference | Override reasons in the saved action | None. Read every one |
| False fraud referrals | Flagged claims that investigation clears, out of all flagged | Flags in the result, fraud team's outcome | Under 5% |
| Query share, queue age | Proposals with open questions, and age of undecided claims | Stored result, event log | Watch by hospital |
| Core writes | Pending, Check status or Reconciled | Sync state and receipt | No duplicates, none open after a day |
| Model cost | Rupees a claim | `model_inr` in the trace | About ₹0.16 |
| Rework minutes, complaints | As the insurer counts them now | Time sheet and complaint register. The desk records neither | No worse |

The queue page shows the median and the slowest 10% from upload to final decision, the claims without one,
and the override rate. A query is not final, and answering one is not an override. Its clock starts at
upload, so join the insurer's intake record before reporting turnaround. An engineer reads the other
metrics from the database.

**Measured so far.** On one 4-core server in Mumbai, 60 past synthetic claims took a median of about 7 s
of processing, at most 19.6 s, at a mean model cost of about ₹0.16. At 40,000 claims a month that is about
₹6,400 of model fees. This is arithmetic, not a test, and leaves out hosting and officer time.

**Capacity.** Ten busy hours a day means about 133 claims an hour. One worker at 20 s a claim finishes
180, which leaves little room for bursts. The pilot is far smaller. Load-test 40-page claims arriving
together before expanding.

## 5. Risks

| Risk | Sign | What we do | Owner |
|---|---|---|---|
| Wrong payout | Reviewer's amount differs, or the same line keeps being corrected | An officer decides every claim, and doubt becomes a query. Sample approvals | Claims lead |
| Wrong rejection | Appeal, complaint or reviewer disagrees | The model cannot reject alone. A second officer reads every rejection during the pilot | Medical reviewer |
| Model down | More queries, and notes that the second reading is missing | Rules carry on. If the treatment check cannot run, a claim inside the 24-month wait that the rules would pay goes to an officer | Engineer |
| Core down | "Verify policy wording and plan" on many claims | The desk retries, then passes the claim to an officer with ₹0 proposed. Use the present process | IT |
| Model budget runs out | As model down, with spend near the limit | Compose sets ₹150 a day and ₹1,100 in all, about 940 and 6,900 claims. Enough for the pilot, too little for full volume | Budget owner |
| One server, one worker | Health check fails, or claims stay queued | Unfinished claims resume after a restart. Restoring a daily snapshot can lose a day. Never start a second copy, which could take the same claim twice | IT |
| Unfamiliar layouts | Queries rise for one hospital | Return that hospital to shadow | Engineer |
| Officers trust the desk too much | Almost everything accepted, with thin reasons | The form opens with the proposal filled in, so this is likely. A second officer redoes 10% of accepted claims without seeing it | Claims lead |
| Claim data leaks | Unknown login, or a claim seen elsewhere | Evaluation API off, because anyone with its status link can read a name and diagnosis. Close the site, change passwords, tell compliance | Security |
| Scope changes mid-week | A new rule or claim type after day 1 | It ships only with new tests, a full rerun and time in shadow. Old proposals stay as they were | Claims lead |

## 6. Where claim data goes

The model facts and their sources are in [HOSTING.md, section 3](HOSTING.md#3-where-claim-data-goes).

| | Today |
|---|---|
| In India | The desk runs in Mumbai. The model reads pages in AWS Mumbai, and AWS says those requests stay in the region |
| Kept by the model service | Nothing by default, by AWS's description. Content is not shared with model providers |
| May leave India | An image flagged as apparent child abuse material may be stored, reviewed and reported, including to a US body |
| Not guaranteed | "Keep nothing" is a default, not a rule. Making it one is **not done** and needs the AWS organisation's administrator. What other AWS logs hold is **not verified** |
| Not checked | Where the organiser's sandbox and file servers are, and where OneDrive keeps the synthetic pack |

So we do not claim end-to-end residency, and nobody should upload a real claim yet. First it needs:

- **Network.** A private Indian network, approved file sources, the contracted core only, and restricted
  outbound routes. Today the desk accepts any public web address through its API.
- **Access.** Single sign-on, roles and short sessions. Today there are named logins with passwords.
- **Records.** A separate audit log, encryption, backups in India, a retention period, deletion and a tested
  restore. Today the log shares the claims database and nothing is deleted automatically.
- **Page reading.** Isolation with processor and memory limits. Today there are only file and page limits.

## 7. Rollback

The present process stays open throughout. Nothing reaches the core unless an officer has decided the
claim, sending is switched on and someone presses send. Sending is off by default, and then officers
enter decisions in the core as they do now.

1. **Stop.** Officers stop uploading and sending. New claims go to the present intake.
2. **Settle what was sent.** Skip this if sending was never on. Wait for "Pending" to clear and press
   "Reconcile again" on "Check status". The desk can do this only while sending is on. If wrong decisions
   are going out, do step 3 first and check each one in the core by hand.
3. **Switch off.** In `.env` set `SOAP_WRITES=false` and `EVAL_HOOK_ENABLED=false`, then run
   `sudo docker compose --profile public up -d`. To close the site as well, run
   `sudo docker compose --profile public stop web`. Never run `down -v`, which deletes the records.
4. **Hand back open claims.** List claims with no final decision, failed ones included, and decisions not
   yet in the core. An engineer takes the list from the database, because the queue shows only the latest
   150. Officers finish them in the present process.
5. **Correct mistakes in the core** through the present process, and tell claims operations which claims
   were affected. The desk keeps its record as evidence.
6. **Return to the last good version.** Restore code and policy files together, then run
   `sudo bash scripts/setup_server.sh DOMAIN`. Rerun the tests and the labelled claims. Come back through
   shadow, after operations signs off.

## 8. Not decided

| Open point | Who decides |
|---|---|
| The approval line, now 5% of the bill, and the rounding rule | Claims head |
| Every threshold here, and who makes the go or no-go call | Claims head, compliance |
| What starts and stops the turnaround clock | Compliance |
| The amount above which a supervisor approves, and where that is recorded | Claims head |
| Whether the desk may write to the insurer's core. CORE_URL points the desk at another core with the same SOAP interface, which has not been tried on a real one. At most 25 decisions can be sent in all unless the limit is raised | IT, claims head |
| What should happen when one claim is uploaded twice. The desk refuses to send a second decision, unless the first was a query | IT, claims head |
| Whether real claims may be used, where, and how long they are kept | Compliance, security |
| Who makes "keep nothing" a rule on the AWS account | AWS organisation administrator |
| Who pays after the pilot. The present server is set to stop on 1 February 2027 | Budget owner |
