# Development

[Documentation index](README.md) · [Project overview](../README.md)

Commands start at the repository root unless a block explicitly changes directory. Use
the committed lockfiles to reproduce dependencies. Python 3.13 is pinned in
[backend/.python-version](../backend/.python-version), Node.js 24 in
[frontend/.nvmrc](../frontend/.nvmrc), and pnpm in the frontend `packageManager`. The
backend uv bootstrap is pinned in [backend/pins/uv.txt](../backend/pins/uv.txt).

## Repository commands

The root [Makefile](../Makefile) provides shortcuts without changing the package
commands or their lockfile behavior:

| Command | Purpose |
| --- | --- |
| `make install` | Install backend development tools and frontend dependencies |
| `make check` | Run formatting, lint and strict typing checks |
| `make lint` | Run backend formatting/lint and frontend ESLint |
| `make typecheck` | Run backend strict typing/test typing and frontend TypeScript |
| `make test` | Run both test suites; requires local PostgreSQL |
| `make test-backend` | Run pytest against its disposable database |
| `make test-frontend` | Run Vitest |
| `make build` | Build the frontend for production |

Run `make help` to list targets. Coverage and browser checks use the package commands
described below.

## Local API and frontend

Run PostgreSQL 16 locally with a role that can create a database, then install and start
the API:

```sh
cd backend
uv sync --locked --extra dev
createdb goatfarm
GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://localhost:5432/goatfarm \
  ./.venv/bin/alembic upgrade head
./.venv/bin/uvicorn app.main:app --reload --port 8000
```

For a custom database or settings, copy `backend/.env.example` to `backend/.env` and
adjust it before migration. Keep the application's database URL and the explicit
migration URL pointed at the same development database. The backend loads `.env`
relative to its directory, regardless of the launch directory.

Start the frontend in another terminal:

```sh
cd frontend
corepack enable
pnpm install --frozen-lockfile
pnpm dev
```

