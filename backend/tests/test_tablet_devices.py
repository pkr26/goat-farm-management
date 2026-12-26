"""security-02: enrolled shared tablets (be-auth-api-5, x-tenancy-platform-2, UI-046).

A manager enrols the farm's shared tablet inside "Set up this tablet"
(POST /api/team/tablets, owner or team.manage, password sessions only). The
tablet then holds a random 256-bit device token in an httpOnly SameSite=Strict
cookie; only its SHA-256 is stored. A live device of the farm skips the
unauthenticated roster's anonymous budgets and is charged its own, so nobody
elsewhere can empty the farm tablet's name list. The Team page lists the
farm's live tablets and revokes them, and the tablet's own "Manager: set this
tablet up for another farm" link revokes its device through the same
server-checked route before the tablet forgets its farm (UI-046: unpinning the
shared device is a privileged function, OWASP ASVS 5.0 8.2.1 / 8.3.1).

tab-fu-01: PIN sign-in on a live device of the farm is charged device-keyed
budgets of the anonymous ones' sizes instead of them, so wrong PINs sent from
anywhere else (anyone who read the roster can send them) never lock the shed
tablet's crew out, and the tablet's own failures spend no anonymous budget.

The roster tests named in the plan live in test_worker_pin_auth.py; this
module covers the device lifecycle, the cookie, the settings, the revision and
PIN sign-in on an enrolled tablet.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import subprocess
from collections.abc import Iterator
from datetime import timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, func, select, text, update

from app.core.config import Settings, get_settings
from app.db import get_engine, get_sessionmaker
from app.main import create_app
from app.models import SecurityEvent, TabletDevice
from app.ratelimit import auth_limiter, drain_throttle_rejections
from app.utils import utcnow

from .conftest import BACKEND_DIR, create_farm, login_and_rotate, owner_with_farm
from .settings_helpers import settings_from_input

REVISION = "e7b9d1f3a5c8"
PARENT = "d0e2f4a6b8c1"
MIGRATION = f"{REVISION}_tablet_devices.py"


@pytest.fixture(autouse=True)
def _clear_roster_limiters() -> Iterator[None]:
    from app.api.auth import worker_roster_device_limiter, worker_roster_farm_limiter

    for limiter in (auth_limiter, worker_roster_farm_limiter, worker_roster_device_limiter):
        limiter.clear()
    yield
    for limiter in (auth_limiter, worker_roster_farm_limiter, worker_roster_device_limiter):
        limiter.clear()


def _browser(ip: str = "127.0.0.1") -> httpx.AsyncClient:
    """One tablet browser: its own cookie jar against the shared app state.

    ``ip`` is its address; the default is httpx's own (127.0.0.1, port 123)."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=create_app(), raise_app_exceptions=False, client=(ip, 123)
        ),
        base_url="http://test",
    )


def _cookie_name() -> str:
    return get_settings().tablet_cookie_name


async def _enrol(
    tablet: httpx.AsyncClient, manager: dict[str, str], **body: object
) -> dict[str, object]:
    enrolled = await tablet.post("/api/team/tablets", json=body, headers=manager)
    assert enrolled.status_code == 201, enrolled.text
    device: dict[str, object] = enrolled.json()
    return device


async def _rows(farm_id: int) -> list[TabletDevice]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(TabletDevice)
                    .where(TabletDevice.farm_id == farm_id)
                    .order_by(TabletDevice.id)
                )
            ).scalars()
        )


async def _events(name: str) -> list[dict[str, object]]:
    async with get_sessionmaker()() as db:
        return [
            dict(targets)
            for targets in (
                await db.execute(
                    select(SecurityEvent.targets)
                    .where(SecurityEvent.event == name)
                    .order_by(SecurityEvent.id)
                )
            ).scalars()
        ]


