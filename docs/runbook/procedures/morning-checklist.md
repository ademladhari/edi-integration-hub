# Morning checklist

For the person on duty, at the start of the day. Ten minutes if all is well.

1. **Alerts.** Is the red bar on the [dashboard](http://localhost:8080) there? Read the emails of the night in
   [Mailpit](http://localhost:8025), also those that begin with "Over". Something that solves itself every night
   will one day not solve itself.
2. **Services.** Grafana, [Overview](http://localhost:3001/d/hub-overview): all are *Up*.
3. **Stuck messages.** *Dead letters* and *Waiting for a corrected file* are 0. If not:
   [DeadLetterNotEmpty](../DeadLetterNotEmpty.md), [MessagesFailed](../MessagesFailed.md).
4. **Partners.** [Partners](http://localhost:3001/d/hub-partners): has everyone sent something who should have by
   now? Does anyone have more rejected messages than usual?
5. **Speed.** *End-to-end time* of the night: any peaks? Large files and a slow ERP show here first.
6. **Queues.** [Queues](http://localhost:3001/d/hub-queues): all near 0, `edi.poison` exactly 0.
7. **Files we don't take.** `make logs SERVICE=intake SINCE=12h`: files that are too large, or that failed, stay in the
   inbox. No alert reports a single one.
8. **Hand over.** Write down what you found, what you did, and what is still open.
