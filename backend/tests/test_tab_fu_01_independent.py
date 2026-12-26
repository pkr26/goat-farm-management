"""tab-fu-01, independent tester: PIN sign-in on an enrolled shed tablet is
charged budgets of the tablet's own.

Written from the spec, not from the implementer's tests (those live in
test_tablet_devices.py). worker_login keeps three anonymous budgets per
window: 10 failures per (address, farm, worker), 100 per (address, farm) and
30 per worker whatever the address. A live device of the farm, presented by
its cookie, is charged device-keyed buckets of the same sizes instead:
identity 'dev:<sha>|<farm>|<membership>' and spray 'dev:<sha>|<farm>' in the
existing scopes, and a per-worker ceiling '<sha>|<membership>' in
worker-pin-device-account. Anything else takes today's anonymous path with
today's keys.

These tests drive the scenarios end to end through the API: a whole crew
attacked from several addresses, two shed tablets behind one farm router, a
tablet that changes address, the tablet-wide budget, the re-check after the
password-work reservation, the reservation key, the 403s, a PIN rotation, a
deactivation and an unknown worker on the tablet, revocation, cancellation,
the database cost of a refused request, and the exact limiter calls on both
paths.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import Connection, event, select, update
from sqlalchemy.pool import QueuePool

import app.api.auth as auth_api
from app.api.auth import worker_roster_device_limiter, worker_roster_farm_limiter
from app.core.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.main import create_app
from app.models import FarmMembership, TabletDevice, User
from app.ratelimit import auth_limiter, drain_throttle_rejections
from app.security import verify_password_async
from app.utils import utcnow

from .conftest import BACKEND_DIR, create_farm, owner_with_farm

PIN_SCOPE = "worker-pin"
SPRAY_SCOPE = "worker-pin-spray"
ACCOUNT_SCOPE = "worker-pin-account"
DEVICE_ACCOUNT_SCOPE = "worker-pin-device-account"
WORK_SCOPE = "worker-pin-work"
ROSTER = "/api/auth/worker-roster"
WRONG_PIN = "9090"
TOO_MANY = "Too many attempts — please try again later."
BUSY = "Password service is busy — please retry shortly."
INVALID = "Invalid PIN."

Call = tuple[object, ...]
Browser = Callable[[str], httpx.AsyncClient]


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_limiters() -> Iterator[None]:
    """DB ids restart every test while the in-memory limiters survive."""
    limiters = (auth_limiter, worker_roster_farm_limiter, worker_roster_device_limiter)
    for limiter in limiters:
        limiter.clear()
    drain_throttle_rejections()
    yield
    for limiter in limiters:
        limiter.clear()
    drain_throttle_rejections()


@pytest.fixture
def limits_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite disables auth rate limiting; these tests opt back in."""
    monkeypatch.setattr(get_settings(), "auth_rate_limit_enabled", True)


@pytest.fixture
def browser() -> Browser:
    """A fresh cookie jar at a given address, against one app per test."""
    application = create_app()

    def make(ip: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=application, raise_app_exceptions=False, client=(ip, 4711)
            ),
            base_url="http://test",
        )

    return make


class _Clock:
    def __init__(self, start: float) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """A settable clock for the in-memory auth limiter."""
    fake = _Clock(7_000_000.0)
    backend = auth_limiter._memory()
    monkeypatch.setattr(auth_limiter, "_clock", fake)
    monkeypatch.setattr(backend, "_clock", fake)
    monkeypatch.setattr(backend, "_next_sweep", fake.now + 30)
    return fake


def _cookie_name() -> str:
    return get_settings().tablet_cookie_name


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _window() -> int:
    return get_settings().worker_pin_rate_limit_window_seconds


def _hits(scope: str, key: str) -> int:
    return len(auth_limiter._hits.get((scope, key), ()))


def _fill(scope: str, key: str, times: int, ceiling: int) -> None:
    """Failures recorded in one bucket 'from elsewhere'."""
    for _ in range(times):
        auth_limiter.record(scope, key, _window(), max_attempts=ceiling)


def _pin_buckets() -> list[tuple[str, str]]:
    return sorted(bucket for bucket in auth_limiter._hits if bucket[0].startswith("worker-pin"))


async def _enrol(tablet: httpx.AsyncClient, manager: dict[str, str]) -> tuple[str, int]:
    """Enrol this browser as a shed tablet of the manager's farm: (token, device id)."""
    enrolled = await tablet.post(
        "/api/team/tablets", json={"label": "Shed tablet"}, headers=manager
    )
    assert enrolled.status_code == 201, enrolled.text
    token = tablet.cookies.get(_cookie_name())
    assert token is not None, tablet.cookies
    return token, int(enrolled.json()["id"])


