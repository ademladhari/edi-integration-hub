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

## Step 2 – EDIFACT tokenizer

Sources: the [UNA segment description](https://service.gefeg.com/jwg1/Current/se/se13.htm) of the
EDIFACT syntax group (JSWG), and GS1's
[code list for data element 0001](https://gs1.org/sites/gs1/files/docs/eancom/ean02s4/part3/dc1.htm).
The UNECE site refused an automated download of its own syntax text.

### Split bytes first, decode text second

- **What:** the tokenizer works on bytes, and each value is decoded afterwards.
- **Why:** the character set is named inside UNB, so it isn't known until the file has been split.
  Byte offsets for error messages also stay exact.
- **Limit:** UNOX (ISO 2022) is refused, because its bytes can look like separators.

### Unreadable files raise, wrong files don't

- **What:** `parse` stops with one `EdifactSyntaxError` when no tree can be built. A missing UNT, UNE
  or UNZ leaves `None` in the tree instead.
- **Why:** the envelope checks (step 3) can then report every problem in a readable file at once.
- **Rejected:** collecting errors in the tokenizer. After an unterminated segment or a bad UNA,
  later errors would mostly be noise.

### One interchange per file

- **What:** a second UNB in the same file is an error.
- **Why:** a file maps to one database row and one acknowledgement, which keeps duplicate checks
  simple. EDIFACT itself allows several, so a real hub might split them at intake.

### Tolerated and refused

- Blanks and line breaks between segments are skipped. Inside a value they are kept as data.
- Lower case text is accepted under UNOA, which officially allows capitals only.
- UNOY is read as UTF-8, the usual practice. The code list only says "ISO 10646-1 octet".
- Syntax version 4 repetition separators are stored but not split. D.96A partners normally use
  version 3, where that position is reserved.
- A tag with components (`XYZ:1`, explicit nesting) is refused.

### Open point for step 4: the default decimal mark

- **What:** without UNA, the tree says `.`, as the plan does.
- **Why it's open:** sources disagree. GS1 gives `.`, other descriptions of versions 1 to 3 give
  `,`, and version 4 tells the reader to ignore this position. Number checks should probably
  accept both when there is no UNA.

## Step 3 – Envelope checks

Sources: the [syntax version 3 service segments](https://service.gefeg.com/jwg1/Archive/v3/se/sl1.htm)
of the EDIFACT syntax group for the mandatory values, and the
[service code list for element 0085](https://www.stylusstudio.com/edifact/40003/0085.htm) for the
CONTRL codes. Headers, trailers and these codes belong to the syntax standard, not to D.96A, so the
D.96A download doesn't contain them.

### One `Issue` type for the whole library

- **What:** `parse` and `check_envelope` both report an `Issue`: our code, a message, the position,
  the element and component, and the CONTRL code. The exception from step 2 now wraps one.
- **Why:** the CLI, the dashboard and CONTRL can treat every problem the same way.

### Our own codes, mapped to CONTRL codes

- **What:** each of our codes maps to one CONTRL code. A missing trailer and a missing value are
  separate for us, and both are 13 (missing) in CONTRL.
- **Why:** the official codes are broad, and an operator needs more detail than a partner gets.
- **Rejected:** codes 1, 4, 5 and 9. They fit well, but the list marks them for removal.

### What UNZ counts

- **What:** groups if the file has any, otherwise messages. The plan only says "messages".
- **Why:** that is the definition of element 0036. When groups and loose messages are mixed, the
  mixing is reported and the count is left alone, because either number could be meant.

### Only syntax versions 1 to 3 are accepted

- **What:** version 4 in UNB is an error.
- **Why:** version 4 allows repeated values, which the tokenizer doesn't split. Refusing the file
  is safer than misreading it.

### Two checks beyond the plan

- An interchange or group without messages is an error (CONTRL code 32).
- A message reference used twice in one file is an error (code 26). CONTRL names messages by
  that reference, so a repeated one would make the acknowledgement ambiguous.

### Left for later steps

- **Step 4:** lengths and formats of header values, such as a date that isn't six digits. Only the
  counts are checked here, because they are used as numbers.
- **Step 6:** CONTRL counts the segment tag as position 1, so our element 1 is its position 2.
