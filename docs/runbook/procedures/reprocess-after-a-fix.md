# Reprocess after a fix

**When:** messages are FAILED because of our mapping, a table or `rules.yaml`. **Takes:** ten minutes.

1. Open [Undelivered](http://localhost:8080/#/undelivered), then the message, and read which file is wrong and why.
2. Correct the file in `mappings/partners/<partner>`. For a new article, that is one more line in
   `products.csv`. [mapping.md](../../mapping.md) explains the files.
3. Nothing needs a restart. The files are read again for every message.
4. On *Undelivered*, tick **one** failed message and press **Reprocess**.
5. Open it. *Delivered*: compare the JSON with the original file, then reprocess the others.
   Still *Failed*: read the new reason, and go back to step 2.
6. Commit the change, so that the next person can see it: `git add mappings`, then `git commit`.

If `rules.yaml` was broken, the file is now checked for the first time. It may well be rejected. That is
right, and the partner gets their CONTRL then.