async def _pin_worker(client: httpx.AsyncClient, owner: dict[str, str], email: str) -> int:
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Shed role {email}", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={"name": "Lakshmi", "email": email, "role_id": role.json()["id"], "pin": "4321"},
        headers={**owner, "Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


# ---------------------------------------------------------------------------
# Enrolment and its cookie
# ---------------------------------------------------------------------------


async def test_enrolment_sets_an_httponly_strict_cookie_and_stores_only_its_hash(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="tablet-cookie-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with _browser() as tablet:
        enrolled = await tablet.post(
            "/api/team/tablets", json={"label": "Shed tablet"}, headers=owner
        )
        assert enrolled.status_code == 201, enrolled.text
        body = enrolled.json()
        assert body["farm_id"] == farm_id
        assert body["label"] == "Shed tablet"
        assert body["this_device"] is True
        assert body["last_seen_at"] is None
        assert "token" not in body and "token_sha256" not in body

        header = enrolled.headers["set-cookie"]
        name = _cookie_name()
        assert header.startswith(f"{name}=")
        attributes = {part.strip().lower() for part in header.split(";")[1:]}
        assert "httponly" in attributes
        assert "samesite=strict" in attributes
        assert "path=/" in attributes
        assert not any(part.startswith("domain=") for part in attributes)
        assert f"max-age={get_settings().tablet_device_ttl_seconds}" in attributes

        token = tablet.cookies.get(name)
        assert token is not None and re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
    [row] = await _rows(farm_id)
    assert row.token_sha256 == hashlib.sha256(token.encode()).hexdigest()
    assert row.revoked_at is None
    assert row.label == "Shed tablet"
    [event] = await _events("team.tablet.enrolled")
    assert event["tablet_id"] == row.id
    assert event["farm_id"] == farm_id
    assert token not in str(event)


async def test_enrolment_label_is_validated(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="tablet-label-owner@farm.in")
    async with _browser() as tablet:
        for label in ("", "   ", "x" * 61):
            refused = await tablet.post("/api/team/tablets", json={"label": label}, headers=owner)
            assert refused.status_code == 422, (label, refused.text)
        unknown = await tablet.post("/api/team/tablets", json={"token": "mine"}, headers=owner)
        assert unknown.status_code == 422, unknown.text
        assert _cookie_name() not in tablet.cookies


async def test_reenrolment_on_the_same_tablet_replaces_its_old_device(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="tablet-reenrol-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    other = await create_farm(client, {"Authorization": owner["Authorization"]}, "Hill Farm")
    async with _browser() as tablet:
        first = await _enrol(tablet, owner)
        second = await _enrol(tablet, owner)
        assert second["id"] != first["id"]
        rows = {row.id: row for row in await _rows(farm_id)}
        assert rows[int(str(first["id"]))].revoked_at is not None
        assert rows[int(str(second["id"]))].revoked_at is None
        [revoked] = await _events("team.tablet.revoked")
        assert revoked["tablet_id"] == first["id"]
        [_, replacing] = await _events("team.tablet.enrolled")
        assert replacing["replaced_tablet_id"] == first["id"]

        # Another farm's enrolment on this browser leaves farm one's row to
        # farm one's managers: the cookie is replaced, the row is not touched.
        moved = await _enrol(tablet, other)
        assert moved["farm_id"] == int(other["X-Farm-Id"])
        rows = {row.id: row for row in await _rows(farm_id)}
        assert rows[int(str(second["id"]))].revoked_at is None


async def test_a_farm_holds_at_most_fifty_live_tablets(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.team as team_api

    monkeypatch.setattr(team_api, "MAX_LIVE_TABLETS_PER_FARM", 2)
    owner = await owner_with_farm(client, email="tablet-cap-owner@farm.in")
    async with _browser() as one, _browser() as two, _browser() as three:
        await _enrol(one, owner)
        await _enrol(two, owner)
        refused = await three.post("/api/team/tablets", json={}, headers=owner)
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == "STANDING_QUOTA_CONFLICT"
        assert _cookie_name() not in three.cookies
        # Re-enrolling a tablet that already holds a live device replaces it,
        # so the cap never strands a manager re-running setup.
        await _enrol(two, owner)
        live = [row for row in await _rows(int(owner["X-Farm-Id"])) if row.revoked_at is None]
        assert len(live) == 2


def test_the_shipped_cap_is_fifty() -> None:
    import app.api.team as team_api

    assert team_api.MAX_LIVE_TABLETS_PER_FARM == 50


# ---------------------------------------------------------------------------
# Listing and revocation (Team page; the tablet's own manager link)
# ---------------------------------------------------------------------------


async def test_list_marks_this_device_and_leaves_out_revoked_and_foreign_tablets(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="tablet-list-owner@farm.in")
    other_owner = await owner_with_farm(
        client, email="tablet-list-other@farm.in", farm_name="Other Farm"
    )
    async with _browser() as shed, _browser() as kidding, _browser() as foreign:
        shed_device = await _enrol(shed, owner, label="Shed")
        kidding_device = await _enrol(kidding, owner, label="Kidding pen")
        await _enrol(foreign, other_owner)

        listed = await shed.get("/api/team/tablets", headers=owner)
        assert listed.status_code == 200, listed.text
        items = listed.json()["items"]
        assert [item["id"] for item in items] == [kidding_device["id"], shed_device["id"]]
        assert [item["this_device"] for item in items] == [False, True]
        assert items[0]["created_by_name"] == "tablet-list-owner@farm.in"

        removed = await client.delete(f"/api/team/tablets/{kidding_device['id']}", headers=owner)
        assert removed.status_code == 204, removed.text
        after = (await client.get("/api/team/tablets", headers=owner)).json()["items"]
        assert [item["id"] for item in after] == [shed_device["id"]]
        # No cookie on this request: nothing is "this device".
        assert [item["this_device"] for item in after] == [False]


async def test_revoke_is_idempotent_tenant_scoped_and_audited(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="tablet-revoke-owner@farm.in")
    other_owner = await owner_with_farm(
        client, email="tablet-revoke-other@farm.in", farm_name="Other Farm"
    )
    async with _browser() as tablet, _browser() as foreign:
        device = await _enrol(tablet, owner)
        foreign_device = await _enrol(foreign, other_owner)

        # Another farm's tablet answers like one that does not exist.
        cross = await client.delete(f"/api/team/tablets/{foreign_device['id']}", headers=owner)
        assert cross.status_code == 404, cross.text
        for missing in (0, 99999, 2**31, 2**40):
            gone = await client.delete(f"/api/team/tablets/{missing}", headers=owner)
            assert gone.status_code == 404, (missing, gone.text)

        first = await client.delete(f"/api/team/tablets/{device['id']}", headers=owner)
        assert first.status_code == 204, first.text
        again = await client.delete(f"/api/team/tablets/{device['id']}", headers=owner)
        assert again.status_code == 204, again.text

    [row] = await _rows(int(owner["X-Farm-Id"]))
    assert row.revoked_at is not None
    [foreign_row] = await _rows(int(other_owner["X-Farm-Id"]))
    assert foreign_row.revoked_at is None
    # One event for the one real revocation; the repeat changed nothing.
    events = await _events("team.tablet.revoked")
    assert [event["tablet_id"] for event in events] == [device["id"]]


async def test_revoke_all_ends_every_live_tablet_of_the_farm_only(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="tablet-revoke-all-owner@farm.in")
    other_owner = await owner_with_farm(
        client, email="tablet-revoke-all-other@farm.in", farm_name="Other Farm"
    )
    async with _browser() as one, _browser() as two, _browser() as foreign:
        await _enrol(one, owner)
        await _enrol(two, owner)
        await _enrol(foreign, other_owner)
        revoked = await client.delete("/api/team/tablets", headers=owner)
        assert revoked.status_code == 200, revoked.text
        assert revoked.json() == {"revoked": 2}
        assert (await client.delete("/api/team/tablets", headers=owner)).json() == {"revoked": 0}
    assert all(row.revoked_at is not None for row in await _rows(int(owner["X-Farm-Id"])))
    assert all(row.revoked_at is None for row in await _rows(int(other_owner["X-Farm-Id"])))
    [event] = await _events("team.tablet.revoked_all")
    assert event["revoked"] == 2


async def test_only_a_manager_of_the_tablet_farm_can_unpin_it(
    client: httpx.AsyncClient,
) -> None:
    """UI-046, on the server: the tablet's 'Manager: set this tablet up for
    another farm' finds and revokes its own device through routes that refuse
    a worker without team.manage and anybody outside the farm."""
    owner = await owner_with_farm(client, email="tablet-unpin-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    stranger = await owner_with_farm(
        client, email="tablet-unpin-stranger@farm.in", farm_name="Stranger Farm"
    )
    role = await client.post(
        "/api/team/roles",
        json={"name": "Shed feeder", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Feeder",
            "email": "tablet-unpin-feeder@farm.in",
            "role_id": role.json()["id"],
            "password": "feeder-pass-123",
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    feeder = await login_and_rotate(client, "tablet-unpin-feeder@farm.in", "feeder-pass-123")
    feeder_here = {**feeder, "X-Farm-Id": str(farm_id)}
    stranger_here = {"Authorization": stranger["Authorization"], "X-Farm-Id": str(farm_id)}

    async with _browser() as tablet:
        device = await _enrol(tablet, owner)
        for headers, status in ((feeder_here, 403), (stranger_here, 404)):
            assert (await tablet.get("/api/team/tablets", headers=headers)).status_code == status
            refused = await tablet.delete(f"/api/team/tablets/{device['id']}", headers=headers)
            assert refused.status_code == status, refused.text
            assert (await tablet.delete("/api/team/tablets", headers=headers)).status_code == status
        [row] = await _rows(farm_id)
        assert row.revoked_at is None

        # The owner signed in on the tablet finds this device and revokes it.
        listed = (await tablet.get("/api/team/tablets", headers=owner)).json()["items"]
        mine = [item["id"] for item in listed if item["this_device"]]
        assert mine == [device["id"]]
        done = await tablet.delete(f"/api/team/tablets/{mine[0]}", headers=owner)
        assert done.status_code == 204, done.text
    [row] = await _rows(farm_id)
    assert row.revoked_at is not None


# ---------------------------------------------------------------------------
# The roster with a device cookie
# ---------------------------------------------------------------------------


@pytest.fixture
def rate_limits_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(get_settings(), "auth_rate_limit_enabled", True)
    yield


def _saturate_farm(farm_id: int) -> None:
    import app.api.auth as auth_api

    for _ in range(auth_api._WORKER_ROSTER_FARM_MAX_ATTEMPTS):
        auth_api.worker_roster_farm_limiter.record(
            auth_api.WORKER_ROSTER_FARM_SCOPE,
            str(farm_id),
            window_seconds=get_settings().auth_rate_limit_window_seconds,
            max_attempts=auth_api._WORKER_ROSTER_FARM_MAX_ATTEMPTS,
        )


async def test_malformed_or_unknown_cookies_take_the_anonymous_path(
    client: httpx.AsyncClient, rate_limits_on: None
) -> None:
    owner = await owner_with_farm(client, email="tablet-malformed-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    _saturate_farm(farm_id)
    name = _cookie_name()
    # Unknown well-formed tokens, wrong lengths and characters outside base64url.
    for value in ("x", "A" * 43, "A" * 42 + "=", "A" * 44, "A" * 42 + "."):
        async with _browser() as tablet:
            tablet.cookies.set(name, value, domain="test.local", path="/")
            refused = await tablet.get("/api/auth/worker-roster", params={"farm_id": farm_id})
            assert refused.status_code == 429, (value, refused.text)


async def test_two_tablet_cookies_are_ambiguous_and_anonymous(
    client: httpx.AsyncClient, rate_limits_on: None
) -> None:
    owner = await owner_with_farm(client, email="tablet-duplicate-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with _browser() as tablet:
        await _enrol(tablet, owner)
        token = tablet.cookies.get(_cookie_name())
        _saturate_farm(farm_id)
        name = _cookie_name()
        doubled = await tablet.get(
            "/api/auth/worker-roster",
            params={"farm_id": farm_id},
            headers={"Cookie": f"{name}={token}; {name}={token}"},
        )
        assert doubled.status_code == 429, doubled.text


async def test_roster_use_touches_the_device_at_most_hourly_and_slides_its_cookie(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="tablet-touch-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with _browser() as tablet:
        device = await _enrol(tablet, owner)
        first = await tablet.get("/api/auth/worker-roster", params={"farm_id": farm_id})
        assert first.status_code == 200, first.text
        # The first use records the time and renews the cookie's Max-Age.
        assert first.headers.get("set-cookie", "").startswith(f"{_cookie_name()}=")
        [row] = await _rows(farm_id)
        assert row.last_seen_at is not None
        seen = row.last_seen_at

        # Within the hour: no write, no cookie.
        again = await tablet.get("/api/auth/worker-roster", params={"farm_id": farm_id})
        assert again.status_code == 200, again.text
        assert "set-cookie" not in again.headers
        [row] = await _rows(farm_id)
        assert row.last_seen_at == seen

        # Over an hour later: touched again.
        async with get_sessionmaker()() as db:
            await db.execute(
                update(TabletDevice)
                .where(TabletDevice.id == device["id"])
                .values(last_seen_at=utcnow() - timedelta(hours=2))
            )
            await db.commit()
        later = await tablet.get("/api/auth/worker-roster", params={"farm_id": farm_id})
        assert later.status_code == 200, later.text
        assert later.headers.get("set-cookie", "").startswith(f"{_cookie_name()}=")
        [row] = await _rows(farm_id)
        assert row.last_seen_at is not None and row.last_seen_at > seen - timedelta(minutes=1)

        listed = (await client.get("/api/team/tablets", headers=owner)).json()["items"]
        assert listed[0]["last_seen_at"] is not None


async def test_a_tablet_unused_for_the_ttl_is_no_longer_live(
    client: httpx.AsyncClient, rate_limits_on: None
) -> None:
    owner = await owner_with_farm(client, email="tablet-ttl-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    ttl = get_settings().tablet_device_ttl_seconds
    async with _browser() as tablet:
        device = await _enrol(tablet, owner)
        async with get_sessionmaker()() as db:
            await db.execute(
                update(TabletDevice)
                .where(TabletDevice.id == device["id"])
                .values(
                    created_at=utcnow() - timedelta(seconds=ttl + 60),
                    last_seen_at=utcnow() - timedelta(seconds=ttl + 60),
                )
            )
            await db.commit()
        _saturate_farm(farm_id)
        refused = await tablet.get("/api/auth/worker-roster", params={"farm_id": farm_id})
        assert refused.status_code == 429, refused.text
        listed = (await client.get("/api/team/tablets", headers=owner)).json()["items"]
        assert listed == []


async def test_a_disabled_roster_answers_before_any_device_lookup(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="tablet-disabled-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with _browser() as tablet:
        await _enrol(tablet, owner)
        monkeypatch.setattr(get_settings(), "worker_roster_enabled", False)
        disabled = await tablet.get("/api/auth/worker-roster", params={"farm_id": farm_id})
        assert disabled.status_code == 404, disabled.text
        assert disabled.json()["code"] == "FEATURE_DISABLED"
        assert "set-cookie" not in disabled.headers
    [row] = await _rows(farm_id)
    assert row.last_seen_at is None


async def test_the_device_cookie_names_no_one_and_unlocks_nothing_else(
    client: httpx.AsyncClient,
) -> None:
    """The device token buys the tablet budgets of its own (names, and PIN
    sign-in since tab-fu-01) and nothing else: it is no session, a request
    carrying it without a bearer is as anonymous as any other, and it unlocks
    nothing without the worker's PIN."""
    owner = await owner_with_farm(client, email="tablet-nothing-else@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "tablet-nothing-else-worker@farm.in")
    async with _browser() as tablet:
        await _enrol(tablet, owner)
        assert (await tablet.get("/api/auth/me")).status_code == 401
        tasks = await tablet.get("/api/tasks", headers={"X-Farm-Id": str(farm_id)})
        assert tasks.status_code == 401
        assert (await tablet.post("/api/auth/refresh")).status_code == 401
        # A wrong PIN, and a worker who does not exist, get the same generic 401.
        for membership, pin in ((membership_id, "0000"), (999_999_999, "4321")):
            refused = await tablet.post(
                "/api/auth/worker-login",
                json={"farm_id": farm_id, "membership_id": membership, "pin": pin},
            )
            assert refused.status_code == 401, refused.text
            assert refused.json()["detail"] == "Invalid PIN."
            assert "set-cookie" not in refused.headers


# ---------------------------------------------------------------------------
# PIN sign-in on an enrolled tablet (tab-fu-01)
# ---------------------------------------------------------------------------
#
# worker_login keeps three anonymous budgets per window: 10 failures per (address, farm, worker),
# 100 per (address, farm), and 30 per worker whatever the address, which refuses even the right
# PIN. Anyone who reads the roster can spend the last one. A live device of the farm is charged
# device-keyed buckets of the same sizes instead, so failures from anywhere else never lock the
# shed tablet's crew out, and the tablet's own failures never spend the anonymous budgets.

PIN = "4321"  # _pin_worker's
WRONG_PIN = "0000"
ATTACKERS = ("203.0.113.71", "203.0.113.72", "203.0.113.73")


class _LimiterClock:
    """A settable clock for the in-memory auth limiter."""

    def __init__(self, start: float) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def limiter_clock(monkeypatch: pytest.MonkeyPatch) -> _LimiterClock:
    clock = _LimiterClock(1_000_000.0)
    backend = auth_limiter._memory()
    monkeypatch.setattr(auth_limiter, "_clock", clock)
    monkeypatch.setattr(backend, "_clock", clock)
    monkeypatch.setattr(backend, "_next_sweep", clock.now + 30)
    return clock


def _digest(browser: httpx.AsyncClient) -> str:
    token = browser.cookies.get(_cookie_name())
    assert token is not None, browser.cookies
    return hashlib.sha256(token.encode("ascii")).hexdigest()


async def _sign_in(
    browser: httpx.AsyncClient,
    farm_id: int,
    membership_id: int,
    pin: str,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await browser.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": pin},
        headers=headers,
    )


def _hits(scope: str, key: str) -> int:
    """Attempts recorded in one auth-limiter bucket."""
    return len(auth_limiter._hits.get((scope, key), ()))


def _window() -> int:
    return get_settings().worker_pin_rate_limit_window_seconds


def _charge(scope: str, key: str, times: int, ceiling: int) -> None:
    """Failures recorded 'from elsewhere' in one bucket."""
    for _ in range(times):
        auth_limiter.record(scope, key, _window(), max_attempts=ceiling)


async def test_failures_from_anywhere_else_never_lock_the_enrolled_tablets_worker_out(
    client: httpx.AsyncClient, rate_limits_on: None
) -> None:
    """tab-fu-01's scenario: three addresses spend one worker's address-free
    ceiling with 30 wrong PINs. Anybody else's right PIN is then refused until
    the window passes (unchanged), but the farm's enrolled shed tablet still
    signs the worker in, from budgets of its own."""
    owner = await owner_with_farm(client, email="tablet-pin-lockout-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "tablet-pin-lockout-worker@farm.in")
    async with _browser("198.51.100.70") as tablet:
        await _enrol(tablet, owner, label="Shed tablet")
        statuses: list[int] = []
        for ip in ATTACKERS:
            async with _browser(ip) as attacker:
                for _ in range(10):
                    wrong = await _sign_in(attacker, farm_id, membership_id, WRONG_PIN)
                    statuses.append(wrong.status_code)
        # The 30th failure spends the worker's last allowance and says so at once.
        assert statuses == [401] * 29 + [429]
        assert _hits("worker-pin-account", f"{farm_id}|{membership_id}") == 30

        async with _browser("198.51.100.74") as phone:
            refused = await _sign_in(phone, farm_id, membership_id, PIN)
        assert refused.status_code == 429, refused.text
        assert refused.headers["Retry-After"] == str(_window())

        signed_in = await _sign_in(tablet, farm_id, membership_id, PIN)
        assert signed_in.status_code == 200, signed_in.text
        bearer = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
        me = await tablet.get("/api/auth/me", headers=bearer)
        assert me.status_code == 200, me.text
        assert me.json()["email"] == "tablet-pin-lockout-worker@farm.in"

        # The tablet's success resets nothing anonymous: everyone else is still refused.
        assert _hits("worker-pin-account", f"{farm_id}|{membership_id}") == 30
        async with _browser("198.51.100.75") as phone:
            still = await _sign_in(phone, farm_id, membership_id, PIN)
        assert still.status_code == 429, still.text


async def test_the_enrolled_tablets_wrong_pins_spend_only_its_own_budgets(
    client: httpx.AsyncClient, rate_limits_on: None, limiter_clock: _LimiterClock
) -> None:
    """30 wrong PINs from the tablet lock that worker out on the tablet until
    the window passes, under the device scope, and spend no anonymous budget:
    a phone without the cookie, even on the tablet's own address, signs the
    same worker in at once."""
    owner = await owner_with_farm(client, email="tablet-pin-own-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "tablet-pin-own-worker@farm.in")
    async with _browser() as tablet:
        await _enrol(tablet, owner)
        digest = _digest(tablet)
        drain_throttle_rejections()
        statuses = [
            (await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)).status_code
            for _ in range(30)
        ]
        # The tablet's budget for this worker refuses from the 11th wrong PIN on.
        assert statuses == [401] * 10 + [429] * 20
        refused = await _sign_in(tablet, farm_id, membership_id, PIN)
        assert refused.status_code == 429, refused.text
        assert refused.headers["Retry-After"] == str(_window())
        assert drain_throttle_rejections() == {"worker-pin-device-account": 21}

        # Only the device-keyed buckets were charged ...
        assert _hits("worker-pin", f"dev:{digest}|{farm_id}|{membership_id}") == 10
        assert _hits("worker-pin-spray", f"dev:{digest}|{farm_id}") == 10
        assert _hits("worker-pin-device-account", f"{digest}|{membership_id}") == 10
        # ... and none of the anonymous ones.
        assert _hits("worker-pin", f"127.0.0.1|{farm_id}|{membership_id}") == 0
        assert _hits("worker-pin-spray", f"127.0.0.1|{farm_id}") == 0
        assert _hits("worker-pin-account", f"{farm_id}|{membership_id}") == 0

        async with _browser() as phone:
            ok = await _sign_in(phone, farm_id, membership_id, PIN)
        assert ok.status_code == 200, ok.text
        # That success clears nothing of the tablet's.
        assert (await _sign_in(tablet, farm_id, membership_id, PIN)).status_code == 429

        limiter_clock.now += _window() + 1
        again = await _sign_in(tablet, farm_id, membership_id, PIN)
        assert again.status_code == 200, again.text


async def test_a_cookie_that_is_no_live_device_of_this_farm_signs_in_on_the_anonymous_budgets(
    client: httpx.AsyncClient, rate_limits_on: None
) -> None:
    """Revoked, idle past the device lifetime, another farm's, unknown,
    malformed and doubled cookies take the anonymous path: with the worker's
    address-free ceiling spent, each is refused. The live device of this farm,
    presented once, is not."""
    owner = await owner_with_farm(client, email="tablet-pin-anon-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    other = await create_farm(client, {"Authorization": owner["Authorization"]}, "Hill Farm")
    membership_id = await _pin_worker(client, owner, "tablet-pin-anon-worker@farm.in")
    name = _cookie_name()
    ttl = get_settings().tablet_device_ttl_seconds
    async with (
        _browser() as revoked,
        _browser() as idle,
        _browser() as foreign,
        _browser() as live,
    ):
        revoked_device = await _enrol(revoked, owner)
        gone = await client.delete(f"/api/team/tablets/{revoked_device['id']}", headers=owner)
        assert gone.status_code == 204, gone.text
        idle_device = await _enrol(idle, owner)
        async with get_sessionmaker()() as db:
            await db.execute(
                update(TabletDevice)
                .where(TabletDevice.id == idle_device["id"])
                .values(
                    created_at=utcnow() - timedelta(seconds=ttl + 60),
                    last_seen_at=utcnow() - timedelta(seconds=ttl + 60),
                )
            )
            await db.commit()
        await _enrol(foreign, other)
        await _enrol(live, owner)
        tokens = {
            "revoked": revoked.cookies.get(name),
            "idle past the device lifetime": idle.cookies.get(name),
            "another farm's": foreign.cookies.get(name),
            "unknown": "A" * 43,
        }
        live_token = live.cookies.get(name)
    assert live_token is not None and all(tokens.values()), tokens
    cookies = {label: f"{name}={token}" for label, token in tokens.items()}
    for value in ("x", "A" * 42 + "=", "A" * 44, "A" * 42 + "."):
        cookies[f"malformed {value!r}"] = f"{name}={value}"
    cookies["doubled"] = f"{name}={live_token}; {name}={live_token}"

    _charge("worker-pin-account", f"{farm_id}|{membership_id}", 30, 30)
    for label, cookie in cookies.items():
        async with _browser() as tablet:
            refused = await _sign_in(tablet, farm_id, membership_id, PIN, {"Cookie": cookie})
        assert refused.status_code == 429, (label, refused.text)
    async with _browser() as tablet:
        signed_in = await _sign_in(
            tablet, farm_id, membership_id, PIN, {"Cookie": f"{name}={live_token}"}
        )
    assert signed_in.status_code == 200, signed_in.text


async def test_the_right_pin_on_the_tablet_clears_only_its_own_failures(
    client: httpx.AsyncClient, rate_limits_on: None
) -> None:
    """Nine wrong PINs from the tablet, then the right one: signed in. The
    success clears the tablet's own counts for that worker and nothing else,
    never a spray bucket; the anonymous buckets were neither charged nor
    cleared."""
    owner = await owner_with_farm(client, email="tablet-pin-reset-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "tablet-pin-reset-worker@farm.in")
    anonymous_account = ("worker-pin-account", f"{farm_id}|{membership_id}")
    anonymous_identity = ("worker-pin", f"127.0.0.1|{farm_id}|{membership_id}")
    anonymous_spray = ("worker-pin-spray", f"127.0.0.1|{farm_id}")
    # Earlier failures for this worker from elsewhere, and the tablet address's spray history.
    _charge(*anonymous_account, 5, 30)
    _charge(*anonymous_spray, 5, 100)
    async with _browser() as tablet:
        await _enrol(tablet, owner)
        digest = _digest(tablet)
        identity = ("worker-pin", f"dev:{digest}|{farm_id}|{membership_id}")
        device_account = ("worker-pin-device-account", f"{digest}|{membership_id}")
        device_spray = ("worker-pin-spray", f"dev:{digest}|{farm_id}")
        for _ in range(9):
            wrong = await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)
            assert wrong.status_code == 401, wrong.text
            assert wrong.json()["detail"] == "Invalid PIN."
        assert [_hits(*identity), _hits(*device_account), _hits(*device_spray)] == [9, 9, 9]
        assert [
            _hits(*anonymous_account),
            _hits(*anonymous_identity),
            _hits(*anonymous_spray),
        ] == [5, 0, 5]

        signed_in = await _sign_in(tablet, farm_id, membership_id, PIN)
        assert signed_in.status_code == 200, signed_in.text
        assert [_hits(*identity), _hits(*device_account), _hits(*device_spray)] == [0, 0, 9]
        assert [
            _hits(*anonymous_account),
            _hits(*anonymous_identity),
            _hits(*anonymous_spray),
        ] == [5, 0, 5]

        # The tablet's spray bucket still counts those nine: 91 more spend it for every worker.
        _charge(*device_spray, 91, 100)
        spent = await _sign_in(tablet, farm_id, membership_id, PIN)
        assert spent.status_code == 429, spent.text


async def test_the_tablets_own_ceiling_for_a_worker_refuses_even_the_right_pin(
    client: httpx.AsyncClient, rate_limits_on: None
) -> None:
    """The device-keyed mirror of the address-free ceiling: 30 failures for one
    worker refuse even the right PIN on the tablet, and the request that spends
    the last allowance says so at once, counted under the device scope. (A
    tablet serves one farm, so its budget of 10 per worker binds first in
    practice; the 29 earlier failures are recorded directly, as the anonymous
    ceiling's own tests do.)"""
    owner = await owner_with_farm(client, email="tablet-pin-ceiling-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "tablet-pin-ceiling-worker@farm.in")
    async with _browser() as tablet:
        await _enrol(tablet, owner)
        _charge("worker-pin-device-account", f"{_digest(tablet)}|{membership_id}", 29, 30)
        drain_throttle_rejections()
        last = await _sign_in(tablet, farm_id, membership_id, WRONG_PIN)
        assert last.status_code == 429, last.text
        assert last.headers["Retry-After"] == str(_window())
        assert drain_throttle_rejections() == {"worker-pin-device-account": 1}
        refused = await _sign_in(tablet, farm_id, membership_id, PIN)
        assert refused.status_code == 429, refused.text
        assert drain_throttle_rejections() == {"worker-pin-device-account": 1}
        # The anonymous ceiling is not involved: a phone signs the worker in.
        async with _browser() as phone:
            ok = await _sign_in(phone, farm_id, membership_id, PIN)
        assert ok.status_code == 200, ok.text


async def test_a_disconnect_mid_check_on_the_tablet_is_charged_to_the_tablets_own_budget(
    client: httpx.AsyncClient, rate_limits_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """login's rule, a disconnect during the PIN check is a failed attempt,
    holds on the tablet too, and charges its device-keyed buckets only."""
    import app.api.auth as auth_api
    from app.security import verify_password_async as real_verify

    monkeypatch.setattr(get_settings(), "worker_pin_rate_limit_max_attempts", 1)
    owner = await owner_with_farm(client, email="tablet-pin-cancel-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "tablet-pin-cancel-worker@farm.in")
    checked, release, idle = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def held_verify(pin: str, encoded: str) -> tuple[bool, bool]:
        try:
            result = await real_verify(pin, encoded)
            checked.set()
            await release.wait()
            return result
        finally:
            idle.set()

    async with _browser() as tablet:
        await _enrol(tablet, owner)
        digest = _digest(tablet)
        monkeypatch.setattr(auth_api, "verify_password_async", held_verify)
        attempt = asyncio.create_task(_sign_in(tablet, farm_id, membership_id, WRONG_PIN))
        try:
            await asyncio.wait_for(checked.wait(), 15)
            attempt.cancel()
            with pytest.raises(asyncio.CancelledError):
                await attempt
        finally:
            release.set()
            if not attempt.done():
                attempt.cancel()
            await asyncio.gather(attempt, return_exceptions=True)
        # The check itself finishes before its slot frees: never mistake that for the budget.
        await asyncio.wait_for(idle.wait(), 15)
        monkeypatch.setattr(auth_api, "verify_password_async", real_verify)

        assert _hits("worker-pin", f"dev:{digest}|{farm_id}|{membership_id}") == 1
        assert _hits("worker-pin-device-account", f"{digest}|{membership_id}") == 1
        assert _hits("worker-pin-spray", f"dev:{digest}|{farm_id}") == 1
        assert _hits("worker-pin", f"127.0.0.1|{farm_id}|{membership_id}") == 0
        assert _hits("worker-pin-account", f"{farm_id}|{membership_id}") == 0
        assert _hits("worker-pin-spray", f"127.0.0.1|{farm_id}") == 0
        refused = await _sign_in(tablet, farm_id, membership_id, PIN)
        assert refused.status_code == 429, refused.text
        assert refused.json()["detail"] == "Too many attempts — please try again later."
        async with _browser() as phone:
            ok = await _sign_in(phone, farm_id, membership_id, PIN)
        assert ok.status_code == 200, ok.text


def test_field_workflows_names_every_pin_budget_and_the_tablets_own() -> None:
    """docs/field-workflows.md states the three PIN budgets with the sizes the
    code uses, and the enrolled tablet's own budgets (tab-fu-01)."""
    import app.api.auth as auth_api

    fields = Settings.model_fields
    assert fields["worker_pin_rate_limit_max_attempts"].default == 10
    assert fields["worker_pin_rate_limit_window_seconds"].default == 5 * 60
    assert auth_api.WORKER_PIN_ACCOUNT_LIMIT_MULTIPLIER == 3
    guide = " ".join(
        (BACKEND_DIR.parent / "docs" / "field-workflows.md").read_text(encoding="utf-8").split()
    )
    for phrase in (
        "10 per 5 minutes per (address, farm, worker)",
        "100 per 5 minutes per (address, farm)",
        "30 per 5 minutes per worker whatever the address, which refuses even the right PIN "
        "until the window passes",
        "An enrolled tablet presenting its device cookie for its own farm is charged budgets "
        "of its own, of the same sizes",
        "failures from anywhere else never lock its workers out",
        "on a tablet that is not enrolled, someone spending the farm's anonymous budgets can "
        "still starve the name list and lock its workers out of PIN sign-in; on an enrolled "
        "tablet they cannot",
    ):
        assert phrase in guide, phrase
    # The old wording undersold the budgets and called the cookie a roster pass only.
    assert "plus a farm-wide spray scope at 10×" not in guide
    assert "roster pass and nothing else" not in guide


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

_PRODUCTION = {
    "environment": "production",
    "auth_rate_limit_enabled": True,
    "cookie_secure": True,
    "cors_origins": ["https://app.example.com"],
    "allowed_hosts": ["app.example.com"],
    "db_sslmode": "verify-full",
    "min_password_length": 12,
    "idempotency_request_hmac_secret": "x" * 40,
    "totp_encryption_key": "A" * 43,
}


def test_tablet_cookie_settings() -> None:
    development = Settings(_env_file=None)  # type: ignore[call-arg]
    assert development.tablet_cookie_name == "herdly_tablet"
    assert development.tablet_device_ttl_seconds == 365 * 24 * 60 * 60
    assert development.worker_roster_device_max_attempts == 120

    production = settings_from_input(Settings, _PRODUCTION)
    assert production.tablet_cookie_name == "__Host-herdly_tablet"
    with pytest.raises(ValueError, match="TABLET_COOKIE_NAME"):
        settings_from_input(Settings, _PRODUCTION, tablet_cookie_name="herdly_device")
    with pytest.raises(ValueError, match="TABLET_COOKIE_NAME"):
        settings_from_input(Settings, {}, tablet_cookie_name="goatfarm_refresh")
    with pytest.raises(ValueError, match="TABLET_COOKIE_NAME"):
        settings_from_input(Settings, {}, tablet_cookie_name="bad name")
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        settings_from_input(Settings, {}, tablet_cookie_name="__Host-herdly_tablet")
    for field, value in (
        ("tablet_device_ttl_seconds", 3600),
        ("tablet_device_ttl_seconds", 3 * 365 * 24 * 60 * 60),
        ("worker_roster_device_max_attempts", 0),
    ):
        with pytest.raises(ValueError):
            settings_from_input(Settings, {field: value})


# ---------------------------------------------------------------------------
# The revision
# ---------------------------------------------------------------------------


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION
    spec = spec_from_file_location("tablet_devices_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    with Operations.context(MigrationContext.configure(connection)):
        getattr(_load_migration(), direction)()


def _schema(connection: Connection) -> tuple[bool, int]:
    table = connection.execute(text("SELECT to_regclass('tablet_devices') IS NOT NULL"))
    triggers = connection.execute(
        text(
            "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgname LIKE 'trg_tablet_devices%'"
        )
    )
    return bool(table.scalar_one()), int(triggers.scalar_one())


def test_the_revision_chains_onto_the_previous_head_and_is_restorable() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    script = ScriptDirectory(str(BACKEND_DIR / "alembic"))
    # A later revision may follow it (platform-01's f6b8d0a2c4e9 does): it
    # stays on the single chain, right after its parent in the restore list.
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert REVISION in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    restore_floor = BACKEND_DIR / "scripts" / "restore_floor.sh"
    listed = re.findall(r'^\s+"([0-9a-f]{12})"$', restore_floor.read_text(), flags=re.MULTILINE)
    start = listed.index(PARENT)
    assert listed[start : start + 2] == [PARENT, REVISION]
    allowed = subprocess.run(
        ["bash", str(restore_floor), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


async def test_the_revision_round_trips(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="tablet-migration-owner@farm.in")
    async with _browser() as tablet:
        await _enrol(tablet, owner)
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            assert await connection.run_sync(_schema) == (True, 2)
            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_schema) == (False, 0)
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_schema) == (True, 2)
            count = await connection.execute(text("SELECT count(*) FROM tablet_devices"))
            assert count.scalar_one() == 0
        finally:
            await transaction.rollback()


async def test_the_actor_guard_refuses_an_outsider_as_enroller(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="tablet-actor-owner@farm.in")
    outsider = await owner_with_farm(
        client, email="tablet-actor-outsider@farm.in", farm_name="Outsider Farm"
    )
    me = (await client.get("/api/auth/me", headers=outsider)).json()
    async with get_sessionmaker()() as db:
        db.add(
            TabletDevice(
                farm_id=int(owner["X-Farm-Id"]),
                token_sha256="a" * 64,
                created_by_user_id=int(me["id"]),
            )
        )
        with pytest.raises(Exception, match="no current or retained affiliation"):
            await db.commit()
        await db.rollback()
        count = (await db.execute(select(func.count()).select_from(TabletDevice))).scalar_one()
        assert count == 0


def test_the_downgrade_names_what_it_drops() -> None:
    source = Path(BACKEND_DIR / "alembic" / "versions" / MIGRATION).read_text()
    assert "DROP TRIGGER" in source
    assert "drop_table" in source


def test_the_roster_contract_does_not_name_the_device_cookie() -> None:
    """The roster reads the cookie from request.cookies: its OpenAPI operation
    (and the generated tablet client) stays exactly the anonymous one."""
    operation = create_app().openapi()["paths"]["/api/auth/worker-roster"]["get"]
    locations = {parameter["in"] for parameter in operation.get("parameters", [])}
    assert locations == {"query"}
    assert "security" not in operation


async def test_behind_https_the_cookie_is_secure_and_host_bound(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production's flags reach the header: Secure, the __Host- name, Path=/
    and no Domain (the prefix's own rules)."""
    owner = await owner_with_farm(client, email="tablet-secure-owner@farm.in")
    monkeypatch.setattr(get_settings(), "cookie_secure", True)
    monkeypatch.setattr(get_settings(), "tablet_cookie_name", "__Host-herdly_tablet")
    async with _browser() as tablet:
        enrolled = await tablet.post("/api/team/tablets", json={}, headers=owner)
        assert enrolled.status_code == 201, enrolled.text
        header = enrolled.headers["set-cookie"]
        assert header.startswith("__Host-herdly_tablet=")
        attributes = {part.strip().lower() for part in header.split(";")[1:]}
        assert {"secure", "httponly", "samesite=strict", "path=/"} <= attributes
        assert not any(part.startswith("domain=") for part in attributes)
