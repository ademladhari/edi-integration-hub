#!/bin/sh
# Creates the partner accounts, then starts the SSH server. Safe to run again after a restart.
set -eu

keys=/run/keys

# Files shared from Windows look readable by everyone, and sshd refuses such a private key.
install -m 600 "$keys/ssh_host_ed25519_key" /etc/ssh/ssh_host_ed25519_key

getent group partners >/dev/null || groupadd partners

user_id=2000
for partner in $SFTP_PARTNERS; do
    user_id=$((user_id + 1)) # fixed numbers, so files keep their owner in a new container
    if ! id "$partner" >/dev/null 2>&1; then
        useradd --uid "$user_id" --gid partners --no-create-home --home-dir / \
            --shell /usr/sbin/nologin --password '*' "$partner"
    fi

    # The hub collects and delivers files with its own key, in the partner's account.
    cat "$keys/$partner.pub" "$keys/hub.pub" > "/etc/ssh/authorized_keys/$partner"

    # The folder itself belongs to root, as the lock-in (chroot) requires.
    install -d -o root -g root -m 755 "/srv/sftp/$partner"
    install -d -o "$partner" -g partners -m 750 \
        "/srv/sftp/$partner/inbox" \
        "/srv/sftp/$partner/inbox/processed" \
        "/srv/sftp/$partner/outbox"
done

exec /usr/sbin/sshd -D -e
