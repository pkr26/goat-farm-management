"""Independent tests for security-13 (be-team-owner-7), written by the tester.

A shed tablet is stolen mid-shift; the owner deactivates the workers signed in
on it and reactivates them the next day without rotating their PINs. The fix
revokes a membership's tablet (PIN) refresh families when it is deactivated,
records how many signed-in tablets that ended, and a data revision revokes the
PIN rows still held by memberships deactivated before the release.

These tests aim at what the implementer's own tests leave out: sign-ins and
refreshes that hold the membership BEFORE the deactivation arrives, two
deactivations at once, a replay inside the rotation grace after reactivation
(no false theft alarm), every refused deactivation (tenancy, permission,
ceiling, self-service, validation) revoking nothing, a no-op "activate", rows
that are expired or already revoked, and the data revision over a realistic
mix of rows under a non-UTC session time zone, then end to end through the API.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

import app.api.auth as auth_api
import app.api.team as team_api
import app.deps as deps_api
from app.core.config import get_settings
from app.db import get_engine, get_sessionmaker
from app.main import create_app
from app.models import FarmMembership, RefreshSession, SecurityEvent, User
from app.ratelimit import auth_limiter
from app.utils import utcnow

from .conftest import login_and_rotate, owner_with_farm, register
from .type_helpers import Headers, json_int, json_object

COOKIE = get_settings().refresh_cookie_name
WORKER_PW = "workerpass123"
REVISION = "d0e2f4a6b8c1"
PARENT = "c6e8a0b2d4f7"
MIGRATION = f"{REVISION}_revoke_inactive_membership_pin_sessions.py"
WAIT = 30.0


@pytest.fixture(autouse=True)
def _clear_auth_limiter() -> Iterator[None]:
    auth_limiter.clear()
    yield
    auth_limiter.clear()


# --- helpers ---------------------------------------------------------------


@asynccontextmanager
async def _device() -> AsyncIterator[httpx.AsyncClient]:
    """One device with its own cookie jar (so its own refresh session)."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
        base_url="http://test",
    ) as device:
        yield device


def _present(device: httpx.AsyncClient, cookie: str) -> None:
    device.cookies.clear()
    device.cookies.set(COOKIE, cookie, domain="test.local", path="/")


def _jar(device: httpx.AsyncClient) -> str:
    cookie = device.cookies.get(COOKIE)
    assert cookie, "the device holds no refresh cookie"
    return cookie


