"""security-13 (be-team-owner-7): deactivating a membership ends its tablet sessions.

A shed tablet is stolen mid-shift. The owner deactivates the workers signed in
on it and reactivates them the next day without changing their PINs. Before
this fix the deactivation only flipped is_active, so the stolen tablet's PIN
refresh cookie started working again under the worker's name the moment the
membership was reactivated. Deactivation now revokes that membership's PIN
refresh families (security-01's revoke_membership_pin_sessions) and records
how many signed-in tablet sessions it ended. It stays tenant-local: the
account's password sessions and its tablet sessions on any other farm are
untouched.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.api.team as team_api
import app.deps as deps_api
from app.core.config import get_settings
from app.db import get_sessionmaker
from app.main import create_app
from app.models import FarmMembership, RefreshSession, SecurityEvent, User
from app.ratelimit import auth_limiter

from .conftest import login_and_rotate, owner_with_farm, register
from .type_helpers import Headers, json_int, json_object

COOKIE = get_settings().refresh_cookie_name
WORKER_PW = "workerpass123"


@pytest.fixture(autouse=True)
def _clear_auth_limiter() -> Iterator[None]:
    auth_limiter.clear()
    yield
    auth_limiter.clear()


@asynccontextmanager
async def _device() -> AsyncIterator[httpx.AsyncClient]:
    """One device: its own cookie jar, so its own refresh session."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
        base_url="http://test",
    ) as device:
        yield device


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
    client: httpx.AsyncClient, owner: Headers, email: str, pin: str = "4321"
) -> int:
    """A PIN-only worker this farm provisions; returns the membership id."""
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Shed Worker",
            "email": email,
            "role_id": await _role(client, owner, f"Shed duties {email}"),
            "pin": pin,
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


async def _set_active(
    client: httpx.AsyncClient, actor: Headers, membership_id: int, active: bool
) -> dict[str, Any]:
    changed = await client.put(
        f"/api/team/workers/{membership_id}/status", headers=actor, json={"is_active": active}
    )
    assert changed.status_code == 200, changed.text
    body = json_object(changed.json())
    assert body["is_active"] is active
    return body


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


async def _status_events(membership_id: int) -> list[dict[str, Any]]:
    async with get_sessionmaker()() as db:
        events = await db.scalars(
            select(SecurityEvent)
            .where(SecurityEvent.event == "team.worker.status_change")
            .order_by(SecurityEvent.id)
        )
        return [
            dict(event.targets)
            for event in events
            if event.targets.get("membership_id") == membership_id
        ]


async def _unrevoked_pin_rows(membership_id: int) -> int:
    """PIN rows of the membership not yet revoked (consumed rotations included)."""
    async with get_sessionmaker()() as db:
        return int(
            await db.scalar(
                select(func.count())
                .select_from(RefreshSession)
                .where(
                    RefreshSession.session_origin == "PIN",
                    RefreshSession.membership_id == membership_id,
                    RefreshSession.revoked_at.is_(None),
                )
            )
            or 0
        )


async def _user_id(email: str) -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(User.id).where(User.email == email))).scalar_one()


