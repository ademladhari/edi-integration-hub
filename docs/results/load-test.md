# Load test

Ten invented partners send orders, despatch advices and invoices for 75 minutes. Then every message
is looked up in the database and in the ERP. The test ran twice, before and after an improvement.

**The hub keeps up with 100,000 messages an hour, and loses or doubles none of them.** In a rush at
three times that rate it can't keep up. It delivers about half as fast as the messages come in, and
the rest waits in the queue until the rush is over.

| | Before | After | |
| --- | ---: | ---: | ---: |
| **Steady hour** (26.9 messages a second), delivered within: | | | |
| 50% of the messages | 3.8 s | 2.9 s | -24% |
| 95% | 7.9 s | 4.3 s | -46% |
| 99% | 10.7 s | 5.0 s | -53% |
| the slowest | 17.4 s | 7.4 s | -58% |
| **Rush** (10 minutes, 80.8 messages a second) | | | |
| delivered per second | 29.4 | 39.3 | +34% |
| 50% delivered within | 8.6 min | 5.3 min | -38% |
| 95% delivered within | 17.1 min | 10.5 min | -39% |
| until everything was done, after the last upload | 22.8 min | 13.7 min | -40% |
| longest queue (files) | 15,350 | 13,036 | -15% |
| **Whole run** | | | |
| warnings and errors in the logs | 1,339 | 0 | |
| **messages lost or doubled** | **0** | **0** | |

![Both runs, minute by minute](load-test/comparison.svg)

## Does it add up?

The generator writes down every message that it sends. At the end, that list is compared with the
database and the ERP, message by message. Totals alone wouldn't do: one lost and one doubled message
give the same total.

| | Before | After |
| --- | ---: | ---: |
| Files sent | 58,456 | 57,731 |
| of them, second copies, recognised as such | 596 | 568 |
| Good messages sent | 153,573 | 153,533 |
| Documents in the ERP, one for each | 153,573 | 153,533 |
| Messages with an error, rejected with the expected code | 3,147 | 3,245 |
| Order responses sent back, and confirmed by the partner | 48,891 | 48,835 |
| CONTRL answers | 57,860 | 57,163 |

## Settings

| | |
| --- | --- |
| Computer | Desktop PC, Intel Core i7-13700 (16 cores, 24 threads), 32 GB of memory, Windows 11 |
| **Processor speed** | **limited to 3.5 GHz in Windows, measured 3.3 GHz**. The cooler is too weak for more, see below |
| Docker | Docker Desktop, 24 threads, 16.6 GB. One container per service, no limits |
| Also on this computer | the ten partners and the pretend ERP. A real hub has the computer to itself |
| Phases | 5 minutes to warm up, 60 minutes at 100,000 messages an hour, 10 minutes at 300,000 an hour |
| Mix | 2% of the messages with an error, 1% of the files sent twice, some orders with hundreds of lines |
| Start | an empty database for each run |
| Latency | from the finished upload to the ERP's "stored". About a second of it is intake, which looks every 2 s |
| When | 27 December 2026. After: 15:28, before: 17:00. Hottest core on average 64 °C and 66 °C |

The sender keeps to its timetable, however slow the hub is (at most 0.3 s late). If it waited for the
hub instead, a slow hub would get less work and look better than it is.

To repeat it: `make sim-partners COUNT=10`, `make up`, then `make loadtest NAME=after`. It takes about
90 minutes. `uv run python tools/loadtest/compare.py before after` draws the picture above.

## What was slow

The processor is the first to reach its limit: in the rush, `edi.received` grows, and the queue after it
stays short. `make load-profile` measures where its time goes. This is 40 seconds of a rush, with a
database as full as after an hour:

| Milliseconds per file | Before | With indexes | And with kept connections |
| --- | ---: | ---: | ---: |
| check it | 65 | 48 | 46 |
| translate it | 37 | 36 | 36 |
| put it into the queue | 18 | 24 | 27 |
| answer the partner | 56 | 62 | 22 |
| of that, log in to the SFTP server | 33 | 34 | 0 |
| **all of it** | **178** | **168** | **131** |
| files in 40 seconds | 821 | 828 | 1,015 |

