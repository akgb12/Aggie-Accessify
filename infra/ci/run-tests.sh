#!/bin/sh
# Runs every Python test and Django's checks inside the test image, against a Postgres reached by
# name on the same Docker network (CI's service, or one started by hand):
#   docker run --rm --network <net> -v "$PWD/infra/ci:/ci:ro" accessify-test sh /ci/run-tests.sh [host]
# The tests forbid the network so no test can reach a real service. The database is the one
# exception, allowed by its address alone.
set -eu
host="${1:-postgres}"
address="$(getent hosts "$host" | cut -d ' ' -f 1)"
if [ -z "$address" ]; then
  echo "Cannot find the database host '$host' on this network" >&2
  exit 1
fi
export TEST_DATABASE_URL="postgres://postgres@${address}:5432/honors_thesis"
# The project's options with the database's address allowed, instead of every socket blocked
pytest -q -p no:cacheprovider -o addopts="" --allow-hosts="$address" --allow-unix-socket
python backend/manage.py check
python backend/manage.py makemigrations --check --dry-run
