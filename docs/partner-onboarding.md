# Connecting a trading partner

What we agree with a partner before the first file, and how we add them.

## What we tell the partner

| Topic | Rule |
| --- | --- |
| Transport | SFTP with an SSH key. No passwords. |
| Their folder `/inbox` | They put files for us here. |
| Their folder `/outbox` | We put acknowledgements (CONTRL) and order responses (ORDRSP) here. They collect and delete them. |
| **Confirming** | **They answer each ORDRSP with a CONTRL that repeats its control reference.** |
| File names | Anything ending in `.edi`. We ignore every other name. |
| **Uploading** | **Upload as `name.edi.tmp`, then rename to `name.edi`.** |
| Size | At most 20 MB per file. |
| Format | UN/EDIFACT D.96A. From them: ORDERS, DESADV, INVOIC. From us: ORDRSP. |
| Control reference | A new one in every interchange (UNB, element 5). |

The renaming matters. An upload takes time, and we look into the inbox every two seconds. Without
it, we could read a file that is only half there. Renaming happens in one instant, so a file with
its final name is always complete.

A file moves to `/inbox/processed` once we have stored it safely. The same content under the same
control reference counts as a duplicate: it is recorded, but not processed again.

## What we do

1. Add the partner to `SFTP_PARTNERS` in `.env`, and run `make up`. This creates the key pair and the
   account.
2. Add a folder `mappings/partners/<account name>` with a `partner.yaml`:

   ```yaml
   name: Example Trading GmbH
   silent_after_hours: 24 # optional: raise an alert if they send nothing for this long
   confirm_within_hours: 4 # optional: raise an alert if they don't confirm our messages by then
   ```

   Choose the hours so that a normal weekend doesn't raise an alert.

3. Write one mapping file per message type they send, in the same folder: see [mapping.md](mapping.md).
4. If they want order responses, add an `ordrsp.yaml`. Without it, they get none.

The hub reads these folders all the time, so it notices the new partner without a restart.

If `partner.yaml` has a mistake, this partner's files stay in the inbox until it is corrected. An
alert comes after about four minutes, and the log of the intake service says what is wrong. Other
partners aren't affected.
