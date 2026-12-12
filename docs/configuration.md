# Configuration

[Documentation index](README.md) · [Project overview](../README.md)

Settings use the `GOATFARM_` prefix. The backend environment file is read relative to
`backend/`; the root environment file configures Docker Compose. Keep credentials
outside version control. Use the environment templates and settings implementation as
the authoritative list of accepted variables.

| File | Purpose |
| --- | --- |
| [backend/.env.example](../backend/.env.example) | API, worker and migration settings |
| [.env.example](../.env.example) | Local Compose and production interpolation settings |
| [app/core/config.py](../backend/app/core/config.py) | Defaults, validation and secret-file loading |
| [docker-compose.production.yml](../docker-compose.production.yml) | Supported production mounts and service settings |

## Runtime and production safeguards

Common settings include `GOATFARM_DATABASE_URL`, `GOATFARM_DB_SSLMODE` (TLS to the DB;
production requires `verify-full`), JWT TTLs, Argon2 parameters,
`GOATFARM_CORS_ORIGINS`, `GOATFARM_COOKIE_SECURE` (set `true` behind HTTPS),
`GOATFARM_ENVIRONMENT` (`development`/`production`), `GOATFARM_AUTH_RATE_LIMIT_*`
(login/register and per-owner worker-password throttling), `GOATFARM_ALLOWED_HOSTS` (the
API virtual-host allowlist), `GOATFARM_MAX_FARMS_PER_USER`,
`GOATFARM_MAX_TEAM_MEMBERS_PER_FARM`, `GOATFARM_MAX_ROLES_PER_FARM`,
`GOATFARM_MAX_SIMULATION_SCENARIOS_PER_FARM`,
`GOATFARM_MAX_PENDING_MANUAL_TASKS_PER_FARM`, and the `GOATFARM_DB_POOL_*` /
`GOATFARM_DB_STATEMENT_TIMEOUT_MS` pool guards (a request-path backstop only; migrations
use the separate timeout described in [Database migrations](migrations.md)).

## Features the app reads from the server

`GET /api/auth/permissions` returns `capabilities` beside the caller's permissions
(ui-bug-09), so the app hides what this server has switched off instead of offering it
and failing with "try again":

| Capability | From | What the app does with it |
| --- | --- | --- |
| `screening` | `GOATFARM_SCREENING_ENABLED` | Off: no Photo screening menu item, owner-console screening-flags column or screening SMS alert class; a direct visit to `/screening` says it is not set up on this server and sends no screening request |
| `sms` | `GOATFARM_NOTIFICATIONS_ENABLED` with a provider that can send: `console` (development) or `msg91` with `GOATFARM_MSG91_AUTH_KEY` | Off: the Team page hides each worker's SMS settings and shows one line instead |
| `worker_roster` | `GOATFARM_WORKER_ROSTER_ENABLED` | Off: "Set up this tablet" stops before it pins a farm, and a pinned tablet says tablet sign-in is off (the roster answers 404 with `code: FEATURE_DISABLED`) |
| `worker_pin_min_length`, `worker_pin_max_length` | `GOATFARM_WORKER_PIN_MIN_LENGTH` (12 in production) and 12 | The Team page checks a tablet PIN at this length, generates exactly the minimum and states the length under the field |

Until the answer arrives every feature reads as off and the PIN length as 12.

## Database URLs and TLS

Database URLs must use the exact `postgresql+asyncpg://` scheme. Keep TLS configuration
in `GOATFARM_DB_SSLMODE` and (for a private CA) `GOATFARM_DB_SSLROOTCERT_PATH`; a
matching legacy `?sslmode=` URL parameter is accepted and removed before asyncpg
connects, while conflicting or other URL-level TLS settings are rejected at boot.

## Request bounds

Requests are capped at 1 MiB by default (`GOATFARM_MAX_REQUEST_BODY_BYTES`); configure
the edge proxy to the same or a smaller limit. Request paths plus query strings are
capped at 8 KiB (`GOATFARM_MAX_REQUEST_TARGET_BYTES`, returning 414); the edge must
apply an equal or smaller request-line limit.

## Signing keys

RS256 key pairs are auto-generated on first run in development only: new generations
land in `~/.cache/goatfarm/keys` (`$XDG_CACHE_HOME/goatfarm/keys` when set), outside the
repository tree; an existing `backend/keys/` pair is still honored when already present.
Production must mount a stable matching RSA keypair (at least 2048 bits); startup fails
immediately if it is missing or invalid.

## Production validation

With `GOATFARM_ENVIRONMENT=production` the app **refuses to boot** if
`GOATFARM_COOKIE_SECURE` is false, the password minimum is below 12, database TLS does
not verify both the certificate chain and hostname, or CORS contains anything other than
exact non-loopback HTTPS origins, or the HTTP host allowlist is empty/wildcard/loopback,
or a custom refresh-cookie or tablet-cookie name lacks the case-sensitive `__Host-`
prefix. The development cookie defaults are upgraded to `__Host-goatfarm_refresh` and
`__Host-herdly_tablet` automatically in production, and the two names must differ in every
environment; `/docs`, `/redoc` and `/openapi.json` are not served.

