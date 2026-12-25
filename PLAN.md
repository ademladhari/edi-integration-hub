# Build plan – Mini EDI integration hub

Dec 25, 2026 · Adem Ladhari

## Rules for the agent

These apply to every step and are read first in every session.

1. **One step at a time, in order.** Start each session by reading `PLAN.md` and `docs/progress.md`, then continue with the first unticked step.
2. **A step is done only when its “Done when” checks pass.** Run them, write the command and a one-line result for each in `docs/progress.md`, tick the box, and commit (`feat(step-07): command-line tool`). Never tick a step whose checks were skipped.
3. **Tests come with the code.** Each step adds its own tests; `make test` must stay green. Coverage of `libs/edi_core` stays at 90% or more.
4. **Rules come from the source.** Segment, element and code definitions come only from the UNECE D.96A files in `specs/source/`. Each generated YAML file names the source file it came from. Never write a code value from memory.
5. **No real data, no secrets.** All partners, companies and products are synthetic. SSH keys and passwords are created by `make keys`, kept out of git, and gitleaks runs in CI.
6. **Record decisions.** Every choice that isn’t in this plan, and every approach that failed, gets an entry in `docs/decisions.md`: what, why, and what was rejected.
7. **Only measured numbers.** Results in the README and `docs/results/` come from runs the agent actually did, with the date, hardware and command used.
8. **Stop at You: items.** When a step needs something only Adem can do, stop, say exactly what is needed and why, and continue with any work that doesn’t depend on it.
9. **Keep it runnable.** After every phase, `make up` followed by `make e2e` must pass from a clean checkout.
10. **Stay inside the stack table.** Adding a tool needs a `decisions.md` entry explaining why the planned one wasn’t enough.

## Overview

An AI coding agent builds, step by step, a working EDI hub. The hub receives orders, despatch notices and invoices from simulated trading partners over SFTP, checks them against the official EDIFACT rules, converts them to JSON for a mock ERP, sends acknowledgements back, and recovers from failures. A dashboard, alerts, a runbook and measured load-test results come with it. Steps that only you can do are marked **You:** and collected in “Your tasks” near the end.

The project is done when this demo works from a clean laptop:

1. `make up` starts the whole stack with one command.
2. A valid EDIFACT order dropped into partner A’s SFTP inbox shows as DELIVERED in the dashboard within 10 seconds (target). The mock ERP holds it as JSON, and a positive acknowledgement appears in partner A’s outbox.
3. A broken file (for example a wrong segment count) shows as REJECTED. The dashboard highlights the faulty segment, and a negative acknowledgement names the error.
4. With the mock ERP switched off, messages retry and then land in the dead-letter queue. An alert email with a runbook link arrives in the test inbox. After the ERP is back, one click on Resend makes them DELIVERED.
5. A third partner is added with one new mapping file and no code changes.
6. `make loadtest` and `make chaos` produce the measured results that the README reports.

## Progress tracker

The agent ticks a step only after its “Done when” checks pass, and writes the check results to `docs/progress.md`. The live tick marks are in that file; the list below is the outline.

**Phase 1 – EDI core library**

- [ ] 1\. Repo skeleton and CI
- [ ] 2\. EDIFACT tokenizer
- [ ] 3\. Envelope checks (interchange and message headers and trailers)
- [ ] 4\. Message specs and structure validation (ORDERS, DESADV, INVOIC)
- [ ] 5\. Business rules
- [ ] 6\. Serializer and CONTRL acknowledgements
- [ ] 7\. Command-line tool

**Phase 2 – Pipeline services**

- [ ] 8\. Local stack with Docker Compose
- [ ] 9\. Database and message lifecycle
- [ ] 10\. Intake service (SFTP)
- [ ] 11\. Processor service
- [ ] 12\. Mapping engine
- [ ] 13\. Delivery service and mock ERP
- [ ] 14\. API
- [ ] 15\. Dashboard

**Phase 3 – Monitoring and operations**

- [ ] 16\. Metrics and Grafana dashboards
- [ ] 17\. Alerts
- [ ] 18\. Runbook

**Phase 4 – Outbound messages, load test, failure tests**

- [ ] 19\. Outbound order responses (ORDRSP)
- [ ] 20\. Synthetic message generator
- [ ] 21\. Load test
- [ ] 22\. Failure tests

