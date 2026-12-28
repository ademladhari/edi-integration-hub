# Runbook

What to do when something is wrong. Every alert email and every alert on the dashboard links to its page
here.

## Alerts

| Alert | In one line | Severity |
| --- | --- | --- |
| [ServiceDown](ServiceDown.md) | A part of the hub is down or has stopped working | critical |
| [DeadLetterNotEmpty](DeadLetterNotEmpty.md) | Messages didn't reach the ERP | critical |
| [MessagesFailed](MessagesFailed.md) | Our mapping or rules file has a mistake | critical |
| [SftpPollFailing](SftpPollFailing.md) | We can't collect a partner's files | critical |
| [ArchiveDiskAlmostFull](ArchiveDiskAlmostFull.md) | Soon we can't store any more files | critical |
| [PoisonQueueNotEmpty](PoisonQueueNotEmpty.md) | A queue entry that no service can handle | critical |
| [HighRejectRate](HighRejectRate.md) | A partner sends many files with errors | warning |
| [PartnerSilent](PartnerSilent.md) | A partner sends nothing | warning |
| [OutboundNotAcknowledged](OutboundNotAcknowledged.md) | A partner doesn't confirm our messages, or refuses them | warning |
| [DeliveryLatencyHigh](DeliveryLatencyHigh.md) | Messages arrive, but too slowly | warning |
| [QueueBacklogGrowing](QueueBacklogGrowing.md) | Work piles up faster than it is done | warning |

**Critical:** act now, orders are stuck or soon will be. **Warning:** look at it within the hour.

One email comes when an alert begins, and one, "Over: ...", when it ends. If another partner or service gets the same
trouble, one more email names both. If it only goes on, the next comes after four hours. An alert that ends and
comes back within a minute sends no new email.

Several at once? Start with ServiceDown, then SftpPollFailing. They are often the cause of the others.

## Procedures

- [Morning checklist](procedures/morning-checklist.md)
- [Resend dead messages](procedures/resend-dead-messages.md)
- [Reprocess after a fix](procedures/reprocess-after-a-fix.md)
- [Onboard a partner](procedures/onboard-a-partner.md)
- [Rotate a partner's SSH key](procedures/rotate-an-ssh-key.md)
- [Replay files from the archive](procedures/replay-from-the-archive.md)

## Where to look

| Question | Place |
| --- | --- |
| What happened to one message? | The hub's dashboard, <http://localhost:8080> |
| Is the whole system well? | Grafana, <http://localhost:3001> |
| Which alerts are active? How do I silence one? | Alertmanager, <http://localhost:9093> |
| What waits in the queues? | RabbitMQ, <http://localhost:15672> |

Users and passwords are in `.env`. Run every command in the project's folder. These three are used most:

```
make status                     # all containers and their health
make logs SERVICE=intake        # the last 50 lines of one service. For more: SINCE=1h
make restart SERVICE=intake
```

## Whom to call

This is a demonstration, so these are roles. A real team puts names and numbers here.

| Role | For |
| --- | --- |
| ERP team | The ERP is down, slow, or refuses documents |
| Partner's contact | They send errors or nothing, or their key changes |
| Developer on call | A bug, or nothing on the page helped |
| Infrastructure | Disk, network, the server itself |

When you hand over, say what you see, since when, which partners are affected, and what you have tried.
