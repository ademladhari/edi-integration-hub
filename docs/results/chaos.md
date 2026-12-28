# Failure tests

Written by `make chaos`. Each experiment breaks one thing while partners A and B trade with the
hub, and repairs it the way the [runbook](../runbook/README.md) says. At the end, every message that
was sent is looked up in the database and in the ERP.

*Recovery* is the time from the end of the fault until nothing older than 15 seconds was waiting,
including what the operator does.

In the screenshots, *95% were delivered within* looks back 15 minutes, and *Rejected* an hour. The
experiments follow each other, so these figures still contain the one before. That is why the first
is red for so long after experiment 1.

| | Experiment | Recovery | Lost or doubled |
| --- | --- | ---: | --- |
| 1 | [The ERP is down for ten minutes](#1-the-erp-is-down-for-ten-minutes) | 31 s | nothing |
| 2 | [The processor is killed in the middle of its work](#2-the-processor-is-killed-in-the-middle-of-its-work) | under 15 s | nothing |
| 3 | [PostgreSQL is restarted](#3-postgresql-is-restarted) | under 15 s | nothing |
| 4 | [RabbitMQ is restarted](#4-rabbitmq-is-restarted) | under 15 s | nothing |
| 5 | [Corrupted, truncated and half-uploaded files](#5-corrupted-truncated-and-half-uploaded-files) | under 15 s | nothing |
| 6 | [The same file twice, and the same interchange under a new name](#6-the-same-file-twice-and-the-same-interchange-under-a-new-name) | under 15 s | nothing |
| 7 | [The disk of the archive is full](#7-the-disk-of-the-archive-is-full) | 43 s | nothing |
| 8 | [A broken mapping goes live for partner B](#8-a-broken-mapping-goes-live-for-partner-b) | 5 s | nothing |
| 9 | [The SFTP server is down for five minutes](#9-the-sftp-server-is-down-for-five-minutes) | 44 s | nothing |

## 1. The ERP is down for ten minutes

**Expected:** Partners notice nothing. Messages are tried for a good minute, then they are dead, and an alert comes. After the ERP is back, resending delivers all of them, each one once.

**Done:** Stop the ERP, start it again after ten minutes, and follow the runbook. Run on 2026-12-27 18:50.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 5 messages a second from partners A and B |
| 0:31 | the ERP is stopped |
| 3:12 | email: ALERT: DeadLetterNotEmpty |
| 3:13 | an operator reads DeadLetterNotEmpty: no answer from the ERP, so wait for it |
| 4:12 | email: ALERT: DeadLetterNotEmpty |
| 6:52 | email: ALERT: QueueBacklogGrowing |
| 10:31 | after ten minutes, the ERP is back |
| 10:37 | resent a single dead message first, as the runbook says |
| 10:56 | resent 98 more, a hundred at a time |
| 11:12 | email: Over: DeadLetterNotEmpty |
| 11:23 | recovered after 31 s, and calm since then |
| 11:52 | email: Over: QueueBacklogGrowing |

**Recovery:** 31 s.

**Count:**

- 1167 files sent, 29 of them second copies
- 3478 good messages, 3478 documents in the ERP
- 0 messages with an error
- 1215 order responses, 1215 confirmed
- 1138 CONTRL answers
- 10 min 51 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

**Different from what I expected:** only 99 messages died, although about 3,000 came in during the outage. Delivery works
on eight at a time, and with the ERP gone, each try took 4 seconds. So about eleven messages a minute used up their
eleven tries, after nearly two minutes each. All others waited in the queue and were delivered by themselves within
a minute after the ERP came back.

**Corrected in the runbook:** [DeadLetterNotEmpty](../runbook/DeadLetterNotEmpty.md) said that messages die after about a
minute, usually many at once. It now says how it really is, and that QueueBacklogGrowing has the same cause.
[QueueBacklogGrowing](../runbook/QueueBacklogGrowing.md) had the same mistake. The [overview](../runbook/README.md)
said that only one email comes. A second one came a minute later, when partner B was affected too.

![Grafana during experiment 1](chaos/1-overview.png)

## 2. The processor is killed in the middle of its work

**Expected:** Docker starts it again. RabbitMQ hands out the unfinished files once more, and each goes on where it stopped. No partner gets two answers.

**Done:** Kill the process three times, twelve seconds apart, at 20 messages a second. Run on 2026-12-27 19:03.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 20 messages a second from partners A and B |
| 0:31 | kill number 1, without any warning |
| 0:45 | kill number 2, without any warning |
| 0:58 | kill number 3, without any warning |
| 1:19 | recovered: nothing was held up for more than 15 seconds |
| 1:19 | as expected: Docker started it again by itself, 3 times |

**Recovery:** under 15 s.

**Count:**

- 808 files sent, 14 of them second copies
- 2148 good messages, 2148 documents in the ERP
- 0 messages with an error
- 780 order responses, 780 confirmed
- 794 CONTRL answers
- 8 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

No alert came, and that is right: the service was back before the minute was over that ServiceDown waits.

![Grafana during experiment 2](chaos/2-overview.png)

## 3. PostgreSQL is restarted

**Expected:** Everything stands still for some seconds, and then goes on by itself.

**Done:** Restart the container. Run on 2026-12-27 19:06.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 10 messages a second from partners A and B |
| 0:31 | PostgreSQL was restarted |
| 0:52 | recovered: nothing was held up for more than 15 seconds |

**Recovery:** under 15 s.

**Count:**

- 268 files sent, 3 of them second copies
- 831 good messages, 831 documents in the ERP
- 0 messages with an error
- 361 order responses, 361 confirmed
- 265 CONTRL answers
- 5 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

![Grafana during experiment 3](chaos/3-overview.png)

## 4. RabbitMQ is restarted

**Expected:** The queues are on disk, so nothing in them is lost. The services connect again by themselves.

**Done:** Restart the container. Run on 2026-12-27 19:08.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 10 messages a second from partners A and B |
| 0:31 | RabbitMQ was restarted |
| 0:52 | recovered: nothing was held up for more than 15 seconds |

**Recovery:** under 15 s.

**Count:**

- 282 files sent, 6 of them second copies
- 814 good messages, 814 documents in the ERP
- 0 messages with an error
- 359 order responses, 359 confirmed
- 276 CONTRL answers
- 10 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

**The first run failed, and showed the worst bug of this project.** After RabbitMQ was back, all services
connected again and were *healthy*, but the processor and the delivery service got no more work. New files were
collected and then waited: 126 of them, and 663 messages were not where they should have been. After a restart of
the services, all of them were processed. So nothing was lost, but nothing would have moved until a person
noticed.

- **Cause:** the library restores the listeners of a queue after a lost connection only if it knows the queue. Our
  code had looked it up with `ensure=False`, and then the library forgets it.
- **Why nobody saw it:** a service counted as healthy if it was connected. It never asked whether it was listening.
- **Fix:** the queues are looked up in the normal way. And a service is only healthy if RabbitMQ says that somebody
  listens to each of its queues. If not, *ServiceDown* comes after a minute.
- **Tests:** `test_a_consumer_goes_on_after_the_connection_broke` and `test_a_worker_is_only_alive_while_it_listens`
  in `tests/integration/test_queues.py`. The first one fails with the old line.

The run above is the one after the fix.

![Grafana during experiment 4](chaos/4-overview.png)

## 5. Corrupted, truncated and half-uploaded files

**Expected:** Every damaged file is rejected with an answer. Half an upload isn't touched while it has its .tmp name. The traffic goes on.

**Done:** Upload ten files with random bytes, ten that end too early, one that stops half way, and one that is written slowly under its final name. Run on 2026-12-27 19:10.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 5 messages a second from partners A and B |
| 0:31 | uploaded ten files with random bytes in them, and ten that end too early |
| 0:32 | an upload stopped half way, still under its .tmp name |
| 0:32 | as expected: 20 of 20 damaged files are rejected |
| 0:47 | as expected: the hub doesn't touch it |
| 0:47 | the partner uploads it again, completely |
| 0:48 | as expected: PO-tqpuh9h is in the ERP exactly once |
| 0:49 | another partner system writes slowly, straight under the final name |
| 0:57 | as expected: the half file is rejected, not half processed |
| 0:57 | the partner sees the negative CONTRL and sends the file again |
| 1:00 | as expected: PO-tqpuh9c is in the ERP exactly once |
| 1:20 | recovered: nothing was held up for more than 15 seconds |

**Recovery:** under 15 s.

**Count:**

- 184 files sent, 1 of them second copies
- 564 good messages, 564 documents in the ERP
- 0 messages with an error
- 276 order responses, 276 confirmed
- 183 CONTRL answers
- 4 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

![Grafana during experiment 5](chaos/5-overview.png)

## 6. The same file twice, and the same interchange under a new name

**Expected:** Every copy becomes a duplicate, and the ERP gets the order once. Also if five copies arrive at the same moment.

**Done:** Upload the copies. Run on 2026-12-27 19:12.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 5 messages a second from partners A and B |
| 0:33 | as expected: PO-tqpulgu is in the ERP exactly once |
| 0:33 | the same file, uploaded a second time |
| 0:33 | the same interchange under another file name |
| 0:35 | as expected: both are recognised as duplicates |
| 0:35 | five copies of a new order at the same moment |
| 0:39 | as expected: one of them is the original, the ERP has it once |
| 0:59 | recovered: nothing was held up for more than 15 seconds |

**Recovery:** under 15 s.

**Count:**

- 139 files sent, 4 of them second copies
- 439 good messages, 439 documents in the ERP
- 0 messages with an error
- 244 order responses, 244 confirmed
- 135 CONTRL answers
- 4 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

![Grafana during experiment 6](chaos/6-overview.png)

## 7. The disk of the archive is full

**Expected:** Intake accepts nothing that it can't store. The files wait in the inboxes, and an alert comes. Once there is space, they are collected.

**Done:** Put the archive on a disk of 60 MB and fill it. Run on 2026-12-27 20:27.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 5 messages a second from partners A and B |
| 0:02 | email: Over: ServiceDown |
| 0:54 | the archive is now on a disk of 60 MB |
| 1:15 | the disk is full |
| 7:02 | email: ALERT: ArchiveDiskAlmostFull |
| 7:03 | as expected: nothing is accepted that can't be stored: 550 files wait |
| 7:03 | an operator freed what nobody needs (here: the file that filled the disk) |
| 8:02 | email: Over: ArchiveDiskAlmostFull |
| 8:07 | recovered after 43 s, and calm since then |
| 8:38 | as expected: the failed tries left no half-written files behind |
| 8:48 | back on the normal disk, with everything from the small one |

**Recovery:** 43 s.

**Count:**

- 927 files sent, 14 of them second copies
- 2769 good messages, 2769 documents in the ERP
- 0 messages with an error
- 982 order responses, 982 confirmed
- 913 CONTRL answers
- 5 min 48 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

**The first run counted as passed, and still hid a bug.** Nothing was lost, but the archive held 36,285 useless files
afterwards. Intake tries to store every waiting file every two seconds, and each failed try left an empty `.tmp`
file behind. On a disk that is already full, they would have taken the last of the space.

- **Fix:** a failed try removes its own file. `tests/unit/common/test_archive.py` fails without that.
- **Proof:** the run above is the one after the fix. The experiment now looks for such files itself.

**The second run failed, because of the experiment.** It followed directly on the end-to-end tests, and their files took
up most of a disk of 20 MB. After the space was freed, the waiting files filled it again within a minute, and the hub
waited once more, as it should. Nothing was lost there either. The disk now has 60 MB.

**Corrected in the runbook:** [ArchiveDiskAlmostFull](../runbook/ArchiveDiskAlmostFull.md) didn't say how to see in the log
that the disk is really full, or that nothing needs a restart afterwards. It now also warns that a little space is soon
full again.

**Limit of this test:** only the archive is on the small disk. If the disk of the whole computer is full, PostgreSQL and
RabbitMQ stop as well. That wasn't tried here.

![Grafana during experiment 7](chaos/7-overview.png)

## 8. A broken mapping goes live for partner B

**Expected:** Partner B's orders fail, those of partner A don't. After the correction, reprocessing delivers all of them. Partner B has to send nothing again.

**Done:** Change a code in orders.yaml, wait for the alert, take it back, reprocess. Run on 2026-12-27 19:24.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 5 messages a second from partners A and B |
| 0:30 | a mapping with a wrong quantity code goes live for partner B |
| 1:13 | email: ALERT: MessagesFailed |
| 1:13 | an operator reads MessagesFailed, and opens a message on the dashboard |
| 1:13 | as expected: only partner B is affected |
| 1:13 | the last change is taken back. Nothing is restarted |
| 1:13 | the reason is there: partner-b ORDERS, field lines[1].quantity: the message has no value for it (selector: QTY[99] 1.2) |
| 1:14 | one message was reprocessed first, and is delivered |
| 1:17 | then the other 58 |
| 1:39 | recovered after 5 s, and calm since then |
| 2:13 | email: Over: MessagesFailed |

**Recovery:** 5 s.

**Count:**

- 231 files sent, 2 of them second copies
- 644 good messages, 644 documents in the ERP
- 0 messages with an error
- 307 order responses, 307 confirmed
- 229 CONTRL answers
- 47 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

**Corrected in the runbook:** for the error *the message has no value for it*, [MessagesFailed](../runbook/MessagesFailed.md)
only blamed the partner. Here it was our own change. The page now says to look at the selector in the error first.

![Grafana during experiment 8](chaos/8-overview.png)

## 9. The SFTP server is down for five minutes

**Expected:** Partners can't upload and try again later, as their systems do. The hub does the same with its answers. An alert comes after about four minutes.

**Done:** Stop the server, and follow the runbook after five minutes. Run on 2026-12-27 19:27.

| Time | What happened |
| ---: | --- |
| 0:00 | steady traffic, 5 messages a second from partners A and B |
| 0:30 | the SFTP server is stopped |
| 5:05 | email: ALERT: SftpPollFailing |
| 5:06 | an operator reads SftpPollFailing: all partners, so it is the server |
| 5:31 | make restart SERVICE=sftp, after five minutes |
| 6:05 | email: Over: SftpPollFailing |
| 6:36 | recovered after 44 s, and calm since then |

**Recovery:** 44 s.

**Count:**

- 817 files sent, 14 of them second copies
- 2101 good messages, 2101 documents in the ERP
- 0 messages with an error
- 775 order responses, 775 confirmed
- 803 CONTRL answers
- 5 min 7 s from upload to ERP for the slowest one
- nothing lost, nothing twice, everything as expected

**Corrected in the runbook:** [SftpPollFailing](../runbook/SftpPollFailing.md) said that the alert comes after about four
minutes. It took 4 min 35 s, so it now says four to five. It also says now that no other service needs a restart, and
that the partners can't upload meanwhile.

![Grafana during experiment 9](chaos/9-overview.png)
