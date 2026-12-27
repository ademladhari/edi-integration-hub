# PoisonQueueNotEmpty

**Critical.** Comes at once when something is in the queue `edi.poison`. A service set it aside because it
crashed again and again while working on it, or because it couldn't read the entry at all.

## Impact on partners

One file or message is stuck, and nothing will move it. It doesn't stop the others.

## Check

1. Open [the queue](http://localhost:15672/#/queues/%2F/edi.poison) in RabbitMQ. Under *Get messages*, leave
   *Ack Mode* on **Nack message requeue true**. That looks without taking anything out.
2. Read the payload, and under *Headers* the `x-first-death-queue`:

   | Payload | Meaning |
   | --- | --- |
   | `{"interchange_id": "..."}` | A file that the processor can't finish |
   | `{"message_id": "...", "version": "..."}` | A message that delivery can't finish |
   | anything else | Not from the hub. Someone put it there by hand |

3. Get the log of the last hours: `make logs SERVICE=processor SINCE=3h`, or `delivery`. Search it for
   `set aside`, or for the first eight characters of the id. The reason is at the end of the line.

## Fix

- **Anything else:** save the payload, then take it out: *Ack Mode* **Automatic ack**, *Get Message(s)*.
- **An id of ours:** this is a bug, or a service that is killed for using too much memory. Hand it over
  first. Once the cause is gone, take the entry out as above, and put the same payload back into the queue
  in `x-first-death-queue`: open that queue, *Publish message*, paste it, *Publish message*. Doing this twice
  does no harm: the services see what is already done.

## Escalate

An id of ours always goes to the developer on call, with the payload and the log.

## It is fixed when

`edi.poison` is empty, and the message shows *Delivered* or *Rejected* on the dashboard.
