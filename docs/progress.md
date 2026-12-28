# Progress

The live checklist for [PLAN.md](../PLAN.md). A step is ticked only after its "Done when" checks
pass. Each check gets its command and a one-line result below.

**Next:** the pull request that proves step 23 on GitHub, then branch protection for `main` (Adem). Still open for
Adem: a good and a broken file through FileZilla (step 15), and reading two runbook pages and resending dead
messages (step 18).

## Phase 1 – EDI core library

- [x] 1\. Repo skeleton and CI
- [x] 2\. EDIFACT tokenizer
- [x] 3\. Envelope checks
- [x] 4\. Message specs and structure validation
- [x] 5\. Business rules
- [x] 6\. Serializer and CONTRL acknowledgements
- [x] 7\. Command-line tool

## Phase 2 – Pipeline services

- [x] 8\. Local stack with Docker Compose
- [x] 9\. Database and message lifecycle
- [x] 10\. Intake service (SFTP)
- [x] 11\. Processor service
- [x] 12\. Mapping engine
- [x] 13\. Delivery service and mock ERP
- [x] 14\. API
- [x] 15\. Dashboard

## Phase 3 – Monitoring and operations

- [x] 16\. Metrics and Grafana dashboards
- [x] 17\. Alerts
- [x] 18\. Runbook

## Phase 4 – Outbound messages, load test, failure tests

- [x] 19\. Outbound order responses (ORDRSP)
- [x] 20\. Synthetic message generator
- [x] 21\. Load test
- [x] 22\. Failure tests

## Phase 5 – CI/CD, release, documentation

- [ ] 23\. Full CI with integration tests
- [ ] 24\. Release pipeline
- [ ] 25\. README, architecture, decisions and interview notes

## Check results

### Step 1 – Repo skeleton and CI

Run on 2026-12-25 in a Linux VM on Adem's laptop, with uv 0.13.9 and Python 3.12.16.

