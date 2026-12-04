# Containers, CI and deployment

## What runs where

| Part | Where | Built from |
|---|---|---|
| Frontend | A Cloudflare Worker: the built app as static files, and `frontend/worker` passing `/api` to the server | `frontend/`, `frontend/wrangler.jsonc` |
| Web entrance (HTTPS) | Caddy on the server | `Dockerfile` target `web` |
| API | Django and gunicorn on the server | `Dockerfile` target `app` |
| Task worker | `db_worker` on the server, same image as the API | `Dockerfile` target `app` |
| Files | SeaweedFS (S3) on the server's disk | `compose.yaml` service `storage` |
| Database | Postgres 17 on the server, backed up daily | `compose.yaml` services `db` and `db-backup` |

`compose.yaml` describes the server. Every program the pipeline runs (TeX, LibreOffice,
Poppler, Tesseract) is listed once, in `infra/docker/apt-packages.txt`.

## Running the deployed setup locally

With Docker running, from the repository root:

```bash
docker compose -f compose.yaml -f compose.local.yaml build
docker compose -f compose.yaml -f compose.local.yaml up -d db storage
docker compose -f compose.yaml -f compose.local.yaml run --rm --no-deps api python backend/manage.py migrate
docker compose -f compose.yaml -f compose.local.yaml run --rm --no-deps api python backend/manage.py ensure_bucket
docker compose -f compose.yaml -f compose.local.yaml up -d
```

Open http://localhost:8080. It uses the fake model and its own database. `down -v` removes it
and its data.

To run the tests the way CI does, inside the image:

```bash
docker build --target test -t accessify-test .
docker network create accessify-test
docker run -d --rm --name db --network accessify-test -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=honors_thesis postgres:18-alpine
docker run --rm --network accessify-test -v "$PWD/infra/ci:/ci:ro" accessify-test sh /ci/run-tests.sh db
```

## CI

`.github/workflows/ci.yml` runs on every push to any branch; a pull request shows the results
for its branch. It checks:

- **Python lint:** Ruff lint and format.
- **Frontend:** oxlint, Vitest and a production build.
- **Pipeline and backend tests:** every Python test, plus Django's checks and a missing-migrations
  check, inside the `test` image against Postgres.
- **Deployment images:** that the `app` and `web` images build.

It always uses the fake model and never reads a secret.

## Releasing

1. Merge into `main`.
2. On GitHub, open **Releases**, then **Draft a new release**. Create a tag such as `v0.1.0`
   with **main** as the target, then publish it.
3. `.github/workflows/deploy.yml` then runs these steps in order:
   1. It checks that the tag is on `main`. If it isn't, it deploys nothing.
   2. It runs CI again on that exact commit.
   3. It builds the images and pushes them to `ghcr.io/<owner>/<repo>-app` and `-web`, tagged
      with the release.
   4. On the server, `infra/deploy/deploy.sh` does the following:
      - pulls the images;
      - backs up the database;
      - applies database migrations;
      - restarts the services. The worker first finishes any run it is on, with up to 30
        minutes' grace;
      - checks `/api/health`. If that check fails, the previous release goes back up and the
        deploy fails.
   5. It publishes the frontend Worker to Cloudflare.
   6. It checks that `<site>/api/health` answers through Cloudflare.

**Rolling back:** open **Actions**, then **Deploy**, then **Run workflow**, and enter an older
tag. Database migrations are not undone, so a rollback across a migration needs care.

Until the repository variable `DEPLOY_ENABLED` is `true`, a release is checked (tag on main,
CI) and the summary says that deployment isn't configured yet. Nothing is deployed.

## One-time GitHub setup

- **Protect `main`:** in Settings, Rules, add a ruleset for `main`. It should require a pull
  request and require the four CI checks to pass:
  - Python lint
  - Frontend lint, tests and build
  - Pipeline and backend tests
  - Deployment images build
- **Environment:** in Settings, Environments, add an environment named `production`. It holds
  the variables and secrets below. Optionally, add yourself as a required reviewer so that
  each deploy waits for your click.

| Kind | Name | Where | What |
|---|---|---|---|
| Variable | `DEPLOY_ENABLED` | Repository | `true` once the server and the Cloudflare Worker exist |
| Variable | `SERVER_HOST` | `production` | The server's DNS name |
| Variable | `SERVER_USER` | `production` | The deploy user on the server (in the `docker` group) |
| Variable | `SERVER_APP_DIR` | `production` | Optional; the checkout on the server, default `/opt/accessify` |
| Variable | `SITE_URL` | `production` | The Worker's address, the one people open |
| Secret | `SERVER_SSH_KEY` | `production` | Private key of a key pair used only for deploys |
| Secret | `SERVER_SSH_KNOWN_HOSTS` | `production` | The server's host key line (`ssh-keyscan <host>`) |
| Secret | `CLOUDFLARE_API_TOKEN` | `production` | A token allowed only to edit Workers (the "Edit Cloudflare Workers" template, no zones) |
| Secret | `CLOUDFLARE_ACCOUNT_ID` | `production` | The Cloudflare account id |

