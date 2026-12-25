# Decisions

Choices that aren't in [PLAN.md](../PLAN.md), and approaches that failed. Newest step last.

## Step 1 – Repo skeleton and CI

### Service packages carry a `hub_` prefix

- **What:** `services/intake/` holds the package `hub_intake`, and so on for each service.
- **Why:** all members share one environment, and names like `api` or `processor` are too generic
  to import safely.
- **Rejected:** bare folder names as package names.

### pytest-cov enforces the 90% coverage rule

- **What:** `make test` fails if `edi_core` drops below 90%, counting branches.
- **Why:** the plan sets the number but names no tool. A gate that fails is harder to forget than
  a report.
- **Rejected:** measuring coverage only in CI, which finds the problem later.

### A unit test keeps `edi_core` free of I/O

- **What:** the test reads the library's imports and fails on network, database or process modules.
- **Why:** "no I/O" is the reason the parser can be tested anywhere, and one careless import would
  end that.
- **Limit:** it checks imports only, so a plain `open()` call would get past it.

### gitleaks runs as a pinned binary, and actions are pinned by commit

- **What:** CI downloads one gitleaks version, checks its SHA-256 and scans the full history.
  Third-party actions are referenced by commit hash, with the version in a comment.
- **Why:** a tag can be moved to different code later; a hash can't.
- **Rejected:** `gitleaks-action`, one more third-party action around the same binary.

### Targets that aren't built yet fail

- **What:** `make up`, `down`, `keys` and `e2e` print the step they arrive in and exit with an error.
- **Why:** an empty target that succeeds looks like a passing check.

### EDI sample files are exempt from line-ending conversion

- **What:** `.gitattributes` stores text files with LF, but leaves `*.edi` untouched.
- **Why:** the tokenizer tests need exact CRLF, LF and no-line-break files, and Git on Windows
  can rewrite them.

### Progress is ticked in one place

- **What:** only `docs/progress.md` is ticked. The tracker in `PLAN.md` stays as an outline.
- **Why:** two lists would drift apart.

### The plan's diagrams are Mermaid

- **What:** the two pictures in the original plan were redrawn as Mermaid in `PLAN.md`.
- **Why:** the Markdown export drops them, and Mermaid shows on GitHub and can be compared in diffs.