async def _role(
    client: httpx.AsyncClient, owner: Headers, name: str, permissions: list[str] | None = None
) -> int:
    created = await client.post(
        "/api/team/roles",
        json={"name": name, "permissions": permissions or ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    return json_int(json_object(created.json())["id"])


async def _pin_worker(
    client: httpx.AsyncClient,
    owner: Headers,
    email: str,
    pin: str = "4321",
    permissions: list[str] | None = None,
) -> int:
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Shed Worker",
            "email": email,
            "role_id": await _role(client, owner, f"Shed duties {email}", permissions),
            "pin": pin,
        },
        headers=owner | {"Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return json_int(json_object(created.json())["id"])


async def _password_worker(
    client: httpx.AsyncClient, owner: Headers, email: str, permissions: list[str]
) -> int:
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Office Worker",
            "email": email,
            "password": WORKER_PW,
            "role_id": await _role(client, owner, f"Office duties {email}", permissions),
        },
        headers=owner | {"Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return json_int(json_object(created.json())["id"])


async def _seed_membership(client: httpx.AsyncClient, owner: Headers, email: str) -> int:
    """Attach an existing self-registered account to the owner's farm."""
    role_id = await _role(client, owner, f"Seeded duties {email}")
    async with get_sessionmaker()() as db:
        user_id = (await db.execute(select(User.id).where(User.email == email))).scalar_one()
        membership = FarmMembership(
            farm_id=int(owner["X-Farm-Id"]),
            user_id=user_id,
            role_id=role_id,
            is_active=True,
            account_provisioned_by_farm=False,
        )
        db.add(membership)
        await db.commit()
        return membership.id


async def _reset_pin(
    client: httpx.AsyncClient, owner: Headers, membership_id: int, pin: str
) -> None:
    rotated = await client.post(
        f"/api/team/workers/{membership_id}/reset-pin", headers=owner, json={"pin": pin}
    )
    assert rotated.status_code == 200, rotated.text


async def _put_status(
    client: httpx.AsyncClient, actor: Headers, membership_id: int, body: object
) -> httpx.Response:
    return await client.put(f"/api/team/workers/{membership_id}/status", headers=actor, json=body)


async def _set_active(
    client: httpx.AsyncClient, actor: Headers, membership_id: int, active: bool
) -> None:
    changed = await _put_status(client, actor, membership_id, {"is_active": active})
    assert changed.status_code == 200, changed.text
    assert json_object(changed.json())["is_active"] is active


async def _tablet(device: httpx.AsyncClient, farm_id: int, membership_id: int, pin: str) -> Headers:
    signed_in = await device.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": pin},
    )
    assert signed_in.status_code == 200, signed_in.text
    return {
        "Authorization": f"Bearer {signed_in.json()['access_token']}",
        "X-Farm-Id": str(farm_id),
    }


def _bearer(response: httpx.Response, farm_id: int) -> Headers:
    return {
        "Authorization": f"Bearer {response.json()['access_token']}",
        "X-Farm-Id": str(farm_id),
    }


async def _status_events(membership_id: int) -> list[tuple[bool, bool, int | None]]:
    async with get_sessionmaker()() as db:
        events = await db.scalars(
            select(SecurityEvent)
            .where(SecurityEvent.event == "team.worker.status_change")
            .order_by(SecurityEvent.id)
        )
        return [
            (
                bool(event.targets["from_is_active"]),
                bool(event.targets["to_is_active"]),
                event.targets.get("revoked_pin_sessions"),
            )
            for event in events
            if event.targets.get("membership_id") == membership_id
        ]


async def _event_count(name: str) -> int:
    async with get_sessionmaker()() as db:
        return int(
            await db.scalar(
                select(func.count()).select_from(SecurityEvent).where(SecurityEvent.event == name)
            )
            or 0
        )


async def _pin_rows(membership_id: int, *, unrevoked_only: bool = True) -> int:
    async with get_sessionmaker()() as db:
        statement = (
            select(func.count())
            .select_from(RefreshSession)
            .where(
                RefreshSession.session_origin == "PIN",
                RefreshSession.membership_id == membership_id,
            )
        )
        if unrevoked_only:
            statement = statement.where(RefreshSession.revoked_at.is_(None))
        return int(await db.scalar(statement) or 0)


async def _user_id(email: str) -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(User.id).where(User.email == email))).scalar_one()


async def _lock_waiters(db: AsyncSession) -> int:
    return int(
        await db.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
        )
        or 0
    )


