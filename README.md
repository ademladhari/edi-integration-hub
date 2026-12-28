# EDI integration hub

[![CI](https://github.com/ademladhari/edi-integration-hub/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ademladhari/edi-integration-hub/actions/workflows/ci.yml)

A small, working EDI hub. It receives UN/EDIFACT D.96A orders, despatch advices and invoices
from trading partners over SFTP, validates them, converts them to JSON for an ERP, sends
acknowledgements and the ERP's order responses back, and recovers from failures.

**Status: in development.** The pipeline runs from the partner's inbox to the ERP and back, with a
dashboard to follow it and Grafana to watch it. It has passed a load test and nine failure tests. A
release pipeline comes next.
[PLAN.md](PLAN.md) has the full plan and [docs/progress.md](docs/progress.md) shows what is done.

All partners, companies and products are synthetic.

## Try the parser in one minute

You need Git and [uv](https://docs.astral.sh/uv/). In a clone of this repo, look at an order:

```console
$ uv run edi pretty tests/samples/valid/messages/orders.edi
 1  UNB+UNOC:3+9521000000018:14+9522000000022:14+261225:0930+ORD0001'
 2    UNH+1+ORDERS:D:96A:UN'
 3      BGM+220+PO-2026-1001+9'
 4      DTM+137:20261225:102'
 5      DTM+2:20270104:102'
 6      NAD+BY+9521000000018::9++Testmarkt GmbH+Lindenstraße 5+Berlin++10115+DE'
...
10      LIN+1++9522000010014:EN'
11        IMD+F++:::Whole milk 3.5%, 1 l carton'
12        QTY+21:500:PCE'
13        MOA+203:445.00'
14        PRI+AAA:0.89'
...
20      UNS+S'
21      MOA+79:703.00'
22      CNT+2:2'
23    UNT+22+1'
24  UNZ+1+ORD0001'
```

Ask what it says. Every name and every code meaning comes from the official UN directory:

```console
$ uv run edi explain tests/samples/valid/messages/orders.edi
...
BGM  Beginning of message  (line 4)
     1001  Document/message name, coded              220  = Order
     1004  Document/message number                   PO-2026-1001
     1225  Message function, coded                   9  = Original
...
LIN  Line item  (line 11)
     1082  Line item number                          1
     7140  Item number                               9522000010014
     7143  Item number type, coded                   EN  = International Article Numbering Association (EAN)
...
QTY  Quantity  (line 13)
     6063  Quantity qualifier                        21  = Ordered quantity
     6060  Quantity                                  500
     6411  Measure unit qualifier                    PCE
...
```

Then check an order in which someone typed the letters `OO` instead of zeros:

```console
$ uv run edi validate tests/samples/invalid/structure/letters-in-number.edi
tests/samples/invalid/structure/letters-in-number.edi:13: error: QTY Quantity (6060) must be a number, not '5OO'
    INVALID_TYPE at segment 12, element 1, component 2
    QTY+21:5OO:PCE'
tests/samples/invalid/structure/letters-in-number.edi: invalid (1 error)
```

And write the CONTRL message that tells the partner: message 1 is rejected, because of error 37
(wrong type of characters) in segment 11.

```console
$ uv run edi ack --reference ANSWER1 tests/samples/invalid/structure/letters-in-number.edi
UNB+UNOC:3+9522000000022:14+9521000000018:14+261226:0030+ANSWER1'
UNH+1+CONTRL:D:3:UN'
UCI+ORD0001+9521000000018:14+9522000000022:14+7'
UCM+1+ORDERS:D:96A:UN+4'
UCS+11'
UCD+37+2:2'
UNT+6+1'
UNZ+1+ANSWER1'
```

`uv run edi --help` lists all commands. `validate` ends with exit code 1 if it finds an error, so
scripts can use it.

## Start the local stack

You also need [Docker](https://docs.docker.com/get-started/get-docker/), GNU Make and about 3 GB of
free memory. The first start downloads the images.

```
make up       # creates keys and passwords, then waits until every container is healthy
make smoke    # checks that each part really works
make down     # stops everything and deletes its data
```

| What | Where | Login |
| --- | --- | --- |
| **Dashboard** | <http://localhost:8080> | `admin`, `DASHBOARD_PASSWORD` in `.env` |
| API | <http://localhost:8080/docs> | header `X-API-Key`, `API_KEY` in `.env` |
| Mock ERP, with failure switches | <http://localhost:8090/docs> | none |
| Grafana (dashboards) | <http://localhost:3001> | `admin`, password in `.env` |
| RabbitMQ (queues) | <http://localhost:15672> | `hub`, password in `.env` |
| Mailpit (test inbox) | <http://localhost:8025> | none |
| Prometheus (metrics) | <http://localhost:9090> | none |
| SFTP | `localhost`, port 2222 | `partner-a`, key file `keys/partner-a` |

The logins are a simple stand-in for this demonstration: one user, one key, no HTTPS. A real
installation would use the company's own login and separate rights per person.

Everything listens on this computer only. If a port is taken, change it in `.env`.

## Send a file and follow it

```
make send FILE=tests/samples/valid/messages/orders.edi
make send FILE=tests/samples/invalid/structure/letters-in-number.edi
```

The first one appears on the dashboard and is delivered. The second is rejected, and its page marks
the value that isn't a number. `make send` gives each copy a new control reference. Without that, the
hub would rightly call the second copy a duplicate.

An accepted order also gets an order response from the pretend ERP, which goes back to the partner as
ORDRSP. `make confirm` plays the partner's system and confirms it with a CONTRL. If nobody does that for
some hours, an alert comes.

To act as the partner by hand, use [FileZilla](https://filezilla-project.org/):

1. Open *File > Site Manager* and choose *New site*.
2. Protocol: SFTP. Host: `localhost`. Port: `2222`. Logon type: *Key file*. User: `partner-a`.
   Key file: `keys/partner-a` in this folder (show all file types to see it).
3. Connect. FileZilla offers to convert the key into its own format: accept, and save the copy in the
   `keys` folder, which is never committed.
4. Drop an `.edi` file into `inbox`. Within two seconds it moves to `inbox/processed`, and the
   acknowledgement appears in `outbox`.

## Watch it work

```
make demo-traffic              # two minutes of orders, despatch advices and invoices
```

Then open Grafana at <http://localhost:3001>. It has three dashboards: Overview (is it working, and is
it fast enough?), Partners (who sends what, and who has problems?) and Queues (is work piling up?).
The traffic holds some broken files, some duplicates, and one order that the ERP refuses. That one ends
as Dead, and you can resend it from the hub's own dashboard.

Within about a minute, an alert email arrives in the test inbox at <http://localhost:8025>. Like every alert,
it links to a page of the [runbook](docs/runbook/README.md), which says what to check and what to do.

For more than two partners, `make sim-partners` creates ten invented ones. After `make up`, `make simulate`
lets them trade with the hub, with errors and duplicates, and then accounts for every single message.
[The generator's results](docs/results/generator.md) show which errors it makes and that all are caught.

[How to connect a new partner](docs/partner-onboarding.md) and [how mappings work](docs/mapping.md)
have pages of their own.

## How fast is it?

On a desktop PC at a limited 3.3 GHz, the hub keeps up with 100,000 messages an hour, and 95% of them reach the
ERP within 4.3 seconds. In a rush at three times that rate, it delivers 39 of 81 messages a second, and the rest
waits in the queue. Of 153,533 good messages in that run, none was lost and none was doubled. The
[load test](docs/results/load-test.md) has all numbers, before and after the improvement that it led to.

## What if something breaks?

`make chaos` breaks one thing at a time while messages come in: the ERP is down for ten minutes, the processor is killed,
the database and RabbitMQ restart, files are damaged or sent twice, the disk is full, a mapping is broken, the SFTP
server is gone. Then every message is looked up. In all nine experiments, nothing was lost and nothing was doubled.
The [failure tests](docs/results/chaos.md) say how long each recovery took, and which two bugs they found.

## Develop

You need Git, [uv](https://docs.astral.sh/uv/) and GNU Make. uv fetches Python 3.12 if it is missing.
On Windows, install Make with `winget install ezwinports.make`, then open a new terminal.

```
make install      # dependencies and pre-commit hooks
make lint typecheck test
make integration e2e          # need the running stack; e2e takes about four minutes
```

To work on the dashboard, run `npm install` and `npm run dev` in the `dashboard` folder. It uses the
API of the running stack.

`make help` lists every target.

Every pull request has to pass all of this on a new machine at GitHub: [ci.yml](.github/workflows/ci.yml) starts the
whole stack there, sends files through it and uses the dashboard in a real browser. If a test fails, the run keeps the
logs of every service. [Dependabot](.github/dependabot.yml) proposes newer versions once a week.

## Licence

[MIT](LICENSE)