1. **Missing indexes.** For every new file, intake and the processor read the whole table of files. And the
   question "when did each partner last send something?", which Prometheus asks every few seconds, took up
   to 54 seconds. It takes 0.2 milliseconds now. In the rush, PostgreSQL went from 220% of a CPU to 45%.
2. **A login for every answer.** The processor logged in to the SFTP server again for each CONTRL. All services
   together did so too often, and the server refused some of them. That is where most of the warnings came
   from. Now each service keeps its connections. The SFTP server went from 50% of a CPU to 15%.

The indexes don't show in a short trial, because a small table is read quickly. They show in the first
chart: before, the times get worse during the hour. After, the line stays flat.

The "after" version also held a [fix from the failure tests](chaos.md): a service now asks RabbitMQ now and then
whether it still receives messages. That makes nothing faster.

## CPU and memory

Average CPU, where 100% is one thread, and the most memory at any time.

| | Steady, before | Steady, after | Rush, before | Rush, after | Memory, after |
| --- | ---: | ---: | ---: | ---: | ---: |
| processor | 69% | 58% | 74% | 72% | 173 MB |
| postgres | 73% | 26% | 220% | 45% | 385 MB |
| rabbitmq | 67% | 68% | 66% | 62% | 263 MB |
| intake | 27% | 25% | 54% | 51% | 241 MB |
| sftp | 41% | 8% | 50% | 15% | 124 MB |
| delivery | 28% | 27% | 36% | 37% | 93 MB |
| outbound | 26% | 24% | 31% | 30% | 202 MB |
| erp-mock | 9% | 9% | 10% | 9% | 95 MB |
| api | 5% | 5% | 5% | 5% | 88 MB |

The whole computer was at 31% before and 27% after, on average.

## How sure is this?

Two long runs are only one of each kind. So four short rushes of two minutes followed each other: old, new,
new, old, each with the same 141,000 old messages in the database.

| | Old, 1st | Old, 2nd | New, 1st | New, 2nd |
| --- | ---: | ---: | ---: | ---: |
| Delivered per second | 23.7 | 32.4 | 39.8 | 38.4 |
| 95% delivered within | 223 s | 165 s | 124 s | 129 s |

Both new ones beat both old ones. But the old ones differ a lot from each other, so take "a third
more" as a rough size, not as an exact number.

**Three other full runs** aren't in the comparison, because something else was different:

- [The very first run](load-test/first-run/summary.json), old version, without the limit on the processor's
  speed: 95% within 5.4 s, and 36.8 messages a second in the rush. So a faster processor hides part of the
  problem.
- [A run with the new version](load-test/busy/summary.json), while another heavy program was working on the same
  computer: 95% within 7.6 s, and 30.8 a second in the rush. The hub is as fast as the computer lets it be.
- One of the new version at full speed was stopped after 21 minutes, at 95 °C.

In all of the finished ones, nothing was lost or doubled.

**Why the speed limit:** without it, this computer reached 90 °C and more, and then the processor slows itself
down when it likes. A fixed, lower speed is the same for both runs.

**Not explained:** four minutes before the end of the "before" run, the old version worked at half its speed or
less for some minutes, while the computer was less busy than usual. It is after the rush, so the deliveries per
second in the rush aren't affected, but the 22.8 minutes until everything was done are a little too long.

## What would come next

The processor is one process, which waits more than it computes. A second one would share the work. The
rows are locked already, so two can't take the same file. For a normal day it isn't needed.

## Grafana

Before, and after. The right-hand scale of *End-to-end time* ends at 5 minutes.

![Overview before](load-test/before/overview.png)
![Overview after](load-test/after/overview.png)
![Queues before](load-test/before/queues.png)
![Queues after](load-test/after/queues.png)

Raw data for [before](load-test/before) and [after](load-test/after): `samples.csv` has queues, CPU and
memory every few seconds, `minutes.csv` the times per minute, `summary.json` everything together.
