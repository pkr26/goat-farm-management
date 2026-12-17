"""Independent tests for security-12 (fe-session-transport-2), written by the tester.

On a slow rural link the API can rotate a refresh cookie and lose its answer on
the way back, so the browser keeps the consumed cookie. The web app now
presents that cookie once more, still under its cookie lock, at most about
22 s after the rotation, and the rotation grace
(GOATFARM_REFRESH_REUSE_GRACE_SECONDS) now defaults to 30 s, so that replay
is answered with the very successor the rotation minted instead of revoking
the family and raising the stolen-session alarm.

These tests drive the real API with the SHIPPED default (a developer's
backend/.env may still pin the old 3), on the shed tablet's PIN session as well
as a password session, and probe what the wider window must not do: reach a
microsecond past 30 s either way, hand out anything but the one unused
successor, or bring back a session that a sign-out or a password change ended.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Self

import annotated_types
import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, update

from app import audit, security
from app.api import auth as auth_api
from app.core.config import Settings, get_settings
from app.db import get_sessionmaker
from app.models import RefreshSession, SecurityEvent
from app.ratelimit import auth_limiter
from app.security import decode_refresh_claims
from app.utils import utcnow

from .conftest import OWNER_PW, owner_with_farm, register
from .settings_helpers import settings_from_input
from .type_helpers import Headers, json_int, json_object

PIN = "4321"
ALARM = "auth.refresh.family_revoked"
REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _shipped_grace(monkeypatch: pytest.MonkeyPatch) -> int:
    """Run every API test on the shipped default, whatever backend/.env pins."""
    default = Settings.model_fields["refresh_reuse_grace_seconds"].default
    assert isinstance(default, int)
    monkeypatch.setattr(get_settings(), "refresh_reuse_grace_seconds", default)
    auth_limiter.clear()
    return default


# --- helpers ---------------------------------------------------------------


def _cookie_name() -> str:
    return get_settings().refresh_cookie_name


def _jar(client: httpx.AsyncClient) -> str:
    cookie = client.cookies.get(_cookie_name())
    assert cookie, "the client holds no refresh cookie"
    return cookie


def _present(client: httpx.AsyncClient, cookie: str) -> None:
    """Put exactly this refresh cookie in the jar (the tablet's browser)."""
    client.cookies.clear()
    client.cookies.set(_cookie_name(), cookie, domain="test.local", path="/")


def _jti(cookie: str) -> str:
    claims = decode_refresh_claims(cookie)
    assert claims is not None
    return claims.jti


async def _consumed_at(cookie: str) -> datetime:
    async with get_sessionmaker()() as db:
        consumed = await db.scalar(
            select(RefreshSession.consumed_at).where(RefreshSession.jti == _jti(cookie))
        )
    assert consumed is not None, "the cookie was never rotated"
    return consumed


async def _consumed_seconds_ago(cookie: str, seconds: float) -> None:
    """The rotation happened `seconds` ago (the answer was lost meanwhile)."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(RefreshSession)
            .where(RefreshSession.jti == _jti(cookie))
            .values(consumed_at=utcnow() - timedelta(seconds=seconds))
        )
        await db.commit()


async def _alarms() -> int:
    async with get_sessionmaker()() as db:
        return int(
            await db.scalar(
                select(func.count()).select_from(SecurityEvent).where(SecurityEvent.event == ALARM)
            )
            or 0
        )


async def _rows(user_id: int) -> list[RefreshSession]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(RefreshSession)
                    .where(RefreshSession.user_id == user_id)
                    .order_by(RefreshSession.id)
                )
            ).scalars()
        )


async def _user_id(client: httpx.AsyncClient, headers: Headers) -> int:
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return json_int(json_object(me.json())["id"])


async def _pin_worker(client: httpx.AsyncClient, owner: Headers, email: str) -> int:
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Shed duties {email}", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Shed Worker",
            "email": email,
            "role_id": json_int(json_object(role.json())["id"]),
            "pin": PIN,
        },
        headers=owner | {"Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return json_int(json_object(created.json())["id"])


async def _rotate(client: httpx.AsyncClient) -> tuple[str, str]:
    """One refresh: (the consumed predecessor, the successor it minted)."""
    predecessor = _jar(client)
    rotated = await client.post("/api/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    successor = _jar(client)
    assert successor != predecessor
    return predecessor, successor


# --- the setting -----------------------------------------------------------


def test_the_shipped_grace_is_thirty_seconds_inside_the_unchanged_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    field = Settings.model_fields["refresh_reuse_grace_seconds"]
    assert field.default == 30
    bounds = {type(rule): rule for rule in field.metadata}
    # The schema of the setting did not change: still 0..30.
    assert bounds[annotated_types.Ge] == annotated_types.Ge(ge=0)
    assert bounds[annotated_types.Le] == annotated_types.Le(le=30)

    # With no .env file (CI, the production images), the default applies.
    monkeypatch.delenv("GOATFARM_REFRESH_REUSE_GRACE_SECONDS", raising=False)
    assert settings_from_input(Settings, env_file=None).refresh_reuse_grace_seconds == 30
    # The window cannot be widened past 30 s, and the operator can still
    # narrow it (or close it).
    for allowed in ("0", "3", "30"):
        monkeypatch.setenv("GOATFARM_REFRESH_REUSE_GRACE_SECONDS", allowed)
        settings = settings_from_input(Settings, env_file=None)
        assert settings.refresh_reuse_grace_seconds == int(allowed)
    for refused in ("31", "-1", "3600"):
        monkeypatch.setenv("GOATFARM_REFRESH_REUSE_GRACE_SECONDS", refused)
        with pytest.raises(ValidationError):
            settings_from_input(Settings, env_file=None)


def test_the_documented_default_is_the_shipped_one_and_no_template_pins_the_old_one() -> None:
    example = (REPO_ROOT / "backend" / ".env.example").read_text()
    assert re.findall(r"^GOATFARM_REFRESH_REUSE_GRACE_SECONDS=(\d+)$", example, re.M) == ["30"]
    authentication = (REPO_ROOT / "docs" / "authentication.md").read_text()
    assert "thirty-second" in authentication
    assert "three-second" not in authentication
    # The production and development compose files leave it to the default;
    # a template that forwarded the old 3 would quietly undo the fix.
    for template in ("docker-compose.production.yml", "docker-compose.yml", ".env.example"):
        text = (REPO_ROOT / template).read_text()
        assert not re.search(r"REFRESH_REUSE_GRACE_SECONDS\S*\s*[:=]\s*\S*\b3\b", text), template


# --- the shed tablet's lost answer, through the API -----------------------


async def test_a_lost_tablet_rotation_answer_replayed_22_s_later_gets_the_same_successor(
    client: httpx.AsyncClient,
) -> None:
    """The audit's scenario on the server: Ravi's PIN session rotates P1 into
    P2, the answer is lost on patchy 4G, and the web app re-presents P1 about
    22 s later under its cookie lock. The API hands back P2 itself (same
    signed cookie, same jti), raises no alarm, and P2 works and rotates. Once
    P2 has been used, P1 is a theft signal again."""
    owner = await owner_with_farm(client, "s12i-tablet-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    membership_id = await _pin_worker(client, owner, "s12i-tablet@farm.in")
    signed_in = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": PIN},
    )
    assert signed_in.status_code == 200, signed_in.text
    worker = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
    worker_id = await _user_id(client, worker)

    p1, p2 = await _rotate(client)
    # The answer never reached the tablet: its jar still holds P1.
    _present(client, p1)
    await _consumed_seconds_ago(p1, 22)
    replay = await client.post("/api/auth/refresh")
    assert replay.status_code == 200, replay.text
    assert _jar(client) == p2
    assert _jti(_jar(client)) == _jti(p2)
    assert json_int(json_object(replay.json()["user"])["id"]) == worker_id
    assert await _alarms() == 0
    rows = await _rows(worker_id)
    assert [row.revoked_at for row in rows] == [None, None]
    assert all(row.session_origin == "PIN" for row in rows)

    # The replayed answer's access token is a working tablet session.
    tablet = {"Authorization": f"Bearer {replay.json()['access_token']}", "X-Farm-Id": str(farm_id)}
    assert (await client.get("/api/tasks", headers=tablet)).status_code == 200
    # P2 rotates normally afterwards ...
    _, p3 = await _rotate(client)
    # ... and from then on P1 is a stolen cookie: the family dies.
    _present(client, p1)
    stolen = await client.post("/api/auth/refresh")
    assert stolen.status_code == 401, stolen.text
    assert await _alarms() == 1
    _present(client, p3)
    assert (await client.post("/api/auth/refresh")).status_code == 401


async def test_every_replay_inside_the_grace_gets_the_one_unused_successor(
    client: httpx.AsyncClient,
) -> None:
    """A lost answer, the client's re-present, and a second tab's refresh can
    all present the consumed cookie inside the window: each is answered with
    the same successor, and no new session row is minted."""
    headers = await register(client, "s12i-many@farm.in")
    user_id = await _user_id(client, headers)
    c1, c2 = await _rotate(client)
    for seconds in (1, 15, 22, 29):
        await _consumed_seconds_ago(c1, seconds)
        _present(client, c1)
        replay = await client.post("/api/auth/refresh")
        assert replay.status_code == 200, (seconds, replay.text)
        assert _jar(client) == c2, seconds
    assert len(await _rows(user_id)) == 2
    assert await _alarms() == 0


@pytest.mark.parametrize(
    ("edge", "offset", "answered"),
    [
        ("after", timedelta(seconds=30), True),
        ("before", timedelta(seconds=-30), True),
        ("past-after", timedelta(seconds=30, microseconds=1), False),
        ("past-before", timedelta(seconds=-30, microseconds=-1), False),
    ],
    ids=["30s-after", "30s-before", "just-past-30s-after", "just-past-30s-before"],
)
async def test_the_window_is_thirty_seconds_each_way_and_not_a_microsecond_more(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    edge: str,
    offset: timedelta,
    answered: bool,
) -> None:
    """The window's edges with a frozen clock: a replay exactly 30 s after
    the rotation (or 30 s before it, a clock stepped back) still gets the
    successor; one microsecond more revokes the family and raises the alarm."""
    await register(client, f"s12i-edge-{edge}@farm.in")
    c1, c2 = await _rotate(client)
    moment = await _consumed_at(c1) + offset
    monkeypatch.setattr(auth_api, "utcnow", lambda: moment)
    _present(client, c1)
    replay = await client.post("/api/auth/refresh")
    if answered:
        assert replay.status_code == 200, replay.text
        assert _jar(client) == c2
        assert await _alarms() == 0
    else:
        assert replay.status_code == 401, replay.text
        assert await _alarms() == 1
        monkeypatch.setattr(auth_api, "utcnow", utcnow)
        _present(client, c2)
        assert (await client.post("/api/auth/refresh")).status_code == 401


# --- what the wider window must never do -----------------------------------


@pytest.mark.parametrize("ending", ["logout", "change-password"])
async def test_a_replay_inside_the_grace_never_brings_back_a_session_that_was_ended(
    client: httpx.AsyncClient, ending: str
) -> None:
    """The browser rotated C1 into C2, then the session was ended (a sign-out,
    or a password change that revokes every session). Five seconds after the
    rotation, well inside the 30 s window, a replay of C1 is refused: the
    grace hands out only an UNUSED, LIVE successor."""
    headers = await register(client, f"s12i-ended-{ending}@farm.in")
    user_id = await _user_id(client, headers)
    c1, c2 = await _rotate(client)
    if ending == "logout":
        ended = await client.post("/api/auth/logout")
        assert ended.status_code == 204, ended.text
    else:
        _present(client, c2)
        ended = await client.post(
            "/api/auth/change-password",
            json={"current_password": OWNER_PW, "new_password": f"{OWNER_PW}-new"},
            headers=headers,
        )
        assert ended.status_code == 200, ended.text
    rows_after_ending = len(await _rows(user_id))

    await _consumed_seconds_ago(c1, 5)
    _present(client, c1)
    replay = await client.post("/api/auth/refresh")
    assert replay.status_code == 401, replay.text
    assert _cookie_name() not in replay.cookies
    _present(client, c2)
    assert (await client.post("/api/auth/refresh")).status_code == 401
    assert len(await _rows(user_id)) == rows_after_ending
    # A session ended on purpose is refused as invalid, not as theft.
    assert await _alarms() == 0


# --- round 2: the sign-out chain behind a lost renewal, as the server sees it


@pytest.mark.parametrize(
    "bearer_logout_heard", [True, False], ids=["end-shift-heard", "end-shift-never-heard"]
)
async def test_the_handover_chain_after_a_lost_renewal_ends_the_session_without_an_alarm(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, bearer_logout_heard: bool
) -> None:
    """The shed tablet's handover on a dead link, request by request.

    Ravi's renewal rotates C1 into C2 and the answer is lost; the web app's
    in-lock re-present 20 s later gets C2 back and is lost too, so the jar
    still holds the consumed C1 when the renewal lets the cookie lock go at
    30 s. End shift's logout is sent then, with the bearer installed at the
    tap (expired after 30 idle minutes) and C1, past the 30 s grace; its
    answer is lost, or it never reached the server. Lakshmi's PIN pad then
    tries the sign-out once more, cookie only (no bearer), presenting C1 again
    46 s after the rotation. Whichever request the server heard ends Ravi's
    whole session; none raises the stolen-session alarm or an invalid-token
    signal; and Lakshmi's own sign-in afterwards works."""
    suffix = "heard" if bearer_logout_heard else "unheard"
    owner = await owner_with_farm(client, f"s12i-r2-chain-{suffix}-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    ravi_membership = await _pin_worker(client, owner, f"s12i-r2-ravi-{suffix}@farm.in")
    lakshmi_membership = await _pin_worker(client, owner, f"s12i-r2-lakshmi-{suffix}@farm.in")
    signed_in = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": ravi_membership, "pin": PIN},
    )
    assert signed_in.status_code == 200, signed_in.text
    tap_bearer = str(json_object(signed_in.json())["access_token"])
    ravi_id = await _user_id(client, {"Authorization": f"Bearer {tap_bearer}"})
    alarms = await _alarms()

    # The renewal: rotated on the server, its answer lost on the way back.
    c1, c2 = await _rotate(client)
    _present(client, c1)
    # The in-lock re-present 20 s later: the same successor, lost again.
    await _consumed_seconds_ago(c1, 20)
    represent = await client.post("/api/auth/refresh")
    assert represent.status_code == 200, represent.text
    assert _jti(_jar(client)) == _jti(c2)
    assert await _alarms() == alarms

    if bearer_logout_heard:
        # End shift's logout, 31 s after the rotation, with the tap's bearer.
        _present(client, c1)
        await _consumed_seconds_ago(c1, 31)
        payload, expired = security._decode_payload_result(tap_bearer, "access")
        assert payload is not None and not expired
        after_expiry = datetime.fromtimestamp(int(payload["exp"]), UTC) + timedelta(minutes=2)

        class ClockDateTime(datetime):
            @classmethod
            def now(cls, tz: tzinfo | None = None) -> Self:
                return cls.fromtimestamp(after_expiry.timestamp(), tz)

        # Only the 30-minute access token expires; the 12 h PIN session and
        # the API's own clock are untouched.
        monkeypatch.setattr(security, "datetime", ClockDateTime)
        decoded = security.decode_access_claims_result(tap_bearer)
        assert decoded.claims is None and decoded.expired
        audit.drain_transient_security_signals()
        ended = await client.post(
            "/api/auth/logout", headers={"Authorization": f"Bearer {tap_bearer}"}
        )
        assert ended.status_code == 204, ended.text
        signals = audit.drain_transient_security_signals()
        assert signals.get("auth.token.invalid", 0) == 0, signals
        assert signals.get("auth.refresh.invalid", 0) == 0, signals
        monkeypatch.setattr(security, "datetime", datetime)
        assert all(row.revoked_at is not None for row in await _rows(ravi_id))

    # The PIN pad's cookie-only retry: the answer above was lost (or the
    # request never arrived), so the jar still holds C1.
    _present(client, c1)
    await _consumed_seconds_ago(c1, 46)
    audit.drain_transient_security_signals()
    retry = await client.post("/api/auth/logout")
    assert retry.status_code == 204, retry.text
    signals = audit.drain_transient_security_signals()
    assert signals.get("auth.refresh.invalid", 0) == 0, signals
    assert signals.get("auth.token.invalid", 0) == 0, signals

    # Ravi's whole session is over, and nothing along the way was a theft.
    rows = await _rows(ravi_id)
    assert len(rows) == 2
    assert all(row.revoked_at is not None for row in rows)
    for ended_cookie in (c1, c2):
        _present(client, ended_cookie)
        assert (await client.post("/api/auth/refresh")).status_code == 401
    assert await _alarms() == alarms

    # Lakshmi's PIN sign-in on the same tablet, then her own renewal.
    client.cookies.clear()
    lakshmi = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": lakshmi_membership, "pin": PIN},
    )
    assert lakshmi.status_code == 200, lakshmi.text
    lakshmi_id = await _user_id(
        client, {"Authorization": f"Bearer {json_object(lakshmi.json())['access_token']}"}
    )
    assert lakshmi_id != ravi_id
    renewed = await client.post("/api/auth/refresh")
    assert renewed.status_code == 200, renewed.text
    assert json_int(json_object(json_object(renewed.json())["user"])["id"]) == lakshmi_id
    assert await _alarms() == alarms