## Shared tablets

An enrolled shared tablet (security-02) holds a device cookie named by
`GOATFARM_TABLET_COOKIE_NAME`. Its own worker-roster budget is
`GOATFARM_WORKER_ROSTER_DEVICE_MAX_ATTEMPTS` calls (120 by default) per
`GOATFARM_AUTH_RATE_LIMIT_WINDOW_SECONDS`, instead of the anonymous 30 per address and 30
per farm. A tablet not used for `GOATFARM_TABLET_DEVICE_TTL_SECONDS` (one year by default,
one day to two years) is no longer enrolled; each use renews it. Both compose files
forward the budget and the lifetime.

## API process and proxy limits

The auth rate limiter is in-memory and per process: run exactly **one** uvicorn worker /
replica (with N workers the effective limit multiplies by N). Its storage sits behind
the `LimiterBackend` seam in `backend/app/ratelimit.py` (`MemoryLimiterBackend` is the
only implementation); `GOATFARM_RATE_LIMIT_BACKEND` accepts only `memory` and startup
fails with this same explanation for anything else, so a multi-replica deployment cannot
boot into silently multiplied limits — a shared backend (e.g. Redis) is the future fix
if multi-process is ever needed. The supported production Compose file declares one
backend replica and the API holds PostgreSQL advisory lock `718204615` on a dedicated
connection for its entire serving lifetime. A second API process/container therefore
fails startup even if an orchestrator overrides the manifest. Do not bypass that lease;
move every process-local admission control to a shared backend before scaling. The API
database endpoint must preserve session affinity for that dedicated connection;
transaction-pooled proxies are not part of the supported topology (use a direct
PostgreSQL endpoint or session pooling).

## Password and token work limits

Argon2 hashing and verification run off the event loop in a dedicated, queue-free pool
bounded by `GOATFARM_ARGON2_WORKER_THREADS` (two by default); excess password work gets
a retryable `429` instead of blocking readiness or allocating an unbounded queue.
Minting a set of two-factor recovery codes (ten hashes in one job) may hold at most
`GOATFARM_ARGON2_WORKER_THREADS - 1` of those slots (one when there is a single
thread), so minting never turns away every sign-in. Recovery codes use their own
cheaper Argon2id profile, `GOATFARM_ARGON2_RECOVERY_TIME_COST`,
`GOATFARM_ARGON2_RECOVERY_MEMORY_COST` and `GOATFARM_ARGON2_RECOVERY_PARALLELISM`
(2 passes, 19456 KiB, 1 lane by default: OWASP's minimum, which production enforces
as a floor); the codes are random ~49.5-bit secrets, not chosen passwords. A stored
hash records its own parameters, so codes minted under an earlier profile keep
verifying (security-05).
Rejected refresh tokens use the base `GOATFARM_AUTH_RATE_LIMIT_MAX_ATTEMPTS` per-IP
ceiling, checked before the next JWT decode. A separate all-refresh predecode ceiling is
ten times that value, so successful page loads do not consume the smaller invalid-only
budget. Once an IP fills the invalid-only budget, every refresh from that IP—including a
valid cookie behind the same NAT—is rejected until the window expires; this is the
unavoidable fail-closed tradeoff when validity itself requires signature verification.
Production must also apply a shared edge/WAF rate limit before requests reach the
process: cover login/register/refresh **and every bearer-protected API path**. Fresh
malformed bearer JWTs must be signature-checked before the app can classify them, so an
in-process per-token limiter cannot safely stop a distributed unique-token flood without
also denying valid users behind a shared NAT. Keep this control at the shared edge; the
supported API topology has one process.

## Idempotency fingerprints

Production also requires a stable, independently generated (at least 32 characters)
`GOATFARM_IDEMPOTENCY_REQUEST_HMAC_SECRET` in the API process. It keys fingerprints for
idempotent operations whose request contains password material; the raw password and raw
idempotency key are never stored. The known development fallback is rejected in
production. Keep this secret distinct from JWT, database, and user-password secrets. The
same known fallback is also rejected from the verification-only previous-key list.

For the separate migration credential, timeout and write-quiescence requirements, see
[Database migrations](migrations.md). The migration job also takes the runtime database
role names it grants on every run (`GOATFARM_DB_API_ROLE`, `GOATFARM_DB_WORKER_ROLE` and
optional `GOATFARM_DB_BACKUP_ROLE`; required for a production migration), and the API
and the screening worker check their own login's privileges at start-up; see [Database
roles and privileges](deployment.md#database-roles-and-privileges). See
[Deployment](deployment.md) for service-specific secret directories and proxy
configuration.
