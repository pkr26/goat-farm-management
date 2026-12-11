"""Independent tests for security-07 (fe-worker-offline-1), written by the tester.

An End shift that never reaches the server leaves the worker's httpOnly
refresh cookie in the shared tablet's jar. The server half of the fix caps a
worker PIN refresh session at one shift (12 h, sliding on every rotation), so
that cookie dies on its own even if the tablet never comes back online. These
tests drive the real API with the clock moved, and replay the data revision
c6e8a0b2d4f7 over a pre-release PIN family whose cookie still says 14 days.
"""

from __future__ import annotations

import base64
import json
import re
from datetime import datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import ValidationError
from sqlalchemy import Connection, select, text

from app.api import auth as auth_api
from app.core.config import Settings, get_settings
from app.db import get_engine, get_sessionmaker
from app.models import RefreshSession
from app.ratelimit import auth_limiter
from app.security import decode_refresh_claims
from app.utils import utcnow

from .conftest import OWNER_PW, owner_with_farm
from .settings_helpers import settings_from_input
from .test_totp import _current_code, _enroll_and_activate, stable_totp_key  # noqa: F401

SHIFT = timedelta(hours=12)
FOURTEEN_DAYS = timedelta(days=14)
PIN = "4321"
MIGRATION = "c6e8a0b2d4f7_pin_session_shift_cap.py"


# --- helpers ---------------------------------------------------------------


def _cookie_name() -> str:
    return get_settings().refresh_cookie_name


def _jar(client: httpx.AsyncClient) -> str:
    value = client.cookies.get(_cookie_name())
    assert value, "the client holds no refresh cookie"
    return value


def _present(client: httpx.AsyncClient, cookie: str) -> None:
    """Put exactly this refresh cookie in the jar (the tablet's browser)."""
    client.cookies.clear()
    client.cookies.set(_cookie_name(), cookie, domain="test.local", path="/")


def _max_age(response: httpx.Response) -> int | None:
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{_cookie_name()}="):
            match = re.search(r"Max-Age=(-?\d+)", header)
            assert match is not None, header
            return int(match.group(1))
    return None


async def _row(cookie: str) -> RefreshSession:
    claims = decode_refresh_claims(cookie)
    assert claims is not None
    async with get_sessionmaker()() as db:
        return (
            await db.execute(select(RefreshSession).where(RefreshSession.jti == claims.jti))
        ).scalar_one()


async def _successor(predecessor_cookie: str) -> RefreshSession:
    """The row a rotation minted for this (decodable) predecessor cookie.

    A successor issued under a moved clock carries an iat in the future, which
    the JWT library refuses to decode, so it is found through the
    predecessor's replacement link instead."""
    predecessor = await _row(predecessor_cookie)
    assert predecessor.replacement_jti is not None
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(RefreshSession).where(RefreshSession.jti == predecessor.replacement_jti)
            )
        ).scalar_one()


