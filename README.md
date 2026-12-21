# Starr Health Claims Copilot

An officer can open a recommendation, select a bill line, see the highlighted scan, follow the policy clause and record a reasoned decision. A discrepancy stops automatic approval while preserving the estimated amount. Synthetic competition data only.

**Status on 22 Dec 2026** • Exercised on this machine over HTTP with live sandbox lookups. Not yet hosted, so there is no public URL or published login. M7 waits for the 23 Dec release.

[Architecture and rollout](ARCHITECTURE.md) · [Results and limitations](EVIDENCE.md) · [Changes](CHANGELOG.md)

## Run from a fresh checkout

Use Python 3.14, English Tesseract 5 and the organizer's pack outside the checkout. Extract to a private, non-synced India-local directory. The default layout has sibling folders `data/` and `starr-claims-copilot/`. Only the three policy PDFs under `data/policies/` belong on a deployed service. Never copy the claims, credentials, member snapshots or labels into Git or a container build context.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8011 --no-access-log --no-proxy-headers
```

Set environment values from [.env.example](.env.example) before starting. Use private environment injection on synced machines. Use the organizer's SOAP_USER and SOAP_PASSWORD for sandbox lookups. Missing membership or policy wording sends the proposal to review. Put Tesseract on PATH, at the standard Windows installation path, or set TESSERACT to the executable.

**Test login.** Open [the local desk](http://127.0.0.1:8011/). Native loopback with no configured password or public origin needs no login. With OFFICER_PASSWORD set, use HTTP Basic as `officer` with the configured password. OFFICERS adds named logins such as `asha:secret,ravi:secret`, and the activity log then shows who decided. A nonlocal request cannot open the desk without configured credentials. A public judge experience and safe test account still need verification before release. Never use real patient data.

For this Windows workspace, `.\.venv\Scripts\python -m scripts.local` runs a separate loopback-only configuration. It reads sandbox access from the pack README into process memory, sets local storage under %LOCALAPPDATA%/StarrReview, permits only the local fixture server in addition to normal HTTPS, and disables all decision pushes. Run one server at a time. The model is a separate process.

## Local policy reader

Use [llama.cpp](https://github.com/ggml-org/llama.cpp) (tested Windows CPU build b13368) and [Qwen2.5-0.5B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF). Keep weights outside Git as `local.gguf`. SHA-256 of the tested file is `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`.

```powershell
llama-server -m local.gguf --host 127.0.0.1 --port 8091 -c 2048 -t 4 -np 1 --no-webui
```

Set LLM_ENABLED=true for the app and evaluator. The reader answers one bounded question by picking from a fixed list. Which policy treatment fits an expense that no rule recognises? The answer prices a provisional line, and the claim always goes to an officer.

The quotation always comes from the policy PDF. Only the expense name reaches the model, never patient identity. If the reader is down, the rules carry on alone.

## Exercise the contract

Set EVAL_HOOK_ENABLED=true. On a released host, set PUBLIC_BASE_URL to its exact external HTTPS origin. POST `/api/eval/claims` with the following shape, using accessible document URLs.

```json
{"claim_id":"DEMO-100","policy_number":"P-100","files":["https://example.org/invoice.pdf"],"network":true}
```

The example URL illustrates shape only. The body returned is `{"status_url":"..."}`. GET that URL verbatim. The status moves through queued and processing to ready or failed. The ready result contains decision, payable_amount, fields and fraud_flags. See [the schema](app/schemas.py). Job details and patient pages are kept off the polling response. An identical retry reuses the job. A failed job runs again, and a new release analyses the claim afresh.

```powershell
# From a second terminal, with scripts.local running and a fresh test state
.\.venv\Scripts\python -m scripts.probe --local 8
# For an approved release, use a new private input JSON and the actual HTTPS base
.\.venv\Scripts\python -m scripts.probe --base https://your-approved-host.example --request ..\private-request.json
# Native process environment must contain the SOAP credentials and LLM_ENABLED
.\.venv\Scripts\python -m scripts.evaluate --pack ..\data --count 60
.\.venv\Scripts\python -m scripts.check_release
# Crash, dead link, 40 pages, repeated POSTs and a lost receipt, against a stand-in core
.\.venv\Scripts\python -m scripts.drill --snapshots DIRECTORY
```

`scripts.probe` validates the response structure and replays the POST. A reused fixture can return ready immediately. For timing use a clean state. `scripts.evaluate` runs the same analysis code directly in pack order, then opens labels. Reports are written outside the checkout under STARR_STATE. Evaluation includes unlabelled cases in latency and duplicate history only. `--snapshots DIRECTORY` accepts private GetPolicy JSON files named after claim IDs with suffix .policy for offline replay. No runtime route uses those files.

## On-prem Compose

Supply the variables in .env.example privately. Set POLICY_DIR to the three wordings, MODEL_DIR to the folder containing local.gguf, LLM_ENABLED=true and a strong OFFICER_PASSWORD. Run `docker compose --profile reader config --quiet` and `docker compose --profile reader up --build -d`. Verify /health, reader availability, the desk and a fresh probe. Compose exposes only 127.0.0.1:8011. The reader shares the desk network namespace and binds only its loopback port. The database and images persist in a named volume. Compose configuration was checked, container execution remains unverified.

### Public host

Any single Linux VM in an Indian region with Docker, 2 vCPUs and 4 GB of memory fits this design. Point a domain at it, open ports 80 and 443, set SITE_DOMAIN and `PUBLIC_BASE_URL=https://<that domain>`, then run both commands. Caddy obtains the HTTPS certificate.

