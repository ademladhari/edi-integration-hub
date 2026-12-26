# PartnerSilent

**Warning.** Comes when a partner has sent nothing for longer than `silent_after_hours` in their
`partner.yaml`.

## Impact on partners

Perhaps their orders don't reach us, and they don't know. Perhaps there was simply nothing to order.

## Check

1. Are they alone? In Grafana, [Partners](http://localhost:3001/d/hub-partners), *Time since the last message*.
   If all are quiet, look for the cause on our side: [ServiceDown](ServiceDown.md),
   [SftpPollFailing](SftpPollFailing.md).
2. Is something in their inbox that we don't take?

   ```
   docker compose --env-file .env -f ops/docker-compose.yml exec sftp ls -l /srv/sftp/partner-a/inbox
   ```

   | What you see | Meaning |
   | --- | --- |
   | `name.edi.tmp` | They upload, but forget to rename |
   | another ending, such as `.txt` | We only take `.edi` |
   | `name.edi` | We should take it: `make logs SERVICE=intake`. Perhaps it is over 20 MB |
   | only `processed` | They sent nothing |

3. Can they log in? `Connection closed by authenticating user partner-a` in this log means that their key
   was refused. Our own logins fill it quickly, so search in the whole last hour:

   ```
   docker compose --env-file .env -f ops/docker-compose.yml logs --since 1h sftp
   ```

4. Is it a public holiday there?

## Fix

- **Nothing in the inbox:** call the partner's contact. They often don't know that their export stopped.
- **Key refused:** see [Rotate a partner's SSH key](procedures/rotate-an-ssh-key.md).
- **This is normal for them:** raise `silent_after_hours`. It applies at once.

## Escalate

To the partner's contact by phone, not by email, if they usually send daily.

## It is fixed when

A new file has arrived. The alert then ends by itself.
