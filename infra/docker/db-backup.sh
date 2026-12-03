#!/bin/sh
# Copies the database into /backups (the db-backups volume) now and then once a day, keeping the
# newest seven copies. With "once" it makes one copy and exits; the deploy script does that
# before each release changes the database. Restore a copy with pg_restore (see infra/README.md).
set -eu
export PGPASSWORD="${POSTGRES_PASSWORD:-}"
keep=7

backup() {
  name="/backups/accessify-$(date -u +%Y%m%d-%H%M%S).dump"
  pg_dump --format=custom --file="$name.partial"
  mv "$name.partial" "$name"
  echo "Saved $name"
  # The names sort oldest first, so all but the last seven go
  set -- /backups/accessify-*.dump
  while [ "$#" -gt "$keep" ]; do
    rm -f "$1"
    shift
  done
}

if [ "${1:-}" = "once" ]; then
  backup
  exit 0
fi
while true; do
  backup || echo "The backup failed; the next try is in a day" >&2
  sleep 86400
done