```sh
docker compose --profile reader --profile public up --build -d
docker compose run --rm history   # once, loads earlier claims for duplicate checks
```

SOAP_WRITES defaults to false. Only a claim an officer has reviewed can be sent, and only when enabled. Eval jobs never submit. Use the organizer's synthetic sandbox only, with permission.

## Feature status

| Area | Implemented locally | Remaining |
|---|---|---|
| M1 | Discovery questions, five-officer pilot, deployment and rollback design | Confirm assumptions with client |
| M2 | Images and PDFs, shadow and rotation repair, common bill layouts, joined multi-page bills, progress and retries | Unreadable text goes to an officer. Real handwriting, sustained load |
| M3 | Three plans, a reason and clause on every line, clause reader for unknown expenses | Client to confirm the [approval line](ARCHITECTURE.md#the-approval-line) |
| M4 | Four flags, named earlier claim, history backfill | Real tampering beyond totals and dates |
| M5 | Queue, linked evidence, accept or override with reason, named officers, audit and elapsed time | Public judge login |
| M6 | Session refresh, retries, idempotent submit and reconciliation | Hosted officer push |
| M7 | Expense and diagnosis words separated from the parser to ease the change | Change unlocks 23 Dec |
| G1/G2 | Reproducible scorer, robustness tests, trace and action events | Hosting cost |
| Bonus | Claim-scoped questions, Compose install with HTTPS | Container run on a Docker host, Hindi handwriting |

## AI usage log

| Date | Assistance | Verification and limits |
|---|---|---|
| 21 Dec | Claude Code drafted planning notes, FastAPI contracts, queue, tests and initial hosting/vision experiments. | Four starter tests passed despite a constant zero proposal. Replaced that path and retired the external image sender. |
| 21 Dec | Codex inspected the brief and starter, wrote and revised OCR, rules, SOAP, worker, UI, tests, scoring, packaging and documentation. | Executed local and sandbox checks documented in EVIDENCE.md. The entrant still needs to review and defend this work personally. |
| 21 Dec | Local Qwen selects a supported clause treatment. Tesseract reads documents. | Constrained choices, independent rule check and quotation from policy text. A pharmacy misclassification was discarded during testing. |
| 22 Dec | Claude Code audited the build, found the defects listed in the changelog, rewrote the parser and clause reader, and added tests. A second Claude agent wrote three claim sets, and a third agent a sealed fourth, without seeing this code. | Recorded each first score before fixing anything. Compared old and new code on those sets and on the supplied pack. Rejected a cloud vision model because the OCR text was already right. Checked rounding against the labels when the two sources disagreed. |

No pre-window application repository or third-party submission was imported. Public libraries are dependencies. No human co-author or automated submission.
