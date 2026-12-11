"""security-05 independent verification (be-auth-api-3, x-concurrency-G3).

Minting a two-factor recovery-code set (POST /api/auth/totp/confirm and
/api/auth/totp/recovery/regenerate) is ten Argon2 hashes. security-05 puts the
mint under the account's one password-work reservation, bounds mints to three
an hour per account, keeps a mint from ever holding the last native Argon2
slot, and hashes the codes with a cheaper recovery-code profile. These cases
aim at what the implementer's own tests leave out:

- the audit's enroll -> confirm -> disable loop end to end, with the password,
  the session and the source address all changed before the fourth mint (none
  may reset the budget), and the refusal visible in the throttle summary;
- one account's spent budget leaves every other account alone;
- refusals before the mint (wrong codes, wrong passwords, a full pool or a
  full mint cap) spend nothing;
- the hour is a sliding window: each mint frees its place as it ages out, and
  the budget refuses again inside the new window;
- an abandoned (cancelled) mint is charged and keeps the account reserved
  until its native hashes end;
- what a running mint holds (the same account's re-enrolment, password change,
  second regeneration and disable, refused before any Argon2 work) and what it
  leaves alone (the same account's own sign-in, a worker's tablet PIN sign-in,
  another account's recovery-code sign-in);
- the mint cap and the pool slot come back on every failure path, and the cap
  is one less than the pool for every pool size;
- the recovery-code profile on regeneration, legacy full-cost codes in the
  step-up and after a regeneration, codes minted under another recovery
  profile, and the settings' bounds, environment names and production floor.

TOTP verification is pinned to a fixed step so every authenticator code below
is deterministic whatever the wall clock says.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import argon2
import httpx
import pytest
from argon2.exceptions import HashingError
from pydantic import ValidationError
from sqlalchemy import func, select, update

from app import security
from app.api import auth as auth_api
from app.core.config import Settings, get_settings
from app.db import get_sessionmaker
from app.models import Farm, SecurityEvent, TotpRecoveryCode, User
from app.ratelimit import auth_limiter, drain_throttle_rejections
from app.security import (
    TOTP_STEP_SECONDS,
    _totp_code_for_step,
    generate_totp_recovery_code,
    normalize_totp_recovery_code,
    verify_password,
    verify_totp_code,
)

from .conftest import OWNER_PW, login_and_rotate, owner_with_farm, register
from .settings_helpers import settings_from_input
from .test_session_privacy import _password_worker
from .test_worker_pin_auth import _make_pin_worker, _worker_login
from .type_helpers import json_object, json_string

BACKEND_DIR = Path(__file__).resolve().parent.parent
SERVER_ERROR_PHRASES_TS = (
    BACKEND_DIR.parent / "frontend" / "src" / "lib" / "server-error-phrases.ts"
)

ACTIVATION_LIMITED = (
    "Two-factor was switched on or given new recovery codes too often. Try again in an hour."
)
BUSY = "Password service is busy"
ACTIVATION_SCOPE = "totp-activation"
NEW_PW = "security-05-new-pass-42"
RECOVERY_PROFILE = (2, 19 * 1024, 1)

# Every TOTP check in the auth routes runs at this step (see totp_clock).
PINNED_STEP = int(datetime(2026, 12, 11, 6, 0, 10, tzinfo=UTC).timestamp() // TOTP_STEP_SECONDS)


@dataclass
class TotpClock:
    """The authenticator step the auth routes see; tests may move it on."""

    step: int = PINNED_STEP

    def at(self) -> datetime:
        return datetime.fromtimestamp(self.step * TOTP_STEP_SECONDS + 10, UTC)

    def code(self, secret: str, offset: int = 0) -> str:
        return _totp_code_for_step(secret, self.step + offset)


class LimiterClock:
    """A settable clock for the in-memory auth limiter (its hour window)."""

    def __init__(self, start: float) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now


@dataclass
class MintCounter:
    batches: int = 0
    sizes: list[int] = field(default_factory=list)


@pytest.fixture(autouse=True)
def _fresh_limiter() -> Iterator[None]:
    auth_limiter.clear()
    drain_throttle_rejections()
    yield
    auth_limiter.clear()
    drain_throttle_rejections()


@pytest.fixture(autouse=True)
def totp_clock(monkeypatch: pytest.MonkeyPatch) -> TotpClock:
    clock = TotpClock()
    real = verify_totp_code

    def pinned(
        secret_b32: str, code: str, *, at: datetime, last_used_step: int | None
    ) -> int | None:
        del at
        return real(secret_b32, code, at=clock.at(), last_used_step=last_used_step)

    monkeypatch.setattr(auth_api, "verify_totp_code", pinned)
    return clock


@pytest.fixture
def limiter_clock(monkeypatch: pytest.MonkeyPatch) -> LimiterClock:
    clock = LimiterClock(1_000_000.0)
    backend = auth_limiter._memory()
    monkeypatch.setattr(auth_limiter, "_clock", clock)
    monkeypatch.setattr(backend, "_clock", clock)
    monkeypatch.setattr(backend, "_next_sweep", clock.now + 30)
    return clock


def _rate_limits_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real per-account budgets, with the generic password budget raised
    so only the activation budget can refuse a correct request."""
    monkeypatch.setattr(get_settings(), "auth_rate_limit_enabled", True)
    monkeypatch.setattr(get_settings(), "auth_rate_limit_max_attempts", 50)


def _browser(client: httpx.AsyncClient, *, ip: str) -> httpx.AsyncClient:
    """A second client on the same app with its own cookie jar and address."""
    transport = client._transport
    assert isinstance(transport, httpx.ASGITransport)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=transport.app, client=(ip, 42105), raise_app_exceptions=False
        ),
        base_url="http://test",
    )


