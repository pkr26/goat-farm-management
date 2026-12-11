"""security-01, independent tester: a farm's tablet-PIN rotation stays inside
that farm (be-team-owner-1, x-tenancy-platform-1).

Written from the findings' failure scenario and the plan's Tests section, and
aimed at what the implementer's own tests leave out: the same worker's tablet
on a second farm, every tablet family of one membership (rotated, expired),
the reset-password/PIN-reach invariant across account shapes, tenancy and
role ordering of the new refusals, the owner's password-work budget, and the
idempotency key around a refusal (poisoning, cross-membership replay, a
replay after a new-PIN sign-in), plus a tablet refresh racing the rotation.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

import app.api.team as team_api
import app.deps as deps_api
from app.core.config import Settings, get_settings
from app.db import get_sessionmaker
from app.main import create_app
from app.models import (
    FarmMembership,
    IdempotencyRecord,
    RefreshSession,
    Role,
    SecurityEvent,
    User,
)
from app.ratelimit import auth_limiter
from app.security import decode_access_claims
from app.utils import utcnow

from .conftest import login, login_and_rotate, owner_with_farm, register
from .type_helpers import Headers, json_int, json_object

PIN_INACTIVE = "Reactivate this membership before setting a tablet PIN."
PIN_OWNER = "Farm owners cannot sign in with a tablet PIN."
OWNER_ONLY = "Only the farm owner can reset worker passwords."
RESET_PASSWORD_INACTIVE = "Reactivate this membership before resetting the password."
RESET_PASSWORD_SELF_SERVICE = "This account must use self-service password recovery."
WORKER_PW = "workerpass123"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
@asynccontextmanager
async def _device() -> AsyncIterator[httpx.AsyncClient]:
    """One device: its own cookie jar, so its own refresh session."""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
        base_url="http://test",
    ) as device:
        yield device


async def _role(client: httpx.AsyncClient, owner: Headers, name: str) -> int:
    created = await client.post(
        "/api/team/roles",
        json={"name": name, "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    return json_int(json_object(created.json())["id"])


async def _password_worker(
    client: httpx.AsyncClient, owner: Headers, email: str, role_id: int | None = None
) -> int:
    """A worker this farm provisions with a password; returns the membership id."""
    if role_id is None:
        role_id = await _role(client, owner, f"Tablet duties {email}")
    created = await client.post(
        "/api/team/workers",
        json={"name": "Worker", "email": email, "password": WORKER_PW, "role_id": role_id},
        headers=owner | {"Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return json_int(json_object(created.json())["id"])


async def _seed_membership(
    client: httpx.AsyncClient,
    owner: Headers,
    email: str,
    *,
    is_active: bool = True,
) -> int:
    """Attach an existing account to the owner's farm (no HTTP route does)."""
    role_id = await _role(client, owner, f"Seeded duties {email}")
    async with get_sessionmaker()() as db:
        user_id = (await db.execute(select(User.id).where(User.email == email))).scalar_one()
        membership = FarmMembership(
            farm_id=int(owner["X-Farm-Id"]),
            user_id=user_id,
            role_id=role_id,
            is_active=is_active,
            account_provisioned_by_farm=False,
        )
        db.add(membership)
        await db.commit()
        return membership.id


async def _set_active(
    client: httpx.AsyncClient, owner: Headers, membership_id: int, active: bool
) -> None:
    changed = await client.put(
        f"/api/team/workers/{membership_id}/status", headers=owner, json={"is_active": active}
    )
    assert changed.status_code == 200, changed.text


async def _reset_pin(
    client: httpx.AsyncClient,
    owner: Headers,
    membership_id: int,
    pin: str,
    key: str | None = None,
) -> httpx.Response:
    headers = owner if key is None else owner | {"Idempotency-Key": key}
    return await client.post(
        f"/api/team/workers/{membership_id}/reset-pin", headers=headers, json={"pin": pin}
    )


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


async def _own_farm(device: httpx.AsyncClient, headers: Headers, name: str) -> Headers:
    created = await device.post(
        "/api/auth/farms",
        json={"name": name},
        headers=headers | {"Idempotency-Key": "own-" + name.replace(" ", "-")},
    )
    assert created.status_code == 201, created.text
    return headers | {"X-Farm-Id": str(created.json()["id"])}