Open [localhost:3000](http://localhost:3000). Register an account and create a farm;
presets and inventory are seeded by the application. The Next.js configuration defaults
`BACKEND_URL` to `http://localhost:8000` and proxies API traffic on the same browser
origin. The frontend `/healthz` handler reports frontend liveness, while `/readyz` is
the backend's database-aware probe.

## Local Docker Compose

The default Compose file includes PostgreSQL, the migration job, API, frontend and edge.
The edge is the only published service and binds to loopback.

```sh
cp .env.example .env
```

Choose a database password and set `POSTGRES_PASSWORD` plus both complete
`GOATFARM_DATABASE_URL` and `GOATFARM_MIGRATION_DATABASE_URL` values in `.env`.
Percent-encode reserved characters in URL credentials. The template deliberately
contains placeholders and does not run until these are supplied.

```sh
docker compose config --quiet
docker compose run --rm --no-deps config-guard
docker compose up --build -d
curl -fsS http://127.0.0.1:3000/healthz
curl -fsS http://127.0.0.1:3000/readyz
```

Keep `GOATFARM_ENVIRONMENT=development` for this stack: the bundled database has no
production TLS configuration. Production uses the separate external-database
[Deployment](deployment.md) topology.

## Formatting and static analysis

From `backend/`:

```sh
./.venv/bin/ruff format --check .
./.venv/bin/ruff check .
./.venv/bin/python -m mypy --strict app scripts mutation ../.github/scripts
./.venv/bin/python -m mypy --strict tests
```

Use `./.venv/bin/ruff format .` to apply formatting. The strict tests typing
check must remain at zero errors.

From `frontend/`:

```sh
pnpm lint
pnpm typecheck
pnpm build
```

Frontend UI and styling conventions are in [frontend/AGENTS.md](../frontend/AGENTS.md).

## Testing

### Backend

The integration suite connects to the local PostgreSQL maintenance database as the
operating-system user. That role must be able to create and drop databases. The session
fixture creates a disposable test database, applies migrations, truncates application
tables between tests, and drops the database on exit.

From `backend/`:

```sh
GOATFARM_TEST_DB=goatfarm_test ./.venv/bin/python -m pytest
GOATFARM_TEST_DB=goatfarm_test ./.venv/bin/python -m pytest \
  --cov=app --cov-branch --cov-report=term --cov-report=xml
```

Use a database name ending in `_test` or containing `_test_`; never use a real
application database. Concurrent runs need distinct disposable names. The fixture
explicitly sets the API and migration URLs to its own test target, and disables auth
throttling except in tests that exercise it. Configuration is in
[backend/tests/conftest.py](../backend/tests/conftest.py).

**Database reset.** After every test, `reset_database()` in
[backend/tests/harness_speed.py](../backend/tests/harness_speed.py) runs `SET
lock_timeout = '5s'`, a `TRUNCATE` of every metadata table with `RESTART IDENTITY
CASCADE`, and `seed_reference_data`, in one transaction. Every test therefore starts with
empty tenant tables, restarted sequences and freshly seeded reference rows in their
original physical order. The same reset also runs once when the session database is
built, so the first test of a process starts from that state too, not from rows a
migration inserted. A lock left by a crashed test makes the reset fail within about five
seconds with SQLSTATE 55P03 instead of hanging; the next reset recovers once the lock is
released. The canaries in `tests/test_harness_isolation_canaries.py` prove this after
failing, setup-erroring, cross-event-loop and lock-leaking tests, in two nested pytest
runs (each nested run creates and drops a database, which forces cluster-wide
checkpoints, so the suite keeps exactly two).

Two alternatives are deliberately not used. A template database would save little:
building the session database takes about a second and a half, and on PostgreSQL 14
`CREATE DATABASE ... TEMPLATE` forces the same cluster-wide checkpoints. Per-test
transaction or SAVEPOINT rollback cannot give each test a clean start here: requests open
their own sessions, and many tests use raw connections, concurrent requests,
subprocesses and advisory locks whose commits must be visible across connections.

**Test-only speed levers.** They live in `tests/harness_speed.py`, which the image never
ships and which refuses to load outside a pytest run on a throwaway database
(`tests/harness_guard.py`). Each lever returns exactly what the slow path would:

- the JWT key memo caches PyJWT's parsed RSA key per PEM text, so issuing a token no
  longer re-parses the signing key. RS256 signatures are deterministic, so tokens stay
  byte-identical, and failures are never cached. It caches only PEM text passed as an
  exact `str` or `bytes` to PyJWT's own RSA algorithm classes; key objects, subclasses
  and OpenSSH keys and certificates always get the original code. Before every call its
  guard re-checks, by identity, everything the parse can read: every name it looks up in
  PyJWT and in the helpers it calls (`jwt.utils.force_bytes`, `typing.cast`, the
  `isinstance` hooks of `abc.ABCMeta`), the code, defaults and closures of each of those
  functions, the tables they read, the metaclass of each key ABC whose `isinstance` hooks
  it calls, and the class attributes read through `self`. A test that changes any of
  these, however it spells the change, gets the original code, and a first parse made
  while the change is in place is never stored. Registering a class with any ABC empties
  the memo. Tests in `tests/test_harness_jwt_memo.py` trace the parse to prove that every
  function it runs is covered. The guard cannot see state that only compiled code reads:
  OpenSSL and the Rust bindings, and the C internals of `abc`, including the attributes
  they look up on a key ABC itself (its `_abc_impl`, `__subclasscheck__`,
  `__subclasshook__` or `__subclasses__`) and `_abc_registry_clear`. A test that changes
  such state must be listed in `COLD_MODULES` in `tests/harness_speed.py` with an owner
  report, and must make and undo the change inside its test functions. Being cold covers
  only the test functions and function-scoped fixtures of that module, not its
  module-level code, wider-scoped fixtures, or helpers that other modules' tests call;
- the checkpoint pacer issues `CHECKPOINT` every few seconds from a background thread in
  one test process at a time (a session advisory lock in the maintenance database decides
  which). Each reset leaves its old relation files for the next checkpoint to unlink, and
  on PostgreSQL 14 that unlink work grows faster than linearly with the backlog while
  `CREATE DATABASE` waits for it, so without pacing a test that creates a scratch database
  could wait minutes. The pacer changes no setting and never connects to a test database;
  a role that may not run `CHECKPOINT` simply stops it
  (`tests/test_harness_checkpoint_pacing.py`).

Two further levers are deferred to a follow-up, not rejected: handing each test client a
warm app object that is proven equal to a new one, and skipping the reset after a test
that could not have touched the database. Today every test client gets a new app and
every test gets the full reset above.

Two environment switches can only turn levers off: `HERDLY_TEST_HARNESS_OFF=all` (or a
comma list of `jwt_memo` and `checkpoint_pacing`), and
`HERDLY_TEST_COLD_MODULES=tests.test_x,...`, which runs those modules on today's exact
code path (the checkpoint pacer is process-wide and changes nothing a test can see, so it
keeps running; switch it off with `HERDLY_TEST_HARNESS_OFF=checkpoint_pacing`). Pytest's
terminal summary carries one `harness:` line of lever counters (memo hits, paced
checkpoints, and any `unaudited=` lever); it never appears in `--collect-only` output.

**Library version gate.** A lever that wraps a library's internals installs only on the
exact versions it was audited against (`AUDITED_VERSIONS` and `AUDITED_PYTHON` in
`tests/harness_speed.py`: PyJWT 2.15.1 and cryptography 50.0.0 for the JWT key memo, and
CPython 3.13 for every lever). On any other version, or if installing raises, the lever
stays off, the `harness:` line lists it under `unaudited=`, and
`tests/test_harness_versions.py::test_levers_run_only_on_audited_library_versions` fails.
Every other test still runs on today's path, so a dependency bump's other results stay
valid. To re-audit after a bump: re-read the wrapped internals named in the failure
message. For the JWT key memo, that means every function its trace tests list as run on a
cached input; the read set is derived from them, so check that the derivation still
follows each one and that nothing new reads state the guard cannot see. Update the
lever's skip lists if they changed, run its tests (for the JWT key memo,
`tests/test_harness_jwt_memo.py`) and one full suite with the lever on, then update
`AUDITED_VERSIONS`.