def _count_mints(monkeypatch: pytest.MonkeyPatch) -> MintCounter:
    counter = MintCounter()
    real = security.hash_totp_recovery_codes_async

    async def counted(codes: list[str]) -> list[str]:
        counter.batches += 1
        counter.sizes.append(len(codes))
        return await real(codes)

    monkeypatch.setattr(auth_api, "hash_totp_recovery_codes_async", counted)
    return counter


def _stall_mints(monkeypatch: pytest.MonkeyPatch) -> tuple[threading.Event, threading.Event]:
    """Hold every recovery-code hash inside the native pool until released."""
    entered = threading.Event()
    release = threading.Event()
    real = security.hash_totp_recovery_code

    def stalled(code: str) -> str:
        entered.set()
        if not release.wait(timeout=30):
            raise RuntimeError("the stalled mint was never released")
        return real(code)

    monkeypatch.setattr(security, "hash_totp_recovery_code", stalled)
    return entered, release


def _count_password_verifies(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    real = security.verify_password_async

    async def counted(password: str, stored: str) -> tuple[bool, bool]:
        seen.append(stored)
        return await real(password, stored)

    monkeypatch.setattr(auth_api, "verify_password_async", counted)
    return seen


async def _user_id(email: str) -> int:
    async with get_sessionmaker()() as db:
        return int((await db.execute(select(User.id).where(User.email == email))).scalar_one())


async def _enroll(
    browser: httpx.AsyncClient, headers: dict[str, str], *, password: str = OWNER_PW
) -> str:
    enroll = await browser.post(
        "/api/auth/totp/enroll", json={"current_password": password}, headers=headers
    )
    assert enroll.status_code == 200, enroll.text
    return json_string(json_object(enroll.json())["secret"])


async def _confirm(
    browser: httpx.AsyncClient, headers: dict[str, str], secret: str, clock: TotpClock
) -> httpx.Response:
    """Confirm with the previous step's code, leaving the current and next
    steps for the disable or regeneration that follows."""
    return await browser.post(
        "/api/auth/totp/confirm", json={"code": clock.code(secret, -1)}, headers=headers
    )


async def _disable(
    browser: httpx.AsyncClient,
    headers: dict[str, str],
    secret: str,
    clock: TotpClock,
    *,
    password: str = OWNER_PW,
) -> httpx.Response:
    return await browser.post(
        "/api/auth/totp/disable",
        json={"current_password": password, "code": clock.code(secret)},
        headers=headers,
    )


async def _regenerate(
    browser: httpx.AsyncClient,
    headers: dict[str, str],
    code: str,
    *,
    password: str = OWNER_PW,
) -> httpx.Response:
    return await browser.post(
        "/api/auth/totp/recovery/regenerate",
        json={"current_password": password, "code": code},
        headers=headers,
    )


async def _activate(
    browser: httpx.AsyncClient, headers: dict[str, str], clock: TotpClock
) -> tuple[str, list[str]]:
    secret = await _enroll(browser, headers)
    confirmed = await _confirm(browser, headers, secret, clock)
    assert confirmed.status_code == 200, confirmed.text
    codes = [json_string(code) for code in json_object(confirmed.json())["codes"]]
    assert len(codes) == 10
    return secret, codes


def _assert_activation_limited(response: httpx.Response) -> None:
    assert response.status_code == 429, response.text
    body = json_object(response.json())
    assert body["detail"] == ACTIVATION_LIMITED
    assert body["code"] == "RATE_LIMITED"
    assert response.headers["Retry-After"] == "3600"


def _assert_busy(response: httpx.Response) -> None:
    assert response.status_code == 429, response.text
    assert json_string(json_object(response.json())["detail"]).startswith(BUSY)


async def _factor(user_id: int) -> tuple[str | None, bytes | None, int]:
    """(totp_state, encrypted secret, stored recovery-code rows)."""
    async with get_sessionmaker()() as db:
        user = await db.get(User, user_id)
        assert user is not None
        rows = await db.scalar(
            select(func.count())
            .select_from(TotpRecoveryCode)
            .where(TotpRecoveryCode.user_id == user_id)
        )
        return user.totp_state, user.totp_secret_enc, int(rows or 0)


async def _event_count(name: str) -> int:
    async with get_sessionmaker()() as db:
        count = await db.scalar(
            select(func.count()).select_from(SecurityEvent).where(SecurityEvent.event == name)
        )
        return int(count or 0)


async def _stored_hashes(user_id: int) -> list[tuple[str, bool]]:
    """(hash, used) for the account's recovery-code rows, oldest first."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(TotpRecoveryCode.code_hash, TotpRecoveryCode.used_at)
                .where(TotpRecoveryCode.user_id == user_id)
                .order_by(TotpRecoveryCode.id)
            )
        ).all()
    return [(code_hash, used_at is not None) for code_hash, used_at in rows]


def _profile(code_hash: str) -> tuple[int, int, int]:
    params = argon2.extract_parameters(code_hash)
    assert params.type is argon2.Type.ID
    return params.time_cost, params.memory_cost, params.parallelism


async def _sign_in_with_recovery_code(
    browser: httpx.AsyncClient, email: str, password: str, code: str
) -> httpx.Response:
    login = await browser.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    mfa_token = json_string(json_object(login.json())["mfa_token"])
    return await browser.post(
        "/api/auth/totp/challenge", json={"mfa_token": mfa_token, "code": code}
    )


async def _wait_entered(entered: threading.Event) -> None:
    assert await asyncio.to_thread(entered.wait, 10), "the mint never reached the native pool"


# ---------------------------------------------------------------------------
# The audit's loop, end to end.
# ---------------------------------------------------------------------------


async def test_the_audit_loop_stops_at_the_fourth_mint_whatever_else_changes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, totp_clock: TotpClock
) -> None:
    """enroll -> confirm -> disable three times, then a new password, a new
    session and a new source address: the fourth activation is still the
    hourly refusal, before any hashing, and it shows in the throttle summary.
    Before security-05 every successful step cleared its own budget and the
    loop minted ten full-cost hashes per turn without end."""
    _rate_limits_on(monkeypatch)
    mints = _count_mints(monkeypatch)
    email = "s05i-loop@farm.in"
    async with _browser(client, ip="10.5.0.1") as first:
        headers = await register(first, email)
        user_id = await _user_id(email)
        for turn in range(3):
            secret, _codes = await _activate(first, headers, totp_clock)
            disabled = await _disable(first, headers, secret, totp_clock)
            assert disabled.status_code == 204, (turn, disabled.text)
        assert mints.batches == 3
        assert mints.sizes == [10, 10, 10]
        changed = await first.post(
            "/api/auth/change-password",
            json={"current_password": OWNER_PW, "new_password": NEW_PW},
            headers=headers,
        )
        assert changed.status_code == 200, changed.text
    async with _browser(client, ip="10.5.0.2") as second:
        login = await second.post("/api/auth/login", json={"email": email, "password": NEW_PW})
        assert login.status_code == 200, login.text
        fresh = {
            "Authorization": f"Bearer {json_string(json_object(login.json())['access_token'])}"
        }
        # Enrolling mints nothing and stays allowed.
        secret = await _enroll(second, fresh, password=NEW_PW)
        drain_throttle_rejections()
        refused = await _confirm(second, fresh, secret, totp_clock)
    _assert_activation_limited(refused)
    assert mints.batches == 3
    assert drain_throttle_rejections().get(ACTIVATION_SCOPE) == 1
    state, _secret_enc, rows = await _factor(user_id)
    assert (state, rows) == ("PENDING", 0)
    assert await _event_count("auth.totp.enabled") == 3


async def test_one_accounts_spent_budget_leaves_other_accounts_minting(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, totp_clock: TotpClock
) -> None:
    """The budget is per account: another account on the same address mints as
    usual while the first is refused, and the refusal changes nothing of it."""
    _rate_limits_on(monkeypatch)
    spent_headers = await register(client, "s05i-spent@farm.in")
    other_headers = await register(client, "s05i-other@farm.in")
    secret, _codes = await _activate(client, spent_headers, totp_clock)
    for offset in (0, 1):
        renewed = await _regenerate(client, spent_headers, totp_clock.code(secret, offset))
        assert renewed.status_code == 200, renewed.text
    spent_id = await _user_id("s05i-spent@farm.in")
    before = await _stored_hashes(spent_id)

    totp_clock.step += 1
    refused = await _regenerate(client, spent_headers, totp_clock.code(secret, 1))
    _assert_activation_limited(refused)
    assert await _stored_hashes(spent_id) == before

    _other_secret, other_codes = await _activate(client, other_headers, totp_clock)
    assert len(set(other_codes)) == 10


# ---------------------------------------------------------------------------
# Refusals before the mint spend nothing.
# ---------------------------------------------------------------------------


async def test_wrong_codes_and_wrong_passwords_spend_no_mint(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, totp_clock: TotpClock
) -> None:
    """Only a mint is charged: four wrong activation codes, two wrong
    passwords and two wrong regeneration codes leave all three mints of the
    hour to the owner. (A wrong password or code before each successful
    regeneration: regeneration's password and code budgets share one
    (address, account) bucket of five, which a success clears.)"""
    _rate_limits_on(monkeypatch)
    mints = _count_mints(monkeypatch)
    headers = await register(client, "s05i-refusals@farm.in")
    secret = await _enroll(client, headers)
    window = {totp_clock.code(secret, offset) for offset in (-1, 0, 1)}
    wrong = next(f"{n:06d}" for n in range(1000) if f"{n:06d}" not in window)
    for _ in range(4):
        rejected = await client.post(
            "/api/auth/totp/confirm", json={"code": wrong}, headers=headers
        )
        assert rejected.status_code == 400, rejected.text
    confirmed = await _confirm(client, headers, secret, totp_clock)
    assert confirmed.status_code == 200, confirmed.text

    for offset in (0, 1):
        bad_password = await _regenerate(
            client, headers, totp_clock.code(secret, offset), password="not-the-password-1"
        )
        assert bad_password.status_code == 400, bad_password.text
        bad_code = await _regenerate(client, headers, wrong)
        assert bad_code.status_code == 400, bad_code.text
        assert mints.batches == 1 + offset
        renewed = await _regenerate(client, headers, totp_clock.code(secret, offset))
        assert renewed.status_code == 200, renewed.text
    assert mints.batches == 3
    totp_clock.step += 1
    _assert_activation_limited(await _regenerate(client, headers, totp_clock.code(secret, 1)))
    # Refused before the password check: a wrong password is not even counted.
    user_id = await _user_id("s05i-refusals@farm.in")
    wrong_password = await _regenerate(
        client, headers, totp_clock.code(secret, 1), password="not-the-password-1"
    )
    _assert_activation_limited(wrong_password)
    assert not auth_limiter.has_attempts(
        auth_api.ACCOUNT_PASSWORD_CONFIRM_ACCOUNT_SCOPE, str(user_id)
    )
    assert mints.batches == 3


async def test_the_wrong_two_factor_state_is_refused_before_the_mint_and_costs_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, totp_clock: TotpClock
) -> None:
    """Activation with nothing pending or with two-factor already on, and
    regeneration before two-factor is on, are lifecycle refusals that mint
    nothing and spend none of the hour's three mints."""
    _rate_limits_on(monkeypatch)
    mints = _count_mints(monkeypatch)
    headers = await register(client, "s05i-states@farm.in")
    nothing_pending = await client.post(
        "/api/auth/totp/confirm", json={"code": "123456"}, headers=headers
    )
    assert nothing_pending.status_code == 409, nothing_pending.text
    not_on = await _regenerate(client, headers, "123456")
    assert not_on.status_code == 409, not_on.text
    secret = await _enroll(client, headers)
    still_pending = await _regenerate(client, headers, totp_clock.code(secret))
    assert still_pending.status_code == 409, still_pending.text
    confirmed = await _confirm(client, headers, secret, totp_clock)
    assert confirmed.status_code == 200, confirmed.text
    already_on = await _confirm(client, headers, secret, totp_clock)
    assert already_on.status_code == 409, already_on.text
    assert mints.batches == 1

    for offset in (0, 1):
        renewed = await _regenerate(client, headers, totp_clock.code(secret, offset))
        assert renewed.status_code == 200, renewed.text
    assert mints.batches == 3
    totp_clock.step += 1
    _assert_activation_limited(await _regenerate(client, headers, totp_clock.code(secret, 1)))


@pytest.mark.parametrize("full", ["mint-cap", "pool"])
async def test_a_mint_the_pool_turns_away_costs_nothing(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    totp_clock: TotpClock,
    full: str,
) -> None:
    """A confirm whose mint finds the mint cap (or the whole pool) taken is the
    retryable busy 429, did no hashing, keeps the enrollment PENDING with its
    code unspent, and is not charged: the owner still has three mints."""
    _rate_limits_on(monkeypatch)
    cap = threading.BoundedSemaphore(1)
    pool = threading.BoundedSemaphore(2)
    monkeypatch.setattr(security, "_recovery_mint_slots", cap)
    monkeypatch.setattr(security, "_password_slots", pool)
    email = f"s05i-turned-away-{full}@farm.in"
    headers = await register(client, email)
    user_id = await _user_id(email)
    secret = await _enroll(client, headers)

    held = [cap] if full == "mint-cap" else [pool, pool]
    for semaphore in held:
        assert semaphore.acquire(blocking=False)
    try:
        refused = await _confirm(client, headers, secret, totp_clock)
    finally:
        for semaphore in held:
            semaphore.release()
    _assert_busy(refused)
    assert refused.headers["Retry-After"] == "1"
    # The cap the refused mint took before the pool said no is back.
    assert cap.acquire(blocking=False)
    cap.release()
    state, _secret_enc, rows = await _factor(user_id)
    assert (state, rows) == ("PENDING", 0)

    # The same code still activates, and two regenerations follow it.
    confirmed = await _confirm(client, headers, secret, totp_clock)
    assert confirmed.status_code == 200, confirmed.text
    for offset in (0, 1):
        renewed = await _regenerate(client, headers, totp_clock.code(secret, offset))
        assert renewed.status_code == 200, renewed.text
    totp_clock.step += 1
    _assert_activation_limited(await _regenerate(client, headers, totp_clock.code(secret, 1)))


# ---------------------------------------------------------------------------
# The hour is a sliding window.
# ---------------------------------------------------------------------------


async def test_the_hour_slides_one_mint_at_a_time(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    totp_clock: TotpClock,
    limiter_clock: LimiterClock,
) -> None:
    """Mints at t, t+10 s and t+20 s: refused at t+3599 s, the first place
    frees at t+3600 s, refused again at t+3601 s (three inside the new hour),
    and the second place frees at t+3610 s."""
    _rate_limits_on(monkeypatch)
    start = limiter_clock.now
    headers = await register(client, "s05i-window@farm.in")
    for turn in range(3):
        limiter_clock.now = start + 10 * turn
        secret, _codes = await _activate(client, headers, totp_clock)
        disabled = await _disable(client, headers, secret, totp_clock)
        assert disabled.status_code == 204, disabled.text

    limiter_clock.now = start + 3599
    secret = await _enroll(client, headers)
    _assert_activation_limited(await _confirm(client, headers, secret, totp_clock))

    limiter_clock.now = start + 3600
    first_freed = await _confirm(client, headers, secret, totp_clock)
    assert first_freed.status_code == 200, first_freed.text
    disabled = await _disable(client, headers, secret, totp_clock)
    assert disabled.status_code == 204, disabled.text

    limiter_clock.now = start + 3601
    secret = await _enroll(client, headers)
    _assert_activation_limited(await _confirm(client, headers, secret, totp_clock))

    limiter_clock.now = start + 3610
    second_freed = await _confirm(client, headers, secret, totp_clock)
    assert second_freed.status_code == 200, second_freed.text


# ---------------------------------------------------------------------------
# An abandoned mint is charged and keeps the account reserved.
# ---------------------------------------------------------------------------


async def test_an_abandoned_mint_is_charged_and_holds_the_account_until_its_hashes_end(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A client that walks away mid-mint has still spent the ten hashes: the
    mint counts against the hour at once, and the account's reservation is
    returned only when the native work ends, so disconnect-and-retry cannot
    run a second mint beside the first."""
    _rate_limits_on(monkeypatch)
    user_id = 424_242
    key = str(user_id)
    entered, release = _stall_mints(monkeypatch)
    reservation = auth_api._reserve_password_work(auth_api.ACCOUNT_PASSWORD_RESERVATION_SCOPE, key)
    mint = asyncio.create_task(auth_api._mint_totp_recovery_codes(reservation, user_id))
    try:
        await _wait_entered(entered)
        mint.cancel()
        with pytest.raises(asyncio.CancelledError):
            await mint
        reservation.release_when_idle()
        assert auth_limiter.is_blocked(ACTIVATION_SCOPE, key, 1, 3600)
        assert not auth_limiter.is_blocked(ACTIVATION_SCOPE, key, 2, 3600)
        # Still reserved while the abandoned hashes run.
        assert not auth_limiter.try_reserve(auth_api.ACCOUNT_PASSWORD_RESERVATION_SCOPE, key)
    finally:
        release.set()
    for _ in range(500):
        if auth_limiter.try_reserve(auth_api.ACCOUNT_PASSWORD_RESERVATION_SCOPE, key):
            auth_limiter.release(auth_api.ACCOUNT_PASSWORD_RESERVATION_SCOPE, key)
            break
        await asyncio.sleep(0.02)
    else:
        raise AssertionError("the reservation never came back after the native work ended")


# ---------------------------------------------------------------------------
# What a running mint holds, and what it leaves alone.
# ---------------------------------------------------------------------------


async def test_a_confirm_mint_holds_its_account_but_not_sign_ins(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, totp_clock: TotpClock
) -> None:
    """While an owner's activation mints: the owner's re-enrolment, password
    change and farm-ownership transfer are the busy 429 and change nothing;
    the owner can still
    sign in on another device; another account's activation is turned away by
    the mint cap; and a worker's tablet PIN sign-in and another account's
    recovery-code sign-in still get the free native slot. Before security-05
    the second activation minted too, filled both slots, and the PIN sign-in
    was 'Password service is busy'."""
    owner_email = "s05i-hold-owner@farm.in"
    owner = await owner_with_farm(client, owner_email)
    owner_headers = {"Authorization": owner["Authorization"]}
    membership_id, farm_id = await _make_pin_worker(client, owner, email="s05i-hold-pin@farm.in")
    successor_email = "s05i-hold-successor@farm.in"
    successor = await _password_worker(client, owner, successor_email)
    async with _browser(client, ip="10.5.1.5") as successor_browser:
        await login_and_rotate(successor_browser, successor_email, "workerpass123")
    other_headers = await register(client, "s05i-hold-other@farm.in")
    redeemer_email = "s05i-hold-redeemer@farm.in"
    redeemer_headers = await register(client, redeemer_email)
    _redeemer_secret, redeemer_codes = await _activate(client, redeemer_headers, totp_clock)

    owner_id = await _user_id(owner_email)
    owner_secret = await _enroll(client, owner_headers)
    other_secret = await _enroll(client, other_headers)
    pending_factor = await _factor(owner_id)
    entered, release = _stall_mints(monkeypatch)
    confirming = asyncio.create_task(_confirm(client, owner_headers, owner_secret, totp_clock))
    try:
        await _wait_entered(entered)
        re_enrol = await asyncio.wait_for(
            client.post(
                "/api/auth/totp/enroll",
                json={"current_password": OWNER_PW},
                headers=owner_headers,
            ),
            timeout=10,
        )
        change = await asyncio.wait_for(
            client.post(
                "/api/auth/change-password",
                json={"current_password": OWNER_PW, "new_password": NEW_PW},
                headers=owner_headers,
            ),
            timeout=10,
        )
        transfer = await asyncio.wait_for(
            client.post(
                f"/api/auth/farms/{farm_id}/transfer-ownership",
                json={"current_password": OWNER_PW, "membership_id": successor["id"]},
                headers=owner_headers,
            ),
            timeout=10,
        )
        async with _browser(client, ip="10.5.1.2") as phone:
            own_sign_in = await asyncio.wait_for(
                phone.post("/api/auth/login", json={"email": owner_email, "password": OWNER_PW}),
                timeout=10,
            )
        other_mint = await asyncio.wait_for(
            _confirm(client, other_headers, other_secret, totp_clock), timeout=10
        )
        async with _browser(client, ip="10.5.1.3") as tablet:
            pin_sign_in = await asyncio.wait_for(
                _worker_login(tablet, farm_id, membership_id, "4321"), timeout=10
            )
        async with _browser(client, ip="10.5.1.4") as laptop:
            recovery_sign_in = await asyncio.wait_for(
                _sign_in_with_recovery_code(laptop, redeemer_email, OWNER_PW, redeemer_codes[0]),
                timeout=20,
            )
    finally:
        release.set()
    confirmed = await asyncio.wait_for(confirming, timeout=30)

    _assert_busy(re_enrol)
    _assert_busy(change)
    _assert_busy(transfer)
    assert own_sign_in.status_code == 200, own_sign_in.text
    assert json_object(own_sign_in.json())["access_token"]
    _assert_busy(other_mint)
    assert pin_sign_in.status_code == 200, pin_sign_in.text
    assert recovery_sign_in.status_code == 200, recovery_sign_in.text

    assert confirmed.status_code == 200, confirmed.text
    assert len(json_object(confirmed.json())["codes"]) == 10
    state, secret_enc, rows = await _factor(owner_id)
    assert (state, rows) == ("ACTIVE", 10)
    # The refused re-enrolment did not replace the secret being confirmed.
    assert secret_enc == pending_factor[1]
    # The refused password change did not land, nor did the transfer.
    relog = await client.post("/api/auth/login", json={"email": owner_email, "password": OWNER_PW})
    assert relog.status_code == 200, relog.text
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None and farm.owner_id == owner_id
    # The turned-away activation simply retries.
    retried = await _confirm(client, other_headers, other_secret, totp_clock)
    assert retried.status_code == 200, retried.text
    assert not auth_limiter._reservations


async def test_a_regeneration_mint_refuses_its_accounts_other_password_work_before_any_argon2(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, totp_clock: TotpClock
) -> None:
    """While a regeneration mints, a second regeneration, a disable and a
    password change of the same account are each the busy 429 without one
    Argon2 verify. The regeneration then completes: the old set is retired and
    the new one signs in."""
    email = "s05i-regen-hold@farm.in"
    headers = await register(client, email)
    user_id = await _user_id(email)
    secret, old_codes = await _activate(client, headers, totp_clock)
    verifies = _count_password_verifies(monkeypatch)
    entered, release = _stall_mints(monkeypatch)
    regenerating = asyncio.create_task(_regenerate(client, headers, totp_clock.code(secret)))
    try:
        await _wait_entered(entered)
        verified_before = len(verifies)
        second = await asyncio.wait_for(
            _regenerate(client, headers, totp_clock.code(secret, 1)), timeout=10
        )
        disable = await asyncio.wait_for(
            client.post(
                "/api/auth/totp/disable",
                json={"current_password": OWNER_PW, "code": totp_clock.code(secret, 1)},
                headers=headers,
            ),
            timeout=10,
        )
        change = await asyncio.wait_for(
            client.post(
                "/api/auth/change-password",
                json={
                    "current_password": OWNER_PW,
                    "new_password": NEW_PW,
                    "code": totp_clock.code(secret, 1),
                },
                headers=headers,
            ),
            timeout=10,
        )
        verified_while_minting = len(verifies) - verified_before
    finally:
        release.set()
    regenerated = await asyncio.wait_for(regenerating, timeout=30)

    for refused in (second, disable, change):
        _assert_busy(refused)
    assert verified_while_minting == 0
    assert regenerated.status_code == 200, regenerated.text
    new_codes = [json_string(code) for code in json_object(regenerated.json())["codes"]]
    assert len(set(new_codes)) == 10
    assert not set(new_codes) & set(old_codes)
    state, _secret_enc, rows = await _factor(user_id)
    assert (state, rows) == ("ACTIVE", 10)
    async with _browser(client, ip="10.5.2.2") as other:
        retired = await _sign_in_with_recovery_code(other, email, OWNER_PW, old_codes[0])
        assert retired.status_code == 401, retired.text
        accepted = await _sign_in_with_recovery_code(other, email, OWNER_PW, new_codes[0])
        assert accepted.status_code == 200, accepted.text
    assert not auth_limiter._reservations


# ---------------------------------------------------------------------------
# The mint cap and the pool slot on every failure path.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("threads", "cap"), [(1, 1), (2, 1), (3, 2), (4, 3)])
def test_the_mint_cap_is_one_less_than_the_pool_for_every_pool_size(threads: int, cap: int) -> None:
    """The cap is computed once at import from GOATFARM_ARGON2_WORKER_THREADS
    (1-4): every pool larger than one slot keeps a slot that no mint can take."""
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "from app import security; "
            "print(security._password_worker_count, security._recovery_mint_slot_count)",
        ],
        cwd=BACKEND_DIR,
        env=os.environ | {"GOATFARM_ARGON2_WORKER_THREADS": str(threads)},
        check=True,
        capture_output=True,
        text=True,
    )
    assert probe.stdout.split() == [str(threads), str(cap)]


async def test_the_cap_comes_back_when_the_pool_refuses_or_the_executor_rejects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cap = threading.BoundedSemaphore(1)
    pool = threading.BoundedSemaphore(2)
    monkeypatch.setattr(security, "_recovery_mint_slots", cap)
    monkeypatch.setattr(security, "_password_slots", pool)
    code = generate_totp_recovery_code()

    # 1. The pool is full: the cap taken first is returned at once.
    assert pool.acquire(blocking=False) and pool.acquire(blocking=False)
    try:
        with pytest.raises(security.PasswordWorkCapacityError):
            await security.hash_totp_recovery_codes_async([code])
    finally:
        pool.release()
        pool.release()
    assert cap.acquire(blocking=False)
    cap.release()

    # 2. The executor refuses the submission (shutdown): both come back.
    stopped = ThreadPoolExecutor(max_workers=1)
    stopped.shutdown()
    with monkeypatch.context() as patched:
        patched.setattr(security, "_password_executor", stopped)
        with pytest.raises(RuntimeError):
            await security.hash_totp_recovery_codes_async([code])
    assert cap.acquire(blocking=False)
    cap.release()
    assert pool.acquire(blocking=False) and pool.acquire(blocking=False)
    pool.release()
    pool.release()

    # 3. And the real mint afterwards works, returning both once.
    minted = await security.hash_totp_recovery_codes_async([code])
    assert len(minted) == 1 and verify_password(normalize_totp_recovery_code(code), minted[0])[0]
    assert cap.acquire(blocking=False)
    cap.release()


async def test_a_mint_that_fails_inside_the_pool_returns_its_slots_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hash that raises in the executor thread surfaces as itself (a double
    release of a bounded semaphore would replace it with ValueError), and the
    cap and the slot are both free again."""
    cap = threading.BoundedSemaphore(1)
    pool = threading.BoundedSemaphore(2)
    monkeypatch.setattr(security, "_recovery_mint_slots", cap)
    monkeypatch.setattr(security, "_password_slots", pool)

    def failing(code: str) -> str:
        raise HashingError(f"out of memory for {len(code)} characters")

    monkeypatch.setattr(security, "hash_totp_recovery_code", failing)
    with pytest.raises(HashingError):
        await security.hash_totp_recovery_codes_async([generate_totp_recovery_code()])
    assert cap.acquire(blocking=False)
    assert pool.acquire(blocking=False) and pool.acquire(blocking=False)
    cap.release()
    pool.release()
    pool.release()


async def test_a_full_cap_never_refuses_ordinary_password_work_or_redemption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cap is the mint's alone: with it taken, a password hash, a password
    verify and a recovery-code verify all still run."""
    cap = threading.BoundedSemaphore(1)
    monkeypatch.setattr(security, "_recovery_mint_slots", cap)
    assert cap.acquire(blocking=False)
    try:
        with pytest.raises(security.PasswordWorkCapacityError):
            await security.hash_totp_recovery_codes_async([generate_totp_recovery_code()])
        stored = await security.hash_password_async("a-farm-password-1")
        assert (await security.verify_password_async("a-farm-password-1", stored))[0]
        code = generate_totp_recovery_code()
        code_hash = await asyncio.to_thread(security.hash_totp_recovery_code, code)
        assert (await security.verify_password_async(code, code_hash))[0]
    finally:
        cap.release()


# ---------------------------------------------------------------------------
# The recovery-code profile.
# ---------------------------------------------------------------------------


async def test_a_regeneration_retires_a_legacy_full_cost_set_for_a_recovery_profile_one(
    client: httpx.AsyncClient, totp_clock: TotpClock
) -> None:
    """A pre-security-05 set (full-cost password-profile hashes) still proves
    the step-up of a password change; regenerating then replaces the whole set
    with recovery-profile hashes, and no legacy or earlier code signs in any
    more."""
    settings = get_settings()
    email = "s05i-legacy@farm.in"
    headers = await register(client, email)
    user_id = await _user_id(email)
    secret, minted = await _activate(client, headers, totp_clock)
    legacy = [generate_totp_recovery_code(), generate_totp_recovery_code()]
    legacy_hashes = [
        await asyncio.to_thread(security._password_hasher().hash, code) for code in legacy
    ]
    async with get_sessionmaker()() as db:
        ids = list(
            (
                await db.execute(
                    select(TotpRecoveryCode.id)
                    .where(TotpRecoveryCode.user_id == user_id)
                    .order_by(TotpRecoveryCode.id)
                    .limit(2)
                )
            ).scalars()
        )
        for row_id, legacy_hash in zip(ids, legacy_hashes, strict=True):
            await db.execute(
                update(TotpRecoveryCode)
                .where(TotpRecoveryCode.id == row_id)
                .values(code_hash=legacy_hash)
            )
        await db.commit()
    stored = await _stored_hashes(user_id)
    assert _profile(stored[0][0]) == (
        settings.argon2_time_cost,
        settings.argon2_memory_cost,
        settings.argon2_parallelism,
    )
    assert {_profile(code_hash) for code_hash, _used in stored[2:]} == {RECOVERY_PROFILE}

    changed = await client.post(
        "/api/auth/change-password",
        json={"current_password": OWNER_PW, "new_password": NEW_PW, "code": legacy[0].lower()},
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    assert (await _stored_hashes(user_id))[0][1] is True
    fresh = {"Authorization": f"Bearer {json_string(json_object(changed.json())['access_token'])}"}

    regenerated = await _regenerate(client, fresh, totp_clock.code(secret), password=NEW_PW)
    assert regenerated.status_code == 200, regenerated.text
    new_codes = [json_string(code) for code in json_object(regenerated.json())["codes"]]
    stored = await _stored_hashes(user_id)
    assert len(stored) == 10
    assert not any(used for _hash, used in stored)
    assert {_profile(code_hash) for code_hash, _used in stored} == {RECOVERY_PROFILE}
    assert {argon2.extract_parameters(code_hash).hash_len for code_hash, _ in stored} == {
        settings.argon2_hash_len
    }

    async with _browser(client, ip="10.5.3.2") as other:
        for retired in (legacy[1], minted[2]):
            refused = await _sign_in_with_recovery_code(other, email, NEW_PW, retired)
            assert refused.status_code == 401, refused.text
        accepted = await _sign_in_with_recovery_code(other, email, NEW_PW, new_codes[3])
        assert accepted.status_code == 200, accepted.text


async def test_codes_minted_under_another_recovery_profile_keep_working_after_it_changes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, totp_clock: TotpClock
) -> None:
    """Each hash carries its own parameters: a set minted under a different
    recovery profile still signs in and proves a step-up after the deployment
    returns to the shipped profile, and the next set uses the shipped one."""
    settings = get_settings()
    monkeypatch.setattr(settings, "argon2_recovery_time_cost", 1)
    monkeypatch.setattr(settings, "argon2_recovery_memory_cost", 1024)
    monkeypatch.setattr(settings, "argon2_recovery_parallelism", 2)
    email = "s05i-other-profile@farm.in"
    headers = await register(client, email)
    user_id = await _user_id(email)
    secret, codes = await _activate(client, headers, totp_clock)
    assert {_profile(code_hash) for code_hash, _ in await _stored_hashes(user_id)} == {(1, 1024, 2)}

    monkeypatch.setattr(settings, "argon2_recovery_time_cost", RECOVERY_PROFILE[0])
    monkeypatch.setattr(settings, "argon2_recovery_memory_cost", RECOVERY_PROFILE[1])
    monkeypatch.setattr(settings, "argon2_recovery_parallelism", RECOVERY_PROFILE[2])
    async with _browser(client, ip="10.5.4.2") as other:
        accepted = await _sign_in_with_recovery_code(other, email, OWNER_PW, codes[0])
        assert accepted.status_code == 200, accepted.text
    changed = await client.post(
        "/api/auth/change-password",
        json={"current_password": OWNER_PW, "new_password": NEW_PW, "code": codes[1]},
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    fresh = {"Authorization": f"Bearer {json_string(json_object(changed.json())['access_token'])}"}
    regenerated = await _regenerate(client, fresh, totp_clock.code(secret), password=NEW_PW)
    assert regenerated.status_code == 200, regenerated.text
    assert {_profile(code_hash) for code_hash, _ in await _stored_hashes(user_id)} == {
        RECOVERY_PROFILE
    }


def test_the_hourly_refusal_is_the_sentence_the_client_translates() -> None:
    """The client words the hour by the refusal's exact English detail; if the
    two drifted apart, the owner would read the generic 'wait a few minutes'
    429 sentence and come back long before the hour is up."""
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    assert auth_api.TOTP_ACTIVATION_LIMITED_DETAIL == ACTIVATION_LIMITED
    source = SERVER_ERROR_PHRASES_TS.read_text("utf-8")
    assert json.dumps(ACTIVATION_LIMITED) in source
    assert '[TOTP_ACTIVATION_LIMITED_DETAIL]: "serverErrors.totpActivationLimited"' in source
    assert auth_api.TOTP_ACTIVATION_MAX_MINTS == 3
    assert auth_api.TOTP_ACTIVATION_WINDOW_SECONDS == 3600


def test_the_no_codes_left_dummy_is_a_recovery_profile_hash_of_no_real_code() -> None:
    # Computed fresh at the shipped profile, whatever an earlier test primed.
    security.prime_dummy_recovery_code_hash.cache_clear()
    dummy = security.prime_dummy_recovery_code_hash()
    assert _profile(dummy) == RECOVERY_PROFILE
    assert security.prime_dummy_recovery_code_hash() == dummy
    assert not verify_password(normalize_totp_recovery_code(generate_totp_recovery_code()), dummy)[
        0
    ]
    # Distinct from the password dummy, which stays at the password profile.
    assert _profile(security.prime_dummy_password_hash()) != RECOVERY_PROFILE


# ---------------------------------------------------------------------------
# Settings: environment names, bounds and the production floor.
# ---------------------------------------------------------------------------


def test_the_recovery_profile_reads_its_environment_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOATFARM_ARGON2_RECOVERY_TIME_COST", "3")
    monkeypatch.setenv("GOATFARM_ARGON2_RECOVERY_MEMORY_COST", "32768")
    monkeypatch.setenv("GOATFARM_ARGON2_RECOVERY_PARALLELISM", "2")
    configured = settings_from_input(Settings, env_file=None)
    assert (
        configured.argon2_recovery_time_cost,
        configured.argon2_recovery_memory_cost,
        configured.argon2_recovery_parallelism,
    ) == (3, 32768, 2)
    # The password profile is a separate setting and keeps its own values.
    assert (configured.argon2_time_cost, configured.argon2_memory_cost) == (3, 65536)


@pytest.mark.parametrize(
    ("values", "valid"),
    [
        ({"argon2_recovery_time_cost": 1}, True),
        ({"argon2_recovery_time_cost": 6}, True),
        ({"argon2_recovery_time_cost": 0}, False),
        ({"argon2_recovery_time_cost": 7}, False),
        ({"argon2_recovery_memory_cost": 8}, True),
        ({"argon2_recovery_memory_cost": 131_072}, True),
        ({"argon2_recovery_memory_cost": 7}, False),
        ({"argon2_recovery_memory_cost": 131_073}, False),
        ({"argon2_recovery_parallelism": 8}, True),
        ({"argon2_recovery_parallelism": 0}, False),
        ({"argon2_recovery_parallelism": 9}, False),
        ({"argon2_recovery_memory_cost": 16, "argon2_recovery_parallelism": 2}, True),
        ({"argon2_recovery_memory_cost": 15, "argon2_recovery_parallelism": 2}, False),
        ({"argon2_recovery_memory_cost": 63, "argon2_recovery_parallelism": 8}, False),
    ],
)
def test_the_recovery_profile_bounds_hold_at_both_ends(values: dict[str, int], valid: bool) -> None:
    if valid:
        configured = settings_from_input(Settings, values, env_file=None)
        for name, value in values.items():
            assert getattr(configured, name) == value
    else:
        with pytest.raises(ValidationError):
            settings_from_input(Settings, values, env_file=None)


_PRODUCTION: dict[str, object] = {
    "environment": "production",
    "auth_rate_limit_enabled": True,
    "cookie_secure": True,
    "cors_origins": ["https://app.example.com"],
    "allowed_hosts": ["api.example.com"],
    "db_sslmode": "verify-full",
    "min_password_length": 12,
    "idempotency_request_hmac_secret": "production-idempotency-hmac-secret-0000000001",
    "idempotency_request_hmac_previous_secrets": [
        "previous-production-idempotency-hmac-secret-0001"
    ],
    "totp_encryption_key": "VFRUVFRUVFRUVFRUVFRUVFRUVFRUVFRUVFRUVFRUVFQ",
}


@pytest.mark.parametrize(
    ("time_cost", "memory_cost", "parallelism", "refused"),
    [
        (2, 19 * 1024, 1, None),
        (6, 131_072, 8, None),
        (3, 19 * 1024, 4, None),
        (1, 19 * 1024, 1, "GOATFARM_ARGON2_RECOVERY_TIME_COST"),
        (2, 19 * 1024 - 1, 1, "GOATFARM_ARGON2_RECOVERY_MEMORY_COST"),
    ],
)
def test_production_holds_the_recovery_profile_at_owasps_floor(
    time_cost: int, memory_cost: int, parallelism: int, refused: str | None
) -> None:
    profile = {
        "argon2_recovery_time_cost": time_cost,
        "argon2_recovery_memory_cost": memory_cost,
        "argon2_recovery_parallelism": parallelism,
    }
    if refused is None:
        configured = settings_from_input(Settings, _PRODUCTION | profile, env_file=None)
        assert configured.argon2_recovery_time_cost == time_cost
    else:
        with pytest.raises(ValidationError, match=refused):
            settings_from_input(Settings, _PRODUCTION | profile, env_file=None)
