# Evidence register · 21 December 2026 IST

**Scope** • Native Windows service on 127.0.0.1, synthetic organizer data and a remote sandbox. No public deployment, incognito public probe or official hidden score. Mandatory credit depends on live behavior. No points claimed here.

## Rubric

| Row | Observed evidence | Open risk |
|---|---|---|
| M1 · 8 | [Architecture](ARCHITECTURE.md) defines five-officer shadow and assisted phases, thresholds, custody, outage response and rollback. | No actual pilot or certified data path. |
| M2 · 18 | All 286 source files across 60 cases processed. Classification counts 72 bills, 60 summaries, 60 prescriptions, 60 IDs and 34 other. [Service test](tests/test_service.py) uploads an original two-page PDF plus a separate image and runs real OCR. | Counts are predictions. No labels for every page. No 40-page load test. |
| M3 · 20 | 20/20 exact rupee totals on development labels. Ledger sum and referenced clause presence asserted for every evaluated case. Live-SOAP run produced 20 verified model selections, typically the same nursing question. | Selection agreement does not establish free-form policy comprehension. Six decision labels conflict with written semantics. |
| M4 · 10 | Both documented suspicious cases produced their specific flags, with no additional flags on the other 18. Across 60 cases the replay marked 2 duplicates, 2 total mismatches, 3 identity mismatches and 1 impossible date. All four paths and same-claim dedup also tested synthetically. | Remaining 40 have no adjudication labels. No independent precision or recall claim. |
| M5 · 12 | Playwright in a clean local Chrome session found the source link for nursing, selected file four and highlighted its row. Asked why the amount changed, saved an accepted query with reason and found its event. Generated-document test covers override, preservation of original result, conflict on repeat and turnaround. | Public login and multi-officer authorization still open. |
| M6 · 10 | Live Login and GetPolicy for all 60 synthetic records. One invented ₹735 decision, same RequestId replay and status lookup. Both acknowledgements RECORDED, identical reference, then DECIDED and ₹735. [Tests](tests/test_core.py) force timeout, expiry, busy and permanent fault. | Direct sandbox evidence and simulated UI sync are separate. Published workflow not exercised. |
| M7 · 12 | Baseline retained. [Changelog](CHANGELOG.md) awaiting the actual change. | Locked until 23 Dec at 10 AM IST. No change credit assumed. |
| G1 / G2 · 10 | [Evaluator](scripts/evaluate.py), proposal trace, decision history, replay checks, recovery tests and release scanner. | Host cost unknown. No immutable log store. |
| Bonus · up to 30 | Claim-only question and source verified in browser. Compose CLI validated both services with the reader profile. Linux x86-64 wheel resolution succeeded. | Docker engine unavailable. Hindi handwriting unimplemented. No public bonus proof. |

## Measured results

Run from the README with Python 3.14.4, Tesseract 5.5.0.20241111, pinned dependencies, Qwen2.5 0.5B Q4_K_M and local llama.cpp CPU. The offline scorer reads the organizer index in order, calls the production analyzer, asserts reconciliation and citation presence, then loads the 20 labels. It uses exact field equality. A wrong value adds a false positive and a false negative, a missing value only a false negative. Nearest-rank p95. Evals read local files directly and exclude URL download, queuing and UI delay.

| Live policy lookup, 20 cases | Mean seconds | p95 seconds |
|---|---:|---:|
| Local files, OCR, extraction | 6.657 | 11.455 |
| SOAP | 4.952 | 7.056 |
| Rules and checks | 0.004 | 0.011 |
| Local reader | 1.267 | 1.341 |
| End to end | 12.881 | 17.032 |

The 60-case run replayed fresh private GetPolicy snapshots, with mean 7.786 s and p95 14.622 s. It used the preceding clause selector before the final split of the two §4.2 treatments. The 20-case live-SOAP run exercised the final selector. The two runs overlapped on the same machine. Neither is a capacity benchmark.

- Both runs scored micro-F1 0.99 across 100 field values. Patient, admission, diagnosis and total scored 1.00 each. Discharge scored 0.95. One impossible discharge remained as printed rather than inferring a replacement from a room charge.
- Payable MAE ₹0. Decision accuracy 14/20 (70%). The service returned partial for six short payments labelled approve. No unpublished tolerance was fitted. All six differences are in this direction. Waiting-period rejection is tested separately because the development labels have no rejected case.
- Marginal billed OCR, inference and sandbox API fees ₹0 per claim. Electricity, hosting, private connectivity and staff costs were neither paid nor measured. At rollout add monthly infrastructure divided by monthly completed volume, metered fees and review time × loaded wage.
- The labels informed development and rounding checks. These are regression results, not an unbiased estimate of generalization.

## Loopback HTTP receipts

The fixture server exposed only the selected documents on 127.0.0.1. The test posted claim_id, policy_number, files and network to /api/eval/claims, followed the returned absolute status_url, validated the nested keys and replayed the same POST. Each returned HTTP 200, queued → processing → ready, then the same URL on replay. The local URL exception is disabled with a configured public origin. Tests below span incremental local builds.

| Scenario | Result | Seconds to ready |
|---|---|---:|
| Altered invoice | query, ₹43,743, total_mismatch | 22.51 |
| Proportional room cut | partial, ₹83,767 | 20.91 |
| Discharge before admission | query, ₹40,000, impossible_dates | 14.16 |
| Only exclusions | partial, ₹51,300 | 13.87 |
| Senior cataract, final reader | partial, ₹24,000 | 14.54 |

No private bearer URLs, images, policy credentials, member snapshots or gold answers are stored in the application image. Remote HTTPS transport was checked separately against the organizer's service description. A real HTTPS file-host and public reverse-proxy test is outstanding.

## Release gate

1. Obtain approval for the fresh public repository and India-only hosting. Check Git dates, branches, secrets, tracked paths, dependencies and diff manually. No backdating.
2. Provision India-local TLS, storage, backup, inference, logs, egress controls, upload limits, abuse controls and monitoring through 31 Jan. Confirm availability and permitted source origins. Separate judge demo data from evaluation jobs before disclosing test credentials.
3. Deploy an immutable revision. Set the external HTTPS base and enable the hook. Use a clean browser and a new request against that exact host. Verify receipt, absolute poll URL, redirects, completion, source evidence, override, retries, core status and cold restart.
4. Apply the released M7 change with before/after tests. Refresh this register, README, changelog, draft and walkthrough. Confirm public checkout and uptime from another network.
5. Have the entrant explain the code without assistance. Obtain separate approval before submission. Both links lock.
