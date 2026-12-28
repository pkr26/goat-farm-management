"""Test fixtures: real PostgreSQL (`goatfarm_test` database), schema via
`alembic upgrade head` (subprocess, so the migration itself is under test),
per-test table truncation + reference-data seed, and an httpx AsyncClient
wired to the ASGI app. Async throughout (pytest-asyncio auto mode).

The reset (tests/harness_speed.py reset_database) is today's statements:
SET lock_timeout '5s', TRUNCATE of every metadata table RESTART IDENTITY
CASCADE, then seed_reference_data. It runs after every test and once more at
session start, so even the first test of a process starts from exactly that
state (not the rows a migration inserted).

Test-only speed levers live in tests/harness_speed.py (tests-speed-01): the
JWT key memo (K) is installed at import when its library version gate passes,
and the checkpoint pacer (CK) runs while the session database exists.
HERDLY_TEST_HARNESS_OFF=all (or a comma list) switches levers off and
HERDLY_TEST_COLD_MODULES=tests.test_x runs a module on today's exact path; see
docs/development.md (Testing > Backend)."""

import asyncio
import json
import os
import re
import subprocess
import sys
from collections.abc import AsyncGenerator, Callable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import asyncpg
import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
TEST_DB = os.environ.get("GOATFARM_TEST_DB", "goatfarm_test")
if not (TEST_DB.endswith("_test") or "_test_" in TEST_DB):
    # The suite drops the database and truncates every table per test —
    # an unchecked GOATFARM_TEST_DB=goatfarm would wipe the dev/prod data.
    # Parallel test runs use suffixed throwaway DBs (goatfarm_test_ops, …).
    raise RuntimeError(
        f"Refusing to run the test suite against database {TEST_DB!r}: "
        "GOATFARM_TEST_DB must name a throwaway database ending in '_test'."
    )
ADMIN_URL = os.environ.get("MUTATION_TEST_ADMIN_URL", "postgresql://localhost:5432/postgres")
_admin_endpoint = urlsplit(ADMIN_URL)


def database_direct_url(database: str) -> str:
    return urlunsplit(
        (_admin_endpoint.scheme, _admin_endpoint.netloc, f"/{database}", _admin_endpoint.query, "")
    )


TEST_DIRECT_URL = database_direct_url(TEST_DB)
TEST_URL = TEST_DIRECT_URL.replace("postgresql://", "postgresql+asyncpg://", 1)

os.environ["GOATFARM_DATABASE_URL"] = TEST_URL  # before any app import
# Alembic deliberately refuses the application's implicit/default target. The
# suite creates this guarded throwaway database above, so name it explicitly as
# the one migration target too.
os.environ["GOATFARM_MIGRATION_DATABASE_URL"] = TEST_URL
# The suite logs in/registers constantly from one client — the auth rate
# limiter stays off globally; its tests re-enable it per-test (monkeypatch).
os.environ["GOATFARM_AUTH_RATE_LIMIT_ENABLED"] = "false"
# The roster is privacy-safe by default. Tests that exercise the explicitly
# provisioned shared-tablet product opt into it at the test deployment level.
os.environ["GOATFARM_WORKER_ROSTER_ENABLED"] = "true"

# Test-only speed levers: refuses to load outside pytest or without a
# throwaway database name, and installs only audited levers (tests-speed-01).
from . import harness_speed  # noqa: E402

harness_speed.require_pytest_harness(TEST_DB)
harness_speed.install_default_levers()

from app.db import get_engine, get_sessionmaker, reset_engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed import seed_reference_data  # noqa: E402
from app.services import bakrid_guard as _bakrid_guard  # noqa: E402
from app.services import cadence as _cadence  # noqa: E402
from app.services import health_rounds as _health_rounds  # noqa: E402
from app.services import medicines as _medicines  # noqa: E402
from app.services import quarantine_plan as _quarantine_plan  # noqa: E402
from app.services import young_stock as _young_stock  # noqa: E402
from app.simulation import market as _market  # noqa: E402

OWNER_PW = "ownerpass123"
# medicine-register (repair I26): the embedded Bakrid calendar as imported. A
# test that places Bakrid replaces the object (monkeypatch.setattr), never
# edits it in place (tests/test_medicine_register_repair.py checks that).
_REAL_BAKRID_CALENDAR = _market.BAKRID_DATES_BY_YEAR


