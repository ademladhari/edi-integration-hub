# Rotate a partner's SSH key

**When:** once a year, or at once if a key was lost or stolen. **Takes:** five minutes on our side.

For a while both keys work, so the partner can change over without a gap. The example is `partner-a`.

1. The partner creates a new pair and sends us **only the public part**, the `.pub` file. In this demonstration
   we play the partner (press Enter twice for no passphrase):

   ```
   ssh-keygen -t ed25519 -C partner-a -f keys/partner-a.new
   ```

2. Confirm it by phone: both sides read out the fingerprint, from `ssh-keygen -l -f keys/partner-a.new.pub`.
3. Add its line to those that are allowed. Open `keys/sftp-server/partner-a.pub` in an editor, and paste the
   content of `keys/partner-a.new.pub` as a second line. Then:

   ```
   make restart SERVICE=sftp
   ```

   Don't run `make up` or `make keys` before step 5: they write this file again, with the old key only.
4. The partner changes over and tells us that it works. To try it ourselves:

   ```
   sftp -P 2222 -i keys/partner-a.new -o UserKnownHostsFile=keys/known_hosts partner-a@localhost
   ```

5. Take the old key away. Replace `keys/partner-a` by `keys/partner-a.new`, delete `keys/partner-a.new.pub`,
   and then:

   ```
   make keys
   make restart SERVICE=sftp
   ```

6. Check that the old key is refused, and that the partner's next file arrives.

**If the key was stolen,** skip steps 3 and 4. Take the old one away first, and let them wait. Then look for
files that they didn't send: on the dashboard, since the day of the theft.
