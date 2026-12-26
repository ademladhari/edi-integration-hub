#!/bin/sh
# Prepares a service, then runs it as the user "hub", who has no special rights.
set -e
export HOME=/nonexistent # otherwise it stays root's folder, which "hub" may not open

# The hub's private key belongs to someone outside the container, who may be the only one allowed
# to read it. So make a copy that only "hub" can read.
if [ -f /run/keys/hub ]; then
    install -d -o hub -g hub -m 700 /run/hub
    install -o hub -g hub -m 400 /run/keys/hub /run/keys/known_hosts /run/hub/
fi

# Every service brings the database up to date. The first one does it, the others wait for it.
if [ -n "$HUB_DATABASE_URL" ]; then
    setpriv --reuid=hub --regid=hub --init-groups hub-migrate
fi

exec setpriv --reuid=hub --regid=hub --init-groups "$@"