def _admin_sql(sql: str) -> None:
    async def run() -> None:
        conn = await asyncpg.connect(ADMIN_URL)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(run())


@pytest.fixture(scope="session", autouse=True)
def _database(request: pytest.FixtureRequest) -> Iterator[None]:
    _admin_sql(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
    _admin_sql(f'CREATE DATABASE "{TEST_DB}"')
    # Invoke alembic via the current interpreter so this works both under
    # a local `.venv` and CI's system-level `pip install -e '.[dev]'`.
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_DIR,
        env=os.environ.copy(),
        check=True,
        capture_output=True,
        text=True,
    )

    async def seed_once() -> None:
        async with get_sessionmaker()() as db:
            await seed_reference_data(db)
            await db.commit()
        # Session-start reset (S0): the first test of the process starts from
        # the same state as every later test, not from the rows a migration
        # inserted (maintenance_progress, f8e2f6a0c5d3).
        await harness_speed.reset_database(force_full=True)
        # Dispose on the loop that opened asyncpg connections. Disposing after
        # asyncio.run() closes it logs cross-loop errors during short reruns.
        await get_engine().dispose()

    asyncio.run(seed_once())
    reset_engine()  # seed_once bound the engine to a throwaway loop; tests rebind
    # Checkpoint pacing (CK): keeps the files each reset leaves for the next
    # checkpoint from piling up, so CREATE DATABASE never waits minutes.
    harness_speed.start_checkpoint_pacer(ADMIN_URL)
    yield
    harness_speed.stop_checkpoint_pacer()
    _admin_sql(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')


@pytest.fixture(autouse=True)
def _harness_cold_path(request: pytest.FixtureRequest) -> Iterator[None]:
    """A module named in HERDLY_TEST_COLD_MODULES runs on today's exact path."""
    if not harness_speed.is_cold(request.module.__name__):
        yield
        return
    with harness_speed.cold_path():
        yield


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    # One additive 'harness:' line (lever counters, unaudited levers); never in
    # a collect-only run, whose '::' lines other tools parse.
    if terminalreporter.config.option.collectonly:
        return
    line = harness_speed.summary_line()
    if line is not None:
        terminalreporter.write_line(line)


def pytest_unconfigure(config: pytest.Config) -> None:
    harness_speed.uninstall_all()


@pytest.fixture(autouse=True)
def _medicine_bakrid_reads_only_a_patched_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    """medicine-register (repair I26): the medicine path's Bakrid reads
    (the lot's withdrawal caution and the drench pairs' Bakrid lot, both
    through services.medicines.guarded_bakrid) see no Bakrid unless the test
    placed one, so a medicine test passes on any real date. A test that
    patches the calendar gets the guard's own answer, read at call time."""

    def guarded(day: date) -> date | None:
        if _market.BAKRID_DATES_BY_YEAR is _REAL_BAKRID_CALENDAR:
            return None
        return _bakrid_guard.guarded_bakrid(day)

    monkeypatch.setattr(_medicines, "guarded_bakrid", guarded)


@pytest.fixture(autouse=True)
def _deferral_bakrid_reads_only_a_patched_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    """herd-round-deferrals-and-spacing: the one deferral rule's Bakrid lot
    (the facts loader's Qurbani lots, read through health_rounds'
    vaccine_hold_bakrid and festival_hold_bakrid), the cadence's catch-up
    day and the kids' rounds' pull-forward and festival-hold lot (young_stock)
    see no Bakrid unless the test placed one, as the medicine path's do
    (above): a vaccine test passes on any real date. A test that patches the
    calendar gets the guard's own answer, read at call time. The pure rule
    (services/vaccine_deferrals) is untouched: its tests build the lots by
    hand."""

    def placed(read: Callable[..., date | None]) -> Callable[..., date | None]:
        def guarded(*args: object, **kwargs: object) -> date | None:
            if _market.BAKRID_DATES_BY_YEAR is _REAL_BAKRID_CALENDAR:
                return None
            return read(*args, **kwargs)

        return guarded

    monkeypatch.setattr(
        _health_rounds, "vaccine_hold_bakrid", placed(_bakrid_guard.vaccine_hold_bakrid)
    )
    monkeypatch.setattr(
        _health_rounds, "festival_hold_bakrid", placed(_bakrid_guard.festival_hold_bakrid)
    )
    monkeypatch.setattr(_cadence, "guarded_bakrid", placed(_bakrid_guard.guarded_bakrid))
    # dated-repeats-and-young-stock-guards: the kids' rounds' Bakrid reads (the
    # ET pull-forward and the second dose's festival-hold lot) likewise.
    monkeypatch.setattr(
        _young_stock, "vaccine_hold_bakrid", placed(_bakrid_guard.vaccine_hold_bakrid)
    )
    monkeypatch.setattr(
        _young_stock, "festival_hold_bakrid", placed(_bakrid_guard.festival_hold_bakrid)
    )
    # quarantine-v2: the catch-up planner's ET pull-forward reads the festival.
    monkeypatch.setattr(
        _quarantine_plan, "vaccine_hold_bakrid", placed(_bakrid_guard.vaccine_hold_bakrid)
    )


@pytest.fixture(autouse=True)
async def _clean_tables(request: pytest.FixtureRequest) -> AsyncGenerator[None]:
    yield
    _ROTATED_EMAILS.clear()
    # TRUNCATE ... RESTART IDENTITY CASCADE + seed, with SET lock_timeout
    # '5s' first: a leaked lock fails loudly (55P03) instead of hanging.
    await harness_speed.reset_database()


# Emails auto-rotated during the current test (gates the 401 retry).
_ROTATED_EMAILS: set[str] = set()


async def _rotate_provisioned_password(response: httpx.Response) -> None:
    """Transparent forced-rotation for owner-provisioned worker logins.

    OPT-IN ONLY: attached to the shared client by the
    ``auto_rotate_worker_logins`` fixture, never by default — a default-on
    hook rewrites worker-login 401s into 200s and could mask a genuinely
    broken login. Tests should prefer the explicit ``login_and_rotate``
    helper; this hook exists for flows (cookie/session juggling) that
    cannot drive the rotation themselves.

    Production blocks domain mutations until the worker changes an
    owner-set password; the test suite's workers act immediately, so the
    shared client finishes the rotation with a deterministic derived
    password ("{original}!r1"). A 401 on a repeat login transparently
    retries the derived form, so tests that keep using the original
    password work both before and after rotation. Owner resets re-flag the
    account and the next login simply rotates again.
    """
    import json as _json

    if not str(response.request.url).endswith("/api/auth/login"):
        return
    if response.request.headers.get("x-no-auto-rotate"):
        # The test drives the rotation itself (it needs the post-rotation
        # refresh cookie in THIS client's jar, which a hook cannot deliver).
        return
    try:
        request_content = response.request.content
    except httpx.RequestNotRead:
        # Streaming uploads (oversized-body probes in test_ops) never
        # materialize request content; nothing to inspect.
        return
    if not hasattr(response, "_content"):
        await response.aread()
    try:
        payload = _json.loads(request_content)
    except ValueError:
        return
    if not isinstance(payload, dict) or "email" not in payload or "password" not in payload:
        # Validation-garbage probes: not a rotation candidate.
        return
    email = payload["email"]
    submitted = payload["password"]

    async def _fresh_login(password: str) -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
            base_url="http://test",
        ) as probe:
            return await probe.post("/api/auth/login", json={"email": email, "password": password})

    if response.status_code == 401 and email in _ROTATED_EMAILS:
        # This account was auto-rotated earlier in the test; a login with the
        # original password retries the derived form. Never probe otherwise:
        # deliberate wrong-password tests count their verifies.
        retried = await _fresh_login(f"{submitted}!r1")
        if retried.status_code != 200:
            return  # genuinely wrong password: leave the 401 for the test
        response.status_code = 200
        response._content = retried.content
        response.headers["content-length"] = str(len(response._content))
        return  # already rotated on an earlier login

    if response.status_code != 200:
        return
    body = _json.loads(response.content)
    user = body.get("user") or {}
    if not user.get("must_change_password"):
        return
    rotated = f"{submitted}!r1"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
        base_url="http://test",
    ) as rotator:
        changed = await rotator.post(
            "/api/auth/change-password",
            json={"current_password": submitted, "new_password": rotated},
            headers={"Authorization": f"Bearer {body['access_token']}"},
        )
    assert changed.status_code == 200, changed.text
    new_body = changed.json()
    _ROTATED_EMAILS.add(email)
    patched = {**body, "access_token": new_body["access_token"], "user": new_body["user"]}
    response._content = _json.dumps(patched).encode()
    response.headers["content-length"] = str(len(response._content))
    # Carry the post-rotation session's cookies onto the login response so
    # the caller's client holds the NEW refresh cookie, not the pre-rotation
    # one the server set on this response.
    # Replace the pre-rotation refresh cookie with the post-rotation one.
    new_cookies = changed.headers.get_list("set-cookie")
    kept = [
        (k, v)
        for k, v in response.headers.raw
        if k.lower() != b"set-cookie" or b"refresh" not in v.lower()
    ]
    response.headers.raw[:] = kept + [(b"set-cookie", v.encode()) for v in new_cookies]


