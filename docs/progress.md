# Progress

The live checklist for [PLAN.md](../PLAN.md). A step is ticked only after its "Done when" checks
pass. Each check gets its command and a one-line result below.

**Next:** finish step 1 (first push turns CI green), then step 2.

## Phase 1 – EDI core library

- [ ] 1\. Repo skeleton and CI *(built and passing locally, waiting for the first CI run)*
- [ ] 2\. EDIFACT tokenizer
- [ ] 3\. Envelope checks
- [ ] 4\. Message specs and structure validation
- [ ] 5\. Business rules
- [ ] 6\. Serializer and CONTRL acknowledgements
- [ ] 7\. Command-line tool

## Phase 2 – Pipeline services

- [ ] 8\. Local stack with Docker Compose
- [ ] 9\. Database and message lifecycle
- [ ] 10\. Intake service (SFTP)
- [ ] 11\. Processor service
- [ ] 12\. Mapping engine
- [ ] 13\. Delivery service and mock ERP
- [ ] 14\. API
- [ ] 15\. Dashboard

## Phase 3 – Monitoring and operations

- [ ] 16\. Metrics and Grafana dashboards
- [ ] 17\. Alerts
- [ ] 18\. Runbook

## Phase 4 – Outbound messages, load test, failure tests

- [ ] 19\. Outbound order responses (ORDRSP)
- [ ] 20\. Synthetic message generator
- [ ] 21\. Load test
- [ ] 22\. Failure tests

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
| First push turns CI green | GitHub Actions | **Not run yet:** needs the GitHub repo and a push |
