# ServiceDown

**Critical.** Comes when a service hasn't answered for one minute, or answers but has stopped working.
The alert names the service.

## Impact on partners

No file is lost: they wait in the inbox, in the queues or in the database, and go on by themselves.

| Service | Until it is back |
| --- | --- |
| `intake` | Files stay in the partners' inboxes |
| `processor` | Files are collected, but not checked. Partners get no CONTRL |
| `delivery` | Orders are accepted, but don't reach the ERP |
| `outbound` | Partners get no order responses. The orders themselves go on |
| `postgres`, `rabbitmq` | Everything stands still |
| `api` | Partners notice nothing. We have no dashboard, and some alerts can't come |
| `prometheus`, `alertmanager`, `grafana` | Partners notice nothing, but we are blind |

`postgres` and `rabbitmq` take other services down with them. The email then only names the cause.

## Check

1. `make status`. Look at the column STATUS: *Exited*, *Restarting*, *Paused* and *unhealthy* are bad.
2. `make logs SERVICE=<service>`. The last lines usually say why.
   - `Connect call failed`, `Name or service not known`: it misses another service. Go there first.
   - The log looks normal, but its last line is minutes old: it hangs, or gets no work from its queue. A restart
     helps.
   - `out of memory`, or exit code 137 in `make status`: it was killed for using too much memory.
3. In Grafana, [Overview](http://localhost:3001/d/hub-overview): which one went first?

## Fix

1. `make restart SERVICE=<service>`
2. If the container is gone, or that didn't help: `make up`. It starts what is missing and keeps all data.
3. Was it `postgres`? Then intake follows by itself, but up to a minute later. To save that minute:
   `make restart SERVICE=intake`
4. Never use `make down` here. It deletes the data.

## Escalate

To the developer on call, if it stops again after a restart, or after 15 minutes. Keep the log:
`make logs SERVICE=<service> SINCE=1h > service.log`.

## It is fixed when

- `make status` shows it as *healthy*, and an email "Over: ServiceDown" has arrived (up to two minutes).
- In Grafana, [Queues](http://localhost:3001/d/hub-queues) go back to 0.
- [No messages are left as dead](DeadLetterNotEmpty.md).