**Parallel runs.** Split the files across processes by hand, each with its own database
and a disjoint file list; balance the lists with the per-file times from an earlier
run's JUnit report:

```sh
GOATFARM_TEST_DB=goatfarm_p0_test ./.venv/bin/python -m pytest -q --junitxml=p0.xml $(cat files0.txt) &
GOATFARM_TEST_DB=goatfarm_p1_test ./.venv/bin/python -m pytest -q --junitxml=p1.xml $(cat files1.txt) &
wait
```

A failure in a split run can depend on the files that ran before it in the same process.
Rerun it with its process's whole file list before calling it a flake.

`tests/test_edge_proxy_nginx.py` renders both edge templates through
`docker/edge-entrypoint.sh`, runs a real `nginx -t` on them and starts the production edge
on loopback to check its `/api/auth` flood limit. It needs an installed nginx 1.19.5 or
later (Homebrew's or the distribution's package) and skips those tests without it. CI's
docker job runs the same checks in the built edge image.

### Frontend

From `frontend/`:

```sh
pnpm test
pnpm test:coverage
```

Coverage thresholds are configured in [vitest.config.ts](../frontend/vitest.config.ts)
and evaluated by the coverage command. Plain `pnpm test` does not enforce those
thresholds.

Vitest runs each test file in a fresh worker (two at a time, forked processes). Command
line flags override the config, for example `pnpm exec vitest run --maxWorkers=3
--pool=forks`.

### Browser tests

