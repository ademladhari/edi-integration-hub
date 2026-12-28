# SftpPollFailing

**Critical.** Comes when for four to five minutes no look into a partner's inbox has worked. We normally look
every two seconds.

## Impact on partners

Their files stay in the inbox. Nothing is lost, but nothing is processed. If the server itself is down, they can't
upload either, and their systems try again later. They also get no CONTRL for files
that we collected before.

## Check

1. How many partners does the email name?
   - **All:** the SFTP server or the network. `make status`: is `sftp` *healthy*?
   - **One:** their account, key or folder.
2. `make logs SERVICE=intake`

   | The log says | Meaning |
   | --- | --- |
   | `files stay in the inbox until this is fixed: partner.yaml: ...` | A mistake in that file |
   | `PermissionDenied` | Our key isn't accepted, or the account doesn't exist |
   | `Connection refused`, `Name or service not known` | The server is down |
   | `HostKeyNotVerifiable` | The server has another key than before. **Stop,** see below |

## Fix

- **Server down:** `make restart SERVICE=sftp`. The other services don't need a restart. The waiting files are
  through in about a minute, and the answers that we couldn't deliver go out as well.
- **`partner.yaml`:** correct it. Intake reads it again within two seconds.
- **No account:** the partner must be in `SFTP_PARTNERS` in `.env`. Then run `make up`.
- **`HostKeyNotVerifiable`:** either someone replaced the server, or someone poses as it. Don't accept the new
  key before infrastructure has confirmed it by phone.

## Escalate

To infrastructure if the server doesn't start or the host key changed. To the partners if it takes longer
than an hour: they can see their files waiting, and may send them again.

## It is fixed when

In Grafana, [Partners](http://localhost:3001/d/hub-partners), *Failed looks into the inbox* is 0, and the
files have left the inbox.
