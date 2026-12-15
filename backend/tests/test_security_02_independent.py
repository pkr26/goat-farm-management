"""security-02, independent tests (be-auth-api-5, x-tenancy-platform-2, UI-046).

Written by an independent tester from the two findings' failure scenarios and
the plan's Tests section, aimed at what the implementer's own tests leave out:

- the finding's exact scenario end to end, with the attacker and the farm's
  tablets on different addresses, and the PIN pad behind a name still working;
- the device budget once spent (it never falls back to, or spends, the
  anonymous budgets) and the same cookie after a revoke;
- another farm's roster read with this farm's cookie (anonymous, no touch);
- the live side of the idle lifetime, and renewal by use;
- rate limiting switched off (no bookkeeping, like the anonymous path);
- who may list or revoke every tablet (a PIN session never, even with
  team.manage; a password team manager may), and a refused PIN-session
  enrolment that must leave the tablet's existing device alone;
- a device set up by a manager who has since left the farm;
- the cap with revoked and idle devices, and under two concurrent enrolments;
- the same owner's two farms (one farm's tablet is never reachable through
  the other);
- a fresh token after a revoke and re-setup; the old one stays dead;
- labels (trimmed, Telugu, NUL refused with a 422 rather than a 500);
- the table's own constraints, and the revision's round trip over farm rows
  that must survive it;
- production cookie-name rules beyond the implementer's.

Round 2 adds the flows the tablet really runs, end to end through the API:

- "Set up this tablet" signs in with ``tablet_setup`` (no refresh cookie),
  enrols, and ends that exact session: the device cookie survives the
  sign-out and the setup bearer is dead;
- a two-factor owner enrols through the challenge, with an authenticator
  code and with a recovery code;
- a worker's whole shift on an enrolled tablet (PIN sign-in, refresh, End
  shift) never costs the tablet its device cookie;
- the manager link (UI-046) on the server: the tablet's own setup sign-in
  finds this_device, revokes it, and enrols the new farm;
- a worker of this farm who owns another farm can neither list nor revoke
  this farm's tablet, from either farm; a PIN team manager cannot revoke it;
- a revoke racing the tablet's own name read settles cleanly every time.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.config import Settings, get_settings
from app.db import get_engine, get_sessionmaker
from app.main import create_app
from app.models import SecurityEvent, TabletDevice
from app.ratelimit import auth_limiter
from app.security import TOTP_STEP_SECONDS, _totp_code_for_step
from app.utils import utcnow

from .conftest import (
    BACKEND_DIR,
    OWNER_PW,
    create_farm,
    login_and_rotate,
    owner_with_farm,
    register,
)
from .settings_helpers import settings_from_input

MIGRATION = "e7b9d1f3a5c8_tablet_devices.py"
ROSTER = "/api/auth/worker-roster"
TABLETS = "/api/team/tablets"
ATTACKER_IP = "203.0.113.66"


@pytest.fixture(autouse=True)
def _fresh_limiters() -> Iterator[None]:
    from app.api.auth import worker_roster_device_limiter, worker_roster_farm_limiter

    limiters = (auth_limiter, worker_roster_farm_limiter, worker_roster_device_limiter)
    for limiter in limiters:
        limiter.clear()
    yield
    for limiter in limiters:
        limiter.clear()


@pytest.fixture
def limits_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite's conftest switches auth rate limiting off; these tests opt in."""
    monkeypatch.setattr(get_settings(), "auth_rate_limit_enabled", True)


def _browser(ip: str) -> httpx.AsyncClient:
    """One browser at one address, with its own cookie jar, on the shared app state."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=create_app(), raise_app_exceptions=False, client=(ip, 51000)
        ),
        base_url="http://test",
    )


def _cookie_name() -> str:
    return get_settings().tablet_cookie_name


def _token(browser: httpx.AsyncClient) -> str:
    token = browser.cookies.get(_cookie_name())
    assert token is not None, browser.cookies
    return token


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _with_cookie(token: str) -> dict[str, str]:
    return {"Cookie": f"{_cookie_name()}={token}"}


def _window() -> int:
    return get_settings().auth_rate_limit_window_seconds


async def _enrol(
    browser: httpx.AsyncClient, headers: dict[str, str], **body: object
) -> dict[str, object]:
    enrolled = await browser.post(TABLETS, json=body, headers=headers)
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


async def _row(device_id: object) -> TabletDevice:
    async with get_sessionmaker()() as db:
        row = await db.get(TabletDevice, int(str(device_id)))
        assert row is not None
        return row


async def _set_times(
    device_id: object,
    *,
    created_ago: timedelta,
    last_seen_ago: timedelta | None,
) -> None:
    now = utcnow()
    async with get_sessionmaker()() as db:
        await db.execute(
            update(TabletDevice)
            .where(TabletDevice.id == int(str(device_id)))
            .values(
                created_at=now - created_ago,
                last_seen_at=None if last_seen_ago is None else now - last_seen_ago,
            )
        )
        await db.commit()


def _saturate_farm(farm_id: int) -> None:
    """The farm's anonymous budget spent 'from elsewhere' (charges only the farm bucket)."""
    import app.api.auth as auth_api

    for _ in range(auth_api._WORKER_ROSTER_FARM_MAX_ATTEMPTS):
        auth_api.worker_roster_farm_limiter.record(
            auth_api.WORKER_ROSTER_FARM_SCOPE,
            str(farm_id),
            window_seconds=_window(),
            max_attempts=auth_api._WORKER_ROSTER_FARM_MAX_ATTEMPTS,
        )


def _farm_bucket_charged(farm_id: int) -> bool:
    import app.api.auth as auth_api

    return auth_api.worker_roster_farm_limiter.has_attempts(
        auth_api.WORKER_ROSTER_FARM_SCOPE, str(farm_id)
    )


