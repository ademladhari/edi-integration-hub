# Replay files from the archive

**When:** the ERP lost documents, for example because it was restored from an old backup. The archive holds
every file exactly as the partner sent it. **Takes:** ten minutes for a few files.

**This makes new messages.** The ERP gets the documents once more, under new keys. So first agree with the ERP
team which ones are missing, and replay only those. Tell the partner too: they get another CONTRL, for a control
reference that they don't know.

## A few files

1. On the dashboard, open the message and press *Download the file*.
2. Send it again as **the same partner**. As another one, it meets the wrong mapping and ends as FAILED. It
   gets a new control reference, or it would count as a duplicate:

   ```
   make send FILE=<the downloaded file> PARTNER=partner-a
   ```

3. Check that the new message is *Delivered*, and that the ERP team sees the document.

## Many files

1. List them. This example takes everything from partner A in two hours:

   ```
   docker compose --env-file .env -f ops/docker-compose.yml exec postgres psql -U hub -d hub -c "SELECT archive_path FROM interchanges WHERE partner_id = 'partner-a' AND duplicate_of IS NULL AND received_at BETWEEN '2026-12-26 08:00' AND '2026-12-26 10:00' ORDER BY received_at"
   ```

2. Copy the archive out of the container, to a folder that Git ignores:

   ```
   docker compose --env-file .env -f ops/docker-compose.yml cp intake:/data/archive/partner-a data/replay
   ```

3. Send those on the list. `make send` takes several files at once: `FILE="data/replay/ab/ab12.edi data/replay/cd/cd34.edi"`
4. Compare the number of *Delivered* messages with the list, then delete `data/replay`.
