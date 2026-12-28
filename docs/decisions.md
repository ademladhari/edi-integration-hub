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

### The default decimal mark

- **What:** without UNA, the tree says `.`, as the plan does, but number checks accept `.` and `,`.
- **Why:** sources disagreed at first. Step 4 settled it: section 10.1 of the syntax rules in the
  UNECE download allows both marks, and UNA narrows that to one.

## Step 3 – Envelope checks

Sources: the [syntax version 3 service segments](https://service.gefeg.com/jwg1/Archive/v3/se/sl1.htm)
of the EDIFACT syntax group for the mandatory values, and the
[service code list for element 0085](https://www.stylusstudio.com/edifact/40003/0085.htm) for the
CONTRL codes. The D.96A download from step 4 turned out to contain both as well, and a test now
compares this step's rules with it.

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

## Step 4 – Message specs and structure validation

Source: the UNECE D.96A download (`d96a.zip`, SHA-256 `1f94c766…`), and nothing else.

### The zip stays out of git, its checksum goes in

- **What:** the generator refuses any file with another SHA-256. The generated YAML is committed.
- **Why:** anyone can check that the rules come from the official file, without this repo
  redistributing it.
- **Cost:** CI can't rebuild the YAML, so that one test runs only where the zip is present.

### The generator distrusts the source

- **What:** it stops at any line it doesn't understand. It also checks that segments repeat their
  composites exactly, that elements have one format everywhere, and that groups close.
- **Why:** the files are text laid out for people. A line skipped silently would become a wrong rule.

### PyYAML is a dependency of `edi_core`

- **What:** the library reads its rules from YAML with PyYAML, in `load_directory`. That function is
  the only place in the library that opens files.
- **Why:** the plan sets YAML as the format, and Python has no YAML reader of its own.

### First match wins

- **What:** each segment goes to the nearest place that takes it: the current place, the rest of
  its group, a repeat of the group, then outwards.
- **Why:** section 9.2 of the syntax rules orders segments strictly top to bottom, so nesting
  follows from the order.
- **Rejected:** backtracking to find a better fit. It is slower and its errors are harder to explain.

### One mistake, one error

- A segment that comes too late is reported as out of order, not also as missing.
- A place that is used too often is reported once, and its contents are still checked.
- Where the envelope check already reported a header value, the format check stays quiet.

### Codes from other lists are not judged

- **What:** a code is checked against the UN list unless the sender names another list or agency
  next to it (elements 1131 and 3055). The agency code itself is always checked.
- **Why:** partners legitimately use GS1 or their own codes, and mark them this way.
- **Also:** currencies, countries and units have no list in the directory (they come from ISO and
  UN/ECE recommendations), so any value of the right length passes.

### Differences from the letter of the rules

- Trailing separators (`UNS+S+'`) are accepted. The rules forbid them, but they do no harm.
- Level B (UNOB) officially has control characters as default separators. We use the printable
  ones for every level, which is also what the plan says. A file that needs others can send UNA.
- `tests/samples/valid/envelope` holds files with a sound envelope only. Their short messages lack
  segments that step 4 requires.

## Step 5 – Business rules

The meaning of every code used in the rules comes from the D.96A code lists, and a test compares them.

### A rule only speaks when it is sure

- **What:** if a value is missing or can't be interpreted, the rule stays silent. Examples are a
  line with only a gross price, or an unknown date format.
- **Why:** rejecting a good order costs a partner more than passing one that couldn't be checked.
  Values that must be present are the syntax check's job.

### Nine rules, not eight

- **What:** the invoice total (taxable amounts plus taxes) is a rule of its own, next to the line
  total and the taxes.
- **Why:** the plan names the "message total", and an invoice has two: 79 for all lines and 77 for
  the amount to pay. Partners may need different tolerances for them.
- **Not checked:** control totals in CNT. The plan doesn't ask for it.

### Prices

- Only the net price (AAA) is used. The code list says that it already includes allowances and
  charges, as the line amount (203) does.
- The price basis is respected, so 89 per 100 pieces works.

### Date formats come from the code list

- **What:** the names in list 2379, such as `CCYYMMDD`, are turned into parsing rules.
- **Why:** no format table is typed by hand. Formats without a year, or with weeks or quarters,
  are not judged.

### Partner settings

- **Where:** `mappings/partners/<partner>/rules.yaml`, next to the mappings of step 12, so adding a
  partner stays one folder.
- **Defaults:** every rule is on and rejects. A file names only what differs.
- **Strictness:** an unknown rule or setting is an error, because a typo would otherwise leave a
  rule on (or off) without anyone noticing.

### The caller provides today's date and the open orders

- **What:** `check_business_rules` takes both as arguments.
- **Why:** the library stays free of clocks and databases, so tests give the same result every day.
- **For step 11:** pass the quantities that are still open, so that several partial deliveries
  can't exceed the order together.

### Business errors in CONTRL

- **What:** they map to code 12 (invalid value), and duplicates to 26.
- **Why:** the plan rejects them with a negative CONTRL. Strictly, CONTRL is about syntax, and
  larger partners would expect an APERAK message for these. That is out of scope here.

## Step 6 – Serializer and CONTRL acknowledgements

Sources: the [reporting rules](https://service.gefeg.com/jwg1/Archive/v3/mt/m01.htm),
[structure](https://service.gefeg.com/jwg1/Archive/v3/mt/m31.htm) and segments of CONTRL from the
EDIFACT syntax group, and GS1's [CONTRL guide](https://www.gs1.org/sites/default/files/docs/eancom/s3/contrl.pdf)
for the version (D.3) and as a second source for the structure.

### CONTRL is described by hand, in its own folder

- **What:** `specs/syntax3/CONTRL.yaml` is typed from the pages above, in the format of the
  generated files.
- **Why:** CONTRL belongs to the syntax standard, and the D.96A zip only lists its name and codes.
  Keeping it apart means `make specs` still reproduces `specs/d96a` exactly.

### The writer works out every trailer

- **What:** counts and references in UNT, UNE and UNZ come from the content, never from the tree.
- **Why:** a wrong count can't be written, not even by mistake.
- **Also:** empty values at the end are dropped, as sections 6.4 and 7 of the syntax rules ask.

### An answer checks itself before it leaves

- **What:** `acknowledge` writes the CONTRL, reads it back and validates it.
- **Why:** an invalid answer would confuse a partner more than no answer.

### Some files can't be answered

- **What:** CONTRL must repeat the sender, recipient and reference of the file. If UNB can't be read
  or lacks one of them, `acknowledge` raises an error and no answer is made.
- **Why:** the rules say such errors must be reported by other means.
- **For step 11:** the message still becomes REJECTED, and an operator has to tell the partner.

### A message without a reference rejects the whole file

- **What:** if UNH or UNG lacks the values that UCM or UCF must repeat, the error goes into UCI.
- **Why:** there is no valid way to report it at its own level, and staying silent would mean
  acceptance.

### What is and isn't reported

- Accepted messages are not listed: action 7 accepts whatever isn't rejected explicitly.
- UCI, UCF and UCM have room for one error each, so the first one is reported. Errors inside a
  message are all listed, up to the 999 segments and 99 values that CONTRL allows.
- Warnings are not reported. They don't change the outcome, and partners would take them for errors.
- CONTRL is never answered with CONTRL, so two systems can't keep answering each other.

### pydifact is a test dependency only

- **What:** it reads every valid sample, and the tags and values must match ours.
- **Why:** our writer and parser could share a misunderstanding. An independent parser would show it.

## Step 7 – Command-line tool

### The tool is its own package

- **What:** `libs/edi_cli` holds the `edi` command and depends on `edi_core`.
- **Why:** the core library stays free of files and printing, as the plan asks.
- **Tools:** only Python's own `argparse`. Five commands don't need a framework.

### Exit codes

- 0 means fine, 1 a problem in the file, 2 a problem with the call, such as a missing file.
- `ack` ends with 0 when it could write an answer, also if that answer is a rejection.

### `validate` checks business rules too

- **What:** once the syntax is right, it runs the business rules with the default settings.
  `--rules` takes a partner's file, and `--order` the order that a despatch advice belongs to.
- **Why:** it should give the same verdict as the processor in step 11.

### Finding the rules

- **What:** the tool looks for a `specs` folder from the current folder upwards, then from its own
  location. `--specs` names one directly.
- **Why:** it works anywhere inside a clone without settings. It isn't meant to be installed
  without the repo.

### README examples are tested

- **What:** a test runs each example and compares it with the text in the README.
- **Why:** an outdated example is the first thing a visitor would notice.

## Step 8 – Local stack with Docker Compose

### Our own SFTP image instead of atmoz/sftp

- **What:** a 10-line Dockerfile on Debian with OpenSSH and a short start script.
- **Why:** we need two keys per account (the partner's and the hub's), and a host key that sshd
  accepts although Windows shares it as readable by everyone.
- **Locked down:** keys only, no shell, no tunnels, and each partner sees only its own folder.

### The hub uses the partners' accounts

- **What:** the hub logs in to each partner's account with its own key.
- **Why:** it needs no access to the server's disk, exactly as with a partner's own SFTP server.

### Only public keys reach the SFTP container

- **What:** `keys/sftp-server` holds the server's own key and everyone's public keys. Private keys
  of partners and the hub stay outside.

### RabbitMQ 4.4, PostgreSQL 18

- **RabbitMQ:** the plan asks for 4.3 or newer because of delayed retries. 4.4 has them as well.
- **PostgreSQL:** 19 is out, but 18 has had a year of fixes.
- Every image is pinned to an exact version, so the stack doesn't change by itself.

### Ports

- They are bound to 127.0.0.1, so nobody else on the network can reach them.
- PostgreSQL uses 5433 and Grafana 3001, because 5432 and 3000 are often taken by other projects.

### `make down` deletes the data

- **What:** the plan asks for it to remove everything, and it does. `docker compose stop` keeps
  the data. Keys and `.env` survive both.

## Step 9 – Database and message lifecycle

### Interchanges and messages are two tables

- **What:** hash, control reference and archive path belong to `interchanges` (one row per file).
  Status, type and document number belong to `messages`. The plan lists them all under messages.
- **Why:** a file can hold 1,000 messages. One bad order must not decide the status of the others,
  and the file's facts would otherwise be stored 1,000 times.
- **Duplicates:** the unique key is on originals only, so copies can still be recorded as such.

### Status changes are guarded twice

- **In code:** `change_status` refuses anything but the drawn arrows, and writes the history.
- **In the database:** each message has a version number. If two services change it at once, the
  second commit fails instead of overwriting the first.

### A shared library, `hub_common`

- **What:** tables, lifecycle, settings, queues and SFTP live in `libs/hub_common`.
- **Why:** the plan wants one lifecycle function for every service, and `edi_core` must stay free of
  databases.

### SQLAlchemy with asyncpg

- **Why:** Alembic needs SQLAlchemy anyway, and asyncpg also works on Windows without special settings.

### Services migrate the database themselves

- **What:** each service runs `hub-migrate` before it starts, behind a lock.
- **Why:** there is no separate start-up order to get wrong. All but the first find nothing to do.

### Integration tests

- **What:** `make integration` uses the servers of `make up`, but creates and drops a database of its
  own. The CI job used a PostgreSQL service container instead, until step 23.
- **pytest-asyncio** is new: the services are asynchronous, and pytest can't await tests by itself.

## Step 10 – Intake service

### How intake tells an interrupted file from a duplicate

- **Problem:** after a crash, the file is still in the inbox and already in the database. That looks
  exactly like the partner sending it twice.
- **What:** intake stores the file's name and time, and writes `collected_at` only after the file has
  left the inbox. Same name, same time and no `collected_at` means "carry on". Anything else is a
  duplicate.
- **Consequence:** after a crash, a file may be queued twice. The processor therefore checks the status
  first, and a second notice changes nothing.

### Which delayed-retry type to use (measured on RabbitMQ 4.4.2)

With a wait of 0.3 s, at most 0.9 s, and a delivery limit of 4:

| Handed back with | `x-delayed-retry-type` | What happens |
| --- | --- | --- |
| `reject(requeue=True)` | `failed` | tries after 0.3, 0.6, 0.9 and 0.9 s, then dead-lettered: limit 4 means 5 tries |
| `nack(requeue=True)` | `failed` | repeated at once, forever |
| `nack(requeue=True)` | `all` | repeated every 0.3 s, forever |

- **For ERP failures (`edi.mapped`):** `reject` with `failed`. The wait grows and there is an end.
- **For trouble on our side (`edi.received`, `edi.dead`):** `nack` with `all`. If our database is away,
  waiting is right and giving up is not.
- **Rejected:** `nack` with `failed`, the combination one would try first. It is an endless loop.

### A fourth queue, `edi.poison`

- **What:** a message that crashes its consumer more than 20 times (RabbitMQ's default limit) goes there.
- **Why:** otherwise RabbitMQ would drop it.

### Partners are folders

- **What:** a partner exists if `mappings/partners/<name>/partner.yaml` does. Intake copies them to the
  database at every poll. The folder's name is the SFTP account.
- **Why:** step 12 asks for a new partner without a change in the code.

### One image for all Python services

- **What:** `ops/services/Dockerfile` builds one image, and Compose starts it with different commands.
- **Why:** they share almost all their dependencies. One image builds faster and takes less disk space.
- The services run as a user without special rights. The entrypoint copies the hub's private key for
  that user, because on Linux only the key's owner may read the original.

### Files that are too large stay in the inbox

- **What:** intake ignores files over 20 MB and logs an error.
- **Why:** reading them could use up its memory. The onboarding guide tells partners the limit.

## Step 12 – Mapping engine

### Built before step 11

- **Why:** the processor calls the mapping engine. The other order would have needed a dummy first.

### A library of its own, `edi_mapping`

- **Why:** `edi_core` knows only EDIFACT and no company's JSON. The mapping engine needs both, but no
  database, so it is tested without the stack.

### Selectors are short text, not nested YAML

- **What:** `DTM[137] 1.2` instead of `{segment: DTM, qualifier: 137, element: 1, component: 2}`.
- **Why:** it is how EDI people talk about a field, and it fits in one line of an error message.
- **Rejected:** letting a selector search the whole message. A missing delivery date in the header would
  silently have been filled with one from an order line.

### Amounts are text in the JSON

- **What:** `"0.89"`, not `0.89`.
- **Why:** many programs read JSON numbers as floating point, where 0.1 + 0.2 isn't 0.3.

### Units are names we chose

- **What:** `units.csv` turns the partner's `PCE` into `piece`. An unknown unit is an error.
- **Why:** D.96A has no code list for units of measure, so there is no UN file to take names from.

## Step 11 – Processor service

### The processor looks at the database, not at the queue

- **What:** a queue message holds only the file's id. For each part of the work, the processor checks in
  the database whether it is still to do.
- **Why:** RabbitMQ may deliver a message twice, and a crash can come at any point. Both are harmless
  this way.

### The answer to the partner goes out last

- **What:** the CONTRL is written to the database together with the statuses. It is sent after the
  mapped messages are queued.
- **Why:** if a partner's SFTP account is unreachable, their orders should still arrive.
- **Differs from the plan,** which lists the CONTRL first. The partner notices no difference.

### A mapping error is still accepted

- **What:** a message that we can't map gets a positive CONTRL and the status FAILED.
- **Why:** the partner's file was correct. The gap is in our mapping, and we close it ourselves.

### Despatch advices are compared with what is still open

- **What:** ordered quantity minus earlier accepted despatch advices for the same order. A database lock
  per order number keeps two files from using up the same quantity.
- **Limit:** a despatch advice for an order we never received is accepted, because there is nothing to
  compare it with.

### Prometheus reloads its settings by itself

- **What:** switched on with a feature flag of Prometheus 3.
- **Why:** `make up` doesn't restart a container when only a mounted file has changed, so a new service
  stayed invisible.

## Step 13 – Delivery service and mock ERP

### The retry setting

- **What:** `reject(requeue=True)` with `x-delayed-retry-type: failed`, a wait from 1 to 10 seconds, and a
  delivery limit of 10. That is 11 tries in about a minute. The measurements are under step 10.
- **Changing it:** RabbitMQ refuses to declare an existing queue with other settings. Run `make down`
  first, or delete the empty queue.
- **For real use,** a minute is short: hours would be better. For a demonstration it is right.

### Which answers are final

- **Final:** every 4xx except 408, 425 and 429. These three mean "not now", not "no".
- **Repeated:** no answer at all, 5xx, and those three.

### DEAD is written in one place

- **What:** the delivery service also reads `edi.dead` and marks each message there as DEAD.
- **Why:** a message can end up there without the service noticing, for example if it crashes on every
  try. With one place, the queue and the database can't disagree.

### The pretend ERP loses answers on purpose

- **What:** half of its random failures happen after it stored the document.
- **Why:** this is the case that creates duplicates in real life. If it only failed before storing, the
  tests would pass without any idempotency key.

### Unreadable queue entries go to `edi.poison`

- **Why:** trying them again changes nothing, and they would hold up the entries behind them. This
  happened here, when the format of the entries changed.

## Step 14 – API

### Change, queue, then commit

- **What:** a resend locks the message, changes its status, queues it, and only then commits. The
  receiving service takes the same lock before it looks.
- **Why:** a crash in the middle must not leave a message MAPPED that is in no queue. It would wait
  forever, and nobody would notice.

### Login

- **What:** one user with a password for the dashboard, one key for scripts. The session is a signed
  cookie that scripts in the page can't read and other websites can't use.
- **Rejected:** a table of users. It would look like real security without being it. A real installation
  would use the company's login.

### Counting from midnight is the dashboard's job

- **What:** `/api/partners` counts from the time it is given.
- **Why:** only the browser knows in which time zone "today" is.

## Step 15 – Dashboard

### The API serves the dashboard

- **What:** the image build compiles the dashboard, and the API hands out the files.
- **Why:** one address and one login. Browser rules for requests between two addresses don't come up.

### Few libraries

- **What:** React and nothing else at run time. The address after `#` holds the page and its filters, and
  a small hook loads the data again every few seconds.
- **Rejected:** a WebSocket for live updates. Two seconds of delay are fine for an operator, and polling
  recovers by itself after an interruption.

### The browser tests are in Python and use the real stack

- **What:** Playwright runs inside `make e2e`, with the same helpers that upload files as a partner.
- **Rejected:** tests in TypeScript against an imitation of the API. They would be faster, but would not
  notice if the two no longer fit together.

### "Undelivered" instead of "dead-letter queue"

- **What:** one page for DEAD and FAILED messages, since both wait for a person.

### Copies carry the numbers of their original

- **What:** a DUPLICATE gets the document and order number of the first copy.
- **Why:** otherwise a search for the order number would hide that the partner sent it twice.

### Found by `make smoke`

- Alertmanager put all alerts into one group, so a new one could wait five minutes. They are now grouped
  by name.
- The smoke test uploaded a file ending in `.edi`, which the intake service rightly took.

## Review of steps 1 to 15

A review before step 16 found five bugs that the tests had missed. Each fix has a test that failed
before it.

### Business rules are checked message by message

- **What:** `sound_part` leaves out the messages with syntax errors, and the business rules check the
  rest. The processor and `edi validate` both use it.
- **Why:** before, one syntax error anywhere switched the business rules off for the whole file. An
  invoice with a wrong total was accepted if it stood beside a broken order.

### A despatch advice remembers all of its orders

- **What:** a new column, `despatched_orders`, with every order that its lines name (migration 0002).
  Within one file, each accepted message also uses up what is open.
- **Why:** before, only the order in the header counted, and two messages in one file were each
  compared with the full order. Both let a partner despatch more than was ordered.
- **Limit:** for messages from before the migration, only the order in the header is known.

### A file that we can't check

- **What:** if a partner's `rules.yaml` has a mistake, the file becomes FAILED, and the partner gets
  no answer yet. Reprocess sends it back to RECEIVED, so it is checked from the start.
- **Differs from the plan,** which draws neither RECEIVED to FAILED nor the way back.
- **Why:** before, the file was tried again every second, forever, and no operator could see why.
- **Rejected:** using the default rules instead. They could reject a correct file, and a negative
  CONTRL can't be taken back.

### One broken `partner.yaml` stops one partner

- **What:** intake logs the mistake once, leaves that partner's files in the inbox, and carries on with
  the others. The partner's row in the database stays as it is.
- **Why:** before, intake crashed at every start, and no partner's files were collected.

### Zero bytes are refused as an invalid character

- **What:** a value with a zero byte is an `INVALID_CHARACTER`, CONTRL code 21, at its exact place.
- **Why:** PostgreSQL can't store one, so such a file was tried again forever.
- **Rejected:** refusing it in `parse`. Then one bad value would reject every message in the file.

### Known gaps, not closed yet

- **The same order in a new interchange** reaches the ERP twice. Only identical files count as
  duplicates, as the plan says.
- **The sender in UNB** isn't compared with the SFTP account that the file came from.

## Step 16 – Metrics and Grafana dashboards

### Messages are counted where their status changes

- **What:** `hub_common.lifecycle` counts every change in one metric, `hub_messages_total`, with the
  partner, the type and the status. It counts after the commit, never before.
- **Why:** the services had a counter each, and each could forget a case. Now none can.
- **Removed:** `hub_messages_processed_total`, `hub_dead_messages_total` and `hub_files_received_total`.

### Partners can't create new metrics

- **What:** the type is ORDERS, DESADV, INVOIC, `other` or `unknown`, and nothing else.
- **Why:** it comes out of the partner's file. Every new value would become a time series of its own,
  which Prometheus keeps in memory. A bad file could fill it.

### Counters start at 0

- **What:** each service creates its counters for all known partners when it starts.
- **Why:** Prometheus can't see an increase if the first value it reads is already 5.
- **Limit:** for a partner added while the services run, the first few messages may be missing.

### The end-to-end time leaves out rescued messages

- **What:** a message that was DEAD or FAILED on its way isn't timed.
- **Why:** its time says how long people took. One resend after a weekend would hide how fast the hub is.
- **Limit:** the clock starts when intake takes the file. The wait in the inbox, up to two seconds
  if intake runs, isn't in it.

### What only the database knows comes from the API

- **What:** open messages and each partner's last message are read from the database at every scrape.
- **Why:** a counter starts again after a restart, and these must not.
- **If the database is down,** the API still answers, with `hub_database_up 0` and without those numbers.
  Old numbers would look like the truth.

### A dashboard is changed in its file

- **What:** Grafana reads `ops/grafana/dashboards/*.json` and refuses to save changes from the browser.
  A test compares what it shows with the files.
- **How to change one:** edit it in the browser, copy its JSON from there, and paste it into the file.

## Step 17 – Alerts

### Two alerts more than the plan's list

- **What:** MessagesFailed, for messages that wait for a corrected mapping or rules file, and
  PoisonQueueNotEmpty, for queue entries that no service can handle. ServiceDown also covers PostgreSQL
  and services that answer but have stopped working.
- **Why:** the plan says that a mapping error raises an alert, but its list has none for it. And without
  the second one, a message could be stuck with nobody knowing.

### The banner asks Alertmanager, without a webhook

- **What:** the plan sends alerts to the API as a webhook. Here the API asks Alertmanager for the active
  ones whenever the dashboard wants to show them. That was already built in step 15.
- **Why:** a webhook only says what changes. The API would have to remember all of it, and would miss what
  happens while it is down or restarts. Asking always gives the truth.

### An alert that only follows from another one is held back

- **What:** if PostgreSQL is down, the email names PostgreSQL, and not intake, which can't run without it.
  Alertmanager has five such rules.
- **Limit:** a second, independent fault of the same kind stays hidden until the first one is solved.

### Alerts look at the state, not at a single event

- HighRejectRate needs at least five messages in ten minutes. A small partner's one bad file is no trend.
- QueueBacklogGrowing also comes if a long queue stands still. Then nobody takes anything out.
- SftpPollFailing only comes if no look works at all. One that fails now and then is normal.
- A broken `partner.yaml` counts as a failed look, because nobody collects that partner's files.

### Emails have our own text

- **What:** what is wrong, since when, and a link to the runbook page. The usual template shows a table of
  labels, and links to an address that only exists inside Docker.

### Every alert was caused for real

- **What:** `make alert-drill` causes each condition on the running stack and measures the time until the
  email. For the full disk, intake gets a disk of 10 MB for a few minutes, so the real one isn't filled.
  It is mounted in a folder of its own: with the archive's folder, Compose silently keeps the real archive.
- **Found that way:** if an alert ends and comes back within a minute, there is no second email. Alertmanager
  takes it for the same one. That is right for people, but the drill has to start in quiet.

## Step 18 – Runbook

### The pages were tried out where that was safe

- **What:** most commands were run on the stack, and four procedures were followed: resend, reprocess, rotate
  a key, and replay. Resend and reprocess went through the API, which the dashboard's buttons call as well. A
  test checks that every alert has a complete page and that no link between pages is broken.
- **Not tried yet:** the clicks in RabbitMQ's web page, `docker builder prune`, and following each alert page
  from start to end. The plan does the last one in step 22.
- **Changed after trying:** the SFTP log is full of our own logins, so the page now says how to search it. The
  replay page now warns that a file must go back under its own partner.

### Known gap: a dead message can't be closed

- **What:** if the ERP will never take a message, it stays DEAD, and its alert goes on. The runbook says to
  silence it. A "close" action would need a new status, so it isn't built without a decision.

## Step 19 – Outbound order responses

### Messages from us have a lifecycle of their own

- **What:** CREATED → VALIDATED → SENT → ACKNOWLEDGED, as planned. Three more ways: FAILED if our template is
  wrong, REJECTED if the partner refuses the file, and both can be reprocessed. An operator can also send a
  file again. They are rows in the same tables as the partners' messages, marked with `direction`.
- **Why the same tables:** history, search, dashboard and archive work for them without new code.
- **Why their own counter:** `hub_outbound_messages_total` is separate from `hub_messages_total`. Otherwise a
  partner's refusal of our file would raise their own share of errors.

### A partner's CONTRL becomes MATCHED

- **What:** the plan has no status for it. A CONTRL that fits one of our files is MATCHED, which is an end. One
  that names a file we never sent to this partner is REJECTED with the new code UNKNOWN_REFERENCE.
- **Why:** it is no business document, so it is neither mapped nor delivered. But it must not vanish: it is
  the proof that the partner has our answer.
- **All action codes count:** 3, 4 and 6 refuse something, at any level. Partners also use codes for yes that
  our own answers never contain.
- **CONTRL is left out of the share of rejected messages.** Partners confirm far more than they get wrong, so
  the confirmations would hide their errors.

### The ERP is asked, it doesn't call us

- **What:** the outbound service asks the ERP every two seconds for new answers, and tells it afterwards which
  ones are safely stored. Until then, the ERP offers them again.
- **Why:** if the ERP called us, it would need our address, a password, and its own way to try again. This way
  neither a crash nor an outage on either side can lose an answer. Its id tells us if we already have it.
- **No queue:** the three steps look for their work in the database by status. A queue would bring nothing
  here but a second place that has to agree with the first.

### The template looks like the result

- **What:** the plan asks for a mapping per partner. Selectors, which read values, don't fit writing. So
  `ordrsp.yaml` shows the segments as they will be sent, with fields in braces.
- **Why:** somebody who knows EDIFACT can read and change it at once. All mistakes, such as a wrong field name,
  are found when the file is read, not only when an order needs that line.
- **Partner B gets something else:** their own item numbers, no prices, and code 4 for a change where partner
  A gets 30.

### Checked before sending, in the form in which it is sent

- **What:** the finished bytes are read back, and go through the same syntax and business rules as partners'
  files. If anything is wrong, nothing is sent.

### A file may reach the outbox twice, but never as two

- **What:** if the service stops between the upload and saving SENT, the same file is uploaded again: same
  name, same control reference. After a refusal, the corrected file gets a new reference.
- **If their CONTRL is faster than our database:** the processor sees VALIDATED instead of SENT, and records
  both steps.

### What pydifact proves, and what it doesn't

- **What:** the plan asks for a check with pydifact. It reads the file independently of our code, and the tests
  compare every value. But its `validate()` is empty: it knows no rules for messages. Those are only checked by
  our own validator, with the official D.96A tables.

### Limits

- A partner without `ordrsp.yaml` gets no order responses, and nothing is stored for them.
- ORDCHG, with which a partner would react to our change, isn't supported.
- The pretend ERP always changes the first line, to 80 percent. A real one decides line by line.

## Step 20 – Synthetic message generator

### An error counts as caught only if it is the only one found

- **What:** each of the 27 faults breaks one rule. The hub must report exactly that code, and all other messages
  in the file must be accepted.
- **Why:** "something was wrong" is a weak test. A validator that rejects everything would pass it.
- **How:** some faults need a second change to stay single. A wrong tax amount also changes the invoice total,
  so that only the tax is wrong.
- **Two limits:** a wrong GTIN in a despatch advice is really two errors, as that item was never ordered, so
  the generator doesn't make it there. And "more despatched than ordered" can only be found after the order was
  processed, so it is only made in the offline check, where the order of the files is certain.

### The check runs the processor's code, not the whole stack

- **What:** `make generator-check` calls the same functions as the processor, without a database. `make simulate`
  uses the running stack, with fewer messages.
- **Why:** 38,000 messages in half a minute, and any surprise can be repeated from its seed.

### Check digits and totals are calculated separately

- **What:** the generator has its own few lines for them and doesn't call the validator's.
- **Why:** with shared code, a mistake in it would be in both, and nobody would notice.

### The generator keeps a list, and the end result is compared with it

- **What:** for each file, the list says what has to become of it. At the end, the database, the ERP, the order
  responses and the CONTRL files are compared with the list, one by one.
- **Why:** equal totals can hide one lost and one doubled message.

### Test partners are made on demand, and aren't committed

- **What:** `make sim-partners COUNT=10` writes their mapping folders, keys and accounts. They copy the mappings
  of partner A or B, with 60 products each. `COUNT=0` removes them.
- **No real numbers:** every GLN and GTIN starts with 952, which GS1 keeps for examples.

## Step 21 – Load test

### Both runs start with an empty hub, in a Docker project of their own

- **What:** `COMPOSE_PROJECT_NAME=edi-hub-load` gives the test its own database, archive and queues. The normal
  stack is stopped meanwhile.
- **Why:** the database gets slower as it fills, so "before" and "after" are only comparable from the same start.

### Latency is measured from the finished upload to the ERP's answer

- **What:** the partner's clock starts when the file is complete on the SFTP server. It stops when the ERP has
  confirmed the message. The difference between the clocks of Windows and the containers is measured and taken off.
- **Why:** that is what a partner notices. Intake looks every two seconds, so about one second of it is waiting.

### The traffic comes at a fixed pace, however slow the hub is

- **What:** a file is due at a certain moment, and the sender never waits for the hub.
- **Why:** a sender that waits for answers sends less when the hub is slow, and so hides the problem.

### Missing indexes: found by the hour, not by the short trial

- **What:** migration 0004 adds three indexes, and two queries are written so that an index fits.
- **Why:** intake and the processor each read the whole table of files for every new file: 448,036 times in one
  run. The query for "the last message of each partner" took 54 seconds for a partner who never sent anything.
  Prometheus asks for it every few seconds, so 69 of its visits got no numbers, and alerts need those.
- **How it stays fixed:** a test fills the tables, runs every regular query, and asks PostgreSQL for its plan. It
  fails if one of them reads a whole table.
- **Two traps:** a partial index "where direction = 'in'" isn't used, because the value arrives as a parameter.
  And for `max(created_at)`, PostgreSQL may prefer to walk through everybody's messages by time. Asking for a
  range and two sort keys leaves it only the right index.

### SFTP connections are kept, one per partner and service

- **What:** `Accounts` in `hub_common/sftp.py` logs in once and lets everyone share the connection.
- **Why:** the processor logged in for every CONTRL, which took a fifth of its time. All services together
  logged in so often that the SFTP server refused some, as it does from ten at once.
- **When it logs in again:** after an error, and after five minutes, so that a key that was withdrawn doesn't
  stay in use. At most four logins run at the same time.

### Not done: a second processor

- **What:** one processor handles about 25 files a second, using two thirds of one CPU.
- **Why not:** a normal day needs less, and a rush waits safely in the queue. More would need a second
  container. The rows are locked already, so two can't work on the same file. Prometheus would have to
  watch both.

### The computer's speed is limited for both runs

- **What:** Windows keeps the processor at 3.5 GHz at most, and the speed and temperature are recorded.
- **Why:** at full speed, this PC reached 95 °C and more. Then the processor slows itself down at times that
  nobody chooses, and two runs can't be compared.
- **Rejected:** switching the turbo off completely. At 2.0 GHz, the hub no longer kept up with the
  steady rate, so the test would have measured the limit and not the hub.
- **Also learned:** the first comparison was worthless, because another program was using the computer. The
  test now writes down how busy the whole computer is.

### Short rushes in the order old, new, new, old

- **What:** besides the two long runs, four rushes of two minutes on a database that already holds 141,000 messages.
- **Why:** one run of each kind can't show how much the numbers vary by themselves. With this order, a computer
  that slowly gets warmer or busier doesn't favour one version.

## Step 22 – Failure tests

### Faults are caused under traffic, and every message is looked up afterwards

- **What:** each experiment starts with 30 seconds of calm traffic, breaks one thing, repairs it with the steps of
  the runbook, and ends with the same count as the load test: list, database and ERP, message by message.
- **Why:** a restart without traffic proves little. What breaks is the work that was half done at that moment.

### A service is only healthy if it listens

- **What:** the queues are looked up so that the library restores their listeners after a lost connection. And
  `report_alive` asks RabbitMQ whether somebody listens to each of the service's queues.
- **Why:** after a restart of RabbitMQ, the processor and the delivery service were connected, *healthy*, and deaf.
  The cause was `ensure=False` in one line. The old health check asked whether the connection was open, which it was.
- **Rejected:** only correcting the line. Then the next reason for a deaf service would again be invisible.

### The process is killed from outside

- **What:** experiment 2 sends SIGKILL from the host to the process in the container.
- **Why:** Docker takes `docker kill` for an operator's wish and doesn't start the container again. A process that
  runs out of memory is killed in the first way, and that is the case that we want to see.

### Recovery means calm, not the first good moment

- **What:** a fault counts as over when nothing older than 15 seconds has waited for 20 seconds in a row. The time
  is taken at the beginning of that calm.
- **Why:** right after a restart, nothing old is waiting yet. The first version of the test therefore reported a
  recovery after 0 seconds for nearly everything.

### A failed try cleans up after itself

- **What:** the archive removes its half-written file if storing fails.
- **Why:** intake tries every waiting file every two seconds. Six minutes of a full disk left 36,285 empty files, and
  the experiment still passed, because it only counted messages. It now looks at the archive as well.

## Step 23 – Full CI with integration tests

### One job starts the whole stack

- **What:** the job "Integration and end-to-end tests" builds the images, then runs `make up`, `make smoke`,
  `make integration` and `make e2e`. These are the same commands as on a developer's computer.
- **Why:** what CI tests is what people run. The separate job with only a PostgreSQL is gone, because
  `make integration` runs the same database tests against the stack's own PostgreSQL.
- **Rejected:** one job per kind of test. Each would have to build the images and start the stack again.

### Branch protection asks for one check

- **What:** the last job, "CI passed", needs all others and fails unless every one of them succeeded.
- **Why:** the list of required checks lives in the GitHub settings, outside the repo. With one name there, a new
  job is required as soon as it is in the workflow. A unit test makes sure that no job is forgotten.
- **Careful:** the job runs with `if: always()`. Without it, a failure would skip the job, and GitHub counts a
  skipped check as passed.

### Pull requests and `main`, not every branch

- **What:** CI runs for each push to a pull request and for what lands on `main`. The plan said "on every push".
- **Why:** a push to a branch with an open pull request would start everything twice. Other branches can be
  tested by hand (`workflow_dispatch`).

### The cache for images

- **What:** the images are built by Docker's own action, with their layers kept in GitHub's cache. `make up` uses the
  same builder and finds them ready.
- **Why:** without a cache, each run would install every Python and npm package again.

### Dependabot waits a week

- **What:** weekly pull requests for Python, npm, Docker, Compose and Actions. Small updates come together, major ones
  one by one, and nothing that is younger than seven days.
- **Why:** a broken or hijacked release is mostly noticed within days. Security updates don't wait.
- **Not covered:** the versions of uv and gitleaks, which are written in the workflow. A unit test keeps uv and Node
  the same in CI and in the image.