async def _await_lock_waiter() -> bool:
    """True once some backend of this database waits on a row lock."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT
    async with get_sessionmaker()() as observer:
        while loop.time() < deadline:
            if await _lock_waiters(observer) > 0:
                return True
            # pg_stat_activity is a per-transaction snapshot.
            await observer.rollback()
            await asyncio.sleep(0.025)
    return False


async def _tablet_is_live(device: httpx.AsyncClient, headers: Headers) -> None:
    assert (await device.get("/api/tasks", headers=headers)).status_code == 200
    refreshed = await device.post("/api/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text


# ---------------------------------------------------------------------------
# 1. A PIN sign-in that holds the membership first is ended by the deactivation
# ---------------------------------------------------------------------------
async def test_a_pin_sign_in_holding_the_membership_first_is_ended_by_the_deactivation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sign-in has minted its row under Membership FOR SHARE when the
    owner's deactivation arrives. The deactivation must wait for it, then
    revoke the row it committed; otherwise that brand-new tablet session would
    survive into the reactivation."""
    owner = await owner_with_farm(client, email="s13i-login-first-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13i-login-first@farm.in")
    real_issue = auth_api._issue_tokens
    minted = asyncio.Event()
    release = asyncio.Event()

    async def paused_issue(*args: Any, **kwargs: Any) -> Any:
        out = await real_issue(*args, **kwargs)
        scope = kwargs.get("scope")
        if (
            scope is not None
            and scope.origin == "PIN"
            and kwargs.get("replacement_for") is None
            and not release.is_set()
        ):
            minted.set()
            await asyncio.wait_for(release.wait(), timeout=WAIT)
        return out

    monkeypatch.setattr(auth_api, "_issue_tokens", paused_issue)
    async with _device() as tablet:
        login_task = asyncio.create_task(
            tablet.post(
                "/api/auth/worker-login",
                json={"farm_id": farm_id, "membership_id": membership_id, "pin": "4321"},
            )
        )
        await asyncio.wait_for(minted.wait(), timeout=WAIT)
        status_task = asyncio.create_task(
            _put_status(client, owner, membership_id, {"is_active": False})
        )
        assert await _await_lock_waiter(), "the deactivation should wait on the sign-in"
        assert not status_task.done()
        release.set()
        login = await asyncio.wait_for(login_task, timeout=WAIT)
        assert login.status_code == 200, login.text
        status = await asyncio.wait_for(status_task, timeout=WAIT)
        assert status.status_code == 200, status.text
        headers = _bearer(login, farm_id)
        cookie = _jar(tablet)
        monkeypatch.setattr(auth_api, "_issue_tokens", real_issue)

        assert await _status_events(membership_id) == [(True, False, 1)]
        assert await _pin_rows(membership_id) == 0

        await _set_active(client, owner, membership_id, True)
        _present(tablet, cookie)
        assert (await tablet.post("/api/auth/refresh")).status_code == 401
        assert (await tablet.get("/api/tasks", headers=headers)).status_code == 401


# ---------------------------------------------------------------------------
# 2. A refresh that holds the membership first has its successor ended
# ---------------------------------------------------------------------------
async def test_a_tablet_refresh_holding_the_membership_first_has_its_successor_ended(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="s13i-refresh-first-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13i-refresh-first@farm.in")
    real_issue = auth_api._issue_tokens
    minted = asyncio.Event()
    release = asyncio.Event()

    async def paused_rotation(*args: Any, **kwargs: Any) -> Any:
        out = await real_issue(*args, **kwargs)
        if kwargs.get("replacement_for") is not None and not release.is_set():
            minted.set()
            await asyncio.wait_for(release.wait(), timeout=WAIT)
        return out

    async with _device() as tablet:
        await _tablet(tablet, farm_id, membership_id, "4321")
        monkeypatch.setattr(auth_api, "_issue_tokens", paused_rotation)
        refresh_task = asyncio.create_task(tablet.post("/api/auth/refresh"))
        await asyncio.wait_for(minted.wait(), timeout=WAIT)
        status_task = asyncio.create_task(
            _put_status(client, owner, membership_id, {"is_active": False})
        )
        assert await _await_lock_waiter(), "the deactivation should wait on the refresh"
        assert not status_task.done()
        release.set()
        refreshed = await asyncio.wait_for(refresh_task, timeout=WAIT)
        assert refreshed.status_code == 200, refreshed.text
        status = await asyncio.wait_for(status_task, timeout=WAIT)
        assert status.status_code == 200, status.text
        monkeypatch.setattr(auth_api, "_issue_tokens", real_issue)
        successor = _jar(tablet)
        headers = _bearer(refreshed, farm_id)

        # One family: its consumed predecessor and the live successor are both
        # revoked, and the family is counted once.
        assert await _status_events(membership_id) == [(True, False, 1)]
        assert await _pin_rows(membership_id) == 0
        assert await _pin_rows(membership_id, unrevoked_only=False) == 2

        await _set_active(client, owner, membership_id, True)
        _present(tablet, successor)
        assert (await tablet.post("/api/auth/refresh")).status_code == 401
        assert (await tablet.get("/api/tasks", headers=headers)).status_code == 401