async def _pin_worker(
    client: httpx.AsyncClient, owner: dict[str, str], *, email: str
) -> tuple[int, int]:
    role = await client.post(
        "/api/team/roles",
        json={"name": f"Shift role {email}", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    created = await client.post(
        "/api/team/workers",
        json={"name": "Ravi", "email": email, "role_id": role.json()["id"], "pin": PIN},
        headers={**owner, "Idempotency-Key": f"create-{email}"},
    )
    assert created.status_code == 201, created.text
    return int(created.json()["id"]), int(owner["X-Farm-Id"])


async def _pin_login(client: httpx.AsyncClient, farm_id: int, membership_id: int) -> httpx.Response:
    login = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": PIN},
    )
    assert login.status_code == 200, login.text
    return login


def _at(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    """Move the API's clock (only the auth routes read it here)."""
    monkeypatch.setattr(auth_api, "utcnow", lambda: moment)


# --- the shift cap, through the API ----------------------------------------


async def test_an_offline_end_shift_cookie_dies_one_shift_after_its_last_use(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The audit's scenario on the server: Ravi signs in by PIN, his End
    shift never reaches the server, and the cookie stays in the tablet's jar.
    Eleven hours later it still refreshes (a long field shift must not lose
    the board), and that refresh slides the window another 12 hours. A cookie
    left alone for more than 12 hours is refused, even though nothing ever
    revoked it."""
    owner = await owner_with_farm(client, email="s07-shift-owner@farm.in")
    membership_id, farm_id = await _pin_worker(client, owner, email="s07-shift-ravi@farm.in")

    first_login = await _pin_login(client, farm_id, membership_id)
    assert _max_age(first_login) == int(SHIFT.total_seconds())
    abandoned = _jar(client)
    abandoned_row = await _row(abandoned)
    issued = abandoned_row.created_at
    assert abandoned_row.expires_at == issued + SHIFT

    # 12 h and one minute later nobody has used it: refused, nothing minted.
    _at(monkeypatch, issued + SHIFT + timedelta(minutes=1))
    _present(client, abandoned)
    late = await client.post("/api/auth/refresh")
    assert late.status_code == 401, late.text
    assert _max_age(late) is None
    untouched = await _row(abandoned)
    assert untouched.consumed_at is None and untouched.replacement_jti is None

    # A second shift on the same tablet: Ravi signs in again and keeps
    # working. Eleven hours in, the board refreshes and gets another 12 h
    # from that moment, not 14 days.
    monkeypatch.setattr(auth_api, "utcnow", utcnow)
    await _pin_login(client, farm_id, membership_id)
    in_use = _jar(client)
    in_use_row = await _row(in_use)
    eleven_hours_in = in_use_row.created_at + timedelta(hours=11)
    _at(monkeypatch, eleven_hours_in)
    rotated = await client.post("/api/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    assert _max_age(rotated) == int(SHIFT.total_seconds())
    successor = await _successor(in_use)
    assert successor.session_origin == "PIN"
    assert successor.family_id == in_use_row.family_id
    assert successor.created_at == eleven_hours_in
    assert successor.expires_at == eleven_hours_in + SHIFT


async def test_password_sessions_keep_their_fourteen_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neighbouring scope: the manager's password family is not a shift. It
    still refreshes on day 13 and still gets 14 days from each rotation."""
    await owner_with_farm(client, email="s07-owner-days@farm.in")
    login = await client.post(
        "/api/auth/login", json={"email": "s07-owner-days@farm.in", "password": OWNER_PW}
    )
    assert login.status_code == 200, login.text
    assert _max_age(login) == int(FOURTEEN_DAYS.total_seconds())
    row = await _row(_jar(client))
    assert row.session_origin == "PASSWORD"
    assert row.expires_at - row.created_at == FOURTEEN_DAYS
    password_cookie = _jar(client)

    day_thirteen = row.created_at + timedelta(days=13)
    _at(monkeypatch, day_thirteen)
    rotated = await client.post("/api/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    assert _max_age(rotated) == int(FOURTEEN_DAYS.total_seconds())
    successor = await _successor(password_cookie)
    assert successor.expires_at == day_thirteen + FOURTEEN_DAYS


async def test_the_tablet_setup_grant_stays_cookie_free_and_access_length(
    client: httpx.AsyncClient,
) -> None:
    """The cookie-free tablet setup (transient) is untouched by the PIN rule:
    no refresh cookie, and its row lives no longer than an access token."""
    await owner_with_farm(client, email="s07-setup@farm.in")
    client.cookies.clear()
    setup = await client.post(
        "/api/auth/login",
        json={"email": "s07-setup@farm.in", "password": OWNER_PW, "tablet_setup": True},
    )
    assert setup.status_code == 200, setup.text
    assert setup.json()["access_token"]
    assert _max_age(setup) is None
    assert client.cookies.get(_cookie_name()) is None
    async with get_sessionmaker()() as db:
        newest = (
            await db.execute(select(RefreshSession).order_by(RefreshSession.id.desc()).limit(1))
        ).scalar_one()
    assert newest.session_origin == "PASSWORD"
    assert newest.expires_at - newest.created_at == timedelta(
        seconds=get_settings().access_token_ttl_seconds
    )


async def test_a_concurrent_tab_replay_never_stretches_the_shift(
    client: httpx.AsyncClient,
) -> None:
    """Two tabs refreshing the same cookie inside the reuse grace receive the
    same successor. Its re-sent cookie carries the successor's remaining
    shift, never the 14-day password TTL."""
    owner = await owner_with_farm(client, email="s07-grace-owner@farm.in")
    membership_id, farm_id = await _pin_worker(client, owner, email="s07-grace-ravi@farm.in")
    await _pin_login(client, farm_id, membership_id)
    predecessor = _jar(client)

    first = await client.post("/api/auth/refresh")
    assert first.status_code == 200, first.text
    successor_cookie = _jar(client)

    _present(client, predecessor)
    replay = await client.post("/api/auth/refresh")
    assert replay.status_code == 200, replay.text
    max_age = _max_age(replay)
    assert max_age is not None
    assert int(SHIFT.total_seconds()) - 60 <= max_age <= int(SHIFT.total_seconds())
    assert _jar(client) == successor_cookie


async def test_finishing_an_expired_or_already_revoked_end_shift_is_a_plain_204(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tablet retries a pending revocation at launch, on 'online' and on
    every visibility change, and clears it only on a definitive answer. A
    cookie that already idled out (or was revoked) must get that definitive
    204 every time, never a 429 from the invalid-token ledgers (which would
    keep the tablet retrying for ever) and never a 401."""
    monkeypatch.setattr(get_settings(), "auth_rate_limit_enabled", True)
    auth_limiter.clear()
    try:
        owner = await owner_with_farm(client, email="s07-retry-owner@farm.in")
        membership_id, farm_id = await _pin_worker(client, owner, email="s07-retry-ravi@farm.in")
        # A shift that started 13 hours ago and was never touched again: its
        # signed expiry is an hour in the past.
        _at(monkeypatch, utcnow() - timedelta(hours=13))
        await _pin_login(client, farm_id, membership_id)
        idled_out = _jar(client)
        monkeypatch.setattr(auth_api, "utcnow", utcnow)
        claims = decode_refresh_claims(idled_out)
        assert claims is None, "the cookie should have idled out already"

        for attempt in range(3 * get_settings().auth_rate_limit_max_attempts):
            _present(client, idled_out)
            answer = await client.post("/api/auth/logout")
            assert answer.status_code == 204, (attempt, answer.text)
            assert _max_age(answer) == 0, answer.headers

        # A live cookie whose family was revoked elsewhere (an owner reset).
        await _pin_login(client, farm_id, membership_id)
        revoked = _jar(client)
        row = await _row(revoked)
        async with get_engine().begin() as connection:
            await connection.execute(
                text("UPDATE refresh_sessions SET revoked_at = :now WHERE family_id = :family"),
                {"now": utcnow(), "family": row.family_id},
            )
        for attempt in range(3 * get_settings().auth_rate_limit_max_attempts):
            _present(client, revoked)
            answer = await client.post("/api/auth/logout")
            assert answer.status_code == 204, (attempt, answer.text)
    finally:
        auth_limiter.clear()


# --- the data revision over a pre-release family ---------------------------


def _migration(connection: Connection, direction: str) -> None:
    path = Path(__file__).parents[1] / "alembic" / "versions" / MIGRATION
    spec = spec_from_file_location("s07_independent_pin_session_shift_cap", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


async def _expiries() -> dict[int, tuple[str | None, datetime, datetime | None]]:
    async with get_engine().connect() as connection:
        rows = await connection.execute(
            text("SELECT id, session_origin, expires_at, revoked_at FROM refresh_sessions")
        )
        return {
            int(row_id): (origin, expires_at, revoked_at)
            for row_id, origin, expires_at, revoked_at in rows
        }


async def test_the_revision_ends_a_pre_release_fourteen_day_pin_cookie_after_one_shift(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before the release a tablet's PIN cookie said 14 days in its signed
    expiry and its Max-Age. After the data revision the server row is
    authoritative: that same cookie refreshes inside the 12 h and is refused
    after it, and the successor is a 12 h one. Rows the revision must not
    touch (the owner's password family, a legacy row of unknown origin, a
    revoked PIN row, a PIN row already inside 12 h) keep their expiry through
    upgrade, downgrade and re-upgrade."""
    owner = await owner_with_farm(client, email="s07-rev-owner@farm.in")
    membership_id, farm_id = await _pin_worker(client, owner, email="s07-rev-ravi@farm.in")

    # The pre-release API: PIN families got the full refresh TTL.
    monkeypatch.setattr(
        get_settings(), "worker_pin_refresh_ttl_seconds", int(FOURTEEN_DAYS.total_seconds())
    )
    old_login = await _pin_login(client, farm_id, membership_id)
    assert _max_age(old_login) == int(FOURTEEN_DAYS.total_seconds())
    old_cookie = _jar(client)
    old_claims = decode_refresh_claims(old_cookie)
    assert old_claims is not None
    revoked_pin = await _pin_login(client, farm_id, membership_id)
    revoked_cookie = _jar(client)
    short_pin = await _pin_login(client, farm_id, membership_id)
    short_cookie = _jar(client)
    assert revoked_pin.status_code == short_pin.status_code == 200
    monkeypatch.undo()

    revoked_row = await _row(revoked_cookie)
    short_row = await _row(short_cookie)
    async with get_engine().begin() as connection:
        db_now = (await connection.execute(text("SELECT timezone('UTC', now())"))).scalar_one()
        await connection.execute(
            text("UPDATE refresh_sessions SET revoked_at = :now WHERE id = :id"),
            {"now": db_now, "id": revoked_row.id},
        )
        await connection.execute(
            text("UPDATE refresh_sessions SET expires_at = :at WHERE id = :id"),
            {"at": db_now + timedelta(hours=2), "id": short_row.id},
        )
        user_id = (
            await connection.execute(
                text("SELECT user_id FROM refresh_sessions WHERE id = :id"), {"id": short_row.id}
            )
        ).scalar_one()
        # A legacy row from before session origins were recorded.
        await connection.execute(
            text(
                "INSERT INTO refresh_sessions (user_id, session_origin, jti, family_id, "
                "expires_at, created_at) VALUES (:user_id, NULL, 's07-legacy-jti', "
                "'s07-legacy-family', :expires, :now)"
            ),
            {"user_id": user_id, "expires": db_now + FOURTEEN_DAYS, "now": db_now},
        )
    before = await _expiries()
    old_row = await _row(old_cookie)
    assert old_row.expires_at - old_row.created_at == FOURTEEN_DAYS

    async with get_engine().begin() as connection:
        upgrade_now = (await connection.execute(text("SELECT timezone('UTC', now())"))).scalar_one()
        await connection.run_sync(_migration, "upgrade")
    after = await _expiries()
    # Only the live 14-day PIN row moved: the owner's password families, the
    # legacy row, the revoked PIN row and the 2-hour PIN row did not.
    changed = {row_id for row_id in before if before[row_id] != after[row_id]}
    assert changed == {old_row.id}
    assert after[old_row.id][1] == upgrade_now + SHIFT
    assert {origin for origin, _expires, _revoked in after.values()} == {"PASSWORD", "PIN", None}

    # Downgrade and a second upgrade leave every row where it is.
    async with get_engine().begin() as connection:
        await connection.run_sync(_migration, "downgrade")
    assert await _expiries() == after
    async with get_engine().begin() as connection:
        await connection.run_sync(_migration, "upgrade")
    assert await _expiries() == after

    # The 14-day cookie is still signed for 14 days, but the row decides.
    _at(monkeypatch, upgrade_now + SHIFT + timedelta(minutes=1))
    _present(client, old_cookie)
    refused = await client.post("/api/auth/refresh")
    assert refused.status_code == 401, refused.text
    assert (await _row(old_cookie)).consumed_at is None

    # Inside the shift the same cookie still works, and its successor is a
    # one-shift cookie.
    _at(monkeypatch, upgrade_now + timedelta(hours=11))
    _present(client, old_cookie)
    rotated = await client.post("/api/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    assert _max_age(rotated) == int(SHIFT.total_seconds())
    successor = await _successor(old_cookie)
    assert successor.session_origin == "PIN"
    assert successor.expires_at == upgrade_now + timedelta(hours=11) + SHIFT


# --- settings ----------------------------------------------------------------


def test_the_shift_length_is_read_from_its_documented_environment_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS", "28800")
    assert settings_from_input(Settings, env_file=None).worker_pin_refresh_ttl_seconds == 28800
    monkeypatch.setenv("GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS", str(366 * 24 * 3600))
    with pytest.raises(ValidationError):
        settings_from_input(Settings, env_file=None)
    monkeypatch.setenv("GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS", "0")
    with pytest.raises(ValidationError):
        settings_from_input(Settings, env_file=None)


def test_every_deployment_template_ships_the_twelve_hour_default() -> None:
    root = Path(__file__).parents[2]
    production = (root / "docker-compose.production.yml").read_text()
    development = (root / "docker-compose.yml").read_text()
    name = "GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS"
    pattern = rf"{name}: \$\{{{name}:-43200\}}"
    assert re.search(pattern, production)
    assert re.search(pattern, development)
    assert (
        "GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS=43200"
        in (root / "backend/.env.example").read_text()
    )
    assert "GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS=43200" in (root / ".env.example").read_text()


# --- verification round 2: what the tablet reads from a sign-in answer ------
#
# The SPA supersedes an owed End-shift revocation the moment a sign-in answer
# replaces the refresh cookie, while it still holds the auth-cookie lock. It
# cannot see the httpOnly Set-Cookie, so it infers "this answer replaced the
# cookie" from the route, the answer's access_token and, for the TOTP
# exchange, the challenge token's UNVERIFIED tablet_setup claim. If the
# server's answers ever stopped matching that inference, the tablet would
# either forget a debt it still owes (the worker silently signed back in) or
# revoke the session it has just opened. These tests pin the server half.


def _unverified_claims(token: str) -> dict[str, object]:
    """A JWT payload decoded the way the SPA's unverifiedJwtClaims does it:
    base64url, padding restored, no signature check."""
    segment = token.split(".")[1]
    value = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    assert isinstance(value, dict)
    return value


async def _forget_used_totp_step(email: str) -> None:
    """Each exchange burns its code's step; the next one in this test reuses
    the same 30-second window, so forget the burnt step (replay protection is
    not what is under test here)."""
    async with get_engine().begin() as connection:
        await connection.execute(
            text("UPDATE users SET totp_last_step = NULL WHERE email = :email"),
            {"email": email},
        )


def _sets_refresh_cookie(response: httpx.Response) -> bool:
    return any(
        header.startswith(f"{_cookie_name()}=") and "Max-Age=0" not in header
        for header in response.headers.get_list("set-cookie")
    )


@pytest.mark.usefixtures("stable_totp_key")
async def test_the_challenge_claim_tells_the_tablet_whether_the_exchange_replaces_the_cookie(
    client: httpx.AsyncClient,
) -> None:
    """A manager's own TOTP sign-in: the challenge says tablet_setup is a
    literal false, and the exchange sets a 14-day cookie. The tablet setup's
    challenge says a literal true, and its exchange leaves the jar alone, so
    the End-shift cookie the tablet still owes a revocation stays in it."""
    owner = await owner_with_farm(client, email="s07-r2-totp@farm.in")
    secret, _codes = await _enroll_and_activate(client, owner)

    # A cookie sign-in, as /login sends it (no tablet_setup key at all) and
    # as an explicit false.
    for body in (
        {"email": "s07-r2-totp@farm.in", "password": OWNER_PW},
        {"email": "s07-r2-totp@farm.in", "password": OWNER_PW, "tablet_setup": False},
    ):
        client.cookies.clear()
        step_one = await client.post("/api/auth/login", json=body)
        assert step_one.status_code == 200, step_one.text
        assert step_one.json().get("access_token") is None
        assert not _sets_refresh_cookie(step_one), "a TOTP challenge sets no cookie"
        mfa_token = step_one.json()["mfa_token"]
        claims = _unverified_claims(mfa_token)
        assert claims["tablet_setup"] is False
        auth_limiter.clear()
        exchanged = await client.post(
            "/api/auth/totp/challenge",
            json={"mfa_token": mfa_token, "code": _current_code(secret, drift=1)[0]},
        )
        assert exchanged.status_code == 200, exchanged.text
        assert exchanged.headers["content-type"].startswith("application/json")
        assert isinstance(exchanged.json()["access_token"], str)
        assert _max_age(exchanged) == int(FOURTEEN_DAYS.total_seconds())
        await _forget_used_totp_step("s07-r2-totp@farm.in")

    # The tablet setup: a cookie-free grant all the way through.
    _present(client, "end-shift-cookie-still-owed")
    setup = await client.post(
        "/api/auth/login",
        json={"email": "s07-r2-totp@farm.in", "password": OWNER_PW, "tablet_setup": True},
    )
    assert setup.status_code == 200, setup.text
    assert not _sets_refresh_cookie(setup)
    setup_token = setup.json()["mfa_token"]
    assert _unverified_claims(setup_token)["tablet_setup"] is True
    auth_limiter.clear()
    setup_exchange = await client.post(
        "/api/auth/totp/challenge",
        json={"mfa_token": setup_token, "code": _current_code(secret, drift=1)[0]},
    )
    assert setup_exchange.status_code == 200, setup_exchange.text
    assert isinstance(setup_exchange.json()["access_token"], str)
    assert "set-cookie" not in setup_exchange.headers
    assert client.cookies.get(_cookie_name()) == "end-shift-cookie-still-owed"


async def test_every_answer_the_tablet_counts_as_a_cookie_replacement_sets_one(
    client: httpx.AsyncClient,
) -> None:
    """register (201), a password login and change-password answer with a JSON
    access_token AND a fresh refresh cookie; the cookie-free tablet setup's
    password step answers with an access_token and NO cookie, and a wrong
    PIN answers 401 with none."""
    client.cookies.clear()
    created = await client.post(
        "/api/auth/register",
        json={"email": "s07-r2-answers@farm.in", "password": OWNER_PW, "name": None},
    )
    assert created.status_code == 201, created.text
    assert created.headers["content-type"].startswith("application/json")
    assert isinstance(created.json()["access_token"], str)
    assert _max_age(created) == int(FOURTEEN_DAYS.total_seconds())

    client.cookies.clear()
    login = await client.post(
        "/api/auth/login", json={"email": "s07-r2-answers@farm.in", "password": OWNER_PW}
    )
    assert login.status_code == 200, login.text
    assert isinstance(login.json()["access_token"], str)
    assert _max_age(login) == int(FOURTEEN_DAYS.total_seconds())

    changed = await client.post(
        "/api/auth/change-password",
        json={"current_password": OWNER_PW, "new_password": f"{OWNER_PW}-r2"},
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )
    assert changed.status_code == 200, changed.text
    assert isinstance(changed.json()["access_token"], str)
    assert _max_age(changed) == int(FOURTEEN_DAYS.total_seconds())

    _present(client, "end-shift-cookie-still-owed")
    setup = await client.post(
        "/api/auth/login",
        json={
            "email": "s07-r2-answers@farm.in",
            "password": f"{OWNER_PW}-r2",
            "tablet_setup": True,
        },
    )
    assert setup.status_code == 200, setup.text
    assert isinstance(setup.json()["access_token"], str)
    assert "set-cookie" not in setup.headers
    assert client.cookies.get(_cookie_name()) == "end-shift-cookie-still-owed"

    owner = await owner_with_farm(client, email="s07-r2-pin-owner@farm.in")
    membership_id, farm_id = await _pin_worker(client, owner, email="s07-r2-pin@farm.in")
    _present(client, "end-shift-cookie-still-owed")
    wrong = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": "9876"},
    )
    assert wrong.status_code == 401, wrong.text
    assert not _sets_refresh_cookie(wrong)
    assert client.cookies.get(_cookie_name()) == "end-shift-cookie-still-owed"
    right = await _pin_login(client, farm_id, membership_id)
    assert isinstance(right.json()["access_token"], str)
    assert _max_age(right) == int(SHIFT.total_seconds())
    assert client.cookies.get(_cookie_name()) != "end-shift-cookie-still-owed"