# Mutations whose Idempotency-Key the server now REQUIRES (no DB natural key
# backs them, so the key is the only replay defense). The test client injects
# a fresh key when one is absent so existing call sites keep exercising the
# business logic; the 422-on-keyless contract itself is pinned by dedicated
# tests in test_adversarial_regressions.py, which empty this set via
# monkeypatch to send genuinely keyless requests.
IDEMPOTENCY_REQUIRED_PATHS = {
    "/api/finance/new",
    "/api/feeding/dispense",
    "/api/feeding/mix",
    "/api/feeding/inventory-add",  # normalized: /api/feeding/inventory/{id}/add
    "/api/feeding/records-void",  # normalized: /api/feeding/records/{id}/void
    "/api/health/events-void",  # normalized: /api/health/events/{id}/void
    # herd-round-deferrals-and-spacing (R29): voiding a 'Not fit today' mark.
    "/api/health/fitness-marks-void",  # normalized: /api/health/fitness-marks/{id}/void
    "/api/purchases/new",
    "/api/auth/farms",
}

# POST /api/animals requires the key only on the money-booking managed-purchase
# branch; the hook inspects the JSON body for that shape. Dedicated keyless
# tests disable this flag (and empty the set above) via monkeypatch.
AUTO_KEY_MANAGED_PURCHASE = True