**Phase 5 – CI/CD, release, documentation**

- [ ] 23\. Full CI with integration tests
- [ ] 24\. Release pipeline
- [ ] 25\. README, architecture, decisions and interview notes

## Where the agent works

Run the agent as Claude Code on your laptop: from Phase 2 on, everything needs Docker, and this chat’s cloud workspace has none.

| Option | What it can do | What it can’t |
| --- | --- | --- |
| A. Claude Code on your laptop (recommended) | Every step: the Docker stack, dashboards in your browser, load and failure tests | Nothing missing, but it uses your laptop’s CPU and memory |
| B. This Claude chat | Phase 1 (pure Python with unit tests), writing any code, pushing to GitHub once connected | Running the Docker stack, the load test or the failure tests: those would run on your laptop or in GitHub Actions |

The build is large. Run it one phase per session: every step ends with a commit and a ticked box, so a new session (or a usage limit) picks up exactly where the last one stopped. Start each session with: “Read `PLAN.md` and `docs/progress.md`, then continue with the next unticked step.”

**You: before step 1**

- [ ] Install Git, Python 3.12 or newer, Node.js (current LTS), [uv](https://docs.astral.sh/uv/), and Docker Desktop with the WSL 2 backend on Windows. In Docker Desktop’s settings, give it at least 6 GB of memory.
- [ ] Install Claude Code (option A) and sign in.
- [ ] Create an empty public GitHub repo named `edi-integration-hub` (no README; the agent adds it), then run `gh auth login` once so the agent can push.
- [ ] Save this plan into the repo as `PLAN.md` (export this doc as Markdown), so the agent reads it at the start of every session.
- [ ] Install [FileZilla](https://filezilla-project.org/) (free). You’ll use it to drop test files into the SFTP inbox yourself and see the pipeline react.

## Architecture

Every hand-off between services goes through a durable RabbitMQ queue, and every status change is written to PostgreSQL, so no single crash can lose a message.

*Files flow through queued steps; failures wait in a dead-letter queue*

```mermaid
flowchart TB
    subgraph partner["Partner side"]
        TP["Trading partners<br/>simulated, upload files"]
        SFTP["SFTP server<br/>/inbox and /outbox"]
    end
    subgraph hub["Hub"]
        IN["Intake service<br/>hash, record, enqueue"]
        QR(["queue: edi.received"])
        PR["Processor<br/>parse, validate, map<br/>writes CONTRL ack"]
        QM(["queue: edi.mapped"])
        DE["Delivery service<br/>retries with back-off"]
        QD(["dead-letter: edi.dead"])
    end
    subgraph company["Company side"]
        OUT["Outbound service<br/>ERP reply to ORDRSP"]
        ERP["Mock ERP<br/>failure switches"]
        API["API + dashboard<br/>search, detail, resend"]
    end
    SHARED["Shared by every service<br/>PostgreSQL: every status change<br/>Prometheus, Grafana, Alertmanager, Mailpit"]
    TP -->|upload| SFTP
    SFTP -->|poll| IN
    IN --> QR --> PR --> QM --> DE
    PR -->|CONTRL ack| SFTP
    DE -->|POST JSON| ERP
    DE -->|after delivery limit| QD
    API -->|resend| QD
    QD -->|requeued| QM
    ERP -->|order response| OUT
    OUT -->|ORDRSP to partner| SFTP
```

A partner’s file enters on the left, crosses the hub through two queues and reaches the mock ERP on the right. Acknowledgements and order responses travel back to the partner’s outbox. A delivery that keeps failing waits in the dead-letter queue until someone resends it from the dashboard.

## Message lifecycle

Each incoming message has exactly one status at a time, and only the arrows below are allowed; the shared status function refuses any other change.

*Every message ends DELIVERED or stops in a state an operator can see and fix*

```mermaid
stateDiagram-v2
    [*] --> RECEIVED : archived, hashed
    RECEIVED --> DUPLICATE : same file again
    RECEIVED --> REJECTED : errors (negative CONTRL)
    RECEIVED --> VALIDATED : valid (positive CONTRL)
    VALIDATED --> FAILED : mapping error (alert raised)
    FAILED --> VALIDATED : reprocess
    VALIDATED --> MAPPED : JSON, sent to ERP
    MAPPED --> DEAD : retries used up or 4xx
    DEAD --> MAPPED : resend
    MAPPED --> DELIVERED : accepted, stored in ERP
```

Retries don’t change the status: a message stays MAPPED while its delivery is retried, and every attempt is logged. A 4xx answer from the ERP skips the retries and goes straight to DEAD. REJECTED means the partner’s file was wrong; FAILED means our own mapping was wrong.

## Tech stack and repo layout

The hub speaks UN/EDIFACT only, directory D.96A, for three message types: ORDERS (purchase order), DESADV (despatch advice) and INVOIC (invoice). It also sends ORDRSP (order response) back out. X12 is left out on purpose: [X12’s IP policy](https://x12.org/products/ip-use) forbids using its standards with AI tools, including building derivatives or prompting with them, without a licence that allows it or X12’s written permission, and the full standard is sold under licence. EDIFACT’s directories are published free by the UN, and EDIFACT is the standard European companies use.

| Part | Choice | Why |
| --- | --- | --- |
| Language | Python 3.12+, fully typed (mypy strict in the core library) | Your strongest backend language |
| Packaging | uv workspace, one lockfile | Fast, reproducible installs |
| EDI core | Written from scratch; [pydifact](https://github.com/nerdocs/pydifact) only as a cross-check in tests | The parser is the part that proves skill |
| Spec data | YAML files generated from the official UNECE D.96A directory download | Validation rules come from the source, not memory |
| Queue | RabbitMQ 4.3 or newer, quorum queues | Built-in delayed retries with back-off, delivery limits and safe dead-lettering ([4.3 release notes](https://www.rabbitmq.com/blog/2026/04/23/rabbitmq-4.3-release)) |
| Database | PostgreSQL with Alembic migrations | Message tracking and a full audit trail |
| Partner side | An SFTP server container (for example atmoz/sftp), one account per partner; Python client with asyncssh | SFTP is how most trading partners really exchange files |
| Services | Python workers (aio-pika), FastAPI for the API and the mock ERP | Async, small and easy to test |
| Dashboard | React + TypeScript + Vite | Your strongest front-end skills |
| Monitoring | Prometheus, Grafana (dashboards stored as code), Alertmanager, Mailpit as the test email inbox | The standard operations toolkit |
| Tests | pytest, Hypothesis for round-trip properties, an end-to-end test against the running stack | Each layer is tested where it lives |
| CI/CD | GitHub Actions, ruff, mypy, gitleaks, images published to GitHub Container Registry | The build-and-release story |

```
edi-integration-hub/
  PLAN.md                 this plan
  Makefile                up, down, test, e2e, loadtest, chaos, keys
  libs/edi_core/          parser, validator, serializer, acknowledgements (no I/O)
  specs/
    source/               the UNECE D.96A download (not committed if large)
    d96a/                 generated YAML: segments, elements, codes, message structures
  mappings/partners/      one folder per partner, one YAML per message type
  services/
    intake/               SFTP poller
    processor/            parse, validate, map, acknowledge
    delivery/             sends JSON to the ERP, retries
    outbound/             ERP order responses to ORDRSP
    api/                  FastAPI: search, detail, resend
    erp_mock/             fake ERP with failure switches
  dashboard/              React app
  tools/
    generator/            synthetic partner messages
    loadtest/             load driver
    chaos/                failure experiments
  ops/
    docker-compose.yml
    prometheus/  grafana/  alertmanager/  sftp/
  docs/
    progress.md  architecture.md  decisions.md  interview-notes.md
    runbook/              one page per alert
    results/              load-test and failure-test reports
  tests/                  unit, integration, e2e
  .github/workflows/      ci.yml, release.yml
```

## Phase 1 – EDI core library

A pure Python library with no network, database or Docker, so it can be built and tested anywhere, including this chat. Everything later depends on it, so it gets the strictest tests.

### Step 1 – Repo skeleton and CI

- **Build:** uv workspace with `libs/edi_core` and empty service packages; Makefile targets (`test`, `lint`, `typecheck`, `up`, `down`, `e2e`, `keys`); ruff, mypy and pre-commit configs; `.gitignore` covering keys, data and large spec files; MIT licence; `docs/progress.md` and `docs/decisions.md`; a GitHub Actions workflow running lint, type checks, unit tests and gitleaks.
- **Done when:** `make lint typecheck test` passes locally, and the first push turns CI green.
- **You:** the repo and `gh auth login` from “Before step 1” must be done.

### Step 2 – EDIFACT tokenizer

- **Build:** read the optional UNA service string (component separator, element separator, decimal mark, release character, reserved, segment terminator) and fall back to the defaults `: + . ? (space) '` when it is absent. Handle the release character inside values, line breaks between segments, and a UTF-8 byte-order mark. Decode text using the character set named in UNB. Produce a typed tree (interchange, optional functional groups, messages, segments, elements, components), and keep each segment’s number, line and byte offset for error messages.
- **Done when:** unit tests cover default and custom separators, escaped separators inside values, empty and trailing empty elements, files with CRLF, LF or no line breaks, and a BOM. A Hypothesis fuzz test feeds random bytes and gets either a tree or a structured error, never a crash.

### Step 3 – Envelope checks

- **Build:** check the interchange (UNB/UNZ) and message (UNH/UNT) envelopes, plus UNG/UNE if present. The UNZ message count must match the messages present, and its control reference must match UNB’s. The UNT segment count must match the segments from UNH to UNT, and the message references must match. Required UNB parts must be present: syntax identifier, sender, recipient, date and time, control reference. Every error is an object with a code, a segment and element position, a readable message, and the matching syntax error code from the CONTRL code list.
- **Done when:** `tests/samples/invalid/envelope/` holds one file per error type and each gives exactly the expected error. Valid samples give none.

### Step 4 – Message specs and structure validation

- **Build:** a script (`make specs`) that reads the official D.96A directory files (segment, composite and element directories, code lists, and the ORDERS, DESADV and INVOIC message structures) and generates YAML in `specs/d96a/`. Then a validator that walks each message against its structure: segment order, segment groups, mandatory and conditional status, maximum repeats, element formats (alphabetic, numeric or alphanumeric, with maximum or fixed length), composites, and code values where the directory has a code list.
- **Done when:** `make specs` reproduces the committed YAML byte for byte. Five hand-written tests compare generated segments with the directory text. One sample file each fails for: missing mandatory segment, wrong order, too many repeats, value too long, letters in a numeric field, unknown code. Valid ORDERS, DESADV and INVOIC samples pass.
- **You:** if the agent can’t download the D.96A zip from the [UNECE UN/EDIFACT download page](https://unece.org/trade/uncefact/unedifact/download) (that site refuses some automated requests), download it in your browser and put it in `specs/source/`.

### Step 5 – Business rules

- **Build:** a rules layer separate from syntax checks. Line amount equals quantity times price (with a rounding tolerance); line amounts add up to the message total; tax amounts are consistent; dates are real and not far in the future; GTIN and GLN check digits are valid (GS1 modulo-10); no duplicate line numbers; despatched quantities don’t exceed ordered ones when the order is known. Each partner’s YAML switches rules on or off, sets tolerances, and marks each rule as a warning or an error.
- **Done when:** every rule has a passing and a failing sample, and switching a rule off in config changes the result.

### Step 6 – Serializer and CONTRL acknowledgements

- **Build:** a writer from the tree back to EDIFACT text (escaping, UNA when separators aren’t the defaults, UNT and UNZ counts filled in automatically). A CONTRL generator that accepts or rejects at interchange and message level and lists each error with its position and syntax error code.
- **Done when:** a Hypothesis round-trip test (random valid trees, write, parse, compare) passes 1,000 examples. Generated CONTRL messages pass the library’s own validator. pydifact reads every valid sample with the same segments and values as our parser.

### Step 7 – Command-line tool

- **Build:** `edi parse FILE` (tree as JSON), `edi validate FILE` (errors with line and segment, exit code for scripts), `edi ack FILE` (writes the CONTRL), `edi pretty FILE` (one segment per line, aligned), and `edi explain FILE` (each element labelled with its official name from the spec).
- **Done when:** CLI tests run on the sample files, and the README has a “Try the parser in one minute” section.
- **You:** checkpoint. Run `edi explain` and `edi validate` on a few samples yourself and read `docs/decisions.md`. Interviewers ask about this part first, so you need to understand it.

## Phase 2 – Pipeline services

The library becomes a running system. Every service writes each status change to the database, and acknowledges a queue message only after its database write has committed, so a crash at any point loses nothing.

### Step 8 – Local stack with Docker Compose

- **Build:** a compose file with PostgreSQL, RabbitMQ 4.3+ (management and Prometheus plugins on), an SFTP server with three partner accounts (A and B now, C saved for the “add a partner” demo), each with `/inbox` and `/outbox` and key-only login from `make keys`, plus Prometheus, Grafana, Alertmanager and Mailpit. Every container has a health check and a memory limit; settings live in `.env.example`.
- **Done when:** `make up` from a clean checkout reaches “all healthy” (time it and note it in progress). `make smoke` logs in to SFTP with a partner key, queries the database, calls the RabbitMQ API and loads Grafana. `make down` removes everything.
- **You:** Docker Desktop must be running. The first `make up` downloads a couple of GB of images, so use a good connection.

### Step 9 – Database and message lifecycle

- **Build:** Alembic migrations for partners, messages (id, partner, direction, message type, document number, interchange control reference, SHA-256 of the raw file, archive path, status, timestamps), message events (every status change with time, service and detail), delivery attempts and acknowledgements. The lifecycle (see the diagram above) lives in one function that every service uses; it allows only the drawn transitions and raises on anything else. A unique key on partner, control reference and file hash turns a second copy of the same file into DUPLICATE.
- **Done when:** unit tests cover every allowed transition and a set of forbidden ones. CI runs migrations up and down against a real PostgreSQL.

### Step 10 – Intake service (SFTP)

- **Build:** polls each partner’s `/inbox` every few seconds (configurable). It takes only finished files: partners upload as `.tmp` and rename to `.edi`, a rule written into the partner onboarding guide. It downloads the file to the archive, hashes it, records RECEIVED (or DUPLICATE) in one transaction, publishes to the `edi.received` queue with publisher confirms, and only then moves the remote file to `/inbox/processed`.
- **Done when:** 50 uploaded files become 50 RECEIVED rows. The same file uploaded twice gives one DUPLICATE. Killing the intake container mid-batch and restarting it loses no file and processes none twice, checked by database counts.

### Step 11 – Processor service

- **Build:** consumes `edi.received`, then runs envelope, structure and business validation. Errors: status REJECTED and a negative CONTRL in the partner’s `/outbox`. Success: status VALIDATED and a positive CONTRL, then mapping (step 12): status MAPPED and publish to `edi.mapped`. A mapping error gives FAILED, which raises an alert and can be reprocessed once the mapping is fixed. An interchange holding many messages tracks each message separately. Prefetch and worker count are configurable.
- **Done when:** end-to-end tests show a valid ORDERS reaching MAPPED with a positive CONTRL in the outbox, every invalid sample reaching REJECTED with a CONTRL naming its error, and one interchange of 1,000 messages processing completely.

### Step 12 – Mapping engine

- **Build:** a YAML mapping per partner and message type turns the parsed message into canonical JSON (Pydantic models and JSON Schema for Order, DespatchAdvice and Invoice). Selectors pick segments by tag, qualifier and position (for example “DTM with qualifier 137, element 2” for the document date), loop over segment groups (one JSON line per LIN group), and apply transforms (dates to ISO 8601, decimals, unit codes), defaults and lookup tables (the partner’s product codes to internal SKUs, from a CSV). Mapping errors say exactly what failed: partner, message type, field and selector.
- **Done when:** golden-file tests turn each sample input into its committed expected JSON. Partners A and B use different mappings for the same message type. Partner C is onboarded with one new mapping folder and an SFTP account, with no code change, and a test proves it.

### Step 13 – Delivery service and mock ERP

- **Build:** a mock ERP (FastAPI) that stores the JSON and returns 201, with admin switches for a failure rate, extra latency, a full outage, and a 4xx answer for a chosen document. The delivery service consumes `edi.mapped` and posts with an idempotency key (the message id), so a repeated delivery never creates a second ERP record. Transient failures use RabbitMQ’s built-in delayed retry on the quorum queue (linear back-off between a minimum and maximum delay) with a delivery limit; past the limit, the message is dead-lettered (at least once) to `edi.dead` and marked DEAD. A 4xx answer is permanent and goes straight to DEAD. Every attempt is logged. The services use AMQP 0.9.1 (aio-pika), so check in the RabbitMQ 4.3 docs which delayed-retry-type setting applies to a requeued nack, and record the choice in decisions.md.
- **Done when:** with a 30% ERP failure rate, every message ends up DELIVERED and the ERP holds no duplicates. An outage longer than the retry window sends messages to DEAD; with the ERP back, a resend makes them DELIVERED. A 4xx document is DEAD after exactly one attempt.

### Step 14 – API

- **Build:** FastAPI endpoints to search messages (partner, type, status, dates, document number); show one message (event timeline, raw file, parsed tree, JSON, acknowledgements, delivery attempts); resend DEAD messages one by one or in bulk; reprocess FAILED messages after a mapping fix; summarise partner health; expose Prometheus metrics. Login is simple and dev-only (an API key for scripts, a username and password for the dashboard), and the README says so.
- **Done when:** every endpoint has tests, and resend and reprocess are tested end to end.

### Step 15 – Dashboard

- **Build:** a React + TypeScript app with a live message table and filters; a message page with the timeline, the raw file with the failing segment highlighted and official element names on hover, and raw beside JSON; a dead-letter page with select-and-resend; partner cards (last message, today’s volume, reject rate); and a banner for active alerts.
- **Done when:** Playwright tests cover search, the message page, error highlighting and resend. Demo points 2 to 4 from the overview can be done by clicking.
- **You:** checkpoint. Run `make up`, connect FileZilla to the SFTP server as partner A (host, port and key file are in the README), drop a sample file into `/inbox`, and watch it on the dashboard. Then drop a broken one.

## Phase 3 – Monitoring and operations

The system can now tell an operator what is wrong before a partner calls, and the runbook tells the operator what to do about it.

### Step 16 – Metrics and Grafana dashboards

- **Build:** every service exposes Prometheus metrics: messages received, rejected, delivered and dead, by partner and message type; time spent in each stage and end-to-end time from RECEIVED to DELIVERED (histograms); retries; SFTP poll errors. RabbitMQ queue depths come from its Prometheus plugin. Grafana dashboards are provisioned from JSON files in `ops/grafana/`: Overview (throughput, p50/p95/p99 latency, reject rate, dead-letter depth, services up), Partners (volume, last message, errors per partner) and Queues (depth, consumers, redeliveries).
- **Done when:** after `make up` and `make demo-traffic`, every panel shows data and has a one-line description. The dashboards in the repo match what Grafana shows; nothing is edited only in the UI.

### Step 17 – Alerts

- **Build:** Prometheus alert rules, sent by Alertmanager as email to Mailpit and as a webhook to the API for the dashboard banner. Rules: ServiceDown; PartnerSilent (no message from a partner for longer than the interval set in its config); HighRejectRate (rejected share over a threshold for 15 minutes); DeadLetterNotEmpty; DeliveryLatencyHigh (p95 end-to-end time over target for 10 minutes); QueueBacklogGrowing; SftpPollFailing; ArchiveDiskAlmostFull. Each alert has a severity, a summary and a `runbook_url` pointing to its runbook page. Alerts are grouped, and ServiceDown silences the alerts it causes.
- **Done when:** every rule has a `promtool` rule unit test. Triggering each condition on the running stack delivers its email to Mailpit, and the time it took is written down.

### Step 18 – Runbook

- **Build:** `docs/runbook/` gets one page per alert: what it means, the impact on partners, the checks with exact commands and dashboard links, the fix, when and to whom to escalate, and how to confirm it’s fixed. Plus procedures: resend dead messages, onboard a partner, rotate a partner’s SSH key, reprocess after a mapping fix, replay messages from the raw-file archive, and a morning checklist for the person on duty.
- **Done when:** each alert page has been followed for real during the failure tests in step 22 and corrected where it was wrong. Each correction is noted in `docs/progress.md`.
- **You:** read two runbook pages and carry out one procedure yourself (resending dead messages is a good one). Monitoring and NOC interviews ask about exactly this.

## Phase 4 – Outbound messages, load test, failure tests

This phase turns “it works” into measured proof. The load-test and failure-test reports are the parts of the project an AI can’t fake: the numbers come from runs.

### Step 19 – Outbound order responses (ORDRSP)

- **Build:** add ORDRSP to `make specs`. The mock ERP can accept, change or reject an order (per order, or a random mix). The outbound service turns the ERP’s response into an EDIFACT ORDRSP through a per-partner outbound mapping, validates it with the same validator before sending (invalid EDI is never sent), and writes it to the partner’s `/outbox` as `.tmp`, then renames it. Outbound messages have their own lifecycle: CREATED, VALIDATED, SENT, then ACKNOWLEDGED when the partner’s CONTRL comes back. A new alert, OutboundNotAcknowledged, fires when no CONTRL arrives in time.
- **Done when:** an order from partner A produces an ORDRSP in A’s outbox that passes our validator and pydifact. A rejected order produces an ORDRSP carrying the rejection. A missing CONTRL fires the alert.

### Step 20 – Synthetic message generator

- **Build:** `tools/generator` creates realistic ORDERS, DESADV and INVOIC for any number of partners: fake company names, GLNs and GTINs with correct check digits, amounts that add up, and linked flows (order, then despatch, then invoice, sharing numbers and quantities). It injects errors at a set rate by type (wrong envelope count, missing segment, bad code, bad check digit, totals that don’t match), plus duplicates and large interchanges. A partner simulator uploads over SFTP at a set rate and answers ORDRSP with CONTRL.
- **Done when:** 100% of generated valid messages pass validation, and 100% of injected errors are caught as the expected error. The table of expected against caught errors is saved in `docs/results/generator.md`.

### Step 21 – Load test

- **Build:** `make loadtest` runs a 5-minute warm-up, then 100,000 messages an hour (about 28 a second) for 60 minutes from 10 partners, then a 10-minute burst at three times that rate. It records throughput, end-to-end latency (p50, p95, p99), queue depths, CPU and memory per container and error counts, and saves Grafana screenshots and the raw CSV. The agent then profiles the bottleneck, makes one improvement (for example batched database writes, prefetch tuning or more workers), and runs the test again.
- **Done when:** `docs/results/load-test.md` reports hardware, settings, numbers and graphs, before and after the improvement. Database and ERP counts match the generator’s list exactly: nothing lost, nothing duplicated.
- **You:** the run takes about 1.5 hours on your laptop. Plug it in, turn off sleep, close heavy apps, and don’t use it for anything demanding while it runs.

### Step 22 – Failure tests

- **Build:** `make chaos` runs nine experiments under steady traffic. Each one records the expected outcome, the action, what actually happened, the time to recover, data checks (nothing lost, nothing duplicated), and a fix if the expectation failed. The person running it follows the runbook page of whichever alert fires.
  1. ERP down for 10 minutes
  2. Processor killed mid-batch
  3. PostgreSQL restarted
  4. RabbitMQ restarted
  5. Corrupted, truncated and half-uploaded files
  6. The same file uploaded twice, and the same interchange re-sent under a new file name
  7. Archive disk filled (a small, size-limited volume)
  8. A broken mapping deployed for partner B, then fixed and reprocessed
  9. SFTP server down for 5 minutes
- **Done when:** `docs/results/chaos.md` has one section per experiment, with a Grafana screenshot and the recovery time. Every experiment ends with nothing lost and nothing duplicated, or with a fix and a rerun that proves it.

## Phase 5 – CI/CD, release and documentation

This phase covers the “software build and release” side of the jobs, and packages the project so a recruiter can understand it in 30 seconds and run it in 5 minutes.

### Step 23 – Full CI with integration tests

- **Build:** a fast job on every push (lint, types, unit tests). An integration job that starts the stack on the GitHub runner, runs `make e2e` (files in over SFTP, DELIVERED, CONTRL in the outbox, the DEAD path during an ERP outage, resend) and uploads all logs when it fails. Also `promtool` rule tests, the dashboard build with Playwright, image builds with caching, gitleaks, and Dependabot for Python, npm, Docker and Actions.
- **Done when:** a pull request shows every job green (time the run and note it), and a deliberately failing test blocks the merge.
- **You:** in the repo settings on GitHub, turn on branch protection for `main` so that CI must pass before merging.

### Step 24 – Release pipeline

- **Build:** semantic versions and Conventional Commits, with the changelog generated from them. Pushing a tag builds and publishes every service image to GitHub Container Registry, labelled with the version and commit. It also creates a GitHub Release with notes and a `docker-compose.release.yml` that pulls the published images. An image scan (Trivy) fails the release on critical issues. Database migrations stay backward-compatible, so rolling back means deploying the previous tag; the README documents it.
- **Done when:** tagging `v1.0.0` produces a release. On a clean checkout, the release compose file runs the published images and `make e2e` passes. Rolling back to the previous tag is tested.
- **You:** in the package settings on GitHub, make the published images public so anyone can pull them.

### Step 25 – README, architecture, decisions and interview notes

- **Build:** a README in this order:
  1. the result in one line, with real numbers
  2. a 60-second demo GIF
  3. the results tables from the load and failure tests
  4. the architecture picture
  5. “Run it in 5 minutes”
  6. what’s inside
  7. limits, and what production would add (AS2, high availability, real authentication, encryption at rest, a partner portal)
  8. links to the runbook and decisions

  Also `docs/architecture.md` with both diagrams from this plan. And `docs/interview-notes.md`: 20 likely interview questions with short answers drawn from this repo, plus a two-minute spoken summary. Example questions: What happens if the ERP is down for an hour? How do you prevent duplicate orders? What’s in a UNB segment? How do you onboard a partner? Why quorum queues? What did the load test show, and what did you change?
- **Done when:** the agent follows the README in a fresh clone and the demo works. Every number in the README links to the results file it came from.
- **You:** record the demo GIF with ScreenToGif (free on Windows), following the overview demo. Review the README and approve it. Post the agent’s LinkedIn draft with the GIF. Practise the interview notes out loud.

## Your tasks

Everything the agent can’t do for you, in the order it comes up. Most are short; the two that matter most for interviews are the checkpoints where you use the system yourself.

- [ ] **Before step 1:** install Git, Python 3.12+, Node.js LTS, uv, Docker Desktop (WSL 2 backend, at least 6 GB of memory) and Claude Code.
- [ ] **Before step 1:** create the empty public `edi-integration-hub` repo, run `gh auth login`, save this plan as `PLAN.md`, and install FileZilla.
- [ ] **Step 4:** if the agent can’t download the UNECE D.96A zip, download it in your browser and put it in `specs/source/`.
- [ ] **Step 7 (checkpoint):** try `edi explain` and `edi validate` on a few samples, and read `docs/decisions.md`.
- [ ] **Step 8:** keep Docker Desktop running; the first start downloads a couple of GB.
- [ ] **Step 15 (checkpoint):** send a good file and a broken file through FileZilla and follow both on the dashboard.
- [ ] **Step 18:** read two runbook pages and resend dead messages yourself.
- [ ] **Step 21:** leave the laptop plugged in and awake for about 1.5 hours during the load test.
- [ ] **Step 23:** turn on branch protection for `main` in the GitHub repo settings.
- [ ] **Step 24:** make the published container images public in the GitHub package settings.
- [ ] **Step 25:** record the demo GIF, approve the README, post on LinkedIn, and practise the interview notes out loud.
- [ ] **After step 25:** ask me in this chat to add the project to your Junior EDI, Batch Monitoring and Software Build CVs, and to restart applications with them.

Whenever the agent stops at a **You:** item, it will say exactly what it needs. Never paste passwords or private keys into the chat; the keys the hub uses are generated on your laptop by `make keys`.

## Sources

Pages checked on 25 Dec 2026 for the facts this plan relies on:

- [X12 Intellectual Property Use Policy](https://x12.org/products/ip-use): X12 products are copyrighted; using them with AI tools needs a licence that allows it or written permission. This is why X12 is out of scope.
- [RabbitMQ 4.3 release notes](https://www.rabbitmq.com/blog/2026/04/23/rabbitmq-4.3-release) (23 Apr 2026): built-in delayed retries for quorum queues, set with `delayed-retry-type`, `delayed-retry-min` and `delayed-retry-max`, with linear back-off by delivery count.
- [RabbitMQ: Dead Letter Exchanges](https://www.rabbitmq.com/docs/dlx): when messages are dead-lettered, and why the docs recommend quorum queues’ built-in delayed retry over a dead-letter-and-TTL loop.
- [Qlik Talend: Importing EDIFACT specifications](https://help.qlik.com/talend/ja-JP/data-mapper-user-guide/8.0-R2026-05/importing-edifact-specifications): the UN/EDIFACT specifications are downloaded as a zip from the [UNECE download page](https://unece.org/trade/uncefact/unedifact/download), from D.96A onwards. The UNECE page itself refused my automated requests, hence the fallback in step 4.
