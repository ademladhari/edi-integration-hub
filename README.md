# EDI integration hub

A small, working EDI hub. It receives UN/EDIFACT D.96A orders, despatch advices and invoices
from trading partners over SFTP, validates them, converts them to JSON for an ERP, sends
acknowledgements back, and recovers from failures.

**Status: in development.** The EDIFACT library and its command-line tool are done: they read,
validate, explain and answer ORDERS, DESADV and INVOIC. The services around them come next.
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
| API (try it at `/docs`) | <http://localhost:8080> | `X-API-Key`, or `admin`; both in `.env` |
| Mock ERP (failure switches at `/docs`) | <http://localhost:8090> | none |
| Grafana (dashboards) | <http://localhost:3001> | `admin`, password in `.env` |
| RabbitMQ (queues) | <http://localhost:15672> | `hub`, password in `.env` |
| Mailpit (test inbox) | <http://localhost:8025> | none |
| Prometheus (metrics) | <http://localhost:9090> | none |
| SFTP | `localhost`, port 2222 | `partner-a`, key file `keys/partner-a` |

The logins are a simple stand-in for this demonstration: one user, one key, no HTTPS. A real
installation would use the company's own login and separate rights per person.

Everything listens on this computer only. If a port is taken, change it in `.env`.

## Develop

You need Git, [uv](https://docs.astral.sh/uv/) and GNU Make. uv fetches Python 3.12 if it is missing.
On Windows, install Make with `winget install ezwinports.make`, then open a new terminal.

```
make install      # dependencies and pre-commit hooks
make lint typecheck test
```

`make help` lists every target.

## Licence

[MIT](LICENSE)