def _family(headers: Headers) -> str:
    claims = decode_access_claims(headers["Authorization"].removeprefix("Bearer "))
    assert claims is not None and claims.family_id is not None
    return claims.family_id


async def _credential(membership_id: int) -> tuple[str | None, int]:
    async with get_sessionmaker()() as db:
        row = (
            await db.execute(
                select(FarmMembership.pin_hash, User.token_version)
                .join(User, User.id == FarmMembership.user_id)
                .where(FarmMembership.id == membership_id)
            )
        ).one()
        return row[0], row[1]


async def _family_revoked(family_id: str) -> list[bool]:
    async with get_sessionmaker()() as db:
        rows = await db.scalars(
            select(RefreshSession.revoked_at)
            .where(RefreshSession.family_id == family_id)
            .order_by(RefreshSession.id)
        )
        return [revoked_at is not None for revoked_at in rows]


async def _pin_events(membership_id: int) -> list[SecurityEvent]:
    async with get_sessionmaker()() as db:
        return [
            event
            for event in await db.scalars(
                select(SecurityEvent)
                .where(SecurityEvent.event == "team.worker.pin_reset")
                .order_by(SecurityEvent.id)
            )
            if event.targets.get("membership_id") == membership_id
        ]


async def _user_id(email: str) -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(User.id).where(User.email == email))).scalar_one()


async def _pin_records() -> int:
    async with get_sessionmaker()() as db:
        return int(
            await db.scalar(
                select(func.count())
                .select_from(IdempotencyRecord)
                .where(IdempotencyRecord.operation == "team.workers.reset-pin")
            )
            or 0
        )


async def _live_pin_rows(membership_id: int) -> int:
    async with get_sessionmaker()() as db:
        return int(
            await db.scalar(
                select(func.count())
                .select_from(RefreshSession)
                .where(
                    RefreshSession.membership_id == membership_id,
                    RefreshSession.session_origin == "PIN",
                    RefreshSession.revoked_at.is_(None),
                )
            )
            or 0
        )


# ---------------------------------------------------------------------------
# 1. The audit's exact chain, end to end, including the repeat-every-30-s lever
# ---------------------------------------------------------------------------
async def test_audit_chain_former_worker_keeps_their_own_farm_through_every_rotation(
    client: httpx.AsyncClient,
) -> None:
    """Owner A provisions W; W rotates the password and starts farm H; A
    deactivates W. A's PIN reset is refused like reset-password, and W's own
    farm keeps working. After A reactivates W, repeated rotations (the
    'every 30 seconds' lever) each end only A's tablet credential."""
    owner_a = await owner_with_farm(client, email="s01i-chain-owner@farm.in")
    email = "s01i-chain-worker@farm.in"
    membership_id = await _password_worker(client, owner_a, email)
    async with _device() as phone:
        worker = await login_and_rotate(phone, email, WORKER_PW)
        home = await _own_farm(phone, worker, "Chain home farm")
        _, version = await _credential(membership_id)

        await _set_active(client, owner_a, membership_id, False)
        password_refused = await client.post(
            f"/api/team/workers/{membership_id}/reset-password",
            headers=owner_a,
            json={"password": "a-new-password-123"},
        )
        assert password_refused.status_code == 400, password_refused.text
        assert password_refused.json()["detail"] == RESET_PASSWORD_INACTIVE
        pin_refused = await _reset_pin(client, owner_a, membership_id, "4321")
        assert pin_refused.status_code == 400, pin_refused.text
        assert pin_refused.json()["detail"] == PIN_INACTIVE
        assert await _credential(membership_id) == (None, version)
        assert (await phone.get("/api/team", headers=home)).status_code == 200
        assert (await phone.post("/api/auth/refresh")).status_code == 200

        await _set_active(client, owner_a, membership_id, True)
        for attempt, pin in enumerate(("4321", "5678", "9012", "3456")):
            rotated = await _reset_pin(client, owner_a, membership_id, pin)
            assert rotated.status_code == 200, (attempt, rotated.text)
            assert rotated.json()["is_active"] is True
            assert rotated.json()["pin_set"] is True
            assert rotated.json()["can_reset_password"] is False
            assert (await phone.get("/api/team", headers=home)).status_code == 200, attempt
            assert (await phone.post("/api/auth/refresh")).status_code == 200, attempt
            assert (await _credential(membership_id))[1] == version, attempt

        still_refused = await client.post(
            f"/api/team/workers/{membership_id}/reset-password",
            headers=owner_a,
            json={"password": "a-new-password-123"},
        )
        assert still_refused.status_code == 400, still_refused.text
        assert still_refused.json()["detail"] == RESET_PASSWORD_SELF_SERVICE
    events = await _pin_events(membership_id)
    assert [event.targets["revocation_scope"] for event in events] == ["membership_pin"] * 4


