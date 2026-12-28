# DeadLetterNotEmpty

**Critical.** Comes at once when a message is DEAD: we tried to hand it to the ERP and gave up. Either the
ERP didn't answer eleven times, over one to two minutes, or it refused the message.

The number in the email is from the moment it was sent. If more messages of the same partner die later, no second
email comes for four hours, so look at the dashboard for the current number.

**If the ERP is down, only a few messages die,** about ten a minute. Delivery works on eight at a time, and the
others wait in the queue `edi.mapped` until it is their turn. So QueueBacklogGrowing usually comes as well, some
minutes later. It has the same cause.

## Impact on partners

They got a positive CONTRL, so they believe that the order is on its way. **It isn't.** Nobody but us
knows.

## Check

1. Open [Undelivered](http://localhost:8080/#/undelivered) on the dashboard, and then one message. *Tries to
   deliver* shows what the ERP answered:

   | Answer | Meaning |
   | --- | --- |
   | 5xx, 429 or no answer | The ERP is down or overloaded. New ones come every minute |
   | 4xx | The ERP refuses this one message. The text says why |

2. Is the ERP back? In Grafana, [Overview](http://localhost:3001/d/hub-overview), *Tries to deliver per
   minute*: *delivered* must be above 0, and *failed* near 0.
   With the pretend ERP, <http://localhost:8090/admin/switches> shows whether someone made it fail.

## Fix

- **The ERP was down:** wait until it is back, then [resend](procedures/resend-dead-messages.md). Not
  before: each round ends as DEAD again. The messages in the queue go out by themselves.
- **The ERP refuses a message:** resending alone won't help. The ERP team must correct something first,
  such as a missing article. Then resend.

## Escalate

- To the ERP team at once, if the ERP doesn't answer.
- To the partner's contact, if the ERP will never take the message. They must send a corrected one.
  The old one stays DEAD, as there is no way to close it yet, so silence the alert for that partner in
  [Alertmanager](http://localhost:9093) and write down why. New dead messages of this partner are then
  silent as well: keep it short.

## It is fixed when

*Dead letters* in Grafana is 0, and the messages show *Delivered*.