The model's API key and the database password never go to GitHub. They live only in
`production.env` on the server.

## What the server needs

- Docker Engine with the compose plugin.
- A deploy user in the `docker` group.
- This repository cloned at `/opt/accessify`, owned by the deploy user.
- `production.env` in that folder, made from `production.env.example`, with `chmod 600`.
- Ports 80 and 443 open, so that Caddy can get its certificate and serve HTTPS.
- `BACKEND_ORIGIN` in `frontend/wrangler.jsonc` set to `https://<server DNS name>`.

`.deploy/current` and `.deploy/previous` on the server name the live release and the one
before it.

## Accounts and admins

Signing up needs a one-time access code, which an admin makes on the app's Admin page. That page
also lists accounts, adds to their usage limits, makes password reset codes and records what the
model key holds. The first admin is made on the server, from the repository root:

```bash
docker compose --env-file production.env exec api python backend/manage.py set_role <username> admin
```

## Only through the Worker

The server's own address answers too, which would let someone skip the Worker and what it adds.
A shared secret, the origin key, closes that: the Worker sends it with every request it passes
on, and the API refuses requests without it (its health check excepted). It also lets the API
believe the visitor's address the Worker names, which the sign-in limits count by. Set it on the
Worker first, then on the server, so nothing is refused in between:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"    # the key; keep it private
cd frontend && npx wrangler secret put ORIGIN_KEY                # paste it when asked
# on the server: add ORIGIN_KEY=<the key> to production.env, then
docker compose --env-file production.env up -d api
```

Without it the app still works, but someone with the server's address can skip the Worker, and
the sign-in limits apply to all visitors together, by the Worker's address.

## Limits on what one account can do

Each account can keep up to 1 GB of files (every version counted), up to 100 MB per file, 200
projects and 25 runs waiting or running. Sign-in, reset codes and sign-up are limited per
account and per address. The numbers are at the top of `backend/projects/storage.py`,
`backend/projects/api.py` and `backend/accounts/api.py`.

## Many people at once

`WORKER_COUNT` workers (two by default) each work on one file at a time, taking turns from one
shared queue. Each run waits with a lower priority for every run its owner already has going,
so people take turns: one person's folder of decks does not hold up the next person's single
file. A waiting run shows how many files are ahead of it and can be stopped; a working run that
is stopped makes no more model calls and finishes with what it has. Starting a file that is
already waiting or being worked on follows that run instead of starting another. The model sees
up to `WORKER_COUNT` x `MODEL_CONCURRENCY` calls at once, so keep that within the key's rate
limit; each worker may use up to 1.4 GB of memory.

## When requests go wrong

Every API answer is JSON with a readable `detail`, errors included, and carries an
`X-Request-ID` header: Cloudflare's ray id when it came through the Worker. An unexpected error
tells the person that id; find it in the logs with
`docker compose --env-file production.env logs api | grep <id>`. Requests over 5 seconds are
logged as slow. Caddy lets go of clients that send too slowly or sit idle, gunicorn refuses
oversized request lines and headers and replaces each process after a couple of thousand
requests, and one database query may run 30 seconds at most (`DB_STATEMENT_TIMEOUT_MS`).

## The database and its backups

The `db` container keeps its data in the `db-data` volume and answers only to the other
containers. `db-backup` copies it into the `db-backups` volume once a day and keeps the newest
seven copies; each deploy adds one more before it changes the database. The copies are on the
same disk as the database, so they guard against mistakes, not against losing the server.

To restore a copy, from the repository root on the server (this replaces what the database
holds now):

```bash
docker compose --env-file production.env exec db-backup ls /backups
docker compose --env-file production.env stop api worker
docker compose --env-file production.env exec db-backup sh -c \
  'PGPASSWORD="$POSTGRES_PASSWORD" pg_restore --clean --if-exists -d accessify /backups/<copy>.dump'
docker compose --env-file production.env start api worker
```

`DATABASE_URL` can point at any other Postgres instead, such as a Supabase project through its
session pooler with `?sslmode=require`. The `db` container then runs unused.
