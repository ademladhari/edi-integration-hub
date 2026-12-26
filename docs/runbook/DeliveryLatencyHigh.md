# DeliveryLatencyHigh

**Warning.** Comes when for ten minutes 5 of 100 messages have needed longer than 10 seconds from our inbox
to the ERP.

## Impact on partners

Everything arrives, but late. It hurts those who order shortly before the ERP closes for the day.

## Check

In Grafana, [Overview](http://localhost:3001/d/hub-overview), *Time per stage*: which line is high?

| Stage | Likely cause |
| --- | --- |
| *deliver* | The ERP is slow, or fails often. Compare *Tries to deliver per minute* |
| *check* | The processor can't keep up, or waits for the database |
| *map* | The same, but rarely alone |

Then look at [Queues](http://localhost:3001/d/hub-queues): is work piling up? And at *Messages per minute*: is it
simply a lot today?

## Fix

- **ERP:** nothing to do on our side, except to tell the ERP team. Messages keep their place in the queue.
- **Processor or database:** `docker stats --no-stream` shows who is at its limit. If the processor uses a
  whole CPU all the time, it needs more of them: tell the developer on call.
- **A rush:** wait. Watch that the queues get shorter.

## Escalate

To the ERP team, if *deliver* is high for more than half an hour. To the developer on call for the others.

## It is fixed when

*End-to-end time* p95 is below the dashed line. The alert ends up to five minutes after that.
