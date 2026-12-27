# QueueBacklogGrowing

**Warning.** Comes when for five minutes more than 100 messages have been in a queue, and they don't get
fewer. The alert names the queue.

## Impact on partners

Delays. In `edi.received`, partners wait for their CONTRL. In `edi.mapped`, orders wait for the ERP.

## Check

1. In Grafana, [Queues](http://localhost:3001/d/hub-queues), *Consumers*. For this queue, is it 0? Then the
   service is gone:

   | Queue | Service |
   | --- | --- |
   | `edi.received` | `processor` |
   | `edi.mapped` | `delivery` |

2. *Redeliveries per minute* is high: the same messages come again and again. The log says why:
   `make logs SERVICE=<service>`
3. *Finished per minute* is above 0, but lower than what comes in: the service works, but is too slow. For
   `edi.mapped`, that is nearly always the ERP: see [DeliveryLatencyHigh](DeliveryLatencyHigh.md).

## Fix

- **No consumer, or it hangs:** `make restart SERVICE=<service>`
- **ERP slow or down:** tell the ERP team. The queue empties by itself once the ERP is back: 3,000 messages took
  less than a minute. A few will have turned DEAD: see [DeadLetterNotEmpty](DeadLetterNotEmpty.md).
- **Never empty the queue by hand** (*Purge*). Its messages would stay unfinished in the database.

## Escalate

To the developer on call, if it still grows 15 minutes after a restart.

## It is fixed when

The line in *Queue depth* falls to nearly 0.