def _is_managed_purchase_body(request: httpx.Request) -> bool:
    try:
        body = json.loads(request.content) if request.content else {}
    except ValueError:
        return False
    return (
        isinstance(body, dict)
        and body.get("source") == "PURCHASED"
        and not (body.get("historical_import_reason") or "").strip()
    )


async def _auto_idempotency_key(request: httpx.Request) -> None:
    if request.method.upper() != "POST":
        return
    path = request.url.path
    if re.fullmatch(r"/api/feeding/inventory/-?\d+/add", path):
        path = "/api/feeding/inventory-add"
    if re.fullmatch(r"/api/feeding/records/-?\d+/void", path):
        path = "/api/feeding/records-void"
    if re.fullmatch(r"/api/health/events/-?\d+/void", path):
        path = "/api/health/events-void"
    if re.fullmatch(r"/api/health/fitness-marks/-?\d+/void", path):
        path = "/api/health/fitness-marks-void"
    requires_key = path in IDEMPOTENCY_REQUIRED_PATHS or (
        path == "/api/animals" and AUTO_KEY_MANAGED_PURCHASE and _is_managed_purchase_body(request)
    )
    if not requires_key:
        return
    # Presence check, not truthiness: an explicitly empty or otherwise
    # invalid key must reach the server (and its 422), never be silently
    # replaced by a fresh valid one.
    if "idempotency-key" in request.headers:
        return
    request.headers["Idempotency-Key"] = f"test-auto-{uuid4().hex}"


@pytest.fixture()
async def client() -> AsyncGenerator[httpx.AsyncClient]:
    # Exercise the HTTP response contract, including the app's opaque 500 boundary.
    transport = httpx.ASGITransport(app=create_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
        event_hooks={
            "request": [_auto_idempotency_key],
        },
    ) as c:
        yield c