# ---------------------------------------------------------------------------
# 2. The same worker on two farms: farm A's rotation never reaches farm B
# ---------------------------------------------------------------------------
async def test_rotation_on_one_farm_leaves_the_same_workers_tablet_on_another_farm(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="s01i-two-a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="s01i-two-b@farm.in", farm_name="Farm B")
    email = "s01i-two-worker@farm.in"
    on_a = await _password_worker(client, owner_a, email)
    async with _device() as phone:
        worker = await login_and_rotate(phone, email, WORKER_PW)
        on_b = await _seed_membership(client, owner_b, email)
        assert (await _reset_pin(client, owner_a, on_a, "4321")).status_code == 200
        assert (await _reset_pin(client, owner_b, on_b, "5678")).status_code == 200
        _, version = await _credential(on_a)
        async with _device() as tablet_a, _device() as tablet_b:
            pin_a = await _tablet(tablet_a, int(owner_a["X-Farm-Id"]), on_a, "4321")
            pin_b = await _tablet(tablet_b, int(owner_b["X-Farm-Id"]), on_b, "5678")
            assert (await tablet_a.get("/api/tasks", headers=pin_a)).status_code == 200
            assert (await tablet_b.get("/api/tasks", headers=pin_b)).status_code == 200

            rotated = await _reset_pin(client, owner_a, on_a, "9999")
            assert rotated.status_code == 200, rotated.text

            # Farm A's tablet dies at once, on a farm route and on refresh.
            assert (await tablet_a.get("/api/tasks", headers=pin_a)).status_code == 401
            assert (await tablet_a.post("/api/auth/refresh")).status_code == 401
            # Farm B's tablet session is the same account, another farm: untouched.
            assert not any(await _family_revoked(_family(pin_b)))
            assert (await tablet_b.get("/api/tasks", headers=pin_b)).status_code == 200
            assert (await tablet_b.post("/api/auth/refresh")).status_code == 200
        assert (await phone.get("/api/auth/me", headers=worker)).status_code == 200
        assert (await _credential(on_a))[1] == version
        assert (await _credential(on_b))[0] is not None
    last = (await _pin_events(on_a))[-1]
    assert last.targets["revocation_scope"] == "membership_pin"
    assert last.targets["revoked_sessions"] == 1
    assert last.targets["user_id"] == (await _user_id(email))


# ---------------------------------------------------------------------------
# 3. Every tablet family of the membership ends; each live one counts once
# ---------------------------------------------------------------------------
async def test_scoped_rotation_ends_every_tablet_family_and_counts_each_live_one_once(
    client: httpx.AsyncClient,
) -> None:
    """Three tablets: one plain, one that already rotated its refresh cookie
    (a consumed row plus its live successor), one whose session expired. The
    member's own password session is not this farm's."""
    owner = await owner_with_farm(client, email="s01i-three-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    email = "s01i-three-member@farm.in"
    async with _device() as phone:
        own = await register(phone, email)
        membership_id = await _seed_membership(client, owner, email)
        assert (await _reset_pin(client, owner, membership_id, "4321")).status_code == 200
        _, version = await _credential(membership_id)
        async with _device() as one, _device() as two, _device() as three:
            pin_one = await _tablet(one, farm_id, membership_id, "4321")
            pin_two = await _tablet(two, farm_id, membership_id, "4321")
            pin_three = await _tablet(three, farm_id, membership_id, "4321")
            refreshed = await two.post("/api/auth/refresh")
            assert refreshed.status_code == 200, refreshed.text
            assert await _family_revoked(_family(pin_two)) == [False, False]
            async with get_sessionmaker()() as db:
                await db.execute(
                    update(RefreshSession)
                    .where(RefreshSession.family_id == _family(pin_three))
                    .values(expires_at=utcnow() - timedelta(hours=1))
                )
                await db.commit()

            rotated = await _reset_pin(client, owner, membership_id, "8765")
            assert rotated.status_code == 200, rotated.text

            for family in (_family(pin_one), _family(pin_two), _family(pin_three)):
                assert all(await _family_revoked(family)), family
            assert await _live_pin_rows(membership_id) == 0
            assert (await one.post("/api/auth/refresh")).status_code == 401
            assert (await two.post("/api/auth/refresh")).status_code == 401
            assert (await one.get("/api/tasks", headers=pin_one)).status_code == 401
        assert not any(await _family_revoked(_family(own)))
        assert (await phone.get("/api/auth/me", headers=own)).status_code == 200
        assert (await phone.post("/api/auth/refresh")).status_code == 200
        assert (await _credential(membership_id))[1] == version
    last = (await _pin_events(membership_id))[-1]
    assert last.targets["revocation_scope"] == "membership_pin"
    assert last.targets["revoked_sessions"] == 2


# ---------------------------------------------------------------------------
# 4. How far a rotation reaches always matches whether reset-password is open
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "shape",
    [
        "provisioned-only",
        "provisioned-owns-a-farm",
        "provisioned-active-elsewhere",
        "provisioned-inactive-elsewhere",
        "imported",
    ],
)
async def test_rotation_reach_matches_the_reset_password_rule(
    client: httpx.AsyncClient, shape: str
) -> None:
    """Account-wide sign-out only where this farm may also reset the password
    (it provisioned the account and the account has no other farm, active or
    not); everywhere else only this membership's tablet sessions end."""
    owner = await owner_with_farm(client, email=f"s01i-shape-owner-{shape}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    email = f"s01i-shape-{shape}@farm.in"
    async with _device() as phone, _device() as tablet:
        if shape == "imported":
            own = await register(phone, email)
            membership_id = await _seed_membership(client, owner, email)
        else:
            membership_id = await _password_worker(client, owner, email)
            own = await login_and_rotate(phone, email, WORKER_PW)
            if shape == "provisioned-owns-a-farm":
                await _own_farm(phone, own, f"Own farm {shape}")
            elif shape.endswith("-elsewhere"):
                other = await owner_with_farm(
                    client, email=f"s01i-shape-other-{shape}@farm.in", farm_name="Other"
                )
                await _seed_membership(
                    client, other, email, is_active=shape == "provisioned-active-elsewhere"
                )
        roster = await client.get("/api/team", headers=owner)
        row = next(m for m in roster.json()["memberships"] if m["id"] == membership_id)
        account_wide = shape == "provisioned-only"
        assert row["can_reset_password"] is account_wide

        assert (await _reset_pin(client, owner, membership_id, "4321")).status_code == 200
        if account_wide:
            # The first set signed the account out; sign back in by password.
            own = await login(phone, email, WORKER_PW + "!r1")
        pin = await _tablet(tablet, farm_id, membership_id, "4321")
        _, version = await _credential(membership_id)

        rotated = await _reset_pin(client, owner, membership_id, "8765")
        assert rotated.status_code == 200, rotated.text
        assert rotated.json()["can_reset_password"] is account_wide

        assert (await tablet.get("/api/tasks", headers=pin)).status_code == 401
        own_status = (await phone.get("/api/auth/me", headers=own)).status_code
        _, version_after = await _credential(membership_id)
        if account_wide:
            assert own_status == 401
            assert version_after == version + 1
        else:
            assert own_status == 200
            assert version_after == version
            assert (await phone.post("/api/auth/refresh")).status_code == 200
    last = (await _pin_events(membership_id))[-1]
    assert last.targets["revocation_scope"] == ("account" if account_wide else "membership_pin")
    assert last.targets["revoked_sessions"] == (2 if account_wide else 1)


# ---------------------------------------------------------------------------
# 5. The new refusals never disclose another tenant's or role's state
# ---------------------------------------------------------------------------
async def test_another_farms_owner_gets_404_not_the_inactive_refusal(
    client: httpx.AsyncClient,
) -> None:
    owner_a = await owner_with_farm(client, email="s01i-tenant-a@farm.in", farm_name="A")
    owner_b = await owner_with_farm(client, email="s01i-tenant-b@farm.in", farm_name="B")
    membership_id = await _password_worker(client, owner_a, "s01i-tenant-worker@farm.in")
    await _set_active(client, owner_a, membership_id, False)
    before = await _credential(membership_id)
    for key in (None, "s01i-tenant-key"):
        probe = await _reset_pin(client, owner_b, membership_id, "4321", key)
        assert probe.status_code == 404, probe.text
        assert probe.json()["detail"] == "Membership not found"
        # B naming A's farm is not B's farm at all.
        foreign = await _reset_pin(
            client, owner_b | {"X-Farm-Id": owner_a["X-Farm-Id"]}, membership_id, "4321", key
        )
        assert foreign.status_code in (403, 404), foreign.text
        assert foreign.json()["detail"] not in (PIN_INACTIVE, PIN_OWNER)
    assert await _credential(membership_id) == before
    assert await _pin_events(membership_id) == []
    assert await _pin_records() == 0


async def test_a_delegated_team_manager_gets_the_owner_only_403_first(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s01i-delegate-owner@farm.in")
    admin_role = await client.post(
        "/api/team/roles",
        json={"name": "Team admin", "permissions": ["team.manage", "tasks.view"]},
        headers=owner,
    )
    assert admin_role.status_code == 201, admin_role.text
    manager_id = await _password_worker(
        client,
        owner,
        "s01i-delegate-manager@farm.in",
        role_id=json_int(admin_role.json()["id"]),
    )
    worker_id = await _password_worker(client, owner, "s01i-delegate-worker@farm.in")
    await _set_active(client, owner, worker_id, False)
    async with _device() as phone:
        manager = await login_and_rotate(phone, "s01i-delegate-manager@farm.in", WORKER_PW)
        manager = manager | {"X-Farm-Id": owner["X-Farm-Id"]}
        for target in (worker_id, manager_id):
            refused = await _reset_pin(phone, manager, target, "4321", f"s01i-del-{target}")
            assert refused.status_code == 403, refused.text
            assert refused.json()["detail"] == OWNER_ONLY
    assert await _pin_records() == 0


# ---------------------------------------------------------------------------
# 6. A refusal is decided before Argon: it never spends the owner's budget
# ---------------------------------------------------------------------------
async def test_refusals_spend_no_argon_work_and_no_password_budget(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    policy = {
        "auth_rate_limit_enabled": True,
        "auth_rate_limit_max_attempts": 3,
        "auth_rate_limit_window_seconds": 3600,
    }
    validated = Settings.model_validate(settings.model_dump() | policy)
    for name in policy:
        monkeypatch.setattr(settings, name, getattr(validated, name))
    auth_limiter.clear()
    hashed: list[int] = []
    real_hash = team_api._hash_team_password

    async def counted(password: str, *, actor_id: int) -> str:
        hashed.append(actor_id)
        return await real_hash(password, actor_id=actor_id)

    monkeypatch.setattr(team_api, "_hash_team_password", counted)
    try:
        owner = await owner_with_farm(client, email="s01i-budget-owner@farm.in")
        membership_id = await _password_worker(client, owner, "s01i-budget-worker@farm.in")
        assert len(hashed) == 1  # the create
        async with get_sessionmaker()() as db:
            owner_user = (
                await db.execute(select(User).where(User.email == "s01i-budget-owner@farm.in"))
            ).scalar_one()
            role = (
                (await db.execute(select(Role).where(Role.farm_id == int(owner["X-Farm-Id"]))))
                .scalars()
                .first()
            )
            assert role is not None
            own_membership = FarmMembership(
                farm_id=int(owner["X-Farm-Id"]),
                user_id=owner_user.id,
                role_id=role.id,
                is_active=True,
                account_provisioned_by_farm=False,
            )
            db.add(own_membership)
            await db.commit()
            own_membership_id = own_membership.id
        await _set_active(client, owner, membership_id, False)
        for attempt in range(6):
            inactive = await _reset_pin(client, owner, membership_id, "4321", f"s01i-in-{attempt}")
            assert inactive.status_code == 400, inactive.text
            assert inactive.json()["detail"] == PIN_INACTIVE
            self_pin = await _reset_pin(client, owner, own_membership_id, "4321")
            assert self_pin.status_code == 400, self_pin.text
            assert self_pin.json()["detail"] == PIN_OWNER
        assert len(hashed) == 1, "a refusal must be decided before any Argon work"
        await _set_active(client, owner, membership_id, True)
        allowed = await _reset_pin(client, owner, membership_id, "4321", "s01i-in-ok")
        assert allowed.status_code == 200, allowed.text
        assert len(hashed) == 2
    finally:
        auth_limiter.clear()


# ---------------------------------------------------------------------------
# 7. Idempotency around a refusal and around a scoped rotation
# ---------------------------------------------------------------------------
async def test_a_refused_key_is_not_poisoned_for_the_retry_after_reactivation(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s01i-poison-owner@farm.in")
    membership_id = await _password_worker(client, owner, "s01i-poison-worker@farm.in")
    await _set_active(client, owner, membership_id, False)
    refused = await _reset_pin(client, owner, membership_id, "4321", "s01i-poison")
    assert refused.status_code == 400, refused.text
    assert await _pin_records() == 0
    await _set_active(client, owner, membership_id, True)
    retried = await _reset_pin(client, owner, membership_id, "4321", "s01i-poison")
    assert retried.status_code == 200, retried.text
    assert retried.headers.get("Idempotency-Replayed") is None
    assert retried.json()["pin_set"] is True
    assert (await _credential(membership_id))[0] is not None
    assert len(await _pin_events(membership_id)) == 1


async def test_a_key_committed_on_one_worker_cannot_replay_onto_an_inactive_one(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="s01i-cross-owner@farm.in")
    first = await _password_worker(client, owner, "s01i-cross-one@farm.in")
    second = await _password_worker(client, owner, "s01i-cross-two@farm.in")
    committed = await _reset_pin(client, owner, first, "4321", "s01i-cross")
    assert committed.status_code == 200, committed.text
    await _set_active(client, owner, second, False)
    reused = await _reset_pin(client, owner, second, "4321", "s01i-cross")
    assert reused.status_code == 409, reused.text
    assert reused.headers.get("Idempotency-Replayed") is None
    assert (await _credential(second))[0] is None
    assert await _pin_events(second) == []


async def test_replaying_a_scoped_rotation_spares_the_session_signed_in_with_the_new_pin(
    client: httpx.AsyncClient,
) -> None:
    """A lost response retried with the same key must replay, not rotate and
    revoke again: the tablet that already signed in with the new PIN stays."""
    owner = await owner_with_farm(client, email="s01i-replay-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    email = "s01i-replay-member@farm.in"
    async with _device() as phone, _device() as tablet:
        own = await register(phone, email)
        membership_id = await _seed_membership(client, owner, email)
        first = await _reset_pin(client, owner, membership_id, "4321", "s01i-replay-1")
        assert first.status_code == 200, first.text
        pin = await _tablet(tablet, farm_id, membership_id, "4321")
        stored = await _credential(membership_id)
        for _ in range(2):
            replayed = await _reset_pin(client, owner, membership_id, "4321", "s01i-replay-1")
            assert replayed.status_code == 200, replayed.text
            assert replayed.headers.get("Idempotency-Replayed") == "true"
            assert replayed.json() == first.json()
        assert await _credential(membership_id) == stored
        assert (await tablet.get("/api/tasks", headers=pin)).status_code == 200
        assert (await tablet.post("/api/auth/refresh")).status_code == 200
        assert (await phone.get("/api/auth/me", headers=own)).status_code == 200
    assert len(await _pin_events(membership_id)) == 1


# ---------------------------------------------------------------------------
# 8. A deactivation that lands while hashing: refused, and the key stays usable
# ---------------------------------------------------------------------------
async def test_under_lock_refusal_with_a_key_leaves_the_key_usable(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client, email="s01i-lock-owner@farm.in")
    membership_id = await _password_worker(client, owner, "s01i-lock-worker@farm.in")
    before = await _credential(membership_id)
    entered, resume = asyncio.Event(), asyncio.Event()
    real_hash = team_api._hash_team_password

    async def paused(password: str, *, actor_id: int) -> str:
        result = await real_hash(password, actor_id=actor_id)
        entered.set()
        await resume.wait()
        return result

    monkeypatch.setattr(team_api, "_hash_team_password", paused)
    async with _device() as contender:
        attempt = asyncio.create_task(
            _reset_pin(contender, owner, membership_id, "4321", "s01i-lock-key")
        )
        try:
            await asyncio.wait_for(entered.wait(), timeout=20)
            await _set_active(client, owner, membership_id, False)
            resume.set()
            response = await asyncio.wait_for(attempt, timeout=20)
        finally:
            resume.set()
            if not attempt.done():
                attempt.cancel()
            await asyncio.gather(attempt, return_exceptions=True)
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == PIN_INACTIVE
    assert await _credential(membership_id) == before
    assert await _pin_records() == 0
    assert await _pin_events(membership_id) == []
    monkeypatch.setattr(team_api, "_hash_team_password", real_hash)
    await _set_active(client, owner, membership_id, True)
    retried = await _reset_pin(client, owner, membership_id, "4321", "s01i-lock-key")
    assert retried.status_code == 200, retried.text
    assert retried.headers.get("Idempotency-Replayed") is None


# ---------------------------------------------------------------------------
# 9. A tablet refresh racing the scoped rotation leaves no live successor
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


async def test_a_tablet_refresh_racing_a_scoped_rotation_cannot_mint_a_live_successor(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rotation revokes by UPDATE under the Membership -> User locks. A
    refresh arriving while those locks are held must wait for them and then
    find its family revoked; it must not slip a fresh refresh row past the
    UPDATE (which would keep the old-PIN tablet signed in)."""
    owner = await owner_with_farm(client, email="s01i-race-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    email = "s01i-race-member@farm.in"
    async with _device() as phone, _device() as tablet:
        await register(phone, email)
        membership_id = await _seed_membership(client, owner, email)
        assert (await _reset_pin(client, owner, membership_id, "4321")).status_code == 200
        pin = await _tablet(tablet, farm_id, membership_id, "4321")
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
        rotated = await _reset_pin(client, owner, membership_id, "8765")
        assert rotated.status_code == 200, rotated.text
        assert len(racing) == 1
        refreshed = await asyncio.wait_for(racing[0], timeout=20)
        assert blocked == [True], "the refresh should have waited on the rotation's locks"
        assert refreshed.status_code == 401, refreshed.text
        assert await _live_pin_rows(membership_id) == 0
        assert (await tablet.get("/api/tasks", headers=pin)).status_code == 401
        assert (await tablet.post("/api/auth/refresh")).status_code == 401


# ---------------------------------------------------------------------------
# 10. An old-PIN tablet write already past sign-in check, parked before its
#     locks, is refused once the scoped rotation commits
# ---------------------------------------------------------------------------
async def test_an_in_flight_old_pin_write_is_refused_after_a_scoped_rotation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scoped rotation leaves the access generation alone, so a tablet write
    that authenticated before the rotation must be stopped by the family
    recheck under its Membership -> User locks (404 here would mean the stale
    PIN session reached the farm's data)."""
    owner = await owner_with_farm(client, email="s01i-flight-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    email = "s01i-flight-member@farm.in"
    async with _device() as phone, _device() as tablet:
        await register(phone, email)
        membership_id = await _seed_membership(client, owner, email)
        member_id = await _user_id(email)
        assert (await _reset_pin(client, owner, membership_id, "4321")).status_code == 200
        pin = await _tablet(tablet, farm_id, membership_id, "4321")
        missing = await tablet.post(
            "/api/tasks/999999/complete", headers=pin | {"Idempotency-Key": "s01i-before"}
        )
        assert missing.status_code == 404, missing.text

        parked, release = asyncio.Event(), asyncio.Event()
        real_lock = deps_api._lock_membership_row

        async def parked_lock(
            db: AsyncSession, user_id: int, farm_id: int
        ) -> FarmMembership | None:
            if user_id == member_id:
                parked.set()
                await release.wait()
            return await real_lock(db, user_id, farm_id)

        monkeypatch.setattr(deps_api, "_lock_membership_row", parked_lock)
        write = asyncio.create_task(
            tablet.post(
                "/api/tasks/999999/complete", headers=pin | {"Idempotency-Key": "s01i-flight"}
            )
        )
        try:
            await asyncio.wait_for(parked.wait(), timeout=20)
            rotated = await _reset_pin(client, owner, membership_id, "8765")
            assert rotated.status_code == 200, rotated.text
            release.set()
            refused = await asyncio.wait_for(write, timeout=20)
        finally:
            release.set()
            if not write.done():
                write.cancel()
            await asyncio.gather(write, return_exceptions=True)
        assert refused.status_code == 401, refused.text
        assert refused.json()["detail"] == "Session has been revoked"