async def _crew_role(client: httpx.AsyncClient, owner: dict[str, str]) -> int:
    role = await client.post(
        "/api/team/roles",
        json={"name": "Shed crew", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    return int(role.json()["id"])


async def _worker(
    client: httpx.AsyncClient, owner: dict[str, str], role_id: int, email: str, pin: str
) -> int:
    created = await client.post(
        "/api/team/workers",
        json={"name": "Ravi", "email": email, "role_id": role_id, "pin": pin},
        headers={**owner, "Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


async def _sign_in(
    client: httpx.AsyncClient,
    farm_id: int,
    membership_id: int,
    pin: str,
    cookie: str | None = None,
) -> httpx.Response:
    return await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": pin},
        headers={"Cookie": cookie} if cookie is not None else None,
    )


async def _sign_in_from(
    browser: Browser, ip: str, farm_id: int, membership_id: int, pin: str, cookie: str | None
) -> httpx.Response:
    """One request from a fresh browser at ``ip`` presenting ``cookie``."""
    async with browser(ip) as fresh:
        return await _sign_in(fresh, farm_id, membership_id, pin, cookie)


def _spy_on_limiter(monkeypatch: pytest.MonkeyPatch) -> list[Call]:
    """Every auth-limiter call from now on, with its scope, key and sizes."""
    calls: list[Call] = []
    real_is_blocked = auth_limiter.is_blocked
    real_record = auth_limiter.record
    real_reset = auth_limiter.reset
    real_try_reserve = auth_limiter.try_reserve
    real_release = auth_limiter.release

    def is_blocked(scope: str, key: str, max_attempts: int, window_seconds: int) -> bool:
        calls.append(("is_blocked", scope, key, max_attempts, window_seconds))
        return real_is_blocked(scope, key, max_attempts, window_seconds)

    def record(
        scope: str, key: str, window_seconds: int, *, max_attempts: int | None = None
    ) -> None:
        calls.append(("record", scope, key, max_attempts, window_seconds))
        real_record(scope, key, window_seconds, max_attempts=max_attempts)

    def reset(scope: str, key: str) -> None:
        calls.append(("reset", scope, key))
        real_reset(scope, key)

    def try_reserve(scope: str, key: str, *, max_in_flight: int = 1) -> bool:
        calls.append(("try_reserve", scope, key))
        return real_try_reserve(scope, key, max_in_flight=max_in_flight)

    def release(scope: str, key: str) -> None:
        calls.append(("release", scope, key))
        real_release(scope, key)

    monkeypatch.setattr(auth_limiter, "is_blocked", is_blocked)
    monkeypatch.setattr(auth_limiter, "record", record)
    monkeypatch.setattr(auth_limiter, "reset", reset)
    monkeypatch.setattr(auth_limiter, "try_reserve", try_reserve)
    monkeypatch.setattr(auth_limiter, "release", release)
    return calls


def _expected_calls(
    identity: str, spray: str, account_scope: str, account: str, outcomes: Sequence[str]
) -> list[Call]:
    """worker_login's limiter calls for a run of 'wrong' / 'right' PINs.

    The anonymous sequence is the pre-fix code's, call for call; the device
    path must mirror it with its own keys in every place."""
    window = 300
    checks: list[Call] = [
        ("is_blocked", PIN_SCOPE, identity, 10, window),
        ("is_blocked", SPRAY_SCOPE, spray, 100, window),
        ("is_blocked", account_scope, account, 30, window),
    ]
    calls: list[Call] = []
    for outcome in outcomes:
        calls += [
            *checks,
            ("try_reserve", WORK_SCOPE, identity),
            *checks,
            ("release", WORK_SCOPE, identity),
        ]
        if outcome == "wrong":
            calls += [
                ("record", PIN_SCOPE, identity, 10, window),
                ("record", account_scope, account, 30, window),
                ("record", SPRAY_SCOPE, spray, 100, window),
                ("is_blocked", account_scope, account, 30, window),
            ]
        else:
            calls += [("reset", PIN_SCOPE, identity), ("reset", account_scope, account)]
    return calls


@contextmanager
def _sql_statements() -> Iterator[list[str]]:
    """Every SQL statement the application's engine sends meanwhile."""
    seen: list[str] = []
    target = get_engine().sync_engine

    def before_cursor_execute(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        seen.append(statement)

    event.listen(target, "before_cursor_execute", before_cursor_execute)
    try:
        yield seen
    finally:
        event.remove(target, "before_cursor_execute", before_cursor_execute)


def _sign_in_reads(statements: list[str]) -> list[str]:
    """worker_login's own reads among them: the device lookup and the credential snapshot
    (anything else the engine ran meanwhile, e.g. a stray maintenance task, is ignored)."""
    return [sql for sql in statements if "tablet_devices" in sql or "farm_memberships" in sql]


class _HeldCheck:
    """Holds the FIRST PIN check after it ran until released; later checks run freely."""

    def __init__(self) -> None:
        self.calls = 0
        self.checked = asyncio.Event()
        self.release = asyncio.Event()
        self.idle = asyncio.Event()

    async def __call__(self, pin: str, encoded: str) -> tuple[bool, bool]:
        self.calls += 1
        if self.calls > 1:
            return await verify_password_async(pin, encoded)
        try:
            result = await verify_password_async(pin, encoded)
            self.checked.set()
            await self.release.wait()
            return result
        finally:
            self.idle.set()


async def _farm_with_worker(
    client: httpx.AsyncClient, tag: str, pin: str = "4321"
) -> tuple[dict[str, str], int, int]:
    """An owner's farm with one PIN worker: (owner headers, farm id, membership id)."""
    owner = await owner_with_farm(client, email=f"tfu-{tag}-owner@farm.in")
    role_id = await _crew_role(client, owner)
    membership_id = await _worker(client, owner, role_id, f"tfu-{tag}-worker@farm.in", pin)
    return owner, int(owner["X-Farm-Id"]), membership_id


# ---------------------------------------------------------------------------
# The spec's scenario, end to end
# ---------------------------------------------------------------------------


async def test_a_crew_wide_attack_from_three_addresses_never_locks_out_the_shed_tablet(
    client: httpx.AsyncClient, limits_on: None, browser: Browser
) -> None:
    """The attacker reads the anonymous roster once (it publishes every
    membership id), spends the farm's anonymous roster budget, then sends 10
    wrong PINs per worker from each of three addresses, IPv6 among them. Every
    cookie-free sign-in, even at the tablet's own address, is then refused until
    the window passes (unchanged), but the enrolled shed tablet still gets its
    names and signs every worker in, and the attack never touched its budgets."""
    owner = await owner_with_farm(client, email="tfu-crew-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    role_id = await _crew_role(client, owner)
    pins: dict[int, str] = {}
    emails: dict[int, str] = {}
    for index in range(3):
        email = f"tfu-crew-{index}@farm.in"
        membership_id = await _worker(client, owner, role_id, email, f"{5100 + index}")
        pins[membership_id] = f"{5100 + index}"
        emails[membership_id] = email
    shed = "10.20.0.5"
    async with browser(shed) as tablet:
        token, _ = await _enrol(tablet, owner)
        digest = _sha(token)

        async with browser("203.0.113.9") as scout:
            first = await scout.get(ROSTER, params={"farm_id": farm_id})
            assert first.status_code == 200, first.text
            listed = sorted(int(item["membership_id"]) for item in first.json()["items"])
            assert listed == sorted(pins)
            for _ in range(29):
                assert (await scout.get(ROSTER, params={"farm_id": farm_id})).status_code == 200
        drain_throttle_rejections()

        statuses: dict[int, list[int]] = {membership: [] for membership in listed}
        for ip in ("203.0.113.10", "2001:db8:66::10", "198.51.100.10"):
            async with browser(ip) as attacker:
                for membership in listed:
                    for _ in range(10):
                        wrong = await _sign_in(attacker, farm_id, membership, WRONG_PIN)
                        statuses[membership].append(wrong.status_code)
        for membership in listed:
            # The worker's 30th failure spends the address-free ceiling and says so at once.
            assert statuses[membership] == [401] * 29 + [429], membership
            assert _hits(ACCOUNT_SCOPE, f"{farm_id}|{membership}") == 30
        assert drain_throttle_rejections() == {ACCOUNT_SCOPE: 3}

        async with browser(shed) as phone:
            for membership, pin in pins.items():
                refused = await _sign_in(phone, farm_id, membership, pin)
                assert refused.status_code == 429, refused.text
                assert refused.json()["detail"] == TOO_MANY
                assert refused.headers["Retry-After"] == "300"
            blank = await phone.get(ROSTER, params={"farm_id": farm_id})
            assert blank.status_code == 429, blank.text
        assert drain_throttle_rejections() == {PIN_SCOPE: 3, "worker-roster-farm": 1}

        names = await tablet.get(ROSTER, params={"farm_id": farm_id})
        assert names.status_code == 200, names.text
        assert sorted(int(item["membership_id"]) for item in names.json()["items"]) == listed
        for membership, pin in pins.items():
            signed_in = await _sign_in(tablet, farm_id, membership, pin)
            assert signed_in.status_code == 200, signed_in.text
            bearer = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
            me = await tablet.get("/api/auth/me", headers=bearer)
            assert me.status_code == 200, me.text
            assert me.json()["email"] == emails[membership]
        # The tablet was never refused, and the attack charged none of its buckets.
        assert drain_throttle_rejections() == {}
        assert not [key for _, key in _pin_buckets() if digest in key]
        # Its sign-ins cleared nothing anonymous: everyone else is still refused.
        for membership in listed:
            assert _hits(ACCOUNT_SCOPE, f"{farm_id}|{membership}") == 30


async def test_two_shed_tablets_behind_one_farm_router_keep_separate_budgets(
    client: httpx.AsyncClient, limits_on: None, browser: Browser
) -> None:
    """Both shed tablets and the manager's phone share the farm router's
    address. Ten wrong PINs for Ravi on tablet A lock Ravi out on A only: tablet
    B and the phone still sign him in, A still signs in another worker, and none
    of those successes clears A's own count."""
    owner = await owner_with_farm(client, email="tfu-router-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    role_id = await _crew_role(client, owner)
    ravi = await _worker(client, owner, role_id, "tfu-router-ravi@farm.in", "6001")
    sita = await _worker(client, owner, role_id, "tfu-router-sita@farm.in", "6002")
    router = "100.64.7.1"
    async with browser(router) as tablet_a, browser(router) as tablet_b, browser(router) as phone:
        token_a, _ = await _enrol(tablet_a, owner)
        token_b, _ = await _enrol(tablet_b, owner)
        for _ in range(10):
            wrong = await _sign_in(tablet_a, farm_id, ravi, WRONG_PIN)
            assert wrong.status_code == 401, wrong.text
            assert wrong.json()["detail"] == INVALID
        locked = await _sign_in(tablet_a, farm_id, ravi, "6001")
        assert locked.status_code == 429, locked.text
        assert locked.headers["Retry-After"] == "300"

        assert (await _sign_in(tablet_b, farm_id, ravi, "6001")).status_code == 200
        assert (await _sign_in(tablet_a, farm_id, sita, "6002")).status_code == 200
        assert (await _sign_in(phone, farm_id, ravi, "6001")).status_code == 200
        assert (await _sign_in(tablet_a, farm_id, ravi, "6001")).status_code == 429

        assert _hits(PIN_SCOPE, f"dev:{_sha(token_a)}|{farm_id}|{ravi}") == 10
        assert _hits(DEVICE_ACCOUNT_SCOPE, f"{_sha(token_a)}|{ravi}") == 10
        assert _hits(SPRAY_SCOPE, f"dev:{_sha(token_a)}|{farm_id}") == 10
        assert _hits(PIN_SCOPE, f"dev:{_sha(token_b)}|{farm_id}|{ravi}") == 0
        assert _hits(PIN_SCOPE, f"{router}|{farm_id}|{ravi}") == 0
        assert _hits(SPRAY_SCOPE, f"{router}|{farm_id}") == 0
        assert _hits(ACCOUNT_SCOPE, f"{farm_id}|{ravi}") == 0


async def test_the_tablets_budget_follows_its_cookie_from_address_to_address(
    client: httpx.AsyncClient, limits_on: None, browser: Browser
) -> None:
    """The device budget is keyed by the device, never the address: failures
    the tablet makes before and after its address changes add up, while a
    cookie-free phone at the tablet's first address is untouched."""
    owner, farm_id, membership_id = await _farm_with_worker(client, "roam")
    async with browser("192.168.1.20") as tablet:
        token, _ = await _enrol(tablet, owner)
    cookie = f"{_cookie_name()}={token}"
    for _ in range(9):
        wrong = await _sign_in_from(
            browser, "192.168.1.20", farm_id, membership_id, WRONG_PIN, cookie
        )
        assert wrong.status_code == 401, wrong.text
    tenth = await _sign_in_from(browser, "100.70.1.2", farm_id, membership_id, WRONG_PIN, cookie)
    assert tenth.status_code == 401, tenth.text
    moved = await _sign_in_from(browser, "100.70.1.3", farm_id, membership_id, "4321", cookie)
    assert moved.status_code == 429, moved.text
    assert moved.json()["detail"] == TOO_MANY

    phone = await _sign_in_from(browser, "192.168.1.20", farm_id, membership_id, "4321", None)
    assert phone.status_code == 200, phone.text
    digest = _sha(token)
    assert _pin_buckets() == sorted(
        [
            (PIN_SCOPE, f"dev:{digest}|{farm_id}|{membership_id}"),
            (SPRAY_SCOPE, f"dev:{digest}|{farm_id}"),
            (DEVICE_ACCOUNT_SCOPE, f"{digest}|{membership_id}"),
        ]
    )
    assert _hits(PIN_SCOPE, f"dev:{digest}|{farm_id}|{membership_id}") == 10


async def test_the_tablet_wide_budget_stops_everyone_on_that_tablet_after_100_failures_only(
    client: httpx.AsyncClient, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten wrong PINs for each of ten workers spend the tablet's budget of 100:
    the eleventh worker's right PIN is refused on that tablet (counted under the
    device scope), while a phone at the same address and the farm's other
    tablet still sign that worker in."""
    owner = await owner_with_farm(client, email="tfu-spray-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    role_id = await _crew_role(client, owner)
    # Eleven workers are provisioned before limiting is on: the owner's own
    # password-work budget for provisioning is not what this test is about.
    crew = [
        await _worker(client, owner, role_id, f"tfu-spray-{index}@farm.in", f"{7000 + index}")
        for index in range(11)
    ]
    monkeypatch.setattr(get_settings(), "auth_rate_limit_enabled", True)
    shed = "10.0.0.7"
    async with browser(shed) as tablet, browser(shed) as spare, browser(shed) as phone:
        token, _ = await _enrol(tablet, owner)
        await _enrol(spare, owner)
        digest = _sha(token)
        statuses = [
            (await _sign_in(tablet, farm_id, membership, WRONG_PIN)).status_code
            for membership in crew[:10]
            for _ in range(10)
        ]
        assert statuses == [401] * 100
        assert _hits(SPRAY_SCOPE, f"dev:{digest}|{farm_id}") == 100
        drain_throttle_rejections()

        last = crew[10]
        refused = await _sign_in(tablet, farm_id, last, "7010")
        assert refused.status_code == 429, refused.text
        assert refused.headers["Retry-After"] == "300"
        assert drain_throttle_rejections() == {DEVICE_ACCOUNT_SCOPE: 1}

        assert (await _sign_in(phone, farm_id, last, "7010")).status_code == 200
        assert (await _sign_in(spare, farm_id, last, "7010")).status_code == 200
        assert (await _sign_in(tablet, farm_id, last, "7010")).status_code == 429
        assert _hits(SPRAY_SCOPE, f"{shed}|{farm_id}") == 0
        assert _hits(SPRAY_SCOPE, f"dev:{digest}|{farm_id}") == 100


# ---------------------------------------------------------------------------
# Exactly which buckets each path checks, charges and clears
# ---------------------------------------------------------------------------


async def test_the_tablet_path_checks_charges_and_clears_only_its_own_buckets(
    client: httpx.AsyncClient,
    limits_on: None,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec 2: device-keyed identity, spray and per-worker buckets of the
    anonymous sizes in every place the anonymous ones are used (first check,
    re-check after the reservation, the charge, the last-allowance check, the
    success reset); the reservation takes the device identity key; nothing
    anonymous is ever probed, charged or cleared."""
    owner, farm_id, membership_id = await _farm_with_worker(client, "spy")
    async with browser("127.0.0.1") as tablet:
        token, _ = await _enrol(tablet, owner)
        digest = _sha(token)
        # Earlier anonymous history at the tablet's own address must survive untouched.
        _fill(PIN_SCOPE, f"127.0.0.1|{farm_id}|{membership_id}", 4, 10)
        _fill(ACCOUNT_SCOPE, f"{farm_id}|{membership_id}", 4, 30)
        calls = _spy_on_limiter(monkeypatch)
        assert (await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)).status_code == 401
        assert (await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)).status_code == 401
        assert (await _sign_in(tablet, farm_id, membership_id, "4321")).status_code == 200
    assert calls == _expected_calls(
        f"dev:{digest}|{farm_id}|{membership_id}",
        f"dev:{digest}|{farm_id}",
        DEVICE_ACCOUNT_SCOPE,
        f"{digest}|{membership_id}",
        ["wrong", "wrong", "right"],
    )
    assert _hits(PIN_SCOPE, f"127.0.0.1|{farm_id}|{membership_id}") == 4
    assert _hits(ACCOUNT_SCOPE, f"{farm_id}|{membership_id}") == 4
    assert _hits(SPRAY_SCOPE, f"dev:{digest}|{farm_id}") == 2


@pytest.mark.parametrize(
    "cookie_kind",
    ["none", "malformed", "doubled", "unknown", "revoked", "idle", "other farm's"],
)
async def test_without_a_live_device_of_the_farm_the_limiter_calls_are_todays(
    client: httpx.AsyncClient,
    limits_on: None,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
    cookie_kind: str,
) -> None:
    """Spec 3: anything but a live device of this farm takes exactly today's
    anonymous path: the same keys, sizes and order of calls as before the fix."""
    name = _cookie_name()
    owner, farm_id, membership_id = await _farm_with_worker(client, "anon")
    cookie: str | None = None
    if cookie_kind == "malformed":
        cookie = f"{name}={'A' * 42}!"
    elif cookie_kind == "unknown":
        cookie = f"{name}={'B' * 43}"
    elif cookie_kind != "none":
        enrolment = owner
        if cookie_kind == "other farm's":
            enrolment = await create_farm(
                client, {"Authorization": owner["Authorization"]}, "Hill Farm"
            )
        async with browser("127.0.0.1") as setup:
            token, device_id = await _enrol(setup, enrolment)
        cookie = f"{name}={token}"
        if cookie_kind == "doubled":
            cookie = f"{name}={token}; {name}={token}"
        elif cookie_kind == "revoked":
            gone = await client.delete(f"/api/team/tablets/{device_id}", headers=owner)
            assert gone.status_code == 204, gone.text
        elif cookie_kind == "idle":
            long_ago = utcnow() - timedelta(seconds=get_settings().tablet_device_ttl_seconds + 60)
            async with get_sessionmaker()() as db:
                await db.execute(
                    update(TabletDevice)
                    .where(TabletDevice.id == device_id)
                    .values(created_at=long_ago, last_seen_at=long_ago)
                )
                await db.commit()
    ip = "192.0.2.10"
    calls = _spy_on_limiter(monkeypatch)
    wrong = await _sign_in_from(browser, ip, farm_id, membership_id, WRONG_PIN, cookie)
    assert wrong.status_code == 401, wrong.text
    right = await _sign_in_from(browser, ip, farm_id, membership_id, "4321", cookie)
    assert right.status_code == 200, right.text
    assert calls == _expected_calls(
        f"{ip}|{farm_id}|{membership_id}",
        f"{ip}|{farm_id}",
        ACCOUNT_SCOPE,
        f"{farm_id}|{membership_id}",
        ["wrong", "right"],
    )


@pytest.mark.parametrize("bucket", ["identity", "spray", "ceiling", "anonymous identity"])
async def test_the_recheck_after_the_reservation_refuses_on_the_paths_own_buckets(
    client: httpx.AsyncClient,
    limits_on: None,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
    bucket: str,
) -> None:
    """A request that finished just before this one took its slot spent a
    bucket. The re-check after the password-work reservation refuses before
    any PIN check, on the tablet's own buckets (device metric) and, without a
    device, on the anonymous ones (today's metric)."""
    owner, farm_id, membership_id = await _farm_with_worker(client, "recheck")
    async with browser("127.0.0.1") as tablet:
        token, _ = await _enrol(tablet, owner)
    digest = _sha(token)
    targets = {
        "identity": (PIN_SCOPE, f"dev:{digest}|{farm_id}|{membership_id}", 10),
        "spray": (SPRAY_SCOPE, f"dev:{digest}|{farm_id}", 100),
        "ceiling": (DEVICE_ACCOUNT_SCOPE, f"{digest}|{membership_id}", 30),
        "anonymous identity": (PIN_SCOPE, f"127.0.0.1|{farm_id}|{membership_id}", 10),
    }
    scope, key, ceiling = targets[bucket]
    real_reserve = auth_api._reserve_password_work
    reserved: list[tuple[str, str]] = []

    def reserve_then_spend(slot_scope: str, slot_key: str) -> auth_api._PasswordWorkReservation:
        reservation = real_reserve(slot_scope, slot_key)
        reserved.append((slot_scope, slot_key))
        _fill(scope, key, ceiling, ceiling)
        return reservation

    checks = 0

    async def counted_verify(pin: str, encoded: str) -> tuple[bool, bool]:
        nonlocal checks
        checks += 1
        return await verify_password_async(pin, encoded)

    monkeypatch.setattr(auth_api, "_reserve_password_work", reserve_then_spend)
    monkeypatch.setattr(auth_api, "verify_password_async", counted_verify)
    cookie = None if bucket == "anonymous identity" else f"{_cookie_name()}={token}"
    refused = await _sign_in_from(browser, "127.0.0.1", farm_id, membership_id, "4321", cookie)
    assert refused.status_code == 429, refused.text
    assert refused.json()["detail"] == TOO_MANY
    assert refused.headers["Retry-After"] == "300"
    assert checks == 0
    if bucket == "anonymous identity":
        assert reserved == [(WORK_SCOPE, f"127.0.0.1|{farm_id}|{membership_id}")]
        assert drain_throttle_rejections() == {PIN_SCOPE: 1}
    else:
        assert reserved == [(WORK_SCOPE, f"dev:{digest}|{farm_id}|{membership_id}")]
        assert drain_throttle_rejections() == {DEVICE_ACCOUNT_SCOPE: 1}
    assert auth_limiter._reservations == {}


async def test_a_sign_in_in_progress_on_the_tablet_holds_only_the_tablets_slot(
    client: httpx.AsyncClient,
    limits_on: None,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The password-work reservation takes the device identity key: while the
    tablet's PIN is being checked, a second tap on the tablet is told the
    service is busy, but a phone at the same address signs the worker in. The
    device lookup's read transaction has ended before the check (spec 1): no
    database connection is held while Argon2 runs."""
    owner, farm_id, membership_id = await _farm_with_worker(client, "slot")
    held = _HeldCheck()
    async with browser("10.9.8.7") as tablet, browser("10.9.8.7") as phone:
        token, _ = await _enrol(tablet, owner)
        slot = (WORK_SCOPE, f"dev:{_sha(token)}|{farm_id}|{membership_id}")
        pool = get_engine().pool
        assert isinstance(pool, QueuePool)
        # Measured against the pool's state just before (robust to anything else holding one).
        connections_before = pool.checkedout()
        monkeypatch.setattr(auth_api, "verify_password_async", held)
        first = asyncio.create_task(_sign_in(tablet, farm_id, membership_id, "4321"))
        try:
            await asyncio.wait_for(held.checked.wait(), 15)
            assert auth_limiter._reservations == {slot: 1}
            assert pool.checkedout() == connections_before
            busy = await _sign_in(tablet, farm_id, membership_id, "4321")
            assert busy.status_code == 429, busy.text
            assert busy.json()["detail"] == BUSY
            elsewhere = await _sign_in(phone, farm_id, membership_id, "4321")
            assert elsewhere.status_code == 200, elsewhere.text
        finally:
            held.release.set()
        done = await asyncio.wait_for(first, 15)
        assert done.status_code == 200, done.text
        await asyncio.wait_for(held.idle.wait(), 15)
    assert auth_limiter._reservations == {}


async def test_the_tablets_budgets_follow_the_tuned_pin_settings_and_window(
    client: httpx.AsyncClient,
    limits_on: None,
    browser: Browser,
    clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """'Of the same sizes and window': with GOATFARM_WORKER_PIN_RATE_LIMIT_MAX_ATTEMPTS=2
    and a 90 s window (the general auth window stays 300 s) the tablet's buckets
    hold 2, 20 and 6, its 429 cites 90 s, and the lock lifts exactly when the
    window has passed."""
    settings = get_settings()
    monkeypatch.setattr(settings, "worker_pin_rate_limit_max_attempts", 2)
    monkeypatch.setattr(settings, "worker_pin_rate_limit_window_seconds", 90)
    monkeypatch.setattr(settings, "auth_rate_limit_window_seconds", 300)
    owner, farm_id, membership_id = await _farm_with_worker(client, "tuned")
    async with browser("127.0.0.1") as tablet:
        token, _ = await _enrol(tablet, owner)
        digest = _sha(token)
        for _ in range(2):
            wrong = await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)
            assert wrong.status_code == 401, wrong.text
        locked = await _sign_in(tablet, farm_id, membership_id, "4321")
        assert locked.status_code == 429, locked.text
        assert locked.headers["Retry-After"] == "90"
        buckets = {
            (PIN_SCOPE, f"dev:{digest}|{farm_id}|{membership_id}"): 2,
            (SPRAY_SCOPE, f"dev:{digest}|{farm_id}"): 20,
            (DEVICE_ACCOUNT_SCOPE, f"{digest}|{membership_id}"): 6,
        }
        for bucket, ceiling in buckets.items():
            assert auth_limiter._limits[bucket] == ceiling, bucket
            assert auth_limiter._windows[bucket] == 90, bucket
            assert len(auth_limiter._hits[bucket]) == 2, bucket

        clock.now += 89
        assert (await _sign_in(tablet, farm_id, membership_id, "4321")).status_code == 429
        clock.now += 1
        again = await _sign_in(tablet, farm_id, membership_id, "4321")
        assert again.status_code == 200, again.text


# ---------------------------------------------------------------------------
# Unchanged answers on the tablet path
# ---------------------------------------------------------------------------


async def test_the_tablet_keeps_the_must_change_and_two_factor_refusals(
    client: httpx.AsyncClient, limits_on: None, browser: Browser
) -> None:
    """Spec 4: after a right PIN on the tablet, a must-change account and a
    TOTP-active account still get their own 403s. A 403 neither charges nor
    clears the tablet's buckets; a wrong PIN for them is a tablet failure."""
    owner = await owner_with_farm(client, email="tfu-403-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    role_id = await _crew_role(client, owner)
    rotating = await _worker(client, owner, role_id, "tfu-403-rotate@farm.in", "8101")
    second_factor = await _worker(client, owner, role_id, "tfu-403-totp@farm.in", "8102")
    async with browser("127.0.0.1") as tablet:
        token, _ = await _enrol(tablet, owner)
        digest = _sha(token)
        for _ in range(3):
            assert (await _sign_in(tablet, farm_id, rotating, WRONG_PIN)).status_code == 401
        async with get_sessionmaker()() as db:
            await db.execute(
                update(User)
                .where(User.email == "tfu-403-rotate@farm.in")
                .values(must_change_password=True)
            )
            await db.execute(
                update(User)
                .where(User.email == "tfu-403-totp@farm.in")
                .values(totp_secret_enc=b"\x01" * 32, totp_state="ACTIVE")
            )
            await db.commit()

        must_change = await _sign_in(tablet, farm_id, rotating, "8101")
        assert must_change.status_code == 403, must_change.text
        assert must_change.json()["detail"] == (
            "This account must change its password before PIN sign-in."
        )
        two_factor = await _sign_in(tablet, farm_id, second_factor, "8102")
        assert two_factor.status_code == 403, two_factor.text
        assert "two-factor" in two_factor.json()["detail"]
        assert "set-cookie" not in must_change.headers
        assert "set-cookie" not in two_factor.headers
        assert (await _sign_in(tablet, farm_id, second_factor, WRONG_PIN)).status_code == 401

    assert _hits(PIN_SCOPE, f"dev:{digest}|{farm_id}|{rotating}") == 3
    assert _hits(DEVICE_ACCOUNT_SCOPE, f"{digest}|{rotating}") == 3
    assert _hits(PIN_SCOPE, f"dev:{digest}|{farm_id}|{second_factor}") == 1
    assert _hits(SPRAY_SCOPE, f"dev:{digest}|{farm_id}") == 4
    assert not [bucket for bucket in _pin_buckets() if not bucket[1].startswith(("dev:", digest))]


async def test_a_rotation_or_deactivation_during_the_check_on_the_tablet_is_its_failure(
    client: httpx.AsyncClient,
    limits_on: None,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The locked re-read still decides after the PIN check (spec 4): a PIN
    rotation (token_version bump) or a deactivation that lands mid-check gets
    the generic 401, charged to the tablet's buckets, after the read
    transaction was already rolled back."""
    owner = await owner_with_farm(client, email="tfu-race-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    role_id = await _crew_role(client, owner)
    rotated = await _worker(client, owner, role_id, "tfu-race-rotated@farm.in", "8201")
    leaver = await _worker(client, owner, role_id, "tfu-race-leaver@farm.in", "8202")
    landing: list[str] = []

    async def change_then_accept(pin: str, encoded: str) -> tuple[bool, bool]:
        async with get_sessionmaker()() as db:
            if landing[-1] == "rotation":
                await db.execute(
                    update(User)
                    .where(User.email == "tfu-race-rotated@farm.in")
                    .values(token_version=User.token_version + 1)
                )
            else:
                await db.execute(
                    update(FarmMembership)
                    .where(FarmMembership.id == leaver)
                    .values(is_active=False)
                )
            await db.commit()
        return True, False

    async with browser("127.0.0.1") as tablet:
        token, _ = await _enrol(tablet, owner)
        digest = _sha(token)
        monkeypatch.setattr(auth_api, "verify_password_async", change_then_accept)
        for membership_id, pin, what in ((rotated, "8201", "rotation"), (leaver, "8202", "leave")):
            landing.append(what)
            refused = await _sign_in(tablet, farm_id, membership_id, pin)
            assert refused.status_code == 401, (what, refused.text)
            assert refused.json()["detail"] == INVALID
            assert "set-cookie" not in refused.headers
            assert _hits(PIN_SCOPE, f"dev:{digest}|{farm_id}|{membership_id}") == 1
            assert _hits(DEVICE_ACCOUNT_SCOPE, f"{digest}|{membership_id}") == 1
        monkeypatch.setattr(auth_api, "verify_password_async", verify_password_async)
        # The rotation changed no PIN: the right one works on the tablet again and clears its count.
        assert (await _sign_in(tablet, farm_id, rotated, "8201")).status_code == 200
    assert _hits(PIN_SCOPE, f"dev:{digest}|{farm_id}|{rotated}") == 0
    assert _hits(SPRAY_SCOPE, f"dev:{digest}|{farm_id}") == 2
    assert not [bucket for bucket in _pin_buckets() if not bucket[1].startswith(("dev:", digest))]


async def test_an_unknown_worker_on_the_tablet_pays_the_dummy_check_and_the_tablets_budget(
    client: httpx.AsyncClient,
    limits_on: None,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec 4: dummy-hash timing for unknown pairs holds on the tablet, the
    answer is the generic 401, and the failure is charged to the tablet."""
    owner, farm_id, _membership_id = await _farm_with_worker(client, "ghost")
    checked: list[str] = []

    async def recorded_verify(pin: str, encoded: str) -> tuple[bool, bool]:
        checked.append(encoded)
        return await verify_password_async(pin, encoded)

    ghost = 2_000_000_000
    async with browser("127.0.0.1") as tablet:
        token, _ = await _enrol(tablet, owner)
        monkeypatch.setattr(auth_api, "verify_password_async", recorded_verify)
        refused = await _sign_in(tablet, farm_id, ghost, "4321")
    assert refused.status_code == 401, refused.text
    assert refused.json()["detail"] == INVALID
    assert checked == [auth_api._dummy_password_hash()]
    digest = _sha(token)
    assert _pin_buckets() == sorted(
        [
            (PIN_SCOPE, f"dev:{digest}|{farm_id}|{ghost}"),
            (SPRAY_SCOPE, f"dev:{digest}|{farm_id}"),
            (DEVICE_ACCOUNT_SCOPE, f"{digest}|{ghost}"),
        ]
    )


async def test_with_limiting_off_the_tablet_leaves_no_limiter_state(
    client: httpx.AsyncClient, browser: Browser
) -> None:
    """GOATFARM_AUTH_RATE_LIMIT_ENABLED=false: the device path keeps no books
    either, and wrong PINs never turn into 429s."""
    owner, farm_id, membership_id = await _farm_with_worker(client, "off")
    async with browser("127.0.0.1") as tablet:
        await _enrol(tablet, owner)
        for _ in range(12):
            wrong = await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)
            assert wrong.status_code == 401, wrong.text
        assert (await _sign_in(tablet, farm_id, membership_id, "4321")).status_code == 200
    assert _pin_buckets() == []
    assert auth_limiter._reservations == {}
    assert drain_throttle_rejections() == {}


async def test_pin_sign_in_on_the_tablet_neither_touches_the_device_nor_renews_its_cookie(
    client: httpx.AsyncClient, limits_on: None, browser: Browser
) -> None:
    """Out of scope by the spec: PIN sign-in never records the device's use
    (only the roster does, hourly) and never re-sets the device cookie."""
    owner, farm_id, membership_id = await _farm_with_worker(client, "touch")
    async with browser("127.0.0.1") as tablet:
        _, device_id = await _enrol(tablet, owner)
        wrong = await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)
        right = await _sign_in(tablet, farm_id, membership_id, "4321")
    assert wrong.status_code == 401, wrong.text
    assert right.status_code == 200, right.text
    for answer in (wrong, right):
        assert not [
            header
            for header in answer.headers.get_list("set-cookie")
            if header.startswith(f"{_cookie_name()}=")
        ]
    async with get_sessionmaker()() as db:
        device = (
            await db.execute(select(TabletDevice).where(TabletDevice.id == device_id))
        ).scalar_one()
    assert device.last_seen_at is None
    assert device.revoked_at is None


async def test_a_refused_sign_in_reads_the_database_only_for_one_well_formed_cookie(
    client: httpx.AsyncClient, limits_on: None, browser: Browser
) -> None:
    """Spec 1: the device lookup is one SELECT, made only for exactly one
    well-formed cookie. A request refused at the first check costs the
    database nothing without one (as before the fix), and one SELECT of
    tablet_devices with one."""
    name = _cookie_name()
    owner, farm_id, membership_id = await _farm_with_worker(client, "sql")
    async with browser("127.0.0.1") as tablet:
        token, _ = await _enrol(tablet, owner)
    digest = _sha(token)
    _fill(ACCOUNT_SCOPE, f"{farm_id}|{membership_id}", 30, 30)
    _fill(PIN_SCOPE, f"dev:{digest}|{farm_id}|{membership_id}", 10, 10)
    free = {
        "no cookie": None,
        "malformed": f"{name}=not-a-token",
        "doubled": f"{name}={token}; {name}={token}",
        "doubled with junk": f"{name}={token}; {name}={'C' * 43}",
    }
    for label, cookie in free.items():
        with _sql_statements() as statements:
            refused = await _sign_in_from(
                browser, "127.0.0.1", farm_id, membership_id, "4321", cookie
            )
        assert refused.status_code == 429, (label, refused.text)
        assert _sign_in_reads(statements) == [], (label, statements)
    one_read = {"unknown": f"{name}={'D' * 43}", "live, budget spent": f"{name}={token}"}
    for label, cookie in one_read.items():
        with _sql_statements() as statements:
            refused = await _sign_in_from(
                browser, "127.0.0.1", farm_id, membership_id, "4321", cookie
            )
        assert refused.status_code == 429, (label, refused.text)
        reads = _sign_in_reads(statements)
        assert len(reads) == 1, (label, statements)
        assert "FROM tablet_devices" in reads[0], (label, statements)


async def test_after_revocation_the_same_tablet_charges_the_anonymous_budgets(
    client: httpx.AsyncClient, limits_on: None, browser: Browser
) -> None:
    """A revoked tablet is back on the anonymous budgets with today's keys;
    what its device budget recorded stays with the dead device."""
    owner, farm_id, membership_id = await _farm_with_worker(client, "revoked")
    async with browser("127.0.0.1") as tablet:
        token, device_id = await _enrol(tablet, owner)
        digest = _sha(token)
        for _ in range(3):
            assert (await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)).status_code == 401
        gone = await client.delete(f"/api/team/tablets/{device_id}", headers=owner)
        assert gone.status_code == 204, gone.text
        for _ in range(2):
            assert (await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)).status_code == 401
    assert _hits(PIN_SCOPE, f"dev:{digest}|{farm_id}|{membership_id}") == 3
    assert _hits(PIN_SCOPE, f"127.0.0.1|{farm_id}|{membership_id}") == 2
    assert _hits(ACCOUNT_SCOPE, f"{farm_id}|{membership_id}") == 2
    assert _hits(SPRAY_SCOPE, f"127.0.0.1|{farm_id}") == 2


async def test_a_disconnect_mid_check_without_a_device_still_charges_the_anonymous_budgets(
    client: httpx.AsyncClient,
    limits_on: None,
    browser: Browser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cancellation path keeps today's anonymous keys for a cookie-free
    client (the tablet's own cancellation is the implementer's test)."""
    _owner, farm_id, membership_id = await _farm_with_worker(client, "cancel")
    held = _HeldCheck()
    monkeypatch.setattr(auth_api, "verify_password_async", held)
    async with browser("198.51.100.44") as phone:
        attempt = asyncio.create_task(_sign_in(phone, farm_id, membership_id, WRONG_PIN))
        try:
            await asyncio.wait_for(held.checked.wait(), 15)
            attempt.cancel()
            with pytest.raises(asyncio.CancelledError):
                await attempt
        finally:
            held.release.set()
            await asyncio.gather(attempt, return_exceptions=True)
        await asyncio.wait_for(held.idle.wait(), 15)
    assert _pin_buckets() == sorted(
        [
            (PIN_SCOPE, f"198.51.100.44|{farm_id}|{membership_id}"),
            (SPRAY_SCOPE, f"198.51.100.44|{farm_id}"),
            (ACCOUNT_SCOPE, f"{farm_id}|{membership_id}"),
        ]
    )
    assert _hits(ACCOUNT_SCOPE, f"{farm_id}|{membership_id}") == 1


def test_the_device_scope_name_is_the_one_operators_are_told_to_watch() -> None:
    """docs/authentication.md tells operators the device path's refusals are
    counted under this scope (throttle summary log and the Prometheus label)."""
    assert auth_api.WORKER_PIN_DEVICE_ACCOUNT_SCOPE == DEVICE_ACCOUNT_SCOPE
    assert auth_api.WORKER_PIN_ACCOUNT_SCOPE == ACCOUNT_SCOPE
    guide = " ".join(
        (BACKEND_DIR.parent / "docs" / "authentication.md").read_text(encoding="utf-8").split()
    )
    assert f"`{DEVICE_ACCOUNT_SCOPE}` scope" in guide