Playwright starts the frontend and API and provisions a fresh user and farm. Locally it
can reuse running servers. Use a disposable database, and stop servers configured for a
real development database before the run so they cannot be reused accidentally.

From `backend/`, prepare the test database:

```sh
createdb goatfarm_e2e_test
GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://localhost:5432/goatfarm_e2e_test \
  ./.venv/bin/alembic upgrade head
```

Then, from `frontend/`:

```sh
export GOATFARM_DATABASE_URL=postgresql+asyncpg://localhost:5432/goatfarm_e2e_test
export GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://localhost:5432/goatfarm_e2e_test
export GOATFARM_AUTH_RATE_LIMIT_ENABLED=false
export GOATFARM_WORKER_ROSTER_ENABLED=true
pnpm exec playwright install
pnpm e2e
```

Chromium is the default. Set `E2E_BROWSER=firefox` or `E2E_BROWSER=webkit` to reproduce
another CI browser job. The shared-tablet journeys also run at mobile and tablet sizes.
`pnpm exec playwright test --list` discovers tests without creating application state.
Remove the disposable database afterward with `dropdb goatfarm_e2e_test`.

### Migration checks

Use a fresh, explicitly named disposable database for a migration round trip. These
commands create and then remove application schema:

```sh
cd backend
createdb goatfarm_migration_test
export GOATFARM_DATABASE_URL=postgresql+asyncpg://localhost:5432/goatfarm_migration_test
export GOATFARM_MIGRATION_DATABASE_URL=postgresql+asyncpg://localhost:5432/goatfarm_migration_test
./.venv/bin/alembic upgrade head
./.venv/bin/alembic check
./.venv/bin/alembic downgrade base
./.venv/bin/alembic upgrade head
./.venv/bin/alembic check
dropdb goatfarm_migration_test
```

Applied migration files are immutable. Corrections require a new revision. See [Database
migrations](migrations.md) for production upgrade rehearsal and historical
online/offline boundaries.

## Updating the API contract

Regenerate both committed outputs after changing backend routes or schemas:

```sh
cd backend
./.venv/bin/python scripts/export_openapi.py
```

Then, from `frontend/`:

```sh
pnpm orval
```

Review the resulting contract and client diff. Do not hand-edit generated client files.
CI checks freshness and compatibility with the immutable base contract; explicit
compatibility exceptions are recorded in
[shared/openapi-compatibility-waivers.json](../shared/openapi-compatibility-waivers.json).

## Dependency changes

After intentionally changing backend dependencies, update `uv.lock` with `uv lock` or
`uv lock --upgrade` and verify `uv lock --check`. Frontend dependency changes must
update `pnpm-lock.yaml` through pnpm. Keep the bootstrap hash pins, container base-image
digests and documented dependency mitigations consistent.

The frontend dependency verification and production build enforce the sharp/libheif
decoder-safety guard. A Next.js or sharp update must satisfy
[image-deps-guard.ts](../frontend/src/lib/image-deps-guard.ts); changing a version pin
alone does not bypass the image-decoder safety requirement.

## CI and release validation

[CI](../.github/workflows/ci.yml) checks formatting, lint, strict typing, backend and
frontend coverage, changed-code coverage, generated contract/client freshness, OpenAPI
compatibility, migration immutability and round trips, Playwright browser results,
dependency audits, image builds and runtime smoke checks. Browser tests requiring a
retry fail the CI verdict.

The [security workflow](../.github/workflows/security.yml) performs CodeQL, secret
scanning, SBOM generation and image vulnerability checks. A `v*` tag runs the [release
workflow](../.github/workflows/release.yml), which requires successful CI and security
results for the tagged commit, scans each target architecture before publishing, signs
manifest digests and release checksums, and attaches provenance/SBOMs. Existing release
versions are not overwritten. See [Release
authenticity](../SECURITY.md#release-authenticity) and [Deployment](deployment.md)
before using a release artifact.