@pytest.fixture()
async def auto_rotate_worker_logins(
    client: httpx.AsyncClient,
) -> AsyncGenerator[httpx.AsyncClient]:
    """Opt in to transparent owner-provisioned-worker password rotation.

    The default client must never rewrite a 401 into a 200: a broken worker
    login would then pass silently. Tests whose flows cannot drive the
    rotation explicitly (``login_and_rotate``) request this fixture instead.
    """
    client.event_hooks["response"].append(_rotate_provisioned_password)
    yield client


# 15 Aug 2026, 12:00 IST: in the month every breed preset is built for
# (MetaAssumptions.start_year_month, 2026-08).
PRESET_BUILD_INSTANT = datetime(2026, 8, 15, 6, 30, tzinfo=UTC)


@pytest.fixture()
def defaults_clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Freeze the clock GET /api/simulation/defaults starts its preset by.

    The breed defaults start in the farm's current month (ui-bug-11), so a test
    that reads them and pins a month or a Bakrid list freezes this clock. The
    instant is fixed; each farm's timezone still reads its own month from it.
    Only the defaults move: the herd snapshot keeps the real date.
    """
    import app.api.simulation as simulation_api

    def freeze(instant: datetime) -> None:
        def start_month(timezone_name: str) -> str:
            return instant.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m")

        monkeypatch.setattr(simulation_api, "_defaults_start_month", start_month)

    return freeze


@pytest.fixture()
def defaults_in_august_2026(defaults_clock: Callable[[datetime], None]) -> None:
    """For tests built on the presets as built (the 2026-08 start, its Bakrid
    list and anchor), written before the defaults followed the calendar: the
    defaults' clock frozen in August 2026."""
    defaults_clock(PRESET_BUILD_INSTANT)


async def register(
    client: httpx.AsyncClient,
    email: str = "owner@farm.in",
    password: str = OWNER_PW,
    name: str | None = None,
) -> dict[str, str]:
    """Register (which also logs in) → bearer headers."""
    resp = await client.post(
        "/api/auth/register", json={"email": email, "password": password, "name": name}
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def login_and_rotate(client: httpx.AsyncClient, email: str, password: str) -> dict[str, str]:
    """Log in an owner-provisioned worker and complete the forced rotation
    through THIS client, so its cookie jar holds the post-rotation refresh
    session (session-lifecycle tests need exactly that)."""
    resp = await client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
        headers={"X-No-Auto-Rotate": "1"},
    )
    if resp.status_code == 401:
        # An earlier rotation already changed this credential.
        password = f"{password}!r1"
        resp = await client.post(
            "/api/auth/login",
            json={"email": email, "password": password},
            headers={"X-No-Auto-Rotate": "1"},
        )
    assert resp.status_code == 200, resp.text
    headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    changed = await client.post(
        "/api/auth/change-password",
        json={"current_password": password, "new_password": f"{password}!r1"},
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    return {"Authorization": f"Bearer {changed.json()['access_token']}"}


async def login(client: httpx.AsyncClient, email: str, password: str) -> dict[str, str]:
    resp = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def provisioned_worker_login(
    client: httpx.AsyncClient, email: str, password: str
) -> tuple[dict[str, str], int]:
    """Explicitly rotate an owner-provisioned worker's first login; returns
    (bearer headers, user id).

    Worker helpers across the suite must use this (or login_and_rotate)
    rather than a bare ``login``: the default client no longer rewrites
    worker-login 401s, so a provisioned account that never rotated would
    fail loudly here instead of being silently repaired mid-flight.
    """
    headers = await login_and_rotate(client, email, password)
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return headers, me.json()["id"]


async def create_farm(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    name: str = "Alpha Farm",
) -> dict[str, str]:
    """Create a farm → headers with X-Farm-Id added."""
    resp = await client.post("/api/auth/farms", json={"name": name}, headers=headers)
    assert resp.status_code == 201, resp.text
    return headers | {"X-Farm-Id": str(resp.json()["id"])}


async def owner_with_farm(
    client: httpx.AsyncClient, email: str = "owner@farm.in", farm_name: str = "Alpha Farm"
) -> dict[str, str]:
    headers = await register(client, email)
    return await create_farm(client, headers, farm_name)