def _address_bucket_charged(ip: str) -> bool:
    import app.api.auth as auth_api

    return auth_limiter.has_attempts(auth_api.WORKER_ROSTER_SCOPE, ip)


def _device_bucket_charged(token: str) -> bool:
    import app.api.auth as auth_api

    return auth_api.worker_roster_device_limiter.has_attempts(
        auth_api.WORKER_ROSTER_DEVICE_SCOPE, _digest(token)
    )


async def _role(
    client: httpx.AsyncClient, owner: dict[str, str], name: str, perms: list[str]
) -> int:
    role = await client.post(
        "/api/team/roles", json={"name": name, "permissions": perms}, headers=owner
    )
    assert role.status_code == 201, role.text
    return int(role.json()["id"])


async def _pin_member(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    email: str,
    *,
    pin: str = "4321",
    perms: tuple[str, ...] = ("tasks.view", "tasks.complete"),
    name: str = "Lakshmi",
) -> int:
    role_id = await _role(client, owner, f"Role {email}", list(perms))
    created = await client.post(
        "/api/team/workers",
        json={"name": name, "email": email, "role_id": role_id, "pin": pin},
        headers={**owner, "Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


async def _password_member(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    email: str,
    *,
    perms: tuple[str, ...],
    name: str,
) -> tuple[int, dict[str, str]]:
    role_id = await _role(client, owner, f"Role {email}", list(perms))
    created = await client.post(
        "/api/team/workers",
        json={"name": name, "email": email, "role_id": role_id, "password": "member-pass-123"},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    bearer = await login_and_rotate(client, email, "member-pass-123")
    return int(created.json()["id"]), {**bearer, "X-Farm-Id": owner["X-Farm-Id"]}


async def _pin_session(
    client: httpx.AsyncClient, farm_id: int, membership_id: int, pin: str
) -> dict[str, str]:
    signed_in = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": pin},
    )
    assert signed_in.status_code == 200, signed_in.text
    return {
        "Authorization": f"Bearer {signed_in.json()['access_token']}",
        "X-Farm-Id": str(farm_id),
    }


# ---------------------------------------------------------------------------
# The finding's scenario, end to end
# ---------------------------------------------------------------------------


async def test_the_findings_attacker_blanks_an_unenrolled_tablet_but_never_an_enrolled_one(
    client: httpx.AsyncClient, limits_on: None
) -> None:
    """x-tenancy-platform-2 / be-auth-api-5: one address loops the roster 30
    times; every un-enrolled tablet on the farm then gets 429 (the anonymous
    path is unchanged), while the tablet a manager enrolled keeps its names,
    call after call, and the PIN pad behind a name signs the worker in."""
    owner = await owner_with_farm(client, email="s02i-scenario-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_member(client, owner, "s02i-scenario-worker@farm.in")
    async with (
        _browser(ATTACKER_IP) as attacker,
        _browser("198.51.100.20") as old_tablet,
        _browser("198.51.100.21") as tablet,
    ):
        await _enrol(tablet, owner, label="Shed tablet")
        for _ in range(30):
            probe = await attacker.get(ROSTER, params={"farm_id": farm_id})
            assert probe.status_code == 200, probe.text
        assert (await attacker.get(ROSTER, params={"farm_id": farm_id})).status_code == 429

        # A tablet pinned before this release takes the anonymous path: blanked.
        blanked = await old_tablet.get(ROSTER, params={"farm_id": farm_id})
        assert blanked.status_code == 429, blanked.text
        assert not _address_bucket_charged("198.51.100.20")

        # The enrolled tablet: names every time, from its own budget.
        for _ in range(5):
            names = await tablet.get(ROSTER, params={"farm_id": farm_id})
            assert names.status_code == 200, names.text
            assert [item["membership_id"] for item in names.json()["items"]] == [membership_id]
        assert not _address_bucket_charged("198.51.100.21")
        assert _device_bucket_charged(_token(tablet))

        # Tapping the name opens the PIN pad, and the PIN signs the worker in.
        signed_in = await tablet.post(
            "/api/auth/worker-login",
            json={"farm_id": farm_id, "membership_id": membership_id, "pin": "4321"},
        )
        assert signed_in.status_code == 200, signed_in.text

        # The attacker is still refused.
        assert (await attacker.get(ROSTER, params={"farm_id": farm_id})).status_code == 429


# ---------------------------------------------------------------------------
# The device budget
# ---------------------------------------------------------------------------


async def test_a_spent_device_budget_never_spends_the_anonymous_budgets_until_revoked(
    client: httpx.AsyncClient, limits_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "worker_roster_device_max_attempts", 2)
    owner = await owner_with_farm(client, email="s02i-spent-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    ip = "198.51.100.30"
    async with _browser(ip) as tablet:
        device = await _enrol(tablet, owner)
        for _ in range(2):
            ok = await tablet.get(ROSTER, params={"farm_id": farm_id})
            assert ok.status_code == 200, ok.text
        for _ in range(3):
            spent = await tablet.get(ROSTER, params={"farm_id": farm_id})
            assert spent.status_code == 429, spent.text
            assert spent.headers["Retry-After"] == str(_window())
            assert "set-cookie" not in spent.headers
        # A refused device call never falls through to the anonymous path.
        assert not _farm_bucket_charged(farm_id)
        assert not _address_bucket_charged(ip)

        # Revoked, the same cookie is anonymous: the anonymous budgets admit
        # it and are charged, and no cookie is renewed.
        revoked = await client.delete(f"{TABLETS}/{device['id']}", headers=owner)
        assert revoked.status_code == 204, revoked.text
        anonymous = await tablet.get(ROSTER, params={"farm_id": farm_id})
        assert anonymous.status_code == 200, anonymous.text
        assert "set-cookie" not in anonymous.headers
        assert _farm_bucket_charged(farm_id)
        assert _address_bucket_charged(ip)


async def test_another_farms_roster_read_with_this_cookie_is_anonymous_and_touches_nothing(
    client: httpx.AsyncClient, limits_on: None
) -> None:
    owner = await owner_with_farm(client, email="s02i-foreign-owner@farm.in")
    farm_a = int(owner["X-Farm-Id"])
    other = await create_farm(client, {"Authorization": owner["Authorization"]}, "Second Farm")
    farm_b = int(other["X-Farm-Id"])
    ip = "198.51.100.40"
    async with _browser(ip) as tablet:
        device = await _enrol(tablet, owner)
        foreign = await tablet.get(ROSTER, params={"farm_id": farm_b})
        assert foreign.status_code == 200, foreign.text
        assert "set-cookie" not in foreign.headers
        assert (await _row(device["id"])).last_seen_at is None
        assert _farm_bucket_charged(farm_b)
        assert _address_bucket_charged(ip)
        assert not _device_bucket_charged(_token(tablet))

        own = await tablet.get(ROSTER, params={"farm_id": farm_a})
        assert own.status_code == 200, own.text
        assert own.headers.get("set-cookie", "").startswith(f"{_cookie_name()}=")
        assert (await _row(device["id"])).last_seen_at is not None
        assert not _farm_bucket_charged(farm_a)


async def test_with_rate_limiting_off_an_enrolled_tablet_leaves_no_limiter_bookkeeping(
    client: httpx.AsyncClient,
) -> None:
    """Same rule as the anonymous path: limiting off, no bookkeeping at all."""
    assert get_settings().auth_rate_limit_enabled is False
    owner = await owner_with_farm(client, email="s02i-limits-off-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    ip = "198.51.100.45"
    async with _browser(ip) as tablet:
        device = await _enrol(tablet, owner)
        for _ in range(3):
            ok = await tablet.get(ROSTER, params={"farm_id": farm_id})
            assert ok.status_code == 200, ok.text
        assert not _device_bucket_charged(_token(tablet))
        assert not _address_bucket_charged(ip)
        assert not _farm_bucket_charged(farm_id)
        # The use is still recorded for the Team page.
        assert (await _row(device["id"])).last_seen_at is not None


# ---------------------------------------------------------------------------
# The idle lifetime
# ---------------------------------------------------------------------------


async def test_a_device_inside_its_idle_lifetime_stays_live_and_its_use_renews_it(
    client: httpx.AsyncClient, limits_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    ttl = 24 * 60 * 60
    monkeypatch.setattr(get_settings(), "tablet_device_ttl_seconds", ttl)
    owner = await owner_with_farm(client, email="s02i-ttl-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    margin = timedelta(minutes=10)
    lifetime = timedelta(seconds=ttl)
    async with (
        _browser("198.51.100.50") as used_lately,
        _browser("198.51.100.51") as set_up_lately,
        _browser("198.51.100.52") as never_used,
        _browser("198.51.100.53") as idle,
    ):
        used = await _enrol(used_lately, owner)
        fresh = await _enrol(set_up_lately, owner)
        stale = await _enrol(never_used, owner)
        lapsed = await _enrol(idle, owner)
        await _set_times(used["id"], created_ago=timedelta(days=3), last_seen_ago=lifetime - margin)
        await _set_times(fresh["id"], created_ago=lifetime - margin, last_seen_ago=None)
        await _set_times(stale["id"], created_ago=lifetime + margin, last_seen_ago=None)
        await _set_times(
            lapsed["id"], created_ago=timedelta(days=3), last_seen_ago=lifetime + margin
        )
        _saturate_farm(farm_id)

        # Ten minutes before the lifetime ends: still enrolled, and this use
        # renews both the row and the cookie's Max-Age.
        before = utcnow()
        renewed = await used_lately.get(ROSTER, params={"farm_id": farm_id})
        assert renewed.status_code == 200, renewed.text
        header = renewed.headers.get("set-cookie", "")
        assert header.startswith(f"{_cookie_name()}={_token(used_lately)}")
        assert f"max-age={ttl}" in header.lower()
        seen = (await _row(used["id"])).last_seen_at
        assert seen is not None and seen >= before - timedelta(seconds=5)

        # Set up ten minutes short of the lifetime and never used: enrolled.
        assert (await set_up_lately.get(ROSTER, params={"farm_id": farm_id})).status_code == 200
        # Past it, used or not: anonymous, so the spent farm budget refuses them.
        assert (await never_used.get(ROSTER, params={"farm_id": farm_id})).status_code == 429
        assert (await idle.get(ROSTER, params={"farm_id": farm_id})).status_code == 429
        assert (await _row(stale["id"])).last_seen_at is None

        listed = (await client.get(TABLETS, headers=owner)).json()["items"]
        assert {item["id"] for item in listed} == {used["id"], fresh["id"]}


# ---------------------------------------------------------------------------
# Who may list and revoke
# ---------------------------------------------------------------------------


async def test_only_a_password_team_manager_or_the_owner_lists_or_revokes_every_tablet(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s02i-who-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pin_manager_id = await _pin_member(
        client,
        owner,
        "s02i-who-pin-manager@farm.in",
        pin="8642",
        perms=("team.manage", "tasks.view"),
        name="Pin Manager",
    )
    pin_manager = await _pin_session(client, farm_id, pin_manager_id, "8642")
    _, feeder = await _password_member(
        client,
        owner,
        "s02i-who-feeder@farm.in",
        perms=("tasks.view", "tasks.complete"),
        name="Feeder",
    )
    _, manager = await _password_member(
        client, owner, "s02i-who-manager@farm.in", perms=("team.manage", "tasks.view"), name="Boss"
    )
    async with _browser("198.51.100.60") as one, _browser("198.51.100.61") as two:
        await _enrol(one, owner)
        by_manager = await _enrol(two, manager)
        assert by_manager["created_by_name"] == "Boss"
        token = _token(one)

        # A PIN session never enrols, even holding team.manage, and its
        # refusal leaves the tablet's own device and cookie as they were.
        refused = await one.post(TABLETS, json={}, headers=pin_manager)
        assert refused.status_code == 403, refused.text
        assert _token(one) == token
        for headers in (pin_manager, feeder):
            listed = await client.get(TABLETS, headers=headers)
            assert listed.status_code == 403, listed.text
            every = await client.delete(TABLETS, headers=headers)
            assert every.status_code == 403, every.text
        assert all(row.revoked_at is None for row in await _rows(farm_id))

        # A team manager signed in with a password may.
        listed = await two.get(TABLETS, headers=manager)
        assert listed.status_code == 200, listed.text
        assert [item["this_device"] for item in listed.json()["items"]] == [True, False]
        done = await client.delete(TABLETS, headers=manager)
        assert done.status_code == 200, done.text
        assert done.json() == {"revoked": 2}
    assert all(row.revoked_at is not None for row in await _rows(farm_id))


async def test_a_device_set_up_by_a_manager_who_left_is_still_revoked_and_replaced(
    client: httpx.AsyncClient, limits_on: None
) -> None:
    owner = await owner_with_farm(client, email="s02i-leaver-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id, manager = await _password_member(
        client,
        owner,
        "s02i-leaver@farm.in",
        perms=("team.manage", "tasks.view"),
        name="Tablet Boss",
    )
    async with _browser("198.51.100.70") as tablet, _browser("198.51.100.71") as replay:
        first = await _enrol(tablet, manager)
        old_token = _token(tablet)
        left = await client.put(
            f"/api/team/workers/{membership_id}/status", json={"is_active": False}, headers=owner
        )
        assert left.status_code == 200, left.text

        listed = (await client.get(TABLETS, headers=owner)).json()["items"]
        assert [(item["id"], item["created_by_name"]) for item in listed] == [
            (first["id"], "Tablet Boss")
        ]

        # The owner sets the same tablet up again: the departed manager's
        # device is replaced (only revoked_at changes on that row).
        second = await _enrol(tablet, owner)
        assert second["id"] != first["id"]
        assert (await _row(first["id"])).revoked_at is not None
        assert (await _row(second["id"])).revoked_at is None
        assert _token(tablet) != old_token

        _saturate_farm(farm_id)
        stale = await replay.get(
            ROSTER, params={"farm_id": farm_id}, headers=_with_cookie(old_token)
        )
        assert stale.status_code == 429, stale.text
        assert (await tablet.get(ROSTER, params={"farm_id": farm_id})).status_code == 200
        every = await client.delete(TABLETS, headers=owner)
        assert every.json() == {"revoked": 1}


# ---------------------------------------------------------------------------
# The cap
# ---------------------------------------------------------------------------


async def test_the_cap_counts_only_live_devices(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.team as team_api

    monkeypatch.setattr(team_api, "MAX_LIVE_TABLETS_PER_FARM", 2)
    owner = await owner_with_farm(client, email="s02i-cap-owner@farm.in")
    ttl = get_settings().tablet_device_ttl_seconds
    async with (
        _browser("198.51.100.80") as a,
        _browser("198.51.100.81") as b,
        _browser("198.51.100.82") as c,
        _browser("198.51.100.83") as d,
        _browser("198.51.100.84") as e,
    ):
        device_a = await _enrol(a, owner)
        device_b = await _enrol(b, owner)
        full = await c.post(TABLETS, json={}, headers=owner)
        assert full.status_code == 409, full.text

        # A revoked device frees its place ...
        assert (
            await client.delete(f"{TABLETS}/{device_a['id']}", headers=owner)
        ).status_code == 204
        device_c = await _enrol(c, owner)
        # ... and so does one idle past its lifetime.
        await _set_times(
            device_b["id"],
            created_ago=timedelta(seconds=ttl + 120),
            last_seen_ago=timedelta(seconds=ttl + 60),
        )
        device_d = await _enrol(d, owner)

        still_full = await e.post(TABLETS, json={}, headers=owner)
        assert still_full.status_code == 409, still_full.text
        assert still_full.json()["code"] == "STANDING_QUOTA_CONFLICT"
        assert _cookie_name() not in e.cookies
        listed = (await client.get(TABLETS, headers=owner)).json()["items"]
        assert {item["id"] for item in listed} == {device_c["id"], device_d["id"]}


async def test_two_tablets_enrolling_at_once_cannot_pass_the_cap(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.team as team_api

    monkeypatch.setattr(team_api, "MAX_LIVE_TABLETS_PER_FARM", 1)
    owner = await owner_with_farm(client, email="s02i-race-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with _browser("198.51.100.90") as one, _browser("198.51.100.91") as two:
        answers = await asyncio.gather(
            one.post(TABLETS, json={}, headers=owner),
            two.post(TABLETS, json={}, headers=owner),
        )
        assert sorted(answer.status_code for answer in answers) == [201, 409], [
            answer.text for answer in answers
        ]
        assert [_cookie_name() in browser.cookies for browser in (one, two)].count(True) == 1
    live = [row for row in await _rows(farm_id) if row.revoked_at is None]
    assert len(live) == 1


# ---------------------------------------------------------------------------
# Tenancy across one owner's farms
# ---------------------------------------------------------------------------


async def test_the_same_owner_cannot_reach_one_farms_tablet_through_the_other_farm(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s02i-two-farms-owner@farm.in")
    farm_a = int(owner["X-Farm-Id"])
    other = await create_farm(client, {"Authorization": owner["Authorization"]}, "Second Farm")
    async with _browser("198.51.100.100") as tablet:
        device = await _enrol(tablet, owner)

        crossed = await client.delete(f"{TABLETS}/{device['id']}", headers=other)
        assert crossed.status_code == 404, crossed.text
        assert (await tablet.get(TABLETS, headers=other)).json() == {"items": []}
        assert (await client.delete(TABLETS, headers=other)).json() == {"revoked": 0}
        [row] = await _rows(farm_a)
        assert row.revoked_at is None

        mine = (await tablet.get(TABLETS, headers=owner)).json()["items"]
        assert [(item["id"], item["this_device"]) for item in mine] == [(device["id"], True)]


# ---------------------------------------------------------------------------
# Tokens after a revoke
# ---------------------------------------------------------------------------


async def test_a_tablet_set_up_again_after_a_revoke_gets_a_new_token_and_the_old_stays_dead(
    client: httpx.AsyncClient, limits_on: None
) -> None:
    owner = await owner_with_farm(client, email="s02i-again-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with _browser("198.51.100.110") as tablet, _browser("198.51.100.111") as replay:
        first = await _enrol(tablet, owner)
        old_token = _token(tablet)
        assert (await client.delete(f"{TABLETS}/{first['id']}", headers=owner)).status_code == 204
        second = await _enrol(tablet, owner)
        new_token = _token(tablet)
        assert new_token != old_token
        assert second["id"] != first["id"]

        _saturate_farm(farm_id)
        dead = await replay.get(
            ROSTER, params={"farm_id": farm_id}, headers=_with_cookie(old_token)
        )
        assert dead.status_code == 429, dead.text
        alive = await replay.get(
            ROSTER, params={"farm_id": farm_id}, headers=_with_cookie(new_token)
        )
        assert alive.status_code == 200, alive.text
    rows = await _rows(farm_id)
    assert [row.token_sha256 for row in rows] == [_digest(old_token), _digest(new_token)]
    assert [row.revoked_at is None for row in rows] == [False, True]


# ---------------------------------------------------------------------------
# Labels and the table's own constraints
# ---------------------------------------------------------------------------


async def test_labels_are_trimmed_telugu_fits_and_a_nul_is_refused_not_a_server_error(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s02i-label-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    telugu = "షెడ్ టాబ్లెట్"
    sixty = "క" * 60
    async with _browser("198.51.100.120") as tablet:
        padded = await _enrol(tablet, owner, label="  Shed tablet  ")
        assert padded["label"] == "Shed tablet"
        assert (await _enrol(tablet, owner, label=telugu))["label"] == telugu
        assert (await _enrol(tablet, owner, label=sixty))["label"] == sixty
        assert (await _enrol(tablet, owner, label=None))["label"] is None
        for bad in ("Shed\x00tablet", 7, ["Shed"], {"name": "Shed"}):
            refused = await tablet.post(TABLETS, json={"label": bad}, headers=owner)
            assert refused.status_code == 422, (bad, refused.status_code, refused.text)
    labels = [row.label for row in await _rows(farm_id)]
    assert labels == ["Shed tablet", telugu, sixty, None]


async def test_the_table_refuses_a_malformed_hash_a_blank_label_and_a_duplicate_token(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s02i-constraint-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    rejected: list[dict[str, str]] = [
        {"token_sha256": "A" * 64},
        {"token_sha256": "a" * 63},
        {"token_sha256": "g" * 64},
        {"token_sha256": "b" * 64, "label": "   "},
    ]
    for values in rejected:
        async with get_sessionmaker()() as db:
            db.add(TabletDevice(farm_id=farm_id, **values))
            with pytest.raises(IntegrityError):
                await db.commit()
    async with get_sessionmaker()() as db:
        db.add(TabletDevice(farm_id=farm_id, token_sha256="c" * 64, label="x" * 61))
        with pytest.raises(DBAPIError):
            await db.commit()
    async with get_sessionmaker()() as db:
        db.add(TabletDevice(farm_id=farm_id, token_sha256="d" * 64))
        await db.commit()
    async with get_sessionmaker()() as db:
        db.add(TabletDevice(farm_id=farm_id, token_sha256="d" * 64))
        with pytest.raises(IntegrityError):
            await db.commit()
    assert [row.token_sha256 for row in await _rows(farm_id)] == ["d" * 64]


# ---------------------------------------------------------------------------
# The revision over rows that must survive it
# ---------------------------------------------------------------------------


def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION
    spec = spec_from_file_location("tablet_devices_migration_independent", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    with Operations.context(MigrationContext.configure(connection)):
        getattr(_load_migration(), direction)()


_SURVIVORS = ("farms", "users", "farm_memberships", "roles", "refresh_sessions")


def _survivor_counts(connection: Connection) -> dict[str, int]:
    return {
        table: int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())
        for table in _SURVIVORS
    }


def _table_exists(connection: Connection) -> bool:
    return bool(
        connection.execute(text("SELECT to_regclass('tablet_devices') IS NOT NULL")).scalar_one()
    )


class _Warnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


async def test_the_revision_round_trips_over_farm_rows_that_must_survive_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="s02i-revision-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _pin_member(client, owner, "s02i-revision-worker@farm.in")
    outsider = await owner_with_farm(
        client, email="s02i-revision-outsider@farm.in", farm_name="Outsider Farm"
    )
    outsider_id = int((await client.get("/api/auth/me", headers=outsider)).json()["id"])
    async with _browser("198.51.100.130") as one, _browser("198.51.100.131") as two:
        await _enrol(one, owner)
        await _enrol(two, owner)

    migration_logger = logging.getLogger("alembic.runtime.migration")
    monkeypatch.setattr(migration_logger, "disabled", False)
    previous_level = migration_logger.level
    migration_logger.setLevel(logging.WARNING)
    warnings = _Warnings()
    migration_logger.addHandler(warnings)
    try:
        async with get_engine().connect() as connection:
            transaction = await connection.begin()
            try:
                before = await connection.run_sync(_survivor_counts)
                await connection.run_sync(_run, "downgrade")
                assert await connection.run_sync(_table_exists) is False
                assert await connection.run_sync(_survivor_counts) == before
                assert any("Dropping 2 tablet_devices row(s)" in m for m in warnings.messages), (
                    warnings.messages
                )

                await connection.run_sync(_run, "upgrade")
                assert await connection.run_sync(_table_exists) is True
                assert await connection.run_sync(_survivor_counts) == before
                empty = await connection.execute(text("SELECT count(*) FROM tablet_devices"))
                assert empty.scalar_one() == 0

                # The re-created guard still refuses an outsider as the enroller ...
                savepoint = await connection.begin_nested()
                with pytest.raises(DBAPIError, match="no current or retained affiliation"):
                    await connection.execute(
                        text(
                            "INSERT INTO tablet_devices (farm_id, token_sha256, created_by_user_id)"
                            " VALUES (:farm, :token, :actor)"
                        ),
                        {"farm": farm_id, "token": "e" * 64, "actor": outsider_id},
                    )
                await savepoint.rollback()
                # ... and the re-created table takes a well-formed row.
                await connection.execute(
                    text(
                        "INSERT INTO tablet_devices (farm_id, token_sha256) VALUES (:farm, :token)"
                    ),
                    {"farm": farm_id, "token": "f" * 64},
                )
            finally:
                await transaction.rollback()
    finally:
        migration_logger.removeHandler(warnings)
        migration_logger.setLevel(previous_level)
    # The rollback left the live schema and its two enrolled devices in place.
    assert len(await _rows(farm_id)) == 2


# ---------------------------------------------------------------------------
# Production cookie names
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


def test_production_never_lets_the_tablet_cookie_share_the_refresh_cookies_name() -> None:
    # The refresh cookie's own production name, named explicitly for the tablet.
    with pytest.raises(ValueError, match="must differ"):
        settings_from_input(Settings, _PRODUCTION, tablet_cookie_name="__Host-goatfarm_refresh")
    # Two custom names that collide.
    with pytest.raises(ValueError, match="must differ"):
        settings_from_input(
            Settings,
            _PRODUCTION,
            refresh_cookie_name="__Host-shared",
            tablet_cookie_name="__Host-shared",
        )
    # A custom host-bound name of its own is fine, and stays as given.
    custom = settings_from_input(Settings, _PRODUCTION, tablet_cookie_name="__Host-farm_tablet")
    assert custom.tablet_cookie_name == "__Host-farm_tablet"
    assert custom.refresh_cookie_name == "__Host-goatfarm_refresh"
    # The prefix is case-sensitive, like the refresh cookie's.
    with pytest.raises(ValueError, match="TABLET_COOKIE_NAME"):
        settings_from_input(Settings, _PRODUCTION, tablet_cookie_name="__host-herdly_tablet")


# ---------------------------------------------------------------------------
# Round 2: the flows the tablet really runs, end to end through the API
# ---------------------------------------------------------------------------


async def _tablet_setup_sign_in(
    browser: httpx.AsyncClient, email: str, password: str
) -> dict[str, str]:
    """The setup's own sign-in, exactly as the tablet sends it: a temporary
    manager grant that must never replace a worker's browser cookie."""
    signed_in = await browser.post(
        "/api/auth/login", json={"email": email, "password": password, "tablet_setup": True}
    )
    assert signed_in.status_code == 200, signed_in.text
    body = signed_in.json()
    assert body["mfa_token"] is None and body["access_token"], body
    return {"Authorization": f"Bearer {body['access_token']}"}


def _refresh_cookie_name() -> str:
    return get_settings().refresh_cookie_name


async def _tablet_events() -> list[tuple[str, int, int]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(SecurityEvent.event, SecurityEvent.targets)
                .where(SecurityEvent.event.like("team.tablet.%"))
                .order_by(SecurityEvent.id)
            )
        ).all()
    return [
        (event, int(targets["farm_id"]), int(targets.get("tablet_id") or 0))
        for event, targets in rows
    ]


def _totp_code(secret: str, *, drift: int = 0) -> str:
    step = int(datetime.now(UTC).timestamp() // TOTP_STEP_SECONDS) + drift
    return _totp_code_for_step(secret, step)


async def test_the_tablets_own_setup_sign_in_enrols_it_and_ending_that_sign_in_keeps_the_device(
    client: httpx.AsyncClient, limits_on: None
) -> None:
    """The frontend's setup: login with tablet_setup (no refresh cookie), POST
    the enrolment with that bearer, then logout-session. The device cookie
    must outlive the setup session, and the setup bearer must not."""
    email = "s02r2-setup-owner@farm.in"
    owner = await owner_with_farm(client, email=email)
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_member(client, owner, "s02r2-setup-worker@farm.in")
    async with _browser("198.51.100.140") as tablet:
        setup = await _tablet_setup_sign_in(tablet, email, OWNER_PW)
        # A temporary manager grant: no refresh cookie on the shared tablet.
        assert _refresh_cookie_name() not in tablet.cookies
        on_farm = {**setup, "X-Farm-Id": str(farm_id)}
        device = await _enrol(tablet, on_farm)
        assert device["this_device"] is True and device["farm_id"] == farm_id
        token = _token(tablet)

        ended = await tablet.post("/api/auth/logout-session", headers=setup)
        assert ended.status_code == 204, ended.text
        assert _token(tablet) == token
        dead = await tablet.get(TABLETS, headers=on_farm)
        assert dead.status_code == 401, dead.text

        # Nobody elsewhere can starve it now: its names come from its own budget.
        _saturate_farm(farm_id)
        names = await tablet.get(ROSTER, params={"farm_id": farm_id})
        assert names.status_code == 200, names.text
        assert [item["membership_id"] for item in names.json()["items"]] == [membership_id]
        assert _device_bucket_charged(token)
        assert not _address_bucket_charged("198.51.100.140")
    assert (await _row(device["id"])).revoked_at is None
    assert await _tablet_events() == [("team.tablet.enrolled", farm_id, int(str(device["id"])))]


async def test_a_two_factor_owner_enrols_through_the_challenge_with_a_code_or_a_recovery_code(
    client: httpx.AsyncClient,
) -> None:
    """The setup and the manager link take a TOTP or recovery code; the
    challenge's grant is the same temporary setup grant and may enrol."""
    email = "s02r2-totp-owner@farm.in"
    headers = await register(client, email)
    owner = await create_farm(client, headers, "Two Factor Farm")
    farm_id = int(owner["X-Farm-Id"])
    enrolment = await client.post(
        "/api/auth/totp/enroll", json={"current_password": OWNER_PW}, headers=headers
    )
    assert enrolment.status_code == 200, enrolment.text
    secret = str(enrolment.json()["secret"])
    confirmed = await client.post(
        "/api/auth/totp/confirm", json={"code": _totp_code(secret)}, headers=headers
    )
    assert confirmed.status_code == 200, confirmed.text
    recovery_codes = [str(code) for code in confirmed.json()["codes"]]

    async def challenge(browser: httpx.AsyncClient, code: str) -> dict[str, str]:
        first = await browser.post(
            "/api/auth/login",
            json={"email": email, "password": OWNER_PW, "tablet_setup": True},
        )
        assert first.status_code == 200, first.text
        assert first.json()["access_token"] is None and first.json()["mfa_token"]
        second = await browser.post(
            "/api/auth/totp/challenge",
            json={"mfa_token": first.json()["mfa_token"], "code": code},
        )
        assert second.status_code == 200, second.text
        # Still the temporary setup grant: no refresh cookie on the tablet.
        assert _refresh_cookie_name() not in browser.cookies
        return {
            "Authorization": f"Bearer {second.json()['access_token']}",
            "X-Farm-Id": str(farm_id),
        }

    async with _browser("198.51.100.141") as one, _browser("198.51.100.142") as two:
        # The confirm spent this step's code; the next step's is inside the drift window.
        by_code = await challenge(one, _totp_code(secret, drift=1))
        first = await _enrol(one, by_code)
        by_recovery = await challenge(two, recovery_codes[0])
        second = await _enrol(two, by_recovery)
        listed = (await two.get(TABLETS, headers=by_recovery)).json()["items"]
        assert [(item["id"], item["this_device"]) for item in listed] == [
            (second["id"], True),
            (first["id"], False),
        ]


async def test_a_workers_whole_shift_on_an_enrolled_tablet_never_costs_it_the_device(
    client: httpx.AsyncClient, limits_on: None
) -> None:
    """security-07's End shift and the PIN session's refresh run on the same
    tablet as the device cookie: neither may delete or replace it."""
    owner = await owner_with_farm(client, email="s02r2-shift-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_member(client, owner, "s02r2-shift-worker@farm.in", pin="4321")
    ip = "198.51.100.143"
    async with _browser(ip) as tablet:
        await _enrol(tablet, owner)
        token = _token(tablet)
        for _shift in range(2):
            names = await tablet.get(ROSTER, params={"farm_id": farm_id})
            assert names.status_code == 200, names.text
            signed_in = await tablet.post(
                "/api/auth/worker-login",
                json={"farm_id": farm_id, "membership_id": membership_id, "pin": "4321"},
            )
            assert signed_in.status_code == 200, signed_in.text
            assert _refresh_cookie_name() in tablet.cookies
            refreshed = await tablet.post("/api/auth/refresh")
            assert refreshed.status_code == 200, refreshed.text
            ended = await tablet.post(
                "/api/auth/logout",
                headers={"Authorization": f"Bearer {refreshed.json()['access_token']}"},
            )
            assert ended.status_code == 204, ended.text
            # End shift removed the worker's cookie and nothing else.
            assert _refresh_cookie_name() not in tablet.cookies
            assert _token(tablet) == token

        _saturate_farm(farm_id)
        after = await tablet.get(ROSTER, params={"farm_id": farm_id})
        assert after.status_code == 200, after.text
        assert not _address_bucket_charged(ip)


async def test_the_manager_link_releases_this_tablet_on_the_server_and_enrols_the_new_farm(
    client: httpx.AsyncClient, limits_on: None
) -> None:
    """UI-046 on the server: the owner signs in on the tablet itself, the list
    marks this tablet's device, the DELETE revokes it (its cookie is then
    anonymous), and the setup for the other farm enrols there."""
    email = "s02r2-move-owner@farm.in"
    owner_a = await owner_with_farm(client, email=email, farm_name="Tablet Farm")
    farm_a = int(owner_a["X-Farm-Id"])
    owner_b = await create_farm(client, {"Authorization": owner_a["Authorization"]}, "Hill Farm")
    farm_b = int(owner_b["X-Farm-Id"])
    async with _browser("198.51.100.144") as tablet, _browser("198.51.100.145") as replay:
        before = await _enrol(tablet, owner_a, label="Shed tablet")
        other_a = await _enrol(replay, owner_a, label="Office tablet")
        old_token = _token(tablet)

        setup = await _tablet_setup_sign_in(tablet, email, OWNER_PW)
        on_a = {**setup, "X-Farm-Id": str(farm_a)}
        listed = (await tablet.get(TABLETS, headers=on_a)).json()["items"]
        mine = [item for item in listed if item["this_device"]]
        assert [item["id"] for item in mine] == [before["id"]]
        released = await tablet.delete(f"{TABLETS}/{before['id']}", headers=on_a)
        assert released.status_code == 204, released.text

        # The tablet's old cookie opens nothing now: the farm's spent anonymous
        # budget refuses it, as it refuses any caller without a device.
        _saturate_farm(farm_a)
        stale = await tablet.get(ROSTER, params={"farm_id": farm_a})
        assert stale.status_code == 429, stale.text
        assert _token(tablet) == old_token

        moved = await _enrol(tablet, {**setup, "X-Farm-Id": str(farm_b)})
        assert moved["farm_id"] == farm_b
        assert _token(tablet) != old_token
        ended = await tablet.post("/api/auth/logout-session", headers=setup)
        assert ended.status_code == 204, ended.text

        _saturate_farm(farm_b)
        assert (await tablet.get(ROSTER, params={"farm_id": farm_b})).status_code == 200
        # Farm A keeps only its other tablet; farm B has this one.
        left_a = (await client.get(TABLETS, headers=owner_a)).json()["items"]
        assert [item["id"] for item in left_a] == [other_a["id"]]
        on_b = (await tablet.get(TABLETS, headers=owner_b)).json()["items"]
        assert [(item["id"], item["this_device"]) for item in on_b] == [(moved["id"], True)]
    assert await _tablet_events() == [
        ("team.tablet.enrolled", farm_a, int(str(before["id"]))),
        ("team.tablet.enrolled", farm_a, int(str(other_a["id"]))),
        ("team.tablet.revoked", farm_a, int(str(before["id"]))),
        ("team.tablet.enrolled", farm_b, int(str(moved["id"]))),
    ]


async def test_a_worker_who_owns_another_farm_cannot_release_this_farms_tablet(
    client: httpx.AsyncClient,
) -> None:
    """The tablet's farm is in this account's farm list, so the tablet asks
    the server: a plain worker here (owner elsewhere) is refused on this farm
    and cannot reach this farm's device through their own."""
    owner = await owner_with_farm(client, email="s02r2-cross-owner@farm.in")
    farm_a = int(owner["X-Farm-Id"])
    worker_email = "s02r2-cross-worker@farm.in"
    _membership, worker = await _password_member(
        client, owner, worker_email, perms=("tasks.view", "tasks.complete"), name="Feeder"
    )
    own = await create_farm(client, {"Authorization": worker["Authorization"]}, "Feeder Farm")
    farm_b = int(own["X-Farm-Id"])
    async with _browser("198.51.100.146") as tablet:
        device = await _enrol(tablet, owner)
        setup = await _tablet_setup_sign_in(tablet, worker_email, "member-pass-123!r1")
        farms = (await tablet.get("/api/auth/farms", headers=setup)).json()
        assert {farm["id"] for farm in farms} == {farm_a, farm_b}

        on_a = {**setup, "X-Farm-Id": str(farm_a)}
        on_b = {**setup, "X-Farm-Id": str(farm_b)}
        assert (await tablet.get(TABLETS, headers=on_a)).status_code == 403
        assert (await tablet.delete(f"{TABLETS}/{device['id']}", headers=on_a)).status_code == 403
        assert (await tablet.delete(TABLETS, headers=on_a)).status_code == 403
        # As the owner of their own farm: nothing of farm A is visible or reachable.
        assert (await tablet.get(TABLETS, headers=on_b)).json() == {"items": []}
        assert (await tablet.delete(f"{TABLETS}/{device['id']}", headers=on_b)).status_code == 404
        assert (await tablet.delete(TABLETS, headers=on_b)).json() == {"revoked": 0}
    assert (await _row(device["id"])).revoked_at is None
    assert [event for event, _farm, _tablet in await _tablet_events()] == ["team.tablet.enrolled"]


async def test_a_pin_team_manager_on_the_tablet_cannot_revoke_its_device(
    client: httpx.AsyncClient,
) -> None:
    """UI-046's server rule names a password session: a worker holding
    team.manage, signed in by PIN on the tablet itself, cannot unpin it."""
    owner = await owner_with_farm(client, email="s02r2-pin-revoke-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pin_manager_id = await _pin_member(
        client,
        owner,
        "s02r2-pin-revoke-manager@farm.in",
        pin="8642",
        perms=("team.manage", "tasks.view"),
        name="Pin Manager",
    )
    async with _browser("198.51.100.147") as tablet:
        device = await _enrol(tablet, owner)
        session = await _pin_session(tablet, farm_id, pin_manager_id, "8642")
        refused = await tablet.delete(f"{TABLETS}/{device['id']}", headers=session)
        assert refused.status_code == 403, refused.text
        listed = await tablet.get(TABLETS, headers=session)
        assert listed.status_code == 403, listed.text
    assert (await _row(device["id"])).revoked_at is None


async def test_a_revoke_racing_the_tablets_own_name_read_settles_cleanly(
    client: httpx.AsyncClient, limits_on: None
) -> None:
    """The roster records a fresh device's first use while a manager revokes
    it: both answer, nothing deadlocks, and the cookie is dead afterwards
    whichever committed first."""
    import app.api.auth as auth_api

    owner = await owner_with_farm(client, email="s02r2-race-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with _browser("198.51.100.148") as tablet:
        for _round in range(4):
            device = await _enrol(tablet, owner)
            read, revoke = await asyncio.wait_for(
                asyncio.gather(
                    tablet.get(ROSTER, params={"farm_id": farm_id}),
                    client.delete(f"{TABLETS}/{device['id']}", headers=owner),
                ),
                timeout=30,
            )
            assert read.status_code == 200, read.text
            assert revoke.status_code == 204, revoke.text
            assert (await _row(device["id"])).revoked_at is not None
            _saturate_farm(farm_id)
            dead = await tablet.get(ROSTER, params={"farm_id": farm_id})
            assert dead.status_code == 429, dead.text
            auth_api.worker_roster_farm_limiter.clear()
            auth_limiter.clear()
    assert all(row.revoked_at is not None for row in await _rows(farm_id))