| Check | Command | Result |
| --- | --- | --- |
| Lint | `make lint` | Pass |
| Types | `make typecheck` | Pass, no issues in 8 files |
| Unit tests | `make test` | Pass, 9 tests; the coverage gate runs, but `edi_core` has no code to measure yet |
| Gates can fail | a socket import, untested code and a type error, each added then removed | Each one failed its check |
| Secret scan | `gitleaks git --redact .` | No leaks; a planted fake key was caught |
| Workflow file | `actionlint` | No problems |
| Commit hooks | `pre-commit run --all-files` | All pass except the gitleaks hook, **not run yet:** it downloads Go, which the sandbox blocks |
| First push turns CI green | GitHub Actions, commit `d5898de` | Pass: [run 51851689953](https://github.com/ademladhari/edi-integration-hub/actions/runs/51851689953) |

**CI for steps 2 to 6:** pass on commit `97552b9`,
[run 51864341877](https://github.com/ademladhari/edi-integration-hub/actions/runs/51864341877).

### Step 2 – EDIFACT tokenizer

Run on 2026-12-25 in the same Linux VM (4 cores), with Python 3.12.16.

| Check | Command | Result |
| --- | --- | --- |
| Lint and types | `make lint typecheck` | Pass |
| Unit tests: separators, escapes, empty elements, line breaks, BOM | `make test` | Pass, 82 tests, 100% coverage of `edi_core` |
| Fuzz test: a tree or a structured error, never a crash | `make test` (100 examples per property) | Pass |
| Longer fuzz run | the same four properties, 15,000 examples each | Pass, no crash |
| Tests notice bugs | nine bugs added one at a time, then removed | Eight caught; the ninth showed a missing test (data after UNZ), since added |
| Speed | parse 1,000 messages (1.4 MB, 82,000 segments) | 0.6 s |
| Hostile input | 1 MB and 2 MB files built to be slow | Time doubles with size, 0.26 s at worst |

### Step 3 – Envelope checks

Run on 2026-12-25 in the same Linux VM, with Python 3.12.16.

| Check | Command | Result |
| --- | --- | --- |
| Lint and types | `make lint typecheck` | Pass |
| One file per error type gives exactly that error | `make test` | Pass, 31 files in `tests/samples/invalid/envelope/`; code, CONTRL code and place all match |
| Valid samples give no errors | `make test` | Pass, 4 files |
| Every mandatory header and trailer value | `make test` | Pass, each of 51 values blanked in turn and reported |
| Whole suite | `make test` | Pass, 126 tests, 100% coverage of `edi_core` |
| Fuzz test, now including the envelope checks | three properties, 15,000 examples each | Pass, no crash |
| Tests notice bugs | twelve bugs added one at a time, then removed | Ten caught; two showed missing tests, since added, and both are now caught |

### Step 4 – Message specs and structure validation

Run on 2026-12-25 in the same Linux VM, with Python 3.12.16.

| Check | Command | Result |
| --- | --- | --- |
| Lint and types | `make lint typecheck` | Pass |
| `make specs` gives the committed YAML byte for byte | `make test` | Pass; CI skips this test, because the UNECE zip isn't in git |
| Generated rules are complete | compared with the UNECE index files | Same 127 segments, 161 composites and 462 elements; all 508 table rows of the three messages |
| Five handwritten comparisons with the directory text | `make test` | Pass: BGM, DTM, LIN, NAD, QTY |
| One sample file per error | `make test` | Pass, 19 files, each gives exactly its error, including the six the plan names |
| Valid ORDERS, DESADV and INVOIC | `make test` | Pass, no issues |
| Whole suite | `make test` | Pass, 221 tests, 99% coverage of `edi_core` |
| Legal messages are never refused | random messages built from the official structures | 1,267,776 messages, no false alarm |
| Fuzz test with full validation | four properties, 15,000 examples each | Pass, no crash |
| Tests notice bugs | fourteen bugs added one at a time, then removed | All caught |
| Speed | 1,000 orders (0.6 MB) | Parse 0.39 s, validate 0.14 s |

### Step 5 – Business rules

Run on 2026-12-25 in the same Linux VM, with Python 3.12.16.

| Check | Command | Result |
| --- | --- | --- |
| Lint and types | `make lint typecheck` | Pass |
| Every rule has a passing and a failing sample | `make test` | Pass: 9 rules, 13 failing files, and the three valid documents break none |
| Failing samples are valid syntax | `make test` | Pass, `validate` accepts all 13, so only the business rule catches them |
| Switching a rule off in config changes the result | `make test` | Pass for all 13 files: off gives no issue, warning gives a warning |
| Whole suite | `make test` | Pass, 324 tests, 99% coverage of `edi_core` |
| Fuzz test, now including the business rules | 50,000 random and damaged files | Pass, no crash |
| Tests notice bugs | eighteen bugs added one at a time, then removed | Seventeen caught; one showed a weak test, since fixed, and it is now caught |
| Speed | 1,000 invoices | Business rules 0.13 s, syntax validation 0.16 s |

### Step 6 – Serializer and CONTRL acknowledgements

Run on 2026-12-26 in the same Linux VM, with Python 3.12.16.

| Check | Command | Result |
| --- | --- | --- |
| Lint and types | `make lint typecheck` | Pass |
| Round trip: write, read, compare | `make test` | Pass, 1,000 random files with random separators and all 13 character sets |
| Longer round trip | the same property, 20,000 examples | Pass |
| Generated CONTRL passes our own validator | `make test` | Pass for every sample that can be answered |
| pydifact reads every valid sample the same | `make test` | Pass, 7 files, same tags and values |
| Valid samples are written back unchanged | `make test` | Pass, byte for byte |
| Whole suite | `make test` | Pass, 444 tests, 99% coverage of `edi_core` |
| Fuzz test, now including the answer | 30,000 random and damaged files | Pass, no crash |
| Tests notice bugs | fifteen bugs added one at a time, then removed | All caught |
| Speed | 1,000 orders parsed and answered | 0.31 s |

### Step 7 – Command-line tool

Run on 2026-12-26 in the same Linux VM, with Python 3.12.16.

| Check | Command | Result |
| --- | --- | --- |
| Lint and types | `make lint typecheck` | Pass |
| CLI tests on the sample files | `make test` | Pass, 22 tests; `validate` refuses every broken sample |
| README has "Try the parser in one minute" | `make test` | Pass, a test runs the four examples and compares their output |
| Whole suite | `make test` | Pass, 467 tests, 99% coverage of `edi_core` |
| Damaged files | `pretty`, `explain` and `parse` views on 10,000 damaged documents | Pass, no crash |
| Tests notice bugs | seven bugs added one at a time, then removed | All caught |

**Phase 1 is complete.** Rule 9 (`make up` and `make e2e` after every phase) starts to apply in
Phase 2, because there is no stack to start yet.

### Step 8 – Local stack with Docker Compose

Run on 2026-12-26 with Docker 29.10 in a cloud container that can't download images. These checks
used stand-ins with the same names: official release binaries of RabbitMQ 4.4.2, Prometheus,
Alertmanager and Mailpit, PostgreSQL 16 from Ubuntu, and a dummy instead of Grafana.

| Check | Command | Result |
| --- | --- | --- |
| Lint, types, unit tests | `make lint typecheck test` | Pass |
| All containers healthy | `make up` | Pass with stand-ins, 8 s without downloads |
| Every part works | `make smoke` | Pass with stand-ins, 6 of 6, also after restarting every container |
| Nothing is left behind | `make down` | Pass: no containers, volumes or networks |
| SFTP is locked down | tried a shell, a password, another partner's key and a tunnel to the database | All refused |
| All of it with the real images | `make up` and `make smoke` on Adem's laptop (Windows, Docker Desktop) | Pass: 7 of 7 healthy, about 3.5 minutes with 3 minutes of downloads; 6 of 6 smoke checks, with PostgreSQL 18.7 and RabbitMQ 4.4.2 |
| CI | [run 51940142782](https://github.com/ademladhari/edi-integration-hub/actions/runs/51940142782) | Pass |

### Step 9 – Database and message lifecycle

Run on 2026-12-26 in the cloud container, against PostgreSQL 16 in Docker (the laptop and CI use 18.7).

| Check | Command | Result |
| --- | --- | --- |
| Every allowed transition, and all forbidden ones | `make test` | Pass: all 64 pairs of statuses, 9 allowed and 55 refused |
| Migrations up, down and up again | `make integration` | Pass, nothing is left after going down |
| Tables match the models, sequence included | `make integration` | Pass |
| Five services migrating at once | `make integration` | Pass, they wait for each other |
| Two services changing one message | `make integration` | Pass, the second is refused and leaves no trace |
| CI runs the migrations on a real PostgreSQL | job "Integration and end-to-end tests" in `ci.yml` | See step 23 |

### Step 10 – Intake service

Run on 2026-12-26 in the cloud container (RabbitMQ 4.4.2, PostgreSQL 16).

| Check | Command | Result |
| --- | --- | --- |
| 50 files become 50 RECEIVED rows | `make integration` | Pass |
| The same file twice gives one DUPLICATE | `make integration`, `make e2e` | Pass, also with the same name, another name, or the same file time |
| Killing the container mid-batch | `make e2e`: 300 files, `docker kill` twice | Pass: 300 rows, 300 different contents, 0 duplicates |
| A crash before or after each single step | `make integration` | Pass, 12 cases: nothing lost, nothing doubled |
| Tests notice bugs | six bugs added one at a time, then removed | All caught, two only after adding a test for each |
| How RabbitMQ really treats failed messages | `make integration` | Pass: growing waits, then `edi.dead`; no limit for trouble on our side; 21 crashes, then `edi.poison` |

### Step 12 – Mapping engine

Built before step 11, which uses it. Run on 2026-12-26 in the cloud container.

| Check | Command | Result |
| --- | --- | --- |
| Each sample becomes its expected JSON | `make test` | Pass, 7 files: 3 for partner A, 3 for B, 1 for C |
| Partners A and B map the same type differently | `make test` | Pass, each one's mapping refuses the other's order |
| Partner C needs only a folder | `make test` | Pass. With a real SFTP account: see step 11 |
| Errors name partner, type, field and selector | `make test` | Pass, 10 kinds of broken message and 16 kinds of broken mapping file |
| Tests notice bugs | eight bugs added one at a time, then removed | All caught |

### Step 11 – Processor service

Run on 2026-12-26 in the cloud container (2 CPU cores).

| Check | Command | Result |
| --- | --- | --- |
| A valid order reaches MAPPED, with a positive CONTRL in the outbox | `make e2e` | Pass |
| Every invalid sample is rejected, and the CONTRL names its error | `make e2e`, `make integration` | Pass, 63 files. 4 of them can't be answered: without a readable sender, recipient or reference there is nobody to answer |
| One file with 1,000 orders | `make e2e` | Pass, 3 to 4 seconds from the first RECEIVED to the last MAPPED |
| Partner C: one new folder and an account | `make e2e` | Pass, while the services kept running |
| A crash before or after each part of the work | `make integration` | Pass, 10 cases: nothing lost, one answer each |
| A mapping error, corrected and reprocessed | `make integration` | Pass, the partner is answered once |
| Tests notice bugs | seven bugs added one at a time, then removed | All caught, one only after a better test |

### Step 13 – Delivery service and mock ERP

Run on 2026-12-26 in the cloud container.

| Check | Command | Result |
| --- | --- | --- |
| 200 orders at a failure rate of 30% | `make e2e` | Pass: 200 DELIVERED, one document each in the ERP. 283 tries; in 42 of them the ERP had stored the order, but its answer was lost |
| An outage longer than the retry window | `make integration` | Pass: DEAD after the delivery limit, DELIVERED after a resend |
| A refused document (4xx) | `make integration` | Pass: DEAD after exactly one try |
| Repeated and outdated queue entries | `make integration` | Pass: no duplicate, no wrong DEAD |
| Trouble with our own database | `make integration` | Pass: uses up none of the tries |
| Tests notice bugs | seven bugs added one at a time, then removed | Six caught. The seventh did no harm, because the next try corrects it |

### Step 14 – API

Run on 2026-12-26 in the cloud container.

| Check | Command | Result |
| --- | --- | --- |
| Every endpoint | `make integration` | Pass, 30 tests |
| Nothing is open without a login | `make integration` | Pass: a test reads the list of endpoints, so a new one can't be forgotten |
| Resend, end to end | `make e2e` | Pass: 20 orders DEAD in an outage, resent, 19 DELIVERED and one refused with 4xx |
| Reprocess, end to end | `make e2e` | Pass: FAILED, then DELIVERED after the table was corrected |
| Tests notice bugs | three bugs added one at a time, then removed | All caught |

### Step 15 – Dashboard

Run on 2026-12-26 in the cloud container, with Chromium.

| Check | Command | Result |
| --- | --- | --- |
| Search, message page, error highlighting, resend | `make e2e` | Pass, 8 tests in a real browser on the running stack |
| Types, lint and build | `npm run check`, `npm run build` | Pass |
| All parts of the stack | `make smoke` | Pass, 7 of 7, with stand-ins for PostgreSQL and Grafana as in step 8 |
| Checkpoint with FileZilla | by hand, on Adem's laptop | Open |

### Phase 2 from a clean checkout

Rule 9 of the plan. Run on 2026-12-26 in the cloud container, in a new clone.

| Check | Command | Result |
| --- | --- | --- |
| The stack starts | `make up` | Pass, 12 of 12 healthy, 19 s with the images already downloaded |
| End to end | `pytest tests/e2e`, which is `make e2e` without its browser download | Pass, 17 tests in 3 min 13 s |
| Integration | `make integration` | Pass, 157 tests |
| Unit | `make test` | Pass, 606 tests |
| With the real images | `make up`, `make smoke`, `pytest tests/e2e` on Adem's laptop | Pass, 17 end-to-end tests in 2 min 34 s and 7 of 7 smoke checks |

### Review of steps 1 to 15

Run on 2026-12-26 on Adem's laptop (Windows 11, Docker Desktop, the real images). Five bugs fixed, see
[decisions.md](decisions.md). Also fixed: a type error and a test that failed only on Windows.

| Check | Command | Result |
| --- | --- | --- |
| The new tests notice the bugs | the new unit and processor tests, run before the fixes | 18 failed, as they should |
| Lint and types | `make lint typecheck`, and `mypy --platform linux` | Pass |
| Unit | `make test` | Pass, 619 tests, 99% coverage of `edi_core`. 1 skipped: Windows has no such file permissions |
| Integration | `pytest tests/integration`, in three parts | Pass, 172 tests. 1 skipped: Windows can't store such a file name |
| The stack with the fixes, and its database migrated | `make up` | Pass, 12 of 12 healthy |
| End to end | `pytest tests/e2e` | Pass, 19 tests in 2 min 42 s |
| Dashboard | `npm run check` | Pass |

### Step 16 – Metrics and Grafana dashboards

Run on 2026-12-26 on Adem's laptop, with the real images.

| Check | Command | Result |
| --- | --- | --- |
| Every panel shows data after some traffic | `pytest tests/e2e/test_monitoring.py` | Pass: each query of the 25 panels, asked through Grafana |
| Every panel has a one-line description | `make test` | Pass, and every `hub_` metric in a panel exists in the code |
| Grafana shows what is in the repo, and can't be changed in the browser | `pytest tests/e2e/test_monitoring.py` | Pass |
| The dashboards, looked at | `make demo-traffic` | 182 files in 2 minutes; p95 end to end 1.3 s |
| Unit | `make test` | Pass, 640 tests |
| Integration | `pytest tests/integration`, in parts | Pass, 176 tests, 1 skipped |
| End to end | `pytest tests/e2e` | 20 of 21 at first, all after the fix below |

Found on the way: Grafana didn't notice a changed dashboard file, because Docker on Windows doesn't pass
on the signs of a change. It now looks for itself every 15 seconds.

### Step 17 – Alerts

Run on 2026-12-26 on Adem's laptop, with the real images.

| Check | Command | Result |
| --- | --- | --- |
| Every rule has a `promtool` test | `make alert-tests` | Pass, 10 rules. Each is tested for coming and for staying away |
| The tests notice a wrong rule | 20 rules broken on purpose, one at a time | All 20 caught, after two test cases were made stricter |
| Every condition, caused on the running stack, sends its email | `make alert-drill` | All 10, times below. Done in two halves, see below |
| A fault that follows from another isn't reported | the same | Pass: with PostgreSQL stopped, intake is down too, but the email only names PostgreSQL |
| Unit | `make test` | Pass, 697 tests, 1 skipped |
| Integration | `pytest tests/integration`, in two parts | Pass, 176 tests, 1 skipped |
| End to end | `pytest tests/e2e` | 20 of 21. The new check of the link in the alert bar searched in the wrong place; corrected, then all 9 dashboard tests passed |

Time from the cause to the email in Mailpit. "Waits" is the time that the rule waits on purpose:

| Alert | Cause | Waits | Email after |
| --- | --- | --- | --- |
| MessagesFailed | a mapping is missing | none | 44 s |
| PoisonQueueNotEmpty | an unreadable entry | none | 49 s |
| DeadLetterNotEmpty | the ERP refuses an order | none | 49 s |
| PartnerSilent | nothing for longer than agreed | 1 min | 1 min 38 s |
| ServiceDown | PostgreSQL stops | 1 min | 1 min 45 s |
| ServiceDown | delivery is stopped | 1 min | 1 min 48 s |
| SftpPollFailing | no SFTP server | 2 min window, then 2 min | 4 min 28 s |
| ArchiveDiskAlmostFull | a small disk is 95% full | 5 min | 5 min 47 s |
| QueueBacklogGrowing | the ERP needs 8 s per message | 5 min | 8 min 29 s |
| DeliveryLatencyHigh | the ERP needs 8 s per message | 10 min | 11 min 09 s |
| HighRejectRate | every second file is broken | 15 min | 15 min 39 s |

These are from one run each. 30 s of every time is Alertmanager, which waits for more alerts of the same kind.

The drill needed three starts. Each failure was in the drill, and no rule had to change:

1. DeadLetterNotEmpty had ended less than a minute before, so its return sent no second email. The drill now
   begins with a quiet minute.
2. The small disk for ArchiveDiskAlmostFull had no effect, as Compose kept the real archive. It has a folder
   of its own now. The times of the first four alerts in the table and of its last three are from this start.
3. Only the half with the services, where the other times are from. All emails came, but intake wasn't back
   in time after PostgreSQL. Docker waits up to a minute after several crashes. The drill now starts intake
   by hand, and this was tested alone.

So the drill hasn't yet run from start to end in one go.

### Step 18 – Runbook

Written and first tried on 2026-12-26. Each alert page was followed for real on 2026-12-27: see the second table.

| Check | Command | Result |
| --- | --- | --- |
| Every alert has a page with all five parts, every page an alert | `pytest tests/unit/stack/test_runbook.py` | Pass, 10 pages |
| Links between pages and `make` commands exist | the same | Pass, 17 files |
| Resend, reprocess | through the API, on real dead and failed messages | Delivered |
| Rotate a key | the commands of the page, with partner C | Both keys work in between; at the end the old one is refused |
| Replay from the archive | the commands of the page | Delivered. With the wrong partner it fails, which the page now says |

Corrected after trying: how to search the SFTP log, which partner a replay must use, and that intake follows
up to a minute after PostgreSQL.

**Every alert page, followed on the running stack.** Five alerts came from the [failure tests](results/chaos.md). The other
six were caused separately under traffic, and then only what the page says was done.

| Page | Cause | Email after | Corrected |
| --- | --- | --- | --- |
| DeadLetterNotEmpty | the ERP is down (experiment 1) | 2 min 41 s | Messages die after one to two minutes, not one. Only about ten a minute do, the others wait in the queue |
| QueueBacklogGrowing | the ERP is down, and the ERP needs 8 s | 6 min 21 s, 8 min 29 s | It said that the messages turn DEAD. Most don't, and the queue empties by itself |
| ArchiveDiskAlmostFull | a full disk (experiment 7) | 5 min 47 s | How the log shows that the disk is full, that no restart is needed, and that a little space is soon full again |
| MessagesFailed | a broken mapping (experiment 8) | 43 s | It only blamed the partner. Now it says to look at our own last change first |
| SftpPollFailing | no SFTP server (experiment 9) | 4 min 35 s | "About four minutes" is four to five. What happens to the waiting files |
| ServiceDown | the outbound service is frozen | 1 min 46 s | `outbound` was missing in the table, *Paused* in the list, and a service that hangs without an error |
| PoisonQueueNotEmpty | an unreadable entry | 50 s | `make logs` showed only 50 lines, and the reason was gone after 90 s. It now takes `SINCE=1h` |
| OutboundNotAcknowledged | nobody confirms an order response | 2 min 11 s | A single file in the outbox is a sign as well, not only many |
| PartnerSilent | nothing for longer than agreed | 2 min 20 s | Nothing. Each line of the table was tried |
| DeliveryLatencyHigh | the ERP needs 8 s | 10 min 59 s | Nothing. The page leads to the ERP: *deliver* 107 s, the other stages under 1 s |
| HighRejectRate | every second file is broken | 18 min 50 s | Nothing. A looser rule applied to the next file |

Also corrected: the overview said that only one email comes. A second one comes if another partner is affected.
Not tried: handing an entry of our own back from `edi.poison`, and a full disk of the whole computer.

### Step 19 – Outbound order responses

Run on 2026-12-26 on Adem's laptop.

| Check | Command | Result |
| --- | --- | --- |
| An order from partner A gives an ORDRSP in A's outbox that passes our validator, and pydifact reads the same type from it | `pytest tests/e2e/test_outbound.py` | Pass |
| A rejected order gives an ORDRSP with the rejection: 27 for the order, 7 for each line, and the reason | the same | Pass |
| A missing CONTRL causes the alert | `make alert-drill PART=partner` | Email 1 min 58 s after the order. 18 s was the limit in this test, and the rule waits for 1 min |
| pydifact and our parser read the same values | `pytest tests/unit/mapping` | Pass, for six files |
| A refusal is corrected on the dashboard and sent again | `pytest tests/e2e/test_outbound.py` | Pass |
| A stop before or after any step loses nothing and sends nothing twice | `pytest tests/integration/test_outbound.py` | Pass, 27 tests |
| Unit | `make test` | Pass, 998 tests, 1 skipped, 99.83% coverage. This includes the first tests of step 20 |
| Integration | `pytest tests/integration`, in four parts | Pass, 213 tests, 1 skipped |
| End to end | `pytest tests/e2e` | 22 of 24. Two dashboard tests didn't expect the order responses in the list. Corrected, then all 9 passed |

`validate()` of pydifact is an empty function, so it can't confirm that a message follows the standard. It only
proves that a program that isn't ours can read the file.

Found by the end-to-end tests: one test takes a product out of partner A's table for a moment. The answers to
20 older orders were just being written, so they became FAILED, which is right. The test now waits for them.

### Step 20 – Synthetic message generator

Run on 2026-12-26 on Adem's laptop.

| Check | Command | Result |
| --- | --- | --- |
| Generated good messages pass validation | `make generator-check` | 26,552 of 26,552. See [the table](results/generator.md) |
| Errors are caught as the expected one, and no other | the same | 11,301 of 11,301, 27 kinds |
| On the running stack, 10 partners, 20 messages a second for 45 s, a quarter with errors | `tools/generator/simulate.py --minutes 0.75 --rate 20 --errors 0.25 --duplicates 0.1` | 411 files: 619 good messages are in the ERP once each, 215 are rejected with the expected code, 40 copies are duplicates, 256 order responses are confirmed, 371 files got one CONTRL each |
| The final count notices 13 kinds of damage | `pytest tests/unit/generator` | Pass |
| Unit | `make test`, in three parts | Pass, 1,035 tests, 1 skipped |

Found by the check: one good message in 13,324 was rejected, and the hub was right. The generator had rounded a
part delivery of 0.794 kg up to 1 kg, but only 0.882 kg were ordered.

### Step 21 – Load test

Run on 2026-12-27 on Adem's PC (Intel i7-13700, 32 GB, Windows 11), limited to 3.5 GHz because of its temperature.

| Check | Command | Result |
| --- | --- | --- |
| The report has hardware, settings, numbers and graphs, before and after one improvement | [load-test.md](results/load-test.md) | Done |
| Database and ERP counts match the generator's list, before | `make loadtest NAME=before`, 98 minutes | Pass: 153,573 of 153,573, nothing lost, nothing twice |
| The same, after | `make loadtest NAME=after`, 89 minutes | Pass: 153,533 of 153,533, nothing lost, nothing twice |
| Steady hour at 100,000 messages an hour | the same | 95% delivered within 7.9 s before, 4.3 s after |
| Rush at three times that rate | the same | 29.4 messages a second before, 39.3 after |
| The gain isn't chance | four rushes of 2 minutes: old, new, new, old | 23.7, 39.8, 38.4 and 32.4 messages a second |
| No regular query reads a whole table | `pytest tests/integration/database/test_indexes.py` | Pass |
| Unit | `pytest tests/unit`, in three parts | Pass, 1,057 tests, 1 skipped |
| Integration | `pytest tests/integration`, in five parts | Pass, 230 tests, 1 skipped |
| Alert rules and smoke test | `make alert-tests smoke` | Pass |
| End to end | `pytest tests/e2e` | Pass, 24 tests in 4 min 20 s |

The runs needed several tries. A full disk, another program that used the processor, and temperatures of over
95 °C each spoiled one. The report says which of these runs are kept, and why they aren't in the comparison.

The migration tests need an empty database. If the API tests run before them in the same session, four of them fail,
because the oldest version doesn't know the newer statuses. In the normal order they come first.

### Step 22 – Failure tests

Run on 2026-12-27 on Adem's PC, limited to 3.5 GHz.

| Check | Command | Result |
| --- | --- | --- |
| [chaos.md](results/chaos.md) has a section for each of the nine experiments, with a screenshot and the recovery time | `make chaos`, 45 minutes | Done |
| Every experiment ends with nothing lost and nothing twice | the same | Pass, 9 of 9. Two found a bug, which was fixed and proven with another run |
| A service that is connected but gets no work is unhealthy | `pytest tests/integration/test_queues.py` | Pass. Before the fix, it stayed healthy for ever (experiment 4) |
| A full disk leaves no half-written files | `pytest tests/unit/common/test_archive.py`, `make chaos ONLY=7` | Pass. Before the fix, 36,285 files stayed behind |
| Each alert page followed for real | see step 18 | Pass, 11 pages, 8 of them corrected |
| Unit | `pytest tests/unit`, in three parts | Pass, 1,059 tests, 1 skipped |
| Integration | `pytest tests/integration`, in five parts | Pass, 230 tests, 1 skipped |
| End to end | `pytest tests/e2e` | Pass, 24 tests |

### Step 23 – Full CI with integration tests

Run on 2026-12-28 on Adem's PC, in a new Ubuntu 24.04 container with its own Docker, 4 CPUs and 8 GB of memory, like a
machine at GitHub. It started from a fresh clone, without keys, images or data.

| Check | Command | Result |
| --- | --- | --- |
| Build both images | the commands of the job, without GitHub's cache | Pass, 102 s |
| The stack starts from nothing, with new keys | `make up smoke` | Pass, 13 containers healthy, 7 of 7 checks |
| Integration | `make integration` | Pass, 231 tests in 5 min 4 s, also the one that Windows skips |
| End to end, with the browser | `make e2e` | Pass, 24 tests in 4 min 26 s |
| Alert rules | `make alert-tests` | Pass |
| The logs of a failed run | the step "Collect the logs" | One file for each of the 13 containers, and none contains a password |
| The workflow is valid | actionlint 1.7.12 | Pass |
| Dependabot's settings are valid | its official schema | Pass |
| "CI passed" refuses a job that failed, was skipped or was cancelled | its script, with each result | Pass |
| No job is missing in "CI passed" | `pytest tests/unit/test_ci.py` | Pass |
| Unit | `pytest tests/unit`, in three parts | Pass, 1,062 tests, 1 skipped |
| A pull request shows every job green, with its time | GitHub Actions | **Open**, needs a push |
| A failing test blocks the merge | a pull request with such a test | **Open**, needs a push and branch protection |
