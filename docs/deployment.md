# Deployment

[Documentation index](README.md) · [Project overview](../README.md)

The supported production topology is a single host running the API, frontend, nginx edge
and optional screening worker, with an external PostgreSQL server. The public TLS
terminator forwards to the edge's loopback listener. The API holds a PostgreSQL session
advisory lease that prevents a second API process from serving concurrently.

Commands in this runbook start at the repository root unless they explicitly change
directory.

## Before rollout

1. Provision a host with a stable public address and monitoring. A 2–4 vCPU, 8 GB RAM
   host is the documented starting point; measure resource use for the deployment's
   actual workload.
2. Configure public TLS, an external `verify-full` PostgreSQL endpoint, and the four
   separate database logins (migration, API, screening worker and backup) with
   `ops/db/provision_roles.sql`; see [Database roles and
   privileges](#database-roles-and-privileges).
3. Mount the stable JWT keypair, independent TOTP encryption key, idempotency HMAC
   secret, and any enabled provider credentials. Production settings validation rejects
   an incomplete configuration.
4. Configure nightly encrypted, signed backups with recovery inventories, off-host log
   delivery and independently delivered alerts. Complete a recovery drill before
   treating the deployment as ready.
5. Verify the TLS terminator appends its connecting peer to `X-Forwarded-For`. Add its
   exact source address to `GOATFARM_TRUSTED_PROXY_HOSTS` alongside the edge IP. Two
   client source IPs must produce distinct edge forwarding chains; rate limiting one
   client must leave another able to authenticate.

## Health probes

`GET /healthz` reports process liveness without authentication. The frontend origin
serves its own liveness handler. `GET /readyz` checks `SELECT 1` against the backend
pool and returns 503 when the database is unreachable. Point load balancers and
orchestrators at the appropriate probe.

## Metrics

`GET /metrics` serves Prometheus text exposition (`goatfarm_http_requests_total` and
`goatfarm_http_request_duration_seconds` labeled by route template/method/status;
`goatfarm_auth_rate_limit_rejections_total` by limiter scope;
`goatfarm_idempotency_replays_total`; `goatfarm_idempotency_throttle_rejections_total` by
claim limit (`rate`, `backstop`); `goatfarm_idempotency_purge_backlog`, the expired replay
records left after the latest purge tick; `goatfarm_simulation_admission_rejections_total`;
refresh-session purge and maintenance progress/failure counters). Collection defaults to
enabled in production, independently of endpoint exposure. Production `/metrics`
requires an independent random bearer token of at least 32 characters, delivered as
`GOATFARM_METRICS_BEARER_TOKEN` or its `_FILE` route. Without that credential the
endpoint returns 404; missing/wrong bearer authorization returns 401. The Compose edge
keeps it off the public route; scrape on the app network with `Authorization: Bearer
<token>`. In development public scraping defaults to enabled and can be disabled with
`GOATFARM_METRICS_PUBLIC_ENABLED=false`. `GOATFARM_METRICS_ENABLED=false` stops
collection and exposition together; counters are per process, consistent with the
single-process topology.

## Backend image and production topology

Build and run the backend image from the repository root on a private container network
behind the edge. Publish the edge listener only:

```bash
docker build -t goatfarm-backend .
docker run --expose 8000 \
  -v /secure/goatfarm-jwt:/app/keys:ro \
  -v /secure/goatfarm-postgres-ca.pem:/run/secrets/goatfarm-postgres-ca.pem:ro \
  -e GOATFARM_DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/goatfarm \
  -e GOATFARM_ENVIRONMENT=production \
  -e GOATFARM_COOKIE_SECURE=true \
  -e GOATFARM_CORS_ORIGINS='["https://app.example.com"]' \
  -e GOATFARM_ALLOWED_HOSTS='["api.example.com","backend"]' \
  -e GOATFARM_DB_SSLMODE=verify-full \
  -e GOATFARM_DB_SSLROOTCERT_PATH=/run/secrets/goatfarm-postgres-ca.pem \
  -e GOATFARM_MIN_PASSWORD_LENGTH=12 \
  -e GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET="$GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET" \
  -e GOATFARM_TOTP_ENCRYPTION_KEY="$GOATFARM_TOTP_ENCRYPTION_KEY" \
  -e GOATFARM_JWT_PRIVATE_KEY_PATH=/app/keys/jwt_private.pem \
  -e GOATFARM_JWT_PUBLIC_KEY_PATH=/app/keys/jwt_public.pem \
  goatfarm-backend
```

Run `alembic upgrade head` as a separate, one-shot release job before starting or
rolling API containers. The default API command never performs DDL and serves with
uvicorn as a non-root user. Production must use an external PostgreSQL endpoint whose
certificate matches the FQDN in the URL, with a publicly trusted chain or a read-only
private-CA bundle mounted at `GOATFARM_DB_SSLROOTCERT_PATH` in **each** migration, API,
and screening worker container. The application builds an explicit standard-library TLS
context for `verify-full`; it does not depend on asyncpg finding a hidden
`~/.postgresql/root.crt` in the non-root image.

`docker-compose.yml` is deliberately a local-development stack: its bundled PostgreSQL
has no server certificate or CA topology and its migration job refuses
`GOATFARM_ENVIRONMENT=production` before any API starts. Copy the repository-root
`.env.example` to `.env` for that local stack. For a real single-host deployment, use
the separate `docker-compose.production.yml` **by itself** (never merge it with the
local file). It has no `db` service, requires immutable backend/frontend/edge image
digests, mounts the database CA into migration/API/worker only, and mounts JWT PEMs into
the API only. Point its complete separately privileged `GOATFARM_DATABASE_URL`,
`GOATFARM_WORKER_DATABASE_URL` and `GOATFARM_MIGRATION_DATABASE_URL` values at the
external DB: the API and worker logins only read and write rows, and the migration login
is distinct, owns the schema and grants the runtime logins what each release needs (see
[Database roles and privileges](#database-roles-and-privileges)). Percent-encode reserved
characters in URL usernames/passwords. The edge is the only host-published service, and
it binds loopback; a production TLS terminator proxies to it rather than exposing its
HTTP listener.

From the repository root, create a mode-`0600` environment file outside the checkout
(shown values are placeholders) and ensure the non-root container UID 10001 owns or can
read the two host-mounted secret paths. A mode-`0600` file is appropriate when it is
owned by UID 10001; do not make secrets world-readable:

```dotenv
GOATFARM_BACKEND_IMAGE_REPOSITORY=ghcr.io/<owner>/goatfarm-backend
GOATFARM_BACKEND_IMAGE_DIGEST=sha256:<published-backend-manifest-digest>
GOATFARM_FRONTEND_IMAGE_REPOSITORY=ghcr.io/<owner>/goatfarm-frontend
GOATFARM_FRONTEND_IMAGE_DIGEST=sha256:<published-frontend-manifest-digest>
GOATFARM_EDGE_IMAGE_REPOSITORY=ghcr.io/<owner>/goatfarm-edge
GOATFARM_EDGE_IMAGE_DIGEST=sha256:<published-edge-manifest-digest>
GOATFARM_DB_CA_FILE=/secure/goatfarm-postgres-ca.pem
GOATFARM_JWT_SECRET_DIR=/secure/goatfarm-jwt
GOATFARM_COMPOSE_ENV_FILE=/secure/goatfarm.production.env
GOATFARM_DATABASE_URL=postgresql+asyncpg://goatfarm_api:...@db.example.com:5432/goatfarm
GOATFARM_WORKER_DATABASE_URL=postgresql+asyncpg://goatfarm_worker:...@db.example.com:5432/goatfarm
GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://goatfarm_migrate:...@db.example.com:5432/goatfarm
# The runtime logins every migration grants (ops/db/provision_roles.sql
# creates them). Role names, not credentials; the migrate job alone gets them.
GOATFARM_DB_API_ROLE=goatfarm_api
GOATFARM_DB_WORKER_ROLE=goatfarm_worker
GOATFARM_DB_BACKUP_ROLE=goatfarm_backup
GOATFARM_CORS_ORIGINS=["https://app.example.com"]
GOATFARM_ALLOWED_HOSTS=["app.example.com","backend"]
GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET=<independent-32-plus-character-secret>
GOATFARM_TOTP_ENCRYPTION_KEY=<independent-32-byte-base64url-secret>
# Optional file-delivered secrets: replace any of
# the plain secret values above with a *_FILE container path inside the
# read-only /run/secrets/app mount and remove the plain line. The
# config-guard preflight refuses an env file that delivers a required
# secret by both routes or by neither.
# GOATFARM_API_SECRET_DIR=/secure/goatfarm/api
# GOATFARM_MIGRATION_SECRET_DIR=/secure/goatfarm/migration
# GOATFARM_WORKER_SECRET_DIR=/secure/goatfarm/worker
# GOATFARM_WORKER_DATABASE_URL_FILE=/run/secrets/app/worker_database_url
# GOATFARM_DATABASE_URL_FILE=/run/secrets/app/database_url
# GOATFARM_MIGRATION_DATABASE_URL_FILE=/run/secrets/app/migration_database_url
# GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET_FILE=/run/secrets/app/idempotency_request_hmac_secret
# GOATFARM_TOTP_ENCRYPTION_KEY_FILE=/run/secrets/app/totp_encryption_key
# GOATFARM_S3_ACCESS_KEY_ID_FILE=/run/secrets/app/s3_access_key_id
# GOATFARM_S3_SECRET_ACCESS_KEY_FILE=/run/secrets/app/s3_secret_access_key
# GOATFARM_SCREENING_ANTHROPIC_API_KEY_FILE=/run/secrets/app/screening_anthropic_api_key
# GOATFARM_SCREENING_OPENAI_API_KEY_FILE=/run/secrets/app/screening_openai_api_key
# GOATFARM_MSG91_AUTH_KEY_FILE=/run/secrets/app/msg91_auth_key
GOATFARM_DOCKER_SUBNET=198.18.243.0/24
GOATFARM_EDGE_PROXY_IP=198.18.243.10
# The default trusts only the edge. With the required outer TLS terminator,
# append its exact source address as nginx sees it (often the app-network
# gateway, e.g. 198.18.243.1 for a host-local terminator); verify it from
# the edge access log and never substitute the whole Docker subnet.
GOATFARM_TRUSTED_PROXY_HOSTS=198.18.243.10,198.18.243.1
# Maximum farms owned by one account.
GOATFARM_MAX_FARMS_PER_USER=25
# Set both CSP lists and bucket CORS when screening is enabled.
GOATFARM_SCREENING_ENABLED=false
```

File delivery uses three separate host directories mounted read-only at
`/run/secrets/app`: `GOATFARM_API_SECRET_DIR` (default `./secrets/api`),
`GOATFARM_MIGRATION_SECRET_DIR` (`./secrets/migration`), and
`GOATFARM_WORKER_SECRET_DIR` (`./secrets/worker`). Use mode-`0600` files readable by UID
10001 outside the checkout. The migration directory contains only the DDL-role URL; the
API directory contains its runtime DB URL and HMAC/TOTP/metrics/provider credentials;
the worker directory contains its separate `GOATFARM_WORKER_DATABASE_URL` credential and
storage/provider keys. The worker's database login gets only its image-processing
allowlist (granted by every migration) and no DDL, account/authentication or API signing
access. Required provider files
may be duplicated in the two appropriate directories. `*_FILE` paths stay relative to
the same in-container mount; remove each plain secret line after adopting its file
route. Missing, unreadable or blank files fail closed.

Upgrading an older shared-secret deployment requires this preflight: create the three
directories, copy only the role-appropriate files into each, create a separate worker DB
login and URL (the next migration grants it its allowlist, see [Database roles and
privileges](#database-roles-and-privileges)), set the three directory variables and worker DB
delivery route, and remove `GOATFARM_APP_SECRET_DIR`. Run the documented `config-guard`
command on every rollout before migration. It rejects the retired shared-directory knob,
overlapping directory paths, ambiguous delivery, and missing worker DB delivery.
Plain-env deployments remain supported but must explicitly supply the separate worker
URL. Never point service directories at a shared parent. Host-side jobs that read the
URL from their own environment are unaffected: `backend/scripts/backup.sh` reads
`GOATFARM_DATABASE_URL` from its own environment (`/etc/goatfarm/backup.env`), where it
should be the read-only backup login's URL.

Then render and execute the name preflight before every rollout. Rendering proves
required interpolation is present, while the explicit one-shot run catches misspelt
`GOATFARM_*` names in the exact env file — and, since the secrets became deliverable by
file or by plain value, that every required secret is delivered by exactly one of the
two routes. Do not rely on a previously completed `config-guard` container from an older
`up`: Compose can reuse that successful one-shot service even after the bind-mounted env
file changes.

```bash
docker compose --env-file /secure/goatfarm.production.env \
  -f docker-compose.production.yml config --quiet
docker compose --env-file /secure/goatfarm.production.env \
  -f docker-compose.production.yml run --rm --no-deps config-guard
docker compose --env-file /secure/goatfarm.production.env \
  -f docker-compose.production.yml pull
docker compose --env-file /secure/goatfarm.production.env \
  -f docker-compose.production.yml up -d
```

When `config-guard` names an unknown `GOATFARM_*` variable, correct its spelling if the
line is one you added. If the name is one the template above sets, the release is at
fault: report it as a release defect and do not delete the line. Compose needs every
image and path setting in the template and refuses to start without it, so deleting the
line only swaps the guard's refusal for Compose's. Backend images released before the
edge image settings were recognised refuse `GOATFARM_EDGE_IMAGE_REPOSITORY` and
`GOATFARM_EDGE_IMAGE_DIGEST`; the workaround is in [Edge image settings and older backend
images](#edge-image-settings-and-older-backend-images-ops-02).

Do not replace the digest variables with mutable tags. Read the three multi-architecture
manifest digests from the GitHub release published by the gated release workflow; the
release notes pin the exact digests the workflow scanned. The images carry
provenance/SBOM attestations and keyless Sigstore signatures; the release contains a
signed `SHA256SUMS` bundle. Verify both with the exact issuer/repository/workflow
identity commands in [SECURITY.md](../SECURITY.md) before updating the manifest. The
production manifest constructs `repository@sha256:...`, while local/staging examples
below may use a release tag for convenience. Review [Database migrations](migrations.md)
before any upgrade or downgrade.

## Database roles and privileges

Production uses four database logins. `ops/db/provision_roles.sql` creates them, with
the database owned by the migration login:

| Login | Used by | Gets |
| --- | --- | --- |
| `goatfarm_migrate` | the one-shot `migrate` job and the operator scripts | owns the database, its `public` schema and every table; the only login that changes the schema; never a superuser |
| `goatfarm_api` | the API | SELECT, INSERT, UPDATE and DELETE on every application table, USAGE and SELECT on their sequences, SELECT on `alembic_version` |
| `goatfarm_worker` | the screening worker | SELECT on `farms`; SELECT, INSERT and UPDATE on the seven screening tables a screening cycle uses (`screening_images`, `screening_runs`, `screening_crops`, `screening_findings`, `screening_content_claims`, `screening_daily_budgets`, `screening_call_reservations`) and their sequences; nothing else |
| `goatfarm_backup` | `backend/scripts/backup.sh` | SELECT on every table and sequence |

Nobody grants table privileges by hand. A one-shot `GRANT ... ON ALL TABLES` covers only
the tables that exist when it runs, so the first release that added a table used to
break tablet PIN sign-in, farm creation and password changes, and stop the nightly
backup. Instead every `alembic upgrade` or `downgrade`, given the role names in
`GOATFARM_DB_API_ROLE`, `GOATFARM_DB_WORKER_ROLE` and (optional)
`GOATFARM_DB_BACKUP_ROLE`, checks that the roles exist and are not the migration login,
runs the revisions, and then grants each role exactly the privileges it lacks, in the
same transaction: a release's new tables and their grants commit, or roll back,
together. A second run grants nothing. `docker-compose.production.yml` passes the names
to the `migrate` job only and refuses to start without the API and worker names; a
production migration run any other way refuses too. The backend image's
`config-guard` knows the three names.

The API and the screening worker check their own login before they serve. A login that
lacks a privilege, or a database that lacks a table this release needs, stops the API
before it writes anything, and the worker exits nonzero (Docker restarts it); each
names every missing table and privilege, and the fix, so neither ever reports healthy
while a request would fail with "permission denied". The usual fix is to re-run the
migration job with the role name set.

### First install

1. On the database server, as a superuser (or a managed service's admin role), run the
   provisioning script against the maintenance database, then set each login's password
   with psql's `\password` (it hashes the password on the client):

   ```bash
   psql "postgresql://admin@db.example.com:5432/postgres?sslmode=verify-full" \
     -v ON_ERROR_STOP=1 -f ops/db/provision_roles.sql
   ```

   The script revokes `CONNECT` on the database from `PUBLIC`, grants it to the four
   logins, makes the migration login own the `public` schema, takes `CREATE` on it from
   everyone else, and (by default) makes everything the migration login creates readable
   by the backup login. Re-running it is safe. Grant `CONNECT` yourself to any other
   login that must reach the database, such as a monitoring agent.
2. Put the three runtime URLs, the migration URL and the three role names in the
   production env file (the template above), then run the `config-guard` preflight and
   `up` as shown above. The first `migrate` run creates the schema and grants it; the API
   and the worker start after it.
3. Give the backup job the backup login: in `/etc/goatfarm/backup.env`, set
   `GOATFARM_DATABASE_URL` to `goatfarm_backup`'s URL (not the API's). A dump needs only
   `SELECT`, which every migration grants that login.
4. Check the logins: every configured role by name from the `migrate` service, then
   each runtime login as itself from the service that uses it:

   ```bash
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps migrate \
     python scripts/db_privileges.py verify
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps backend \
     python scripts/db_privileges.py verify --kind api
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps screening-worker \
     python scripts/db_privileges.py verify --kind worker
   ```

   On the backup host, with `/etc/goatfarm/backup.env` loaded, run
   `backend/.venv/bin/python backend/scripts/db_privileges.py verify --kind backup`.
   `verify` exits 0 when nothing is missing and 1 with the gaps named.
   `scripts/db_privileges.py apply` (in the `migrate` service; `--dry-run` prints the
   GRANTs) repairs grants out of band, for example after someone revoked one by hand.

Restoring onto a new server follows [Disaster recovery onto a new database
server](backup-recovery.md#disaster-recovery-onto-a-new-database-server).

## Upgrade notes

One-off steps a particular release needs before or after its migrations and rollout,
before the farm works the records they concern.

### Retention settings

This release checks the two task-retention horizons when it starts (see
[Data retention](data-retention.md#terminal-duties-and-the-husbandry-cadence)). Check the
production env file before rolling out:

- `GOATFARM_RETENTION_TERMINAL_TASK_DAYS` must be at least 400 (the new default). A
  lower value refuses to boot.
- `GOATFARM_RETENTION_CADENCE_ROUND_DAYS` is new (default 1,200) and must be at least
  the terminal setting. If `GOATFARM_RETENTION_TERMINAL_TASK_DAYS` is set above 1,200,
  also set `GOATFARM_RETENTION_CADENCE_ROUND_DAYS` to at least that value, or the app
  refuses to boot.

### Vaccination records at go-live

This release also brings the herd-round fixes and the kids' vaccination course. Its
one-off steps run in this order; the farm side is the
[go-live checklist](field-workflows.md#going-live-with-health-records):

1. Before rolling out, run the read-only diagnostic
   `backend/scripts/diagnose_suppressed_herd_rounds.sql` (see
   [Data retention](data-retention.md#herd-round-identity-and-the-pre-deploy-diagnostic))
   and go through it with the owner. Its header says what it does not predict: a farm
   west of UTC may get one more overdue round, and a farm whose only stock is a batch in
   quarantine gets its listed rounds only after the release, pre-credited. Then the owner
   records the doses already given off the app (step 1 of the checklist), while the old
   release is still serving. A dose a seller gave before the animal was bought waits for
   the new release: the old one refuses a health record dated before the animal's
   purchase date (see step 2).
2. Roll out. The first cadence sweep runs
   `GOATFARM_CADENCE_MATERIALIZATION_INTERVAL_SECONDS` (300 by default) after the API
   starts. Besides the rounds the diagnostic listed, it creates this month's kids'
   first-vaccination and booster rounds with the 240-day catch-up (hfu-08, register Q6).
   They list every grower that still lacks a recorded valid dose and whose first-dose
   date falls between 240 days before this month's 1st and the 8th: growers up to about
   12 months old (about 10 for ET, first given at 2 months). They also list every animal,
   adults included, whose FMD or ET course is unboosted (one recorded valid dose, or two
   less than 14 days apart) with its booster date in that window, a doe in her quiet
   period around kidding excepted (Goat Pox and PPR, live vaccines, have no booster). A grower
   further past its first-dose date is in no kids' round, and a lone dose whose booster
   date is older is in no booster round: its first ask is the next whole-herd round of
   the vaccine. Right after the rollout, before the repair and before the crew works any
   kids' or herd round, the owner records the doses sellers gave before the purchase,
   with the health form's "Given before this animal was bought (seller's record)" (step
   1 of the checklist). Each open round that lists the animal is credited with such a
   dose by its own rule as it is recorded: a kids' round that listed a grower for a
   dose his seller gave stops asking for it.
3. Run the repair, `scripts/repair_round_quarantine_targets.py`, as described in
   [Herd rounds opened before the upgrade](#herd-rounds-opened-before-the-upgrade):
   dry-run first, then `--apply` with the owner's consent.
4. Run the vaccination gap report once the first sweep has run, and go through it with the
   owner (step 3 of the checklist). It writes nothing (every transaction is read-only):

   ```bash
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps migrate \
     python scripts/report_vaccination_gaps.py --farm-id 7
   ```

   It lists, per farm on its own date and from one read-only snapshot, four lists: first
   doses no round asks for and no kids' round will (growers past the catch-up, and kids
   due this month that this month's kids' round, already issued, does not list), with
   the next herd round that gives the vaccine; the first doses due this or next month,
   with the round that asks or will ask for each; the lone doses whose booster is due
   this or next month, with that round (`round=none` when no round will, `adult` when
   older than 12 months, `age_unknown` with no birth date); and, as Single doses past
   the booster rounds, the lone doses whose booster date is before this month's
   catch-up window, which no booster round will ask for (adults counted, not listed).
   A round on the board keeps the list the sweep gave it, so an animal registered or a
   dose recorded after the sweep is not in it: the report then names the open round to
   add it to (`add_to=`), but never for an animal a round of the vaccine excluded on
   purpose (`excluded_from=`, with the reason; the round still open, or closed and due
   on or after this month's catch-up window start), nor a kids' round that would also
   ask it for a vaccine it was so excluded from (`excluded_vaccine=`), nor for an
   adult's missing first dose. A first dose's line names such a hold too when the round
   that asks is another one (a herd round still listing a kid whose kids' round left it
   out for the vet): ask the vet before the crew works that round, and if the hold
   stands, exclude the animal there too, after recording through the round any of its
   other vaccines the vet still wants given. The
   excluding round's series is `excluded_series=`; an `excluded_reason=` ending
   "repair, approved by the farm owner)" was recorded by the repair (step 3), not by the
   vet.
   Name the farm with `--farm-id` (repeatable), or use `--all-farms`. Run it again after
   the owner has recorded or added what it listed, and act on any new line.

### Herd rounds opened before the upgrade

The release that brings the herd-round fixes (batch quarantine arrivals left to their
protocol, recent doses credited, kids below a vaccine's first-dose age left to the kids'
course) applies them only to rounds declared from then on. A herd vaccination or
deworming round that was already open keeps its old list: it can ask a released batch
for a second live PPR dose, list kids aged 0-3 months for a live vaccine, and stay open
for animals that have died or been sold (see [Domain model](domain.md), "Rounds opened
before these rules"). Its title may also still say "— all animals", which the workers'
SMS digest shows. Before anyone works such a round:

1. Run the dry-run for the farm. It writes nothing. In the production topology, borrow
   the one-shot `migrate` service (`--verbose` adds, under each round's line, the tags of
   the animals each pass would credit or exclude, each credit with its vaccine and the
   date of the dose it counts):

   ```bash
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps migrate \
     python scripts/repair_round_quarantine_targets.py --farm-id 7 --verbose
   ```

2. Go through the report with the farm owner. Each line is one round and says what the
   repair would record: `credited=` (recorded doses it would credit),
   `departed_excluded=`, `quarantine_excluded=`, `age_gate_excluded=`, `completes=`
   (whether the round then closes) and `title_updated=True` (the round gets the title
   the fixed code gives it, "— listed animals only" in place of "— all animals"). A
   credited dose may be one given months ago: a dose given on or after the round's due
   date is counted as the round's dose, as it would be had it been recorded after the
   upgrade. A dose from before the due date is counted only while it still covers the
   animal until the vaccine's next whole-herd round, by the round's credit rule as of
   today (hfu-08, [Clinical sign-off](clinical-signoff.md) Q1); otherwise the round asks
   for it now. It is not
   counted when the animal has had a later dose of that vaccine, when the dose's repeat
   date, booster date or vet's next-due date has since come (the round asks for that
   dose now), or when it was a kid's dose given too young for the kids' course to count
   it. A line with `quarantine=manual`, `not_due=True` or `departed_added_by_hand=` is a
   round the owner decides by hand; the messages after the summary explain each.
   - `quarantine=manual`: the round lists purchase-batch arrivals still in quarantine,
     and is left unchanged. Do not exclude the arrivals from a round whose
     `not_settled_by_protocol` lists CCPP or HS (the CCPP and ET + HS rounds): an
     exclusion is permanent, because the release never re-adds an excluded animal and
     no catch-up round follows for a round that listed it. Leave them listed and dose
     them through the round after release. From a round that asks them only for FMD or
     ET, excluding the arrivals is safe: their protocol gives the priming dose
     and the young-stock booster rounds ask for the booster after release. Dosing them
     through the round after release, on or after the booster date on the animal's
     vaccination schedule, is also fine. Arrival kids under 4 months were left out of the
     ET + HS round by the age gate: they get ET from the kids' rounds and HS at the next
     May round ([Clinical sign-off](clinical-signoff.md#q5-hs-and-ccpp-for-kids), Q5).
     The repair's other passes (credit, departures, the age gate, the title) still run on
     a manual round; only its arrivals are left listed for this decision.
   - `departed_added_by_hand=`: the round lists an animal that has left the herd but was
     added with a reason (by hand or at a batch release), which the repair never
     excludes. On a line with `departed_added_by_hand=`, exclude each of those animals
     on the round panel before you run `--apply` (or re-run it): a round whose only open
     target is such an animal otherwise stays open.
3. With the owner's consent, run the same command with `--apply`. Every exclusion, skip
   and completion is recorded as the owner's. Running it again changes nothing. If it
   stops part-way ("Herd round repair stopped"), the rounds it already applied are kept:
   fix the cause and run it again to continue.
4. For a round reported `not_due=True`, repeat steps 1 to 3 on or after its due date,
   before the crew works it.

Name the farm with `--farm-id` (repeatable). Use `--all-farms` only when the owner of
every farm on the database has agreed.

### Bought males released into Foundation, and goats stranded in Quarantine

From this release the day-45 quarantine release moves a bought male to `MALE_KIDS` and a
bought female to `FOUNDATION` (UI decision 7), and the release duty of a male batch names
Male kids. Migration `c2e4a6b8d0f1` re-titles the still-pending release duties of male
batches; it moves no animal. Two read-only queries list the animals the owner moves by
hand after the rollout (`docker compose ... exec db psql ...`, or any read-only session):

1. **Bought males the old release put among the doelings.** One may be a planned
   breeding buck, so nothing moves them automatically. The owner moves each one on its
   profile: to Male kids (the new manual `FOUNDATION -> MALE_KIDS` move) for fattening, or
   to Breeding once it meets the sire gate (12 months, 25 kg).

   ```sql
   SELECT a.farm_id, a.id, a.tag_number, a.purchase_batch_id, a.purchase_date
   FROM animals a
   WHERE a.status = 'ACTIVE' AND a.sex = 'M' AND a.current_bucket = 'FOUNDATION'
     AND a.purchase_batch_id IS NOT NULL
   ORDER BY a.farm_id, a.purchase_batch_id, a.tag_number;
   ```

   From this release no male newly enters `FOUNDATION` (the server refuses it on import,
   on a hand move and on a history override), but the males already there stay until they
   are moved, so `ck_animals_bucket_sex` does not take `FOUNDATION` yet. Drop the
   `a.purchase_batch_id IS NOT NULL` line to list every male still there, imports
   included; when it returns no rows on every farm, a later revision can add
   `FOUNDATION` to the constraint.

2. **Goats the old Add animal dialog stranded in Quarantine.** A historical import owns
   no purchase batch, so no protocol or release duty runs for it; a born-on-farm import
   defaulted there. The right pen cannot be inferred, so the owner moves each one on its
   profile: males to Male kids; adult does, and any doe that may be pregnant, to
   Foundation; Female kids only for a weaned doeling (the new manual
   `QUARANTINE -> MALE_KIDS` / `QUARANTINE -> FEMALE_KIDS` moves serve only animals with
   no batch). Female kids is the growing doelings' pen: its ration is not a pregnant or
   nursing doe's, and its acidifier check assumes nobody there is pregnant. A doe known
   to be in kid is recorded from Breeding › Record a pregnancy once she is in Foundation,
   which moves her to her pregnancy pen.

   ```sql
   SELECT farm_id, id, tag_number, sex, source
   FROM animals
   WHERE status = 'ACTIVE' AND current_bucket = 'QUARANTINE' AND purchase_batch_id IS NULL
   ORDER BY farm_id, tag_number;
   ```

   A kid born in quarantine to a bought doe is listed too: leave it, it leaves with her
   batch's release (the move is refused while that release is pending). Goats an earlier
   onboarding pushed through "New purchase"
   as one-head batches dated in the past are listed by
   `SELECT id, farm_id, date, created_at FROM purchase_batches WHERE count = 1 AND
   created_at::date - date > 45;`. No clean repair exists for them yet (a batch void is
   planned); while the farm's data is still pre-production, re-create them through "Already
   on the farm – bought earlier".

### Batches in quarantine with no release duty

A purchase batch's goats leave quarantine only through the batch's day-45 release duty
(an owner's history override works only while none of the batch's protocol duties has
been worked). A goat in quarantine whose batch has no pending release can therefore
neither be moved out, nor recorded pregnant, nor kid there in the app. Normal use cannot
produce this: every new batch gets its release, and the release cannot be skipped while
goats remain in quarantine. Legacy data, or a release closed by hand in the database,
can. Before go-live, list such batches with this read-only query
(`docker compose ... exec db psql ...`, or any read-only session):

```sql
SELECT a.farm_id, a.purchase_batch_id, count(*) AS goats_in_quarantine,
       string_agg(a.tag_number, ', ' ORDER BY a.tag_number) AS tags
FROM animals a
WHERE a.status = 'ACTIVE' AND a.current_bucket = 'QUARANTINE'
  AND a.purchase_batch_id IS NOT NULL
  AND NOT EXISTS (
    SELECT 1 FROM tasks t
    WHERE t.farm_id = a.farm_id AND t.purchase_batch_id = a.purchase_batch_id
      AND t.category = 'BUCKET_MOVE' AND t.auto_generated AND t.status = 'PENDING'
  )
GROUP BY a.farm_id, a.purchase_batch_id
ORDER BY a.farm_id, a.purchase_batch_id;
```

It should return no rows. Give any it lists to the farm owner, batch by batch with its
tags: there is no in-app repair for them yet, so each needs a data fix agreed with the
owner before the farm relies on those goats' records. Kids born in quarantine to such a
batch's does are stuck with them, though the query does not list them (they carry no
batch of their own).

### Recurring cleaning duties waiting on verification

From this release a recurring duty's next occurrence is created when an occurrence is
first completed or skipped, for every category (duties-01). A recurring `CLEANING`
duty used to get its next occurrence only when a supervisor verified the previous one,
dated from the verification day, so a series whose latest occurrence still awaits
verification has no pending duty: the cleaner's board shows nothing for it. Migration
`d6a8c0e2f4b7` gives each such series (latest occurrence `DONE` in `CLEANING`, linked to
no animal or to an active one) one pending occurrence, due `recur_days` after the farm
day the work was done but never before the farm's today, so the rollout sends no burst
of overdue SMS. Cleanings already missed are not recreated. Its downgrade deliberately
leaves these occurrences in place: the previous release treats them as the series' live
occurrence.

Rehearse on a restored copy before the rollout and record the count (any read-only
session); the upgrade inserts this many rows:

```sql
WITH farm_zone AS (
    SELECT f.id AS farm_id,
           COALESCE((SELECT z.name FROM pg_timezone_names z WHERE z.name = f.timezone LIMIT 1),
                    'Asia/Kolkata') AS tz
    FROM farms f
),
latest AS (
    SELECT DISTINCT ON (t.farm_id, t.recurring_series_id) t.*
    FROM tasks t
    WHERE t.recurring_series_id IS NOT NULL
    ORDER BY t.farm_id, t.recurring_series_id, t.due_date DESC, t.id DESC
)
SELECT count(*)
FROM latest l
JOIN farm_zone z ON z.farm_id = l.farm_id
LEFT JOIN farm_memberships m ON m.farm_id = l.farm_id AND m.user_id = l.assigned_user_id
WHERE l.status = 'DONE' AND l.category = 'CLEANING' AND l.completed_at IS NOT NULL
  AND l.recur_days BETWEEN 1 AND 3650
  AND (l.animal_id IS NULL OR EXISTS (
        SELECT 1 FROM animals a
        WHERE a.id = l.animal_id AND a.farm_id = l.farm_id AND a.status = 'ACTIVE'))
  AND (l.assigned_user_id IS NULL OR COALESCE(l.assigned_role_id, m.role_id) IS NOT NULL)
  AND GREATEST(l.due_date, ((l.completed_at AT TIME ZONE 'UTC') AT TIME ZONE z.tz)::date)
      <= DATE '9999-12-31' - l.recur_days;
```

In the same session, count the recurring series that no completion can continue. Only the
latest occurrence of a series continues it (duties-01): when a later occurrence is already
closed (`DONE`, `VERIFIED` or `SKIPPED`), completing or skipping an earlier pending one
adds no next occurrence. A series whose latest pending occurrence has a later closed one
and no later pending one therefore stops after that pending occurrence, with no notice.
The query is read-only and changes nothing; expect 0, and share any other count with the
owner, who re-creates each such duty as a new repeating duty:

```sql
WITH latest_pending AS (
    SELECT DISTINCT ON (t.farm_id, t.recurring_series_id)
           t.farm_id, t.recurring_series_id, t.due_date
    FROM tasks t
    WHERE t.recurring_series_id IS NOT NULL AND t.recur_days IS NOT NULL
      AND t.status = 'PENDING'
    ORDER BY t.farm_id, t.recurring_series_id, t.due_date DESC, t.id DESC
)
SELECT count(*)
FROM latest_pending p
WHERE EXISTS (
        SELECT 1 FROM tasks c
        WHERE c.farm_id = p.farm_id AND c.recurring_series_id = p.recurring_series_id
          AND c.due_date > p.due_date AND c.status IN ('DONE', 'VERIFIED', 'SKIPPED'))
  AND NOT EXISTS (
        SELECT 1 FROM tasks n
        WHERE n.farm_id = p.farm_id AND n.recurring_series_id = p.recurring_series_id
          AND n.due_date > p.due_date AND n.status = 'PENDING');
```

### Duties nobody could see (duties-03)

Before this release anyone holding "Create & assign duties" (`tasks.create`) without the
team roster, the Farm Manager above all, could create a duty with no role and no worker.
Such a duty is visible to the owner only: it vanished from its creator's board and reached
no tablet. From this release `POST /api/tasks` refuses it (400) for everyone but the owner,
and the New-duty dialog lists the roles and workers (`GET /api/tasks/assignees`) for every
duty creator. Migration `e4b6d8f0a2c5` hands each such duty back to the person who created
it, as a personal duty in their current role: a manual duty still `PENDING`, with no role
and no worker, created by someone other than the farm's owner whose account is not deleted
and who still holds an active membership on that farm in a live role that can see and
complete duties. The owner's own to-dos stay the owner's. A hidden duty whose creator has
left, lost their role or cannot complete duties stays with the owner; the migration log
lists each one (`duties-03: review task id=…`) so the owner can reassign or close it. The
downgrade leaves the handed-back duties with their creators: the previous release shows
them to the creator and the owner as ordinary personal duties.

The same migration grants "See the whole team's duties" (`tasks.view_all`) to every live
Farm Manager role that holds "View assigned duties" (`tasks.view`); see
[Authentication](authentication.md#permissions).

Rehearse on a restored copy before the rollout, record the count (any read-only session)
and share it with the owner; the upgrade hands back this many duties:

```sql
SELECT count(*)
FROM tasks t, farms f, farm_memberships m, users u, roles r
WHERE t.status = 'PENDING' AND t.auto_generated IS FALSE
  AND t.assigned_role_id IS NULL AND t.assigned_user_id IS NULL
  AND t.created_by_id IS NOT NULL AND f.id = t.farm_id
  AND t.created_by_id <> f.owner_id
  AND m.farm_id = t.farm_id AND m.user_id = t.created_by_id AND m.is_active IS TRUE
  AND u.id = t.created_by_id AND u.deleted_at IS NULL
  AND r.id = m.role_id AND r.farm_id = t.farm_id AND r.deleted_at IS NULL
  AND r.permissions @> CAST('["tasks.view"]' AS jsonb)
  AND r.permissions @> CAST('["tasks.complete"]' AS jsonb);
```

### Feed-stock alerts turned off by the upgrade

After upgrading, open Feeding › Inventory: any ingredient you still buy that shows No alerts
needs an alert level. The upgrade turned alerts off for ingredients with no stock and no
priced purchase on record, including deliveries received without a price. The migration
log names them, one line per farm (`feeding-05: farm_id=…: alerts turned off …`).

### Animal Mover and Veterinarian roles (duties-fu-02)

Migration `d7f9b1c3e5a8` gives each Animal Mover and Veterinarian role that still shows
an older preset description the current one, which names the monthly weighing round and
the quarantine protocol, where the role still holds the permissions those duties need; a
description the owner wrote is kept, and no permission changes. Two things for the owner to review on the Team page afterwards; the migration
log names each role concerned (`duties-fu-02: farm … role …`):

- A customised Mover that also feeds now records weights too (it holds Record dispensing,
  `feeding.manage`, and since duties-08 Record weights): remove Record weights from it, or
  move weighing to the Manager, so the person who hands out feed does not also set the
  weights the rations are sized from (UI decision 5).
- A delegated team admin manages Movers only if their role holds Record weights
  (`animals.weight`), and Vets only if it holds View purchase batches & quarantine
  (`purchases.view`); otherwise the Team page hides those controls and the API returns
  "You can only manage workers and roles within your own permissions." The owner can
  still manage them.

### Farm Manager loses Plan and Money (ui-bug-01)

Revisions `a4c6e8f0b2d5` (the `role_preset_changes` table) and `b5d7f9a1c3e6` (the data)
take Plan (`simulation.view`) and Money (`finance.view`) off every live Farm Manager role
still at the bundle an unedited farm holds, rewrite the app's own Farm Manager texts to
true ones and drop "parlour" from the Accountant text. After the upgrade the farm owner
sees one notice per trimmed Farm Manager on the Team page, with Keep as is and Give back.
Review the migration log (`ui-bug-01: …`): every customised Farm Manager (its permissions
were left as they are), and every delegated team admin that can now edit the Farm
Manager role.

Before rollout, rehearse on a restored copy and share two counts with the owner: the Farm
Managers the upgrade will trim (this read-only query), and the customised ones, which are
the live Farm Managers at neither this bundle nor the same bundle without `finance.view`
and `simulation.view` (the upgrade log lists those too):

```sql
SELECT count(*) FROM roles
WHERE code = 'MANAGER' AND deleted_at IS NULL
  AND (permissions - 'milk.view' - 'milk.manage' - 'milk.quality')
      @> '["dashboard.view","animals.view","animals.create","animals.move","animals.weight","animals.status","buckets.view","breeding.view","breeding.manage","kidding.view","kidding.manage","health.view","health.manage","purchases.view","purchases.manage","feeding.view","feeding.manage","feeding.rations","tasks.view","tasks.view_all","tasks.create","tasks.complete","tasks.verify","finance.view","simulation.view","reports.view"]'::jsonb
  AND (permissions - 'milk.view' - 'milk.manage' - 'milk.quality')
      <@ '["dashboard.view","animals.view","animals.create","animals.move","animals.weight","animals.status","buckets.view","breeding.view","breeding.manage","kidding.view","kidding.manage","health.view","health.manage","purchases.view","purchases.manage","feeding.view","feeding.manage","feeding.rations","tasks.view","tasks.view_all","tasks.create","tasks.complete","tasks.verify","finance.view","simulation.view","reports.view"]'::jsonb;
```

After every API and worker container runs the new image, recount the old-bundle Farm
Managers that have no `b5d7f9a1c3e6` record and that the owner did not give Plan and
Money back to. A container still on the old image can seed a farm in the rollout window:

```sql
SELECT count(*) FROM roles AS r
WHERE r.code = 'MANAGER' AND r.deleted_at IS NULL
  AND (r.permissions - 'milk.view' - 'milk.manage' - 'milk.quality')
      @> '["dashboard.view","animals.view","animals.create","animals.move","animals.weight","animals.status","buckets.view","breeding.view","breeding.manage","kidding.view","kidding.manage","health.view","health.manage","purchases.view","purchases.manage","feeding.view","feeding.manage","feeding.rations","tasks.view","tasks.view_all","tasks.create","tasks.complete","tasks.verify","finance.view","simulation.view","reports.view"]'::jsonb
  AND (r.permissions - 'milk.view' - 'milk.manage' - 'milk.quality')
      <@ '["dashboard.view","animals.view","animals.create","animals.move","animals.weight","animals.status","buckets.view","breeding.view","breeding.manage","kidding.view","kidding.manage","health.view","health.manage","purchases.view","purchases.manage","feeding.view","feeding.manage","feeding.rations","tasks.view","tasks.view_all","tasks.create","tasks.complete","tasks.verify","finance.view","simulation.view","reports.view"]'::jsonb
  AND NOT EXISTS (
      SELECT 1 FROM role_preset_changes AS c
      WHERE c.farm_id = r.farm_id AND c.role_id = r.id AND c.migration = 'b5d7f9a1c3e6')
  AND COALESCE((
      SELECT e.targets ->> 'outcome' FROM security_events AS e
      WHERE e.event = 'team.role.change_notice_settled'
        AND e.targets @> jsonb_build_object(
            'farm_id', r.farm_id, 'role_id', r.id, 'migration', 'b5d7f9a1c3e6')
      ORDER BY e.id DESC LIMIT 1), '') <> 'given_back';
```

If it is not zero, run `alembic downgrade a4c6e8f0b2d5 && alembic upgrade head` with
writers quiesced. That is safe: the owner's Give back answers are honoured, every other
answered Farm Manager is at the new bundle or is asked again, and unanswered notices are
reopened.

Rollback order: quiesce writers, repin the previous API and worker images, and only then
run `alembic downgrade` to the target revision. The API from this release reads
`role_preset_changes` (the Team page, role saves and the notice), so it answers 500 on
those routes once `a4c6e8f0b2d5` is downgraded. The downgrade gives Plan and Money back
only to Farm Managers whose notice was never answered; it logs one line per role with its
reason, and a warning for each Farm Manager at the new bundle with no `b5d7f9a1c3e6`
record (seeded by this release, or trimmed by hand before it), which keeps the new
bundle.

### Tablet PIN sessions last one shift (security-07)

The API now issues a tablet PIN refresh session for one shift, 12 hours after its last
refresh (`GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS`, default `43200`, at least `900`, never
longer than the refresh TTL; the production compose forwards it). Password sessions keep
14 days. Data revision `c6e8a0b2d4f7` caps every live PIN session issued before the
upgrade at 12 hours from the upgrade, so a tablet whose End shift never reached the server
cannot keep that worker's session for the rest of the old 14 days. A worker whose tablet
sits unused for 12 hours enters the PIN again; tablets in use are not affected, because
each refresh renews the shift. The downgrade changes nothing; the previous API issues
14-day PIN sessions again from each session's next refresh.

### Deactivating a worker ends their tablet sessions (security-13)

Deactivating a farm membership now also revokes that membership's tablet PIN sessions, so
a later reactivation does not sign an old (perhaps stolen) tablet back in. Data revision
`d0e2f4a6b8c1` revokes the PIN sessions still held by memberships that were deactivated
before the upgrade; nothing else changes. When such a worker is reactivated they enter
their PIN again on the tablet. The downgrade changes nothing: un-revoking those sessions
would reopen the hole, and the previous API simply finds them revoked.

### Set each shared tablet up once more (security-02)

Revision `e7b9d1f3a5c8` adds `tablet_devices`. A tablet set up from now on is enrolled: it
keeps its own worker-roster budget, so nobody elsewhere can empty its name list by using
up the farm's anonymous budget, and PIN sign-in on it has budgets of its own too
(tab-fu-01), so nobody elsewhere can lock its workers out with wrong PINs either. Tablets
pinned before the upgrade are not enrolled (nothing is backfilled) and keep today's
anonymous path, now with the saved name list as a fallback; on them both can still
happen. Enrol each one once: on the tablet, tap "Manager: set this tablet up for another
farm" below the names, sign in as the owner or a team manager, and choose the same farm
again. The Team page's "Worker tablets" card then lists it. The new knobs
`GOATFARM_WORKER_ROSTER_DEVICE_MAX_ATTEMPTS` (default `120`) and
`GOATFARM_TABLET_DEVICE_TTL_SECONDS` (default one year) are forwarded by both compose
files; the cookie name upgrades to `__Host-herdly_tablet` in production on its own. The
downgrade drops the table (the number of rows is logged): every tablet takes the anonymous
path again and must be set up again after a re-upgrade.

### Edge image settings and older backend images (ops-02)

`docker-compose.production.yml` requires `GOATFARM_EDGE_IMAGE_REPOSITORY` and
`GOATFARM_EDGE_IMAGE_DIGEST`, and the env-file template above sets both, but until this
release the backend image's `config-guard` did not recognise the two names. It stopped
with `unknown GOATFARM_* environment variable(s): GOATFARM_EDGE_IMAGE_DIGEST,
GOATFARM_EDGE_IMAGE_REPOSITORY`, so the migration never ran and no service started. This
release's backend image accepts them. Nothing else changes: there is no migration or data
change, and the env file stays exactly as the template shows.

The guard runs inside the backend image, so a rollout or rollback that still uses an older
backend digest is refused the same way. For that rollout only, move the two lines out of
the env file and export them, with the edge digest of the release you are deploying, in
the shell that runs every `docker compose` command of the rollout (`config`,
`run ... config-guard`, `pull` and `up`):

```bash
export GOATFARM_EDGE_IMAGE_REPOSITORY=ghcr.io/<owner>/goatfarm-edge
export GOATFARM_EDGE_IMAGE_DIGEST=sha256:<published-edge-manifest-digest>
```

Compose takes shell values before the env file, so the edge still runs its pinned image,
and the older guard checks only the names written in the file. Deleting the two lines
without exporting them makes Compose refuse to start instead (`set the edge registry
repository`). Once the backend runs this release or a later one, put the two lines back
in the env file and `unset GOATFARM_EDGE_IMAGE_REPOSITORY GOATFARM_EDGE_IMAGE_DIGEST`:
a value left in the shell would keep overriding the file's digest at the next rollout.

### The production edge starts again (ops-03)

Until this release nginx refused the production edge configuration. The auth-flood
`map` entry in `docker/edge-proxy.production.conf.template` was a regular expression with
spaces in it and no quotes, so nginx stopped with `invalid number of the map parameters
in /etc/nginx/conf.d/default.conf:7`. The edge restarted in a loop, and the TLS
terminator answered 502 to every phone, tablet and browser. The expression is now quoted
and matches exactly as before: `/api/auth` requests are still limited per client, keyed
on the rightmost `X-Forwarded-For` address.

The template reaches the edge from this checkout through Compose `configs`, so the edge
image and its digest do not change. The edge reads the template only when its container
starts, and `up -d` can keep the existing container when only the template's contents
change, so after updating the checkout and running the rollout above, recreate the edge
once:

```bash
docker compose --env-file /secure/goatfarm.production.env \
  -f docker-compose.production.yml up -d --no-deps --force-recreate edge
```

CI now renders both edge templates with the entrypoint and runs `nginx -t` on them in the
built edge image, then starts the production edge to check its health check and the
`/api/auth` flood limit.

### Database logins get their grants from every migration (ops-01)

From this release the `migrate` job grants the runtime database logins what every
migration's tables need, and the API and the screening worker check their own login
before they start (see [Database roles and privileges](#database-roles-and-privileges)).
Before the rollout:

1. Add `GOATFARM_DB_API_ROLE` and `GOATFARM_DB_WORKER_ROLE` to the production env file:
   the role names of the existing API and worker logins (normally the user names in
   `GOATFARM_DATABASE_URL` and `GOATFARM_WORKER_DATABASE_URL`). Add
   `GOATFARM_DB_BACKUP_ROLE` too once a backup login exists. Compose refuses to start
   without the first two (`set the API database role name (ops/db/provision_roles.sql)`),
   and the migration refuses a name that is the migration login itself or does not exist.
   The three names must differ: a deployment whose worker still signs in as the API login
   creates a separate worker login first (`ops/db/provision_roles.sql` creates only the
   logins that are missing) and points `GOATFARM_WORKER_DATABASE_URL` at it.
2. The migration login must own every table, because only an owner can grant on it. A
   database restored with the earlier runbook by another login belongs to that login,
   and the migrate job then stops with `Runtime role grants failed, so the whole
   migration was rolled back` and the `REASSIGN OWNED` remedy. Fix it once, as a
   superuser connected to the application database (`REASSIGN OWNED BY <restore login>
   TO <migration login>;`), then run the rollout again.
3. Run the rollout. Its `migrate` job grants whatever the old one-shot GRANTs missed (the
   tables later releases added, the worker's screening tables) and logs one line, for
   example `Runtime role grants: api goatfarm_api +6, worker goatfarm_worker +12`.
   Nothing is revoked: privileges granted by hand beyond these stay.
4. Optionally create the backup login (re-run `ops/db/provision_roles.sql`; it keeps
   logins and a database that already exist) and switch `/etc/goatfarm/backup.env` to
   it.

If the API or the worker refuses to start after the rollout, its log names each missing
table and privilege; re-run the migration job with the named role variable set.
Restores now drop the GRANTs saved in a dump; the post-restore migration grants the
runtime logins again ([Backup and recovery](backup-recovery.md#migrate-and-verify-the-restored-database)).

### Nightly backups keep running (ops-04)

Until this release a production backup needed a recovery inventory at most 26 hours old,
and nothing refreshed it. From the second or third night every run stopped before
`pg_dump` with `recovery inventory is older than the 26-hour limit`, so no new database
copy was made at all. The backup unit now rebuilds the inventory before every run, and
an inventory problem never skips the dump: the run publishes a database-only set and
fails with status 4 instead. This is a backup-host change only; the containers, the
database and the API contract are untouched. On the backup host:

1. Write `/etc/goatfarm/recovery-inventory.toml` from
   [`ops/recovery-inventory.example.toml`](../ops/recovery-inventory.example.toml)
   (owner root, group `goatfarm-backup`, mode `0640`). A farm without photo screening
   sets `configured = false`; otherwise name the versioned screening bucket and add its
   read-only credential to `/etc/goatfarm/backup.env` ([Operations
   baseline](../ops/README.md#the-recovery-inventory-rebuilt-before-every-backup)).
2. Delete `GOATFARM_RECOVERY_INVENTORY_FILE` from `/etc/goatfarm/backup.env`: the unit
   sets it now, and a value left in the file would override the unit's.
3. Install the updated `ops/systemd/goatfarm-backup.service`, run
   `sudo systemctl daemon-reload`, then `sudo systemctl start goatfarm-backup.service`
   and check it succeeds (`systemctl status goatfarm-backup.service`). Status 4 means a
   database-only set was published; its `DATABASE-ONLY BACKUP` line in the journal names
   what to fix ([Database-only backups](backup-recovery.md#database-only-backups)).

A production restore of a database-only (`-dbonly`) archive needs
`GOATFARM_RESTORE_ALLOW_DATABASE_ONLY=true` on that restore command.

### A week of saves no longer blocks an account (platform-01)

Until this release the replay records behind every protected save (weights, sales and
deaths, kiddings, health and vaccination records, feed and money entries, duty
completions) doubled as a quota: past 1,000 of them in seven days, every further save by
that account on that farm was refused for up to a week. One weighing round of a
1,000-goat herd reached it. Saves are now refused only past 2,000 in an hour by one
account on one farm, or 50,000 still kept for replay, and those refusals are `429` with
`Retry-After`: the web app keeps the entry and says how many minutes to wait, and the
tablet keeps the duty pending and sends it after the wait. An account blocked before the
upgrade can save again as soon as it is deployed. See [Idempotency retention and write
limits](configuration.md#idempotency-retention-and-write-limits).

1. Delete any `GOATFARM_IDEMPOTENCY_MAX_OPEN_RECORDS_PER_ACTOR=1000` line copied from an
   older `backend/.env.example`: the API now **refuses to boot** when that value is below
   `GOATFARM_IDEMPOTENCY_MAX_CLAIMS_PER_ACTOR_PER_WINDOW` (2,000), naming both. The
   production compose file now forwards every `GOATFARM_IDEMPOTENCY_*` setting, so a line
   in the env file reaches the API where it was ignored before.
2. Do not shorten `GOATFARM_IDEMPOTENCY_RETENTION_HOURS` below the tablet's 72-hour
   re-send horizon (the default is 168).
3. Revision `f6b8d0a2c4e9` builds the index `ix_idempotency_records_actor_created`; there
   is no data change. It builds inside the migration's transaction, so it commits or rolls
   back with the release and its runtime-role grants (ops-01). While it builds, saves to
   the API that is still running wait instead of failing: about 12 ms for 30,000 replay
   records (a week of a large farm's saves), half a second for a million. The downgrade
   drops the index and the previous API goes back to its weekly quota.

The purge of expired records now runs every 10 minutes with up to 20 batches (60,000 rows
an hour, was 5,000). Watch `goatfarm_idempotency_purge_backlog` (expired records left
after the latest purge tick) and `goatfarm_idempotency_throttle_rejections_total`.

### Photo screening keeps every uploaded photo (screening-01)

This matters only where photo screening is switched on (`GOATFARM_SCREENING_ENABLED=true`).
Until this release, a photo the worker had not stored within 75 minutes of its upload
form being issued (because the farm's daily AI call budget was spent, or the worker was
behind) was marked Skipped "presigned upload never arrived (URL expired)", and its bytes
were deleted from storage, so those goats were never screened. The worker now stores and
sanitizes every uploaded photo first, whatever the budget, and a photo with no screening
result yet when the budget runs out waits as Pending until the farm's next local
midnight ([Capture policy and call budget](screening.md#capture-policy-and-call-budget)).
There is no database migration and the API contract is unchanged.

1. Run the read-only `backend/scripts/report_screening_never_arrived.sql` (its header
   says how) and go through it with the owner. Every pen it lists for a recent date may
   hold goats that were never screened: photograph those pens again. The lost photos
   cannot be recovered from the database; if the bucket keeps a replica, their raw keys
   may be restorable by hand.
2. If the bucket has a lifecycle rule on the raw prefix (`GOATFARM_SCREENING_S3_PREFIX`,
   `raw/` by default), make it longer than the longest worker outage you expect. The
   post-expiry cleanup now waits for the worker to store each photo, so a lifecycle rule
   that runs first deletes photos before they are screened.
3. A farm that reaches its budget most days should raise
   `GOATFARM_SCREENING_DAILY_CALL_BUDGET_PER_FARM` (sizing in the section linked above)
   and restart the worker, or its waiting photos build up to the 250 in-flight limit.

After the upgrade a photo held back by the budget shows Pending (it showed Error
before); one interrupted part-way still shows Error "Daily screening call budget
reached; unfinished screening waits for the next local day" and resumes as before.
Uploading the same photo again while it waits does not lose it: the new copy shows
Skipped "duplicate: identical bytes are waiting to be screened for this farm", and the
first copy is screened once the farm's budget reopens at its next local midnight. A
photo whose earlier copy ended Skipped without any result (for example "object bytes
changed after normalized content was claimed") is now screened when it is uploaded
again; before, every later upload of it was refused as "already screened". The worker's
cycle log line now carries `budget_deferred=`, and each photo that ends unscreened logs
`code=UPLOAD_NEVER_ARRIVED` or `code=PHOTO_REMOVED_BEFORE_SCREENING` with its image id.

### Tablets pick up every release (duties-12)

Until this release a tablet kept its offline sign-in page (`/worker/login`) and its
saved-shift page (`/worker/offline`) from the day it was set up, unless that very page
was reloaded with signal. A browser reinstalls a service worker only when its script URL
or bytes change, and `sw.js` is the same file in every release, so a release refreshed
only the page being opened, which on a tablet is the board. Offline and Telugu fixes never
reached those two pages, and after two releases that changed the Telugu text they could
open offline on the "Language could not load" screen. The worker pages now register the
service worker as `/sw.js?build=<build id>`, the id each page also carries in its
`herdly-build` meta tag, so every release installs a fresh worker that saves that
release's copy of every worker page ([Worker tablet app](field-workflows.md#worker-tablet-app)).

- Nothing to run: there is no migration and no API change. A tablet updates the first
  time a worker page loads with signal after the rollout (opening the app from the home
  screen, or reloading it). Until then, and while it has no signal, it keeps working
  offline on its previous pages.
- Every release from now on has each tablet download the three worker pages again, with
  their scripts and that release's Telugu text.
- Only the service worker's page cache is replaced. Unsent duties and receipts, a pending
  End shift, the pinned farm and the saved name list stay on the tablet.
- Keep the `no-store` header for `/sw.js` in `next.config.ts`: it covers the versioned
  URL too. Anything in front of the edge must pass `/sw.js?build=...` through with its
  query string and must not cache it.
- To see which build a server is handing out, compare this before and after the rollout:

  ```bash
  curl -fsS http://127.0.0.1:3000/worker/login | grep -o '<meta[^>]*herdly-build[^>]*>'
  ```

CI checks every build: its end-to-end run loads `/worker/login` from the production build
in Chromium and WebKit and requires the registered service worker to be `/sw.js?build=`
with that page's own `herdly-build` id, served with `Cache-Control: no-store`, and every
offline worker page cached from the same build. The phone and tablet device runs check
the registered worker as well.

### Tablet work is dated when it was done (duties-02)

The worker tablet now sends, with each Done or Skip, the moment the worker tapped it or
recorded it as an offline draft (`performed_at` on `POST /api/tasks/{id}/complete`, which
takes an optional body, and on `/skip`). The server dates the work by it within its
bounds ([Worker tablet app](field-workflows.md#worker-tablet-app)), so `completed_at`
and `skipped_at` now mean when the work was done (bounded), not when the server heard
about it. The time a saved action reached the server stays in the idempotency records
and the request log.

- Nothing to run: there is no migration, and the API change is additive.
- The API must be up before any tablet loads the new web app. An older API refuses a
  Skip that carries the time (422, its body is strict) and the tablet keeps that Skip as
  "Needs checking"; it ignores the time on a Done and dates it on arrival. The rollout
  above already starts the new backend first (the frontend waits for a healthy
  backend). On a rollback, roll the frontend back together with or before the backend.
- Actions a tablet saved before the upgrade carry no time: they are dated when they
  arrive, as before, and their replays still match the results their first attempts
  committed (the request fingerprint without a time is unchanged).
- A tablet clock more than 5 minutes fast, or an action saved more than 7 days earlier,
  is dated on arrival. A clock running slow can date work early by its error, but never
  before a scheduled duty's due date. Set each tablet's date and time to automatic.

### A slow sign-in renewal no longer signs everyone out (security-12)

Until this release, a refresh of the sign-in that took more than 10 seconds (a weak 4G
signal at the farm, a cell handover) was abandoned by the web app. When the server had
already rotated the refresh cookie, the browser dropped the new one, and the next refresh
presented the used cookie after the server's 3-second grace: the server revoked the whole
session as stolen (`auth.refresh.family_revoked`, an alertable event), every open tab was
signed out, and the tablet lost the worker's offline duty list. Now the web app keeps a
slow refresh running for up to 20 seconds under its auth-cookie lock, sends one that was
never answered once more at once, and the API hands a just-rotated cookie's unused
successor back for 30 seconds ([Authentication](authentication.md#access-and-refresh-sessions)).

- Nothing to run: there is no migration and no API contract change. Deploy in either
  order: the new web app with an older API is no worse than before, and an older web app
  only gains from the wider grace.
- `GOATFARM_REFRESH_REUSE_GRACE_SECONDS` now defaults to `30` (was `3`; `30` is its
  maximum). The production compose files do not forward it, so the API uses the default.
  A `backend/.env` copied from an older `backend/.env.example` pins it at `3` for an API
  started from a checkout: delete that line or set it to `30`.
- The trade-off: a stolen refresh cookie replayed within 30 seconds of a legitimate
  rotation, before the browser uses the new cookie, now receives the same new cookie
  instead of revoking the session (the window was 3 seconds). A replay after the browser
  used the new cookie, or after 30 seconds, still revokes the whole session and raises
  the alert.
- A refresh can hold the browser's auth-cookie lock for about 30 seconds on a dead link
  (it was 10). A sign-in, sign-out (End shift) or refresh asked for meanwhile, in the same
  tab or another tab of the same browser, waits for it within its 62-second wait, and its
  own time limit (15 seconds for a sign-out) starts only once it holds the lock. So the
  server hears an End shift made during a slow renewal up to about 20 seconds late (30 if
  the renewal was being sent again). On a dead link the next worker's PIN sign-in waits
  for the renewal, the End shift's sign-out and the PIN pad's own retry of it: up to about
  35 seconds after the PIN is entered on the tablet (about 20 seconds in the previous
  release), and up to about 55 seconds when the renewal was running in another tab of the
  same browser; with still more sign-ins or sign-outs queued from other tabs it can run
  out of its 62-second wait, and the PIN pad then shows its "Too many attempts" message
  although the PIN can be entered again once the queue clears. On a slow but working link
  it waits only for the renewal's answer and a round trip or two. A sign-out also ends a
  sign-in that another tab of the same browser started before it and finished after it.

### Quarantine duties left open by an owner's correction (health-09)

The owner's history correction (`history_override` on `POST /api/animals/{id}/move`)
may take a bought goat out of `QUARANTINE` while its batch's protocol is untouched. Until
this release the batch's duties then stayed pending with no way to close them (a linked
dose reaches only the batch's goats in quarantine, a batch duty could not be skipped while
the batch had any goat in the herd, and the release needs every duty done): overdue on the
board and the dashboard until the goat left the farm. The same happened when the last goat
still in quarantine died or was sold after another had been taken out. From this release
the app closes a batch's pending duties as soon as none of its goats is left in quarantine
(system-skipped, "No batch animals remain in quarantine (owner history correction)"), and
the owner's correction that puts a goat back reopens them while nothing had been worked
(see [Domain model](domain.md)). There is no migration and no API contract change.

Batches stranded before the upgrade are closed by a one-off script, once, after the
rollout. It records exactly what the app now records at a correction or departure, and
nothing else: no goat moves and no dose is written.

1. Run the dry-run for the farm. It writes nothing (`--verbose` lists, under each batch's
   line, the duties it would close):

   ```bash
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps migrate \
     python scripts/close_stranded_quarantine_protocols.py --farm-id 7 --verbose
   ```

2. Go through it with the farm owner. Each line is one batch with a pending duty and none
   of its goats in quarantine: `closed=` (how many duties it closes),
   `outside_quarantine=` (the batch's goats still in the herd, by ear tag) and `reason=`.
   "... (owner history correction)" means nothing of the protocol had been worked: the
   owner can still put a goat back with the same correction into `QUARANTINE`, which
   reopens the duties. "...; its protocol had started" means some duty had been worked:
   those goats can no longer be put back. `release_kept=True` means kids born in quarantine
   still wait there: the day-45 release stays and is completed on its date, as usual, to
   move them on.
3. With the owner's agreement, record it (one transaction per batch; re-running it is a
   no-op, and a run that stops part-way keeps the batches it already closed):

   ```bash
   docker compose --env-file /secure/goatfarm.production.env \
     -f docker-compose.production.yml run --rm --no-deps migrate \
     python scripts/close_stranded_quarantine_protocols.py --farm-id 7 --apply
   ```

From a checkout the same commands are
`.venv/bin/python scripts/close_stranded_quarantine_protocols.py --farm-id 7 --verbose`
and `... --farm-id 7 --apply`, run from `backend/`.

## Proxy trust

Run exactly one API process (see [Configuration](configuration.md)) behind a
TLS-terminating proxy; set `GOATFARM_TRUSTED_PROXY_HOSTS` to the fixed edge IP plus
every trusted forwarding hop's exact address as observed by the next hop, so Uvicorn can
walk past those hops and rate limiting keys on the real client IP. In the standalone
production Compose topology, the default is the edge IP only; its required host-local
TLS terminator commonly reaches Docker through the app-network gateway (for the example
subnet, `198.18.243.1`), which must be appended explicitly after verifying it in the
edge access log. Startup rejects a hostname (it can never match a peer address, so it
would silently trust nothing) and rejects `*` or any prefix-length-0 network
(always-trust, which makes `X-Forwarded-For` and every per-IP ceiling spoofable). Name
the proxy's addresses, not the range it sits in. Keep the raw edge listener
loopback-only and ensure the outer terminator appends the transport peer to
`X-Forwarded-For`; never expose a path that lets an untrusted network client inject a
trusted hop.

## Frontend and edge routing

The frontend runs as a **Next.js Node server**: dynamic routes, security headers and the
same-origin `/api` rewrite require a runtime. Build `frontend/Dockerfile` with the
internal API destination, for example:

```bash
docker build --build-arg BACKEND_URL=http://backend:8000 \
  -t goatfarm-frontend frontend
```

Place it behind the same public origin as the API — route browser `/api/*` traffic
directly through the edge to the backend. Next's rewrite proxy does not emit
`X-Forwarded-For` (it sets only `x-forwarded-host`), so the API would see the Next container's address for
every client: per-IP authentication limits would then apply to every client as one
shared source, causing deployment-wide throttling. `docker-compose.yml` therefore
exposes a single `edge` (nginx) container on loopback port 3000 by default; the API's
`8000` and the frontend's `3000` remain internal-only. It proxies `/api/` straight to
`backend:8000` and everything else to `frontend:3000`, preserves the browser's `Host`,
appends `X-Forwarded-For`, sets `X-Forwarded-Proto` from the static
`GOATFARM_EDGE_PUBLIC_SCHEME` deployment value (never from a client header), and mirrors
`GOATFARM_MAX_REQUEST_BODY_BYTES` with `client_max_body_size 1m`. The edge holds one
fixed address inside the operator-selectable `GOATFARM_DOCKER_SUBNET` network so
`GOATFARM_TRUSTED_PROXY_HOSTS` can name exactly that one host (`GOATFARM_EDGE_PROXY_IP`)
rather than the bridge range, which would also cover the docker gateway. Compose uses
the same edge-IP interpolation for both the nginx address and backend trust
configuration, and an explicit `GOATFARM_TRUSTED_PROXY_HOSTS` in `.env` still overrides
the trust list — required when an additional outer proxy or load balancer fronts the
edge, whose address must also be trusted or every client keys the per-IP auth ceilings
as one IP. Set `GOATFARM_EDGE_PUBLIC_SCHEME=https` when that outer hop terminates public
TLS: Compose refuses to serve when `production` is configured with its HTTP default.
Keep `GOATFARM_EDGE_BIND_HOST=127.0.0.1` unless a deliberate TLS topology requires
another binding; never expose this raw HTTP listener directly. Outside `production`, the
edge refuses to start (exit 2) if `GOATFARM_EDGE_BIND_HOST` names a non-loopback address
— an isolated, firewalled staging box can opt in explicitly with
`GOATFARM_ALLOW_DEV_PUBLIC_BIND=true`. If the documented default conflicts with a host,
VPN, or cloud route, override the subnet and an address inside it in `.env`; no
Compose-file edit is required — but note that changing the subnet or edge IP of an
**already-created** stack (including upgrading across a release that changed the
defaults, e.g. `172.31.243.0/24` → `198.18.243.0/24`) requires recreating the network:
run `docker compose down` once before `docker compose up -d`, or Compose refuses to
start with an "incorrect ipam config" error. The `frontend` service is only `expose`d,
never published. The browser Content-Security-Policy is a per-request nonce policy
emitted by the frontend's `src/proxy.ts` — a nonce must be minted at the render boundary
so Next.js can stamp it on its own scripts, which neither the Next build nor the edge
can do. The deployment's S3/MinIO origins reach the frontend container as runtime env:
when `GOATFARM_SCREENING_ENABLED=true`, set both `GOATFARM_CSP_CONNECT_ORIGINS` and
`GOATFARM_CSP_IMG_ORIGINS` to the public S3/MinIO origin (space-separated exact HTTPS
origins; loopback HTTP is permitted only for local development). The proxy re-validates
them before they enter `connect-src`/`img-src`, and the edge entrypoint independently
validates the same values at boot, refusing startup if either list is blank, malformed,
or attempts header syntax injection — so a bad deployment value fails loudly before
nginx starts. Do not publish the standalone frontend directly: the edge is the sole
published listener and owns that boot-time validation. Next's server-side rewrite still
uses changeOrigin and sends `Host: backend:8000` for anything it does proxy, so every
Compose `GOATFARM_ALLOWED_HOSTS` override must retain the exact `backend` service name
alongside any public API hostname (for example, `["api.example.com","backend"]`).
Omitting it makes the API health check pass while every request Next forwards is
rejected with `400 Invalid host header`.

## Container hardening

Every service in `docker-compose.yml` runs with `security_opt:
["no-new-privileges:true"]` and `cap_drop: ["ALL"]`, and carries explicit
`mem_limit`/`cpus` values (db 1g/2.0, migrate 1g/1.0, backend 2g/2.0, frontend 1g/1.0,
edge 256m/0.5 — plain `docker compose up` enforces these compose-spec limits, no swarm
needed). Two services then re-add only the capabilities their images require: `db` gets
`CHOWN/DAC_OVERRIDE/FSETID/SETGID/SETUID` (initdb on the fresh volume plus the
root→postgres drop), and `edge` gets `CHOWN/SETGID/SETUID` — the official nginx image's
root master chowns its temp dirs at startup and every worker setgid/setuid(101)s, both
fatally without those capabilities. Dropping all of them crash-loops the edge, the sole
public listener. The edge additionally runs with a read-only root filesystem (its
writable surface is two size-capped tmpfs mounts: `/var/cache/nginx` for body/proxy
buffers, `/var/run` for the pid file), healthchecks a loopback-only `/edge-healthz`
location served by nginx itself (so its status never depends on an upstream being up),
and every service rotates its json-file logs at 10 MB × 3 files. Preserve these settings
when overriding `docker-compose.yml` for a deployment — especially the edge capability
set and `read_only`, which are load-bearing, required for startup and isolation.

## Registry images for local and staging environments

Pushing a `v*` tag runs `.github/workflows/release.yml`: it builds
`ghcr.io/<owner>/goatfarm-backend:vX.Y.Z` and `ghcr.io/<owner>/goatfarm-frontend:vX.Y.Z`
plus the hardened `ghcr.io/<owner>/goatfarm-edge:vX.Y.Z` for `linux/amd64` and
`linux/arm64` (so ARM hosts — including Apple-Silicon machines — pull a native
manifest), gates each architecture on the same fixable-HIGH/CRITICAL Trivy policy as the
security workflow **before publishing anything**, pushes the multi-arch manifests with
SLSA provenance and SPDX SBOM attestations attached via buildx, and creates a GitHub
release carrying the six per-architecture SPDX SBOM files, signed checksums, and
published image digests (tags containing a pre-release suffix such as `-rc1` publish as
GitHub pre-releases). On the deployment host, point Compose at the published tags
instead of local builds (`docker login ghcr.io` first — packages are private by
default):

```yaml
# docker-compose.override.yml (`!reset` needs Compose v2.24+)
services:
  # The name preflight runs from the same immutable backend artifact; do
  # not accidentally leave this one service building local checkout code.
  config-guard:
    build: !reset null
    image: ghcr.io/<owner>/goatfarm-backend:vX.Y.Z
  migrate:
    build: !reset null
    image: ghcr.io/<owner>/goatfarm-backend:vX.Y.Z
  backend:
    build: !reset null
    image: ghcr.io/<owner>/goatfarm-backend:vX.Y.Z
  frontend:
    build: !reset null
    image: ghcr.io/<owner>/goatfarm-frontend:vX.Y.Z
  edge:
    build: !reset null
    image: ghcr.io/<owner>/goatfarm-edge:vX.Y.Z
```

```bash
docker compose pull
docker compose run --rm --no-deps config-guard
docker compose up -d   # migrate still runs first as its own job
curl -fsS http://127.0.0.1:3000/healthz       # edge + frontend alive ("ok")
curl -fsS http://127.0.0.1:3000/readyz        # backend ready (SELECT 1 through the edge)
```

The guard validates the file Compose interpolated: plain `docker compose up` uses
`./.env`, and an operator overriding the stack with `docker compose --env-file other.env
up` should set `GOATFARM_COMPOSE_ENV_FILE=other.env` inside that same file (exactly as
the production template requires) so the preflight checks the env file that actually
drove interpolation.

This published-image override is for the local/development Compose topology; it
intentionally refuses `GOATFARM_ENVIRONMENT=production` because the bundled PostgreSQL
is TLS-off. Use the external-DB production topology above (and pin the same image
digests) for a real deployment.

The smoke `curl`s traverse the full edge path: `/healthz` is the frontend's own no-auth
route handler, `/readyz` still proxies through to the backend's DB-aware readiness
probe. Pin the exact tag in the override file — floating tags make rollbacks and the
one-migration-job protocol above impossible to reason about. Roll back by repinning the
previous tag and re-running the pull, `config-guard`, and `up` sequence above (after
checking the migration notes in [Database migrations](migrations.md) for downgrades,
which are not always reversible).

## Image changes and rollback

The frontend's `BACKEND_URL` is a build-time argument baked into its routes manifest.
Rebuild when the internal backend address or port changes; a runtime environment
override does not change the rewrite destination.

The weekly security workflow scans pinned base-image digests. Refresh the Dockerfile,
Compose and workflow pins together when a fixable high or critical vulnerability
requires an update. Production rollback also requires reviewing [Migration
limits](migrations.md#downgrades); repinning an image alone does not reverse a schema
change.

See [Backup and recovery](backup-recovery.md), [Data retention](data-retention.md),
[Security operations](security-operations.md), and the [Operations
baseline](../ops/README.md) for ongoing maintenance.

### Local PostgreSQL runtime security pins

Development Compose builds `goatfarm-postgres:16-security-20261113` from `docker/postgres/Dockerfile`; the upstream `postgres:16` digest is an input, not the accepted derived runtime. The derived image preserves PostgreSQL 16 and Debian trixie/glibc, installing only reviewed PCRE/OpenSSL/zlib security packages. Their amd64/arm64 filenames, exact versions, sizes and SHA-256 values are committed in `docker/debian-security-packages.json` and verified before installation. The backend similarly applies the PCRE fix. PostgreSQL also rebuilds the checksum-pinned gosu 1.20 source using digest-pinned Go 1.27.4; the helper verifies the toolchain, source archive and locked modules before cross-compiling for amd64/arm64. Builds fail closed if package bytes or metadata differ; unsupported architectures are rejected. Refresh these pins from authenticated Debian indexes alongside image digests, rebuild and scan both architectures.

Security CI builds and scans the same local database Dockerfile and records its SBOM. The 2026-11-13 refresh passed the configured fixable HIGH/CRITICAL gates on both architectures and removed all prior gosu exceptions. The PostgreSQL-only review file currently contains no CVE waivers; its existing 30-day review deadline remains enforced. Raw scans retain unfixed findings, and backend/frontend/edge scans never load this file. The production manifest uses an external PostgreSQL service, whose provider/version/patch policy must be assessed separately. CI's disposable PostgreSQL test service is also distinct from the Compose runtime. These repository changes do not upgrade a running database or its data volumes.
