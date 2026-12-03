#!/usr/bin/env bash
# Puts one release live on the server. The Deploy workflow runs it over SSH, from the repository
# checkout on the server, after checking out the release's tag:
#   bash infra/deploy/deploy.sh <tag> <image base, e.g. ghcr.io/owner/repo>
# It pulls that release's images, backs up and updates the database, restarts the services (the
# worker first finishes any run it is on) and checks the API answers. If it does not, the
# previous release goes back up and the script fails, so the workflow shows red.
set -euo pipefail

# Everything runs from main(), which bash reads whole before starting, so a checkout that
# changes this file while it runs cannot change what it does
main() {
  local tag="${1:?usage: deploy.sh <tag> <image base>}"
  local image_base="${2:?usage: deploy.sh <tag> <image base>}"
  cd "$(dirname "$0")/../.."

  if [ ! -f production.env ]; then
    echo "No production.env here; copy production.env.example and fill it in first." >&2
    exit 1
  fi
  mkdir -p .deploy
  local previous=""
  [ -f .deploy/current ] && previous="$(cat .deploy/current)"

  echo "Deploying $tag (live now: ${previous:-nothing})"
  use_release "$image_base" "$tag"
  compose pull --quiet
  compose up -d --wait storage db
  # A copy of the database from before this release changes it
  compose run --rm --no-deps db-backup once
  compose run --rm --no-deps api python backend/manage.py migrate --noinput
  compose run --rm --no-deps api python backend/manage.py ensure_bucket
  # Waits for the old worker to finish its run (up to the 30 minute grace in compose.yaml).
  # A release that does not start is not the end: the health check below decides, and rolls back.
  compose up -d --remove-orphans || true

  if api_healthy; then
    echo "$tag" > .deploy/current
    [ -n "$previous" ] && [ "$previous" != "$tag" ] && echo "$previous" > .deploy/previous
    # Images no container uses and older than two weeks go, so releases do not fill the disk.
    # DEPLOY_PRUNE=false skips it, for a rehearsal on a machine that has other images.
    if [ "${DEPLOY_PRUNE:-true}" = "true" ]; then
      docker image prune -af --filter "until=336h" > /dev/null
    fi
    echo "$tag is live"
    return 0
  fi

  echo "$tag did not come up healthy" >&2
  compose logs --tail 80 api >&2 || true
  if [ -n "$previous" ]; then
    echo "Putting $previous back" >&2
    use_release "$image_base" "$previous"
    compose up -d --remove-orphans || true
    if api_healthy; then
      echo "$previous is live again" >&2
    else
      echo "$previous is not healthy either; look at the server" >&2
    fi
  fi
  exit 1
}

use_release() {
  export APP_IMAGE="$1-app:$2" WEB_IMAGE="$1-web:$2"
}

compose() {
  docker compose --env-file production.env "$@"
}

api_healthy() {
  # Up to three minutes for the API to answer its health check
  local _
  for _ in $(seq 1 36); do
    if compose exec -T api python -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5)" \
      > /dev/null 2>&1; then
      return 0
    fi
    sleep 5
  done
  return 1
}

main "$@"