# ---------------------------------------------------------------------------
# 1. The audit's probe: a PIN-only worker's revived session after reactivation
# ---------------------------------------------------------------------------
async def test_the_audit_probe_a_reactivated_membership_does_not_revive_the_stolen_tablet(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13-probe-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13-probe-worker@farm.in")
    async with _device() as stolen:
        pin = await _tablet(stolen, farm_id, membership_id, "4321")
        cookie = stolen.cookies.get(COOKIE)
        assert cookie
        assert (await stolen.get("/api/tasks", headers=pin)).status_code == 200

        await _set_active(client, owner, membership_id, False)
        inactive = await stolen.post("/api/auth/refresh")
        assert inactive.status_code == 401, inactive.text
        await _set_active(client, owner, membership_id, True)

        stolen.cookies.clear()
        stolen.cookies.set(COOKIE, cookie, domain="test.local", path="/")
        revived = await stolen.post("/api/auth/refresh")
        assert revived.status_code == 401, revived.text
        reads = await stolen.get("/api/tasks", headers=pin)
        assert reads.status_code == 401, reads.text
        writes = await stolen.post(
            "/api/tasks/999999/complete", headers=pin | {"Idempotency-Key": "s13-probe"}
        )
        assert writes.status_code == 401, writes.text
    assert await _unrevoked_pin_rows(membership_id) == 0


# ---------------------------------------------------------------------------
# 2. Every tablet family of the membership ends; each live one counts once
# ---------------------------------------------------------------------------
async def test_deactivation_ends_every_tablet_of_the_membership_and_counts_each_once(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13-count-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13-count-worker@farm.in")
    other_id = await _pin_worker(client, owner, "s13-count-other@farm.in", pin="5678")
    async with _device() as shed, _device() as kidding_pen, _device() as other:
        first = await _tablet(shed, farm_id, membership_id, "4321")
        # A rotated family: one consumed predecessor plus one live successor.
        assert (await shed.post("/api/auth/refresh")).status_code == 200
        second = await _tablet(kidding_pen, farm_id, membership_id, "4321")
        bystander = await _tablet(other, farm_id, other_id, "5678")
        assert await _unrevoked_pin_rows(membership_id) == 3

        await _set_active(client, owner, membership_id, False)
        # A retry of the same deactivation finds nothing left to end.
        await _set_active(client, owner, membership_id, False)
        await _set_active(client, owner, membership_id, True)

        for device, headers in ((shed, first), (kidding_pen, second)):
            assert (await device.get("/api/tasks", headers=headers)).status_code == 401
            assert (await device.post("/api/auth/refresh")).status_code == 401
        # Another worker's tablet on the same farm is not touched.
        assert (await other.get("/api/tasks", headers=bystander)).status_code == 200
        assert (await other.post("/api/auth/refresh")).status_code == 200
    events = await _status_events(membership_id)
    assert [
        (event["from_is_active"], event["to_is_active"], event.get("revoked_pin_sessions"))
        for event in events
    ] == [(True, False, 2), (False, False, 0), (False, True, 0)]
    assert await _unrevoked_pin_rows(membership_id) == 0


# ---------------------------------------------------------------------------
# 3. Tenant-local: the same account's password sessions and other farm survive
# ---------------------------------------------------------------------------
async def test_deactivation_on_one_farm_leaves_the_same_workers_other_farm_and_password(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="s13-two-a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="s13-two-b@farm.in", farm_name="Farm B")
    email = "s13-two-worker@farm.in"
    async with _device() as phone, _device() as tablet_a, _device() as tablet_b:
        password = await register(phone, email)
        on_a = await _seed_membership(client, owner_a, email)
        on_b = await _seed_membership(client, owner_b, email)
        await _reset_pin(client, owner_a, on_a, "4321")
        await _reset_pin(client, owner_b, on_b, "5678")
        pin_a = await _tablet(tablet_a, int(owner_a["X-Farm-Id"]), on_a, "4321")
        pin_b = await _tablet(tablet_b, int(owner_b["X-Farm-Id"]), on_b, "5678")
        user_id = await _user_id(email)
        async with get_sessionmaker()() as db:
            version = (
                await db.execute(select(User.token_version).where(User.id == user_id))
            ).scalar_one()

        await _set_active(client, owner_a, on_a, False)
        await _set_active(client, owner_a, on_a, True)

        assert (await tablet_a.get("/api/tasks", headers=pin_a)).status_code == 401
        assert (await tablet_a.post("/api/auth/refresh")).status_code == 401
        # Farm B's tablet is the same account on another farm: untouched.
        assert (await tablet_b.get("/api/tasks", headers=pin_b)).status_code == 200
        assert (await tablet_b.post("/api/auth/refresh")).status_code == 200
        # The password session is the account's own and works on farm A again.
        farm_a = password | {"X-Farm-Id": owner_a["X-Farm-Id"]}
        assert (await phone.get("/api/tasks", headers=farm_a)).status_code == 200
        assert (await phone.post("/api/auth/refresh")).status_code == 200
        async with get_sessionmaker()() as db:
            password_revoked = await db.scalar(
                select(func.count())
                .select_from(RefreshSession)
                .where(
                    RefreshSession.user_id == user_id,
                    RefreshSession.session_origin == "PASSWORD",
                    RefreshSession.revoked_at.is_not(None),
                )
            )
        assert password_revoked == 0
        async with get_sessionmaker()() as db:
            after = (
                await db.execute(select(User.token_version).where(User.id == user_id))
            ).scalar_one()
        # No account-wide sign-out: the access generation is unchanged.
        assert after == version
    # Farm B's family after its refresh: the consumed login row and its successor.
    assert await _unrevoked_pin_rows(on_b) == 2
    assert [event.get("revoked_pin_sessions") for event in await _status_events(on_a)] == [1, 0]


# ---------------------------------------------------------------------------
# 4. A delegated team manager's deactivation ends the tablet sessions too
# ---------------------------------------------------------------------------
async def test_a_delegated_team_managers_deactivation_ends_the_tablet_sessions(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s13-manager-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    # The clerk's ceiling covers the worker's role (tasks.view, tasks.complete).
    clerk_role = await _role(
        client,
        owner,
        "Team clerk",
        ["team.manage", "dashboard.view", "tasks.view", "tasks.complete"],
    )
    clerk = await client.post(
        "/api/team/workers",
        json={
            "name": "Clerk",
            "email": "s13-clerk@farm.in",
            "password": WORKER_PW,
            "role_id": clerk_role,
        },
        headers=owner | {"Idempotency-Key": "create-s13-clerk"},
    )
    assert clerk.status_code == 201, clerk.text
    membership_id = await _pin_worker(client, owner, "s13-manager-worker@farm.in")
    async with _device() as office, _device() as tablet:
        manager = await login_and_rotate(office, "s13-clerk@farm.in", WORKER_PW)
        manager_farm = manager | {"X-Farm-Id": owner["X-Farm-Id"]}
        pin = await _tablet(tablet, farm_id, membership_id, "4321")
        await _set_active(office, manager_farm, membership_id, False)
        await _set_active(office, manager_farm, membership_id, True)
        assert (await tablet.get("/api/tasks", headers=pin)).status_code == 401
        assert (await tablet.post("/api/auth/refresh")).status_code == 401
    events = await _status_events(membership_id)
    assert [event.get("revoked_pin_sessions") for event in events] == [1, 0]


# ---------------------------------------------------------------------------
# 5. A tablet refresh racing the deactivation cannot leave a live successor
# ---------------------------------------------------------------------------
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


async def test_a_tablet_refresh_racing_the_deactivation_cannot_mint_a_live_successor(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deactivation revokes under its Membership -> User locks. A tablet
    refresh arriving meanwhile waits on the membership row, then finds the
    membership inactive; once reactivated, the old cookie stays dead."""
    owner = await owner_with_farm(client, email="s13-race-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s13-race-worker@farm.in")
    async with _device() as tablet:
        pin = await _tablet(tablet, farm_id, membership_id, "4321")
        cookie = tablet.cookies.get(COOKIE)
        assert cookie
        real_revoke = deps_api.revoke_membership_pin_sessions
        racing: list[asyncio.Task[httpx.Response]] = []
        blocked: list[bool] = []

        async def revoke_with_a_racing_refresh(
            db: AsyncSession, *, user_id: int, farm_id: int, membership_id: int
        ) -> int:
            racing.append(asyncio.create_task(tablet.post("/api/auth/refresh")))
            async with get_sessionmaker()() as observer:
                for _ in range(200):
                    if await _lock_waiters(observer) > 0:
                        blocked.append(True)
                        break
                    await observer.rollback()
                    await asyncio.sleep(0.025)
            return await real_revoke(
                db, user_id=user_id, farm_id=farm_id, membership_id=membership_id
            )

        revoke: Callable[..., Awaitable[int]] = revoke_with_a_racing_refresh
        monkeypatch.setattr(team_api, "revoke_membership_pin_sessions", revoke)
        await _set_active(client, owner, membership_id, False)
        assert len(racing) == 1
        refreshed = await asyncio.wait_for(racing[0], timeout=20)
        assert blocked == [True], "the refresh should have waited on the deactivation's locks"
        assert refreshed.status_code == 401, refreshed.text
        assert await _unrevoked_pin_rows(membership_id) == 0

        monkeypatch.setattr(team_api, "revoke_membership_pin_sessions", real_revoke)
        await _set_active(client, owner, membership_id, True)
        tablet.cookies.clear()
        tablet.cookies.set(COOKIE, cookie, domain="test.local", path="/")
        assert (await tablet.post("/api/auth/refresh")).status_code == 401
        assert (await tablet.get("/api/tasks", headers=pin)).status_code == 401
