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

The roster tests named in the plan live in test_worker_pin_auth.py; this
module covers the device lifecycle, the cookie, the settings and the revision.
"""

from __future__ import annotations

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
from app.ratelimit import auth_limiter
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


def _browser() -> httpx.AsyncClient:
    """One tablet browser: its own cookie jar against the shared app state."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(), raise_app_exceptions=False),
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
    """The device token is a roster pass only: it is no session, and a request
    carrying it without a bearer is as anonymous as any other."""
    owner = await owner_with_farm(client, email="tablet-nothing-else@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _pin_worker(client, owner, "tablet-nothing-else-worker@farm.in")
    async with _browser() as tablet:
        await _enrol(tablet, owner)
        assert (await tablet.get("/api/auth/me")).status_code == 401
        tasks = await tablet.get("/api/tasks", headers={"X-Farm-Id": str(farm_id)})
        assert tasks.status_code == 401
        assert (await tablet.post("/api/auth/refresh")).status_code == 401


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