# ---------------------------------------------------------------------------
# 3. A PIN sign-in that arrives while the deactivation holds the locks is refused
# ---------------------------------------------------------------------------
async def test_a_pin_sign_in_racing_the_deactivation_is_refused_and_mints_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="s13i-login-late-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13i-login-late@farm.in")
    real_revoke = deps_api.revoke_membership_pin_sessions
    racing: list[asyncio.Task[httpx.Response]] = []
    blocked: list[bool] = []

    async with _device() as tablet, _device() as replacement:

        async def revoke_with_a_racing_sign_in(
            db: AsyncSession, *, user_id: int, farm_id: int, membership_id: int
        ) -> int:
            racing.append(
                asyncio.create_task(
                    tablet.post(
                        "/api/auth/worker-login",
                        json={"farm_id": farm_id, "membership_id": membership_id, "pin": "4321"},
                    )
                )
            )
            blocked.append(await _await_lock_waiter())
            return await real_revoke(
                db, user_id=user_id, farm_id=farm_id, membership_id=membership_id
            )

        monkeypatch.setattr(
            team_api, "revoke_membership_pin_sessions", revoke_with_a_racing_sign_in
        )
        await _set_active(client, owner, membership_id, False)
        monkeypatch.setattr(team_api, "revoke_membership_pin_sessions", real_revoke)
        assert blocked == [True], "the sign-in should have waited on the deactivation"
        signed_in = await asyncio.wait_for(racing[0], timeout=WAIT)
        assert signed_in.status_code == 401, signed_in.text
        assert tablet.cookies.get(COOKIE) is None
        # No row was minted for the inactive membership.
        assert await _pin_rows(membership_id, unrevoked_only=False) == 0
        assert await _status_events(membership_id) == [(True, False, 0)]

        # After reactivation the worker signs in with the same PIN.
        await _set_active(client, owner, membership_id, True)
        fresh = await _tablet(replacement, farm_id, membership_id, "4321")
        await _tablet_is_live(replacement, fresh)


