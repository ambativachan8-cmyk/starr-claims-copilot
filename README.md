# Starr Health Claims Copilot

An officer can open a recommendation, select a bill line, see the highlighted scan, follow the policy clause and record a reasoned decision. A discrepancy stops automatic approval while preserving the estimated amount. Synthetic competition data only.

## For judges

**Live desk:** <https://starr.34-93-14-134.sslip.io> · **User:** `evaluator` · **Password:** `Vach@5196`

This login opens invented trial claims only. Never upload real patient data.

1. Sign in and open `TRIAL-CLM008`. The bill prints a total of ₹97,250, but its lines add up to ₹57,250, so it waits for an officer.
2. Click a bill line to see that row marked on the scan. Click a clause number, such as §4.2, to read the policy wording.
3. Under **Ask this claim**, ask "Why was the payout reduced?" Then ask something the papers do not say.
4. Press **New claim** and upload a bill and a discharge summary, with a policy number from your claims pack. Leave the network on "Take it from the hospital" to see both amounts on a claim from 2027.
5. Save a decision with a reason, then press **Send to sandbox**. All reviewers share 15 sends. If none are left, `TRIAL-JUDGE-M7-OUTSIDE` shows a finished one.

**Sending a claim again:** use the same `claim_id`. The same bill under a new ID is flagged as a duplicate, on the desk and in the [evaluation API](#exercise-the-contract).

**Status on 26 Dec 2026** • The live desk runs build `240ca39`, on one server in Mumbai. [Two independent readers](EVIDENCE.md#two-readers) read every page, and what they do not read alike goes to an officer. The client's [rules for 2027](#the-rules-for-2027) are live since 24 Dec. Results: 20/20 decisions and amounts on the organizer's labelled claims. On new claims in the organizer's style, 114/117 decisions right at the first attempt, across six blind exams on earlier builds. On a deliberately hard exam of folded photos, handwriting and split bills, build `883a814`, live until 25 Dec, got 11/24, with none paid or rejected wrongly, and the other 13 went to an officer. With two readers, the newest blind exam gave 24/30, again with none paid or rejected wrongly. [All results](EVIDENCE.md). [Health check](https://starr.34-93-14-134.sslip.io/health) answers without a login.

![A claim on the desk. The officer clicked Room rent, and that row is marked on the scanned bill](docs/review.jpg)

The patient, hospital and policy in this picture are invented.

[Architecture](ARCHITECTURE.md) · [Hosting](docs/HOSTING.md) · [Rollout](docs/ROLLOUT.md) · [Results and limitations](EVIDENCE.md) · [Changes](CHANGELOG.md)

## Try it in two minutes

This needs Python 3.14 and Tesseract, and no login, claims pack or model. It opens a desk on your computer with five invented claims and a stand-in for the core system.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m scripts.demo
```

On Linux or macOS use `.venv/bin/python`. Open <http://127.0.0.1:8030/>. You can accept or override a proposal, ask about it and send it. The stand-in core loses the first receipt, and the desk recovers without paying twice.

## Run from a fresh checkout

Use Python 3.14, English Tesseract 5 and the organizer's pack outside the checkout. Extract to a private, non-synced India-local directory. The default layout has sibling folders `data/` and `starr-claims-copilot/`. A server needs the three policy PDFs under `data/policies/`. The installer also loads the synthetic past claims there, so that a repeated bill is caught. Never copy the claims, credentials, member snapshots or labels into Git or a container build context.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8011 --no-access-log --no-proxy-headers
```

Set environment values from [.env.example](.env.example) before starting. Use private environment injection on synced machines. Use the organizer's SOAP_USER and SOAP_PASSWORD for sandbox lookups. Missing membership or policy wording sends the proposal to review. Put Tesseract on PATH, at the standard Windows installation path, or set TESSERACT to the executable.

**Test login.** Open [the local desk](http://127.0.0.1:8011/). Native loopback with no configured password or public origin needs no login. With OFFICER_PASSWORD set, use HTTP Basic as `officer` with the configured password. OFFICERS adds named logins such as `asha:secret,ravi:secret`, and the activity log then shows who decided. EVALUATOR_PASSWORD adds the login `evaluator`, which reaches only synthetic trial claims. Claims sent through the evaluation API stay with the officers, so upload a claim at the desk to follow it there. A nonlocal request cannot open the desk without configured credentials. The public desk always asks for a login, and its evaluator login is [at the top of this page](#for-judges). Never use real patient data.

## The rules for 2027

The client's change request (M7) applies to claims admitted from 1 January 2027. Earlier claims keep today's rules, whenever they are read.

| Change | Rule |
|---|---|
| Day-care claims | When the discharge summary says day care, or admission and discharge share a date. No room limit. Every other rule still applies |
| Hospital outside the network | 15% co-pay after all other deductions, on top of the plan's own, never above 30% in all |

Both are plain code in [rulebook.py](app/rulebook.py) and [rules.py](app/rules.py), never a prompt. The same 14 new claims, worked out by hand and sent through the test hook, before and after:

| Result on 14 new claims | Before | After |
|---|---:|---:|
| Decision right | 7 | 14 |
| Payable amount exact | 5 | 14 |
| Claim type right | 0 | 14 |
| Older practice claims whose answer moved, of 414 | | 0 |

`python -m scripts.new_rules` repeats it on your computer in half a minute, with no login or model. The 14 cover the last old day and the first new one, day care, outside the network, and both together. We wrote them ourselves, so they show that the rules are followed. For unseen claims, a separate agent wrote 24 more from the client's text without seeing our code. On the first attempt 23 decisions and all 24 amounts were right, and the miss went to an officer. [Results](EVIDENCE.md#the-rules-for-2027). The [change log](CHANGELOG.md) says how claims already in the queue were kept safe.

At the desk, choose **Take it from the hospital** when you do not know the network. The claim then shows both amounts and asks.

## Local policy reader

Use [llama.cpp](https://github.com/ggml-org/llama.cpp) (tested Windows CPU build b13368) and [Qwen2.5-0.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF). Keep weights outside Git as `local.gguf`. SHA-256 of the tested file is `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`.

```powershell
llama-server -m local.gguf --host 127.0.0.1 --port 8091 -c 2048 -t 4 -np 1 --no-webui
```

Set LLM_ENABLED=true for the app and evaluator. The reader has two bounded jobs.

| Job | When | What code checks |
|---|---|---|
| Read each limit in the policy wording and quote it | Once per wording, then shown on every claim | The quote must be in the PDF word for word, contain the number and use the right unit. Then it is compared with the rule in use |
| Pick a treatment for an expense no rule recognises | Per unknown expense | It must be one of four options and match an item printed in the policy. Lines of at most 5% of the bill together are then settled. Anything else goes to an officer |

`python -m scripts.check_reader --reworded` reproduces the results. The model never works out an amount. The rules take each number from the policy wording itself, so a changed percentage, age or limit is followed with the model on or off. A clause written in a sentence form the rules do not know sends the claim to an officer.

The quotation always comes from the policy PDF. Only policy text and expense names reach the model, never patient identity. If the reader is down, the rules carry on alone.

## Hosted reader

Any server that speaks the OpenAI chat format can replace the local model. Use one that runs in an Indian region.

| Setting | Meaning |
|---|---|
| READER_URL | Address before `/v1/chat/completions` |
| READER_MODEL, READER_KEY | Model name and key. Leave both empty for the local model |
| READER_ROLE | On a Google Cloud server, an AWS role to borrow instead of a key. See [hosting](docs/HOSTING.md) |
| VISION_ENABLED | true only for a model that can see. It gives doubtful pages a [second reading](ARCHITECTURE.md#when-the-two-readers-differ) and is off by default |
| READER_INPUT_INR, READER_OUTPUT_INR | ₹ per million tokens, so each claim shows what it cost |
| READER_DAILY_INR, READER_TOTAL_INR | After this many ₹ in a day, or in all, the desk stops calling the model and the rules carry on. The evaluation address is public, so a stranger could spend the credit. They need both prices above. 0 is no limit |

A hosted model also checks which [waiting-period or exclusion clause](ARCHITECTURE.md#which-clause-does-this-treatment-fall-under) a treatment falls under. If it cannot be reached, a claim inside the 24-month wait that the rules would pay goes to an officer. The rules' own word list can still reject.

It also lets officers ask a claim free-form questions. An answer appears only when it names its evidence and every number in it is printed there. An answer about the decision or the payment must rest on what the rules worked out, not on what a page claims.

## Exercise the contract

Set EVAL_HOOK_ENABLED=true. On a released host, set PUBLIC_BASE_URL to its exact external HTTPS origin. POST `/api/eval/claims` with the following shape, using accessible document URLs.

```json
{"claim_id":"DEMO-100","policy_number":"P-100","files":["https://example.org/invoice.pdf"],"network":true}
```

The example URL illustrates shape only. The body returned is `{"status_url":"..."}`. GET that URL verbatim. The status moves through queued and processing to ready or failed. The ready result contains decision, payable_amount, fields, fraud_flags and claim_type. See [the schema](app/schemas.py). Job details and patient pages are kept off the polling response. An identical retry reuses the job. A failed job runs again, and a new release analyses the claim afresh. A retry must keep the same `claim_id`. The same bill under a new ID is flagged as `duplicate_bill` and goes to an officer.

```powershell
# For an approved release, use a new private input JSON and the actual HTTPS base
.\.venv\Scripts\python -m scripts.probe --base https://your-approved-host.example --request ..\private-request.json
# Native process environment must contain the SOAP credentials and LLM_ENABLED
.\.venv\Scripts\python -m scripts.evaluate --pack ..\data --count 60
.\.venv\Scripts\python -m scripts.check_release
# Crash, dead link, 40 pages, repeated POSTs and a lost receipt, against a stand-in core.
# The first command saves the policy records that the drill needs
.\.venv\Scripts\python -m scripts.evaluate --count 60 --save DIRECTORY
.\.venv\Scripts\python -m scripts.drill --snapshots DIRECTORY
```

`scripts.probe` validates the response structure and replays the POST. A reused fixture can return ready immediately. For timing use a clean state. `scripts.evaluate` runs the same analysis code directly in pack order, then opens labels. Reports are written outside the checkout under STARR_STATE. Evaluation includes unlabelled cases in latency and duplicate history only. `--snapshots DIRECTORY` accepts private GetPolicy JSON files named after claim IDs with suffix .policy for offline replay. No runtime route uses those files.

## On-prem Compose

Supply the variables in .env.example privately. Set POLICY_DIR to the three wordings, MODEL_DIR to the folder containing local.gguf, LLM_ENABLED=true and a strong OFFICER_PASSWORD. Run `docker compose --profile reader config --quiet` and `docker compose --profile reader up --build -d`. Verify /health, reader availability, the desk and a fresh probe. Compose exposes only 127.0.0.1:8011. The reader has no published port. The database and images persist in a named volume.

`scripts.compose_check` checks the install on any Docker host. It starts the whole stack from nothing with invented claims and a stand-in core, kills the desk mid-claim, and takes an officer decision through to the core. GitHub runs both forms on every push.

| Command | Setup | What is pretend |
|---|---|---|
| `python -m scripts.compose_check` | Production. Hosted model, borrowed AWS role, no local model | Google, AWS and the model's replies. It also cuts the model off, revokes the role and waits for a renewal |
| `python -m scripts.compose_check --models DIRECTORY` | On-prem. The small local model | Only the claims and the core |

### Public host

Any single Ubuntu 24.04 VM in an Indian region with 2 vCPUs and 4 GB of memory fits this design. Point a domain at it and open ports 80 and 443. The script installs Docker, asks for the secrets, starts everything, checks the sandbox login, loads earlier claims for duplicate checks and tests the model. It stops if the sandbox refuses the login. Compose limits a hosted model to ₹150 a day and ₹1,100 in all. It downloads a local model only when no hosted one is given. Caddy obtains the HTTPS certificate. Run it again to update.

```sh
sudo bash scripts/setup_server.sh desk.example.in
```

SOAP_WRITES defaults to false, and SOAP_WRITE_LIMIT caps how many decisions a desk can ever send. Only a claim an officer has reviewed can be sent, and only when enabled. Eval jobs never submit. Use the organizer's synthetic sandbox only, with permission.

## Feature status

| Area | Implemented | Remaining |
|---|---|---|
| M1 | Discovery questions, five-officer pilot, deployment and rollback design | Confirm assumptions with client |
| M2 | Images and PDFs, shadow and rotation repair, common bill layouts, joined multi-page bills, progress and retries | Unreadable text goes to an officer. Devanagari digits, real handwriting, sustained load |
| M3 | Three plans, a reason and clause on every line, every limit read from the policy PDF and checked by the model with quotes, treatments checked against the waiting-period and exclusion clauses | Client to confirm the [approval line](ARCHITECTURE.md#the-approval-line) |
| M4 | Four flags, named earlier claim, history backfill | Real tampering beyond totals and dates |
| M5 | Queue, linked evidence, accept or override with reason, named officers, audit and elapsed time | Single sign-on and roles |
| M6 | Session refresh, retries, idempotent submit and reconciliation | Faults of the real core cannot be ordered, so they are tested against a stand-in |
| M7 | Rules chosen by admission date, day-care claims, co-pay outside the network, claim type in the hook and the desk, network set by an officer | Client to confirm [three readings](CHANGELOG.md) of the request |
| G1/G2 | Reproducible scorer, robustness tests, trace and action events | Actual hosting bill. The [cost](docs/HOSTING.md#1-the-server) is an estimate |
| Bonus | Claim-scoped questions. Full Compose install with HTTPS passes in CI, and the desk is live in Mumbai with no stored AWS key. With the hosted model, Hindi print is read and an officer confirms it | Real Hindi handwriting |

## AI usage log

| Date | Assistance | Verification and limits |
|---|---|---|
| 21 Dec | Claude Code drafted planning notes, FastAPI contracts, queue, tests and initial hosting/vision experiments. | Four starter tests passed despite a constant zero proposal. Replaced that path and retired the external image sender. |
| 21 Dec | Codex inspected the brief and starter, wrote and revised OCR, rules, SOAP, worker, UI, tests, scoring, packaging and documentation. | Executed local and sandbox checks documented in EVIDENCE.md. The entrant still needs to review and defend this work personally. |
| 21 Dec | Local Qwen selects a supported clause treatment. Tesseract reads documents. | Constrained choices, independent rule check and quotation from policy text. A pharmacy misclassification was discarded during testing. |
| 22 Dec | Claude Code audited the build, found the defects listed in the changelog, rewrote the parser and clause reader, and added tests. A second Claude agent wrote three claim sets, and a third agent a sealed fourth, without seeing this code. | Recorded each first score before fixing anything. Compared old and new code on those sets and on the supplied pack. Rejected a cloud vision model because the OCR text was already right. Checked rounding against the labels when the two sources disagreed. |
| 22 Dec | Claude Code added the second reading, the hosted reader and the evidence-checked chat. | Tested with stand-in replies, including a model that hides forged totals. The real hosted model came next. |
| 22 Dec | Claude Code ran Qwen3-VL on Bedrock Mumbai, then added the treatment check. Separate Claude agents wrote the keyless AWS link and attacked the treatment check. | Scored the same claims with and without the model. The attack proved six faults, each fixed with a test. The keyless link met a real server later that day. |
| 22 Dec | Claude Code helped move the desk to a Google Cloud server in Mumbai. | On the server, AWS accepted the real Google token, Bedrock answered with the allowed model and refused another, and a discarded token was replaced at once. Hourly renewal and recovery after a reboot are not proven there yet. |
| 23 Dec | Claude Code tested the live server, which approved one invented claim for twice its bill. It fixed that and the smaller gaps in the change log. Separate Claude agents attacked the spending limit, audited the entry against the scoring table and wrote the outage, officer desk and rollout changes. | Every fix has a test. The practice claims were run again before and after. |
| 23 Dec | Claude Code made the rules read every limit from the policy PDF, and fixed the bill and Hindi faults of a sixth exam. Separate Claude agents wrote that exam and 67 policy rewordings without seeing the code, and a third reproduced 16 reliability and security faults, all now fixed. It then worked through every miss of the sixth exam. | First scores were recorded before any fix. The 278 practice claims were run again after each step. |
| 23 Dec | Claude Code updated the live server, broke the code on purpose to find missing tests, and walked through the desk in a browser. One Claude agent hunted for wrong payments and reproduced ten. Another graded the entry against the scoring table. | All ten are fixed, with answers worked out by hand in [the tests](tests/test_bill_traps.py). The newest code ran on the server in a throwaway copy, not on the live desk. |
| 23 Dec | Separate Claude agents reworked the reader, the policy rules, the queue and Hindi handwriting, each on its own branch. Claude Code merged them, then sat a seventh exam written by another agent and worked through its misses. | The first score was recorded before any fix. All earlier exams were scored again after each step. |
| 24 Dec | An independent Claude agent worked 37 hard claims out by hand, and two others wrote an eighth and a ninth exam. Claude Code settled each disagreement, sat each exam once on a frozen build and fixed its general faults. | Each first score was recorded before any fix. The ninth found two wrong amounts on the live build. The organizer's 20 labels still match in full. |
| 24 Dec | Claude Code built the client's rules for 2027, starting from failing cases. | Amounts were worked out by hand first. The 414 older practice claims were run again and none moved. |
| 24 Dec | A separate Claude agent wrote a tenth exam from the client's request. Claude Code sat it and the sealed exam 5b once each on the frozen build, and checked the sums against a second calculator on 12,000 random claims. | Both first scores were recorded before anyone opened the answers. Three faults found on the way were then fixed and are listed in [EVIDENCE.md](EVIDENCE.md#the-rules-for-2027). |
| 24–25 Dec | Claude Code sent 16 invented claims to the live desk and walked through it in a browser as a reviewer. | One claim was overpaid because a pharmacy charge stood on two papers. The fix has a test and was checked again on the live desk. |
| 25 Dec | A new Claude agent wrote an eleventh exam from the brief and the policies alone. Claude Code sat it on build `883a814`, which was live then. | The first score is [recorded as it was](EVIDENCE.md#exam-11-on-build-883a814). |
| 26 Dec | Claude Code added RapidOCR as an independent second page reader and removed the rereading, voting and digit repair that it replaces. | The readers were compared on every organizer page, clean and blurred, before the change. Each confirmed fault got a test that failed on the live build first. |

No pre-window application repository or third-party submission was imported. Public libraries are dependencies. No human co-author or automated submission.
