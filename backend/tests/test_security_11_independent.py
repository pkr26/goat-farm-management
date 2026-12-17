"""security-11, independent verification on the API side (fe-auth-pages-shell-1).

The frontend now keeps a session whose farm list could not be read right after
a sign-in, instead of revoking it. These tests pin, end to end through the
API, the server facts that make the change matter for a TOTP recovery-code
sign-in (the owner who lost the authenticator):

- the recovery code is spent by POST /api/auth/totp/challenge itself, before
  any farm-list read, and the same code never works again;
- the session it bought is real: its bearer lists the owner's farm and its
  refresh cookie rotates, so a client that keeps it needs no second code;
- the /logout the old client posted after a failed farm read revoked that
  session while the code stayed spent: the code bought nothing.
"""

from collections.abc import Iterator
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import func, select

from app.db import get_sessionmaker
from app.models import TotpRecoveryCode
from app.ratelimit import auth_limiter
from app.security import TOTP_STEP_SECONDS, _totp_code_for_step

from .conftest import OWNER_PW, create_farm, register
from .type_helpers import json_string

EMAIL = "lost-phone-owner@nizamabad.farm"


@pytest.fixture(autouse=True)
def _fresh_auth_limits() -> Iterator[None]:
    """The in-memory auth limiter outlives each test's truncated tables."""
    auth_limiter.clear()
    yield
    auth_limiter.clear()


async def _owner_with_farm_and_recovery_codes(
    client: httpx.AsyncClient,
) -> tuple[int, int, list[str]]:
    """An owner with a farm and an active authenticator: (user id, farm id,
    the ten recovery codes)."""
    headers = await register(client, EMAIL)
    farm_headers = await create_farm(client, headers, "Nizamabad Osmanabadi Unit")
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    enroll = await client.post(
        "/api/auth/totp/enroll", json={"current_password": OWNER_PW}, headers=headers
    )
    assert enroll.status_code == 200, enroll.text
    step = int(datetime.now(UTC).timestamp() // TOTP_STEP_SECONDS)
    code = _totp_code_for_step(json_string(enroll.json()["secret"]), step)
    confirm = await client.post("/api/auth/totp/confirm", json={"code": code}, headers=headers)
    assert confirm.status_code == 200, confirm.text
    codes = [json_string(item) for item in confirm.json()["codes"]]
    assert len(codes) == 10
    return int(me.json()["id"]), int(farm_headers["X-Farm-Id"]), codes


async def _sign_in_with_recovery_code(client: httpx.AsyncClient, code: str) -> httpx.Response:
    """A fresh browser: password, then the challenge with a recovery code."""
    client.cookies.clear()
    login = await client.post("/api/auth/login", json={"email": EMAIL, "password": OWNER_PW})
    assert login.status_code == 200, login.text
    mfa_token = json_string(login.json()["mfa_token"])
    return await client.post(
        "/api/auth/totp/challenge", json={"mfa_token": mfa_token, "code": code}
    )


async def _unused_recovery_codes(user_id: int) -> int:
    async with get_sessionmaker()() as db:
        count = (
            await db.execute(
                select(func.count())
                .select_from(TotpRecoveryCode)
                .where(TotpRecoveryCode.user_id == user_id, TotpRecoveryCode.used_at.is_(None))
            )
        ).scalar_one()
    return int(count)


async def test_the_challenge_spends_the_code_and_the_session_it_buys_reads_the_farms(
    client: httpx.AsyncClient,
) -> None:
    user_id, farm_id, codes = await _owner_with_farm_and_recovery_codes(client)

    challenge = await _sign_in_with_recovery_code(client, codes[0])

    assert challenge.status_code == 200, challenge.text
    # Spent by the challenge itself, before any farm-list read.
    assert await _unused_recovery_codes(user_id) == 9
    bearer = {"Authorization": f"Bearer {json_string(challenge.json()['access_token'])}"}
    # The session the client now keeps is a real one: the farm list a retry
    # reads, and a refresh after a reload.
    farms = await client.get("/api/auth/farms", headers=bearer)
    assert farms.status_code == 200, farms.text
    assert [farm["id"] for farm in farms.json()] == [farm_id]
    refreshed = await client.post("/api/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["user"]["email"] == EMAIL

    # The same code never works again: a second sign-in needs another code.
    again = await _sign_in_with_recovery_code(client, codes[0])
    assert again.status_code == 401
    assert await _unused_recovery_codes(user_id) == 9


async def test_the_old_clients_logout_after_a_failed_farm_read_wasted_the_code(
    client: httpx.AsyncClient,
) -> None:
    user_id, _farm_id, codes = await _owner_with_farm_and_recovery_codes(client)
    challenge = await _sign_in_with_recovery_code(client, codes[0])
    assert challenge.status_code == 200, challenge.text
    bearer = {"Authorization": f"Bearer {json_string(challenge.json()['access_token'])}"}

    # What the pre-fix client did when GET /api/auth/farms failed twice.
    logout = await client.post("/api/auth/logout", headers=bearer)
    assert logout.status_code == 204, logout.text

    assert (await client.post("/api/auth/refresh")).status_code == 401
    assert await _unused_recovery_codes(user_id) == 9
    # Signing in again takes another of the owner's codes.
    second = await _sign_in_with_recovery_code(client, codes[1])
    assert second.status_code == 200, second.text
    assert await _unused_recovery_codes(user_id) == 8