# ---------------------------------------------------------------------------
# 4. Two deactivations at once: serialized, each tablet counted once
# ---------------------------------------------------------------------------
async def test_two_simultaneous_deactivations_end_the_tablets_once(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13i-double-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13i-double@farm.in")
    async with _device() as shed, _device() as pen, _device() as office:
        await _tablet(shed, farm_id, membership_id, "4321")
        await _tablet(pen, farm_id, membership_id, "4321")
        first, second = await asyncio.wait_for(
            asyncio.gather(
                _put_status(client, owner, membership_id, {"is_active": False}),
                _put_status(office, owner, membership_id, {"is_active": False}),
            ),
            timeout=WAIT,
        )
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
    assert await _status_events(membership_id) == [(True, False, 2), (False, False, 0)]
    assert await _pin_rows(membership_id) == 0


# ---------------------------------------------------------------------------
# 5. A replay inside the rotation grace after reactivation: refused, no alarm
# ---------------------------------------------------------------------------
async def test_a_grace_window_replay_after_reactivation_is_refused_without_a_theft_alarm(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pre-fix, a consumed predecessor presented within the grace window after
    reactivation was answered with its live successor (200). Now both are
    revoked: refused as plain invalid tokens, never as a family-theft event
    (the owner did this on purpose; nothing was stolen from the server's view)."""
    monkeypatch.setattr(get_settings(), "refresh_reuse_grace_seconds", 3600)
    owner = await owner_with_farm(client, email="s13i-grace-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13i-grace@farm.in")
    async with _device() as tablet:
        await _tablet(tablet, farm_id, membership_id, "4321")
        predecessor = _jar(tablet)
        rotated = await tablet.post("/api/auth/refresh")
        assert rotated.status_code == 200, rotated.text
        successor = _jar(tablet)
        assert successor != predecessor
        # Control: inside the grace the predecessor is answered idempotently.
        _present(tablet, predecessor)
        again = await tablet.post("/api/auth/refresh")
        assert again.status_code == 200, again.text
        assert _jar(tablet) == successor

        await _set_active(client, owner, membership_id, False)
        await _set_active(client, owner, membership_id, True)

        for cookie in (predecessor, successor):
            _present(tablet, cookie)
            refused = await tablet.post("/api/auth/refresh")
            assert refused.status_code == 401, refused.text
        assert await _event_count("auth.refresh.family_revoked") == 0
        # End shift on the dead tablet is still a clean 204 and changes nothing.
        ended = await tablet.post("/api/auth/logout")
        assert ended.status_code == 204, ended.text
    assert await _event_count("auth.logout.completed") == 0
    assert await _status_events(membership_id) == [(True, False, 1), (False, True, 0)]


# ---------------------------------------------------------------------------
# 6. Every refused deactivation revokes nothing
# ---------------------------------------------------------------------------
async def test_refused_deactivations_leave_the_tablet_signed_in(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13i-refused-owner@farm.in", farm_name="Farm A")
    other_owner = await owner_with_farm(
        client, email="s13i-refused-other@farm.in", farm_name="Farm B"
    )
    farm_id = int(owner["X-Farm-Id"])
    # The tablet worker's role carries animals.view, above the clerk's ceiling.
    membership_id = await _pin_worker(
        client,
        owner,
        "s13i-refused-worker@farm.in",
        permissions=["tasks.view", "tasks.complete", "animals.view"],
    )
    clerk_id = await _password_worker(
        client,
        owner,
        "s13i-refused-clerk@farm.in",
        ["team.manage", "dashboard.view", "tasks.view", "tasks.complete"],
    )
    await _password_worker(client, owner, "s13i-refused-hand@farm.in", ["tasks.view"])
    async with _device() as tablet, _device() as office, _device() as hand_phone:
        pin = await _tablet(tablet, farm_id, membership_id, "4321")
        clerk = await login_and_rotate(office, "s13i-refused-clerk@farm.in", WORKER_PW)
        clerk_farm = clerk | {"X-Farm-Id": owner["X-Farm-Id"]}
        hand = await login_and_rotate(hand_phone, "s13i-refused-hand@farm.in", WORKER_PW)
        hand_farm = hand | {"X-Farm-Id": owner["X-Farm-Id"]}

        refusals: list[tuple[httpx.AsyncClient, Headers, int, object, int]] = [
            # Another farm's owner, under their own farm: not their membership.
            (client, other_owner, membership_id, {"is_active": False}, 404),
            # Another farm's owner, naming farm A: not a member of farm A.
            (
                client,
                other_owner | {"X-Farm-Id": owner["X-Farm-Id"]},
                membership_id,
                {"is_active": False},
                404,
            ),
            # A worker without team.manage.
            (hand_phone, hand_farm, membership_id, {"is_active": False}, 403),
            # A delegated manager over a role above their ceiling.
            (office, clerk_farm, membership_id, {"is_active": False}, 403),
            # A delegated manager deactivating themselves.
            (office, clerk_farm, clerk_id, {"is_active": False}, 400),
            # Malformed bodies (strict booleans).
            (client, owner, membership_id, {"is_active": "false"}, 422),
            (client, owner, membership_id, {"is_active": 0}, 422),
            (client, owner, membership_id, {}, 422),
        ]
        for device, headers, target, body, expected in refusals:
            refused = await _put_status(device, headers, target, body)
            assert refused.status_code == expected, (headers, body, refused.text)

        assert await _status_events(membership_id) == []
        assert await _status_events(clerk_id) == []
        assert await _pin_rows(membership_id) == 1
        await _tablet_is_live(tablet, pin)


# ---------------------------------------------------------------------------
# 7. "Activate" on an already active member keeps its tablets signed in
# ---------------------------------------------------------------------------
async def test_activating_an_already_active_member_keeps_every_tablet_signed_in(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13i-noop-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13i-noop@farm.in")
    async with _device() as tablet:
        pin = await _tablet(tablet, farm_id, membership_id, "4321")
        await _set_active(client, owner, membership_id, True)
        await _set_active(client, owner, membership_id, True)
        await _tablet_is_live(tablet, pin)
    assert await _status_events(membership_id) == [(True, True, 0), (True, True, 0)]
    assert await _pin_rows(membership_id) == 2


# ---------------------------------------------------------------------------
# 8. Expired and already-revoked rows: not counted, the earlier stamp is kept
# ---------------------------------------------------------------------------
async def test_expired_and_already_revoked_tablet_rows_are_not_counted(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13i-stale-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13i-stale@farm.in")
    user_id = await _user_id("s13i-stale@farm.in")
    earlier = utcnow().replace(microsecond=0) - timedelta(days=2)
    async with _device() as tablet:
        await _tablet(tablet, farm_id, membership_id, "4321")
        async with get_sessionmaker()() as db:
            for label, expires_at, revoked_at in (
                ("expired", utcnow() - timedelta(hours=1), None),
                ("revoked", utcnow() + timedelta(hours=6), earlier),
            ):
                db.add(
                    RefreshSession(
                        user_id=user_id,
                        jti=f"s13i-{label}-{uuid4().hex}",
                        family_id=f"s13i-{label}-{uuid4().hex}",
                        session_origin="PIN",
                        farm_id=farm_id,
                        membership_id=membership_id,
                        expires_at=expires_at,
                        revoked_at=revoked_at,
                        created_at=utcnow() - timedelta(days=3),
                    )
                )
            await db.commit()

        await _set_active(client, owner, membership_id, False)

    # Only the signed-in tablet counts; the expired row is closed off too.
    assert await _status_events(membership_id) == [(True, False, 1)]
    assert await _pin_rows(membership_id) == 0
    async with get_sessionmaker()() as db:
        stamps = {
            jti.split("-")[1]: revoked_at
            for jti, revoked_at in (
                await db.execute(
                    select(RefreshSession.jti, RefreshSession.revoked_at).where(
                        RefreshSession.jti.like("s13i-%")
                    )
                )
            ).all()
        }
    assert stamps["revoked"] == earlier
    assert stamps["expired"] is not None and stamps["expired"] > earlier


# ---------------------------------------------------------------------------
# 9. A password-only worker: nothing to end, the account keeps its session
# ---------------------------------------------------------------------------
async def test_a_password_workers_deactivation_counts_no_tablets_and_keeps_the_account(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13i-pw-owner@farm.in")
    membership_id = await _password_worker(
        client, owner, "s13i-pw-worker@farm.in", ["tasks.view", "tasks.complete"]
    )
    async with _device() as phone:
        worker = await login_and_rotate(phone, "s13i-pw-worker@farm.in", WORKER_PW)
        on_farm = worker | {"X-Farm-Id": owner["X-Farm-Id"]}
        await _set_active(client, owner, membership_id, False)
        assert (await phone.get("/api/tasks", headers=on_farm)).status_code == 404
        await _set_active(client, owner, membership_id, True)
        assert (await phone.get("/api/tasks", headers=on_farm)).status_code == 200
        assert (await phone.post("/api/auth/refresh")).status_code == 200
    assert await _status_events(membership_id) == [(True, False, 0), (False, True, 0)]


# ---------------------------------------------------------------------------
# 10. The data revision over a realistic mix of rows, under a non-UTC session
# ---------------------------------------------------------------------------
def _migration(connection: Connection, direction: str) -> None:
    path = Path(__file__).parents[1] / "alembic" / "versions" / MIGRATION
    spec = spec_from_file_location("s13i_revoke_inactive_membership_pin_sessions", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


_COLUMNS = (
    "id, user_id, session_origin, farm_id, membership_id, jti, family_id, "
    "expires_at, consumed_at, replacement_jti, revoked_at, created_at"
)


def _rows(connection: Connection) -> dict[int, tuple[Any, ...]]:
    rows = connection.execute(text(f"SELECT {_COLUMNS} FROM refresh_sessions ORDER BY id"))
    return {int(row[0]): tuple(row) for row in rows}


async def _row_ids(connection: AsyncConnection, where: str, params: dict[str, Any]) -> set[int]:
    result = await connection.execute(
        text(f"SELECT id FROM refresh_sessions WHERE {where}"), params
    )
    return {int(row_id) for (row_id,) in result}


async def test_the_revision_revokes_only_inactive_memberships_tablet_rows_in_utc(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="s13i-mig-a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="s13i-mig-b@farm.in", farm_name="Farm B")
    farm_a = int(owner_a["X-Farm-Id"])
    farm_b = int(owner_b["X-Farm-Id"])
    gone = await _pin_worker(client, owner_a, "s13i-mig-gone@farm.in", "4321")
    stays = await _pin_worker(client, owner_a, "s13i-mig-stays@farm.in", "5678")
    password_member = await _password_worker(client, owner_a, "s13i-mig-pw@farm.in", ["tasks.view"])
    dual_email = "s13i-mig-dual@farm.in"
    gone_user = await _user_id("s13i-mig-gone@farm.in")
    async with (
        _device() as shed,
        _device() as pen,
        _device() as other,
        _device() as phone,
        _device() as dual_phone,
        _device() as dual_a,
        _device() as dual_b,
    ):
        await _tablet(shed, farm_a, gone, "4321")
        assert (await shed.post("/api/auth/refresh")).status_code == 200
        await _tablet(pen, farm_a, gone, "4321")
        await _tablet(other, farm_a, stays, "5678")
        await login_and_rotate(phone, "s13i-mig-pw@farm.in", WORKER_PW)
        await register(dual_phone, dual_email)
        dual_on_a = await _seed_membership(client, owner_a, dual_email)
        dual_on_b = await _seed_membership(client, owner_b, dual_email)
        await _reset_pin(client, owner_a, dual_on_a, "2468")
        await _reset_pin(client, owner_b, dual_on_b, "1357")
        await _tablet(dual_a, farm_a, dual_on_a, "2468")
        await _tablet(dual_b, farm_b, dual_on_b, "1357")
    dual_user = await _user_id(dual_email)

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            # A non-UTC session must not shift the stamp by +05:30.
            await connection.execute(text("SET LOCAL TIME ZONE 'Asia/Kolkata'"))
            earlier = (
                await connection.execute(text("SELECT timezone('UTC', now())"))
            ).scalar_one() - timedelta(days=1)
            # Rows seeded straight into the table: an expired tablet row and a
            # tablet row the owner had already revoked, both on the gone member.
            for label, expires_at, revoked_at in (
                ("expired", earlier - timedelta(days=1), None),
                ("revoked", earlier + timedelta(days=2), earlier),
            ):
                await connection.execute(
                    text(
                        "INSERT INTO refresh_sessions (user_id, jti, family_id, "
                        "session_origin, farm_id, membership_id, expires_at, revoked_at, "
                        "created_at) VALUES (:u, :j, :f, 'PIN', :farm, :m, :exp, :rev, :at)"
                    ),
                    {
                        "u": gone_user,
                        "j": f"s13i-mig-{label}",
                        "f": f"s13i-mig-{label}-family",
                        "farm": farm_a,
                        "m": gone,
                        "exp": expires_at,
                        "rev": revoked_at,
                        "at": earlier - timedelta(days=2),
                    },
                )
            # Deactivations committed before this release flipped is_active only.
            await connection.execute(
                text("UPDATE farm_memberships SET is_active = false WHERE id = ANY(:ids)"),
                {"ids": [gone, dual_on_a, password_member]},
            )
            expected = await _row_ids(
                connection,
                "session_origin = 'PIN' AND revoked_at IS NULL AND membership_id = ANY(:m)",
                {"m": [gone, dual_on_a]},
            )
            pre_revoked = await _row_ids(connection, "jti = 's13i-mig-revoked'", {})
            dual_b_rows = await _row_ids(connection, "membership_id = :m", {"m": dual_on_b})
            stays_rows = await _row_ids(connection, "membership_id = :m", {"m": stays})
            password_rows = await _row_ids(connection, "session_origin = 'PASSWORD'", {})
            # gone: consumed + successor + second tablet + the expired row; dual on A: one.
            assert len(expected) == 5
            assert len(dual_b_rows) == 1 and len(stays_rows) == 1
            # Owners, the password worker and the dual account's phone.
            assert len(password_rows) >= 4
            before = await connection.run_sync(_rows)
            now_utc = (await connection.execute(text("SELECT timezone('UTC', now())"))).scalar_one()
            wall_utc = datetime.now(UTC).replace(tzinfo=None)
            assert abs(now_utc - wall_utc) < timedelta(minutes=10)

            await connection.run_sync(_migration, "upgrade")
            after = await connection.run_sync(_rows)
            changed = {row_id for row_id in before if before[row_id] != after[row_id]}
            assert changed == expected
            for row_id in expected:
                # Only revoked_at (index 10) moved, to UTC now.
                assert after[row_id][:10] == before[row_id][:10]
                assert after[row_id][11:] == before[row_id][11:]
                assert after[row_id][10] == now_utc
            for row_id in pre_revoked | dual_b_rows | stays_rows | password_rows:
                assert after[row_id] == before[row_id]
            assert after[next(iter(pre_revoked))][10] == earlier
            # The dual account's other farm and password are untouched.
            assert all(
                after[row_id][10] is None
                for row_id in after
                if after[row_id][1] == dual_user and after[row_id][4] != dual_on_a
            )

            # A rerun, the no-op downgrade and a second upgrade change nothing.
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_rows) == after
            await connection.run_sync(_migration, "downgrade")
            assert await connection.run_sync(_rows) == after
            await connection.run_sync(_migration, "upgrade")
            assert await connection.run_sync(_rows) == after
        finally:
            await transaction.rollback()


# ---------------------------------------------------------------------------
# 11. After the revision, a pre-release deactivation's tablet stays dead
# ---------------------------------------------------------------------------
async def test_after_the_revision_reactivating_a_pre_release_deactivation_needs_the_pin(
    client: httpx.AsyncClient,
) -> None:
    """End to end: deactivated before the release (is_active only), the
    revision runs and commits, then the owner reactivates through the API."""
    owner = await owner_with_farm(client, email="s13i-e2e-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    gone = await _pin_worker(client, owner, "s13i-e2e-gone@farm.in", "4321")
    stays = await _pin_worker(client, owner, "s13i-e2e-stays@farm.in", "5678")
    async with _device() as stolen, _device() as working, _device() as replacement:
        stolen_bearer = await _tablet(stolen, farm_id, gone, "4321")
        stolen_cookie = _jar(stolen)
        working_bearer = await _tablet(working, farm_id, stays, "5678")

        async with get_engine().connect() as connection:
            transaction = await connection.begin()
            await connection.execute(
                text("UPDATE farm_memberships SET is_active = false WHERE id = :m"), {"m": gone}
            )
            await transaction.commit()
        async with get_engine().connect() as connection:
            transaction = await connection.begin()
            await connection.run_sync(_migration, "upgrade")
            await transaction.commit()

        await _set_active(client, owner, gone, True)
        _present(stolen, stolen_cookie)
        assert (await stolen.post("/api/auth/refresh")).status_code == 401
        assert (await stolen.get("/api/tasks", headers=stolen_bearer)).status_code == 401
        # The worker signs in again with the same PIN on the replacement tablet.
        fresh = await _tablet(replacement, farm_id, gone, "4321")
        await _tablet_is_live(replacement, fresh)
        # A worker who was never deactivated keeps working.
        await _tablet_is_live(working, working_bearer)
    assert await _status_events(gone) == [(False, True, 0)]
