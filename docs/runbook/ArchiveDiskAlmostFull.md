# ArchiveDiskAlmostFull

**Critical.** Comes when less than 10% of the archive's disk has been free for five minutes.

## Impact on partners

None yet. On a full disk, intake can't store files, so it leaves them in the inbox. Order responses wait too.
PostgreSQL and RabbitMQ use the same disk here, and stop as well.

If it is full already, `make logs SERVICE=intake` shows `No space left on device` for every file.

## Check

1. How full, and how fast? In [Prometheus](http://localhost:9090), look at
   `hub_archive_disk_free_bytes / 1e9` over the last week.
2. What uses the space? `docker system df -v`. Look at the volumes `edi-hub_...` and at *Build cache*.

## Fix

1. Free what nobody needs: `docker builder prune` removes old build steps. It asks first.
2. If the archive itself is big, give it a larger disk.
3. **Never delete files from the archive to make space.** They prove what a partner sent us, and the law
   sets how long business letters must be kept. Moving old ones elsewhere needs a decision, not a night shift.

Once there is space, intake collects the waiting files by itself, without a restart. They come in all at once, so
a little space is soon full again. Look at the free space once more after five minutes.

## Escalate

To infrastructure at once, if step 1 doesn't bring it above 10%. At this level there may be only hours left.

## It is fixed when

More than 10% is free, and the email "Over: ArchiveDiskAlmostFull" has arrived. If the disk was really full,
also check [ServiceDown](ServiceDown.md).
