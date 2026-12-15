"""security-04 independent verification (be-auth-api-2).

On an account whose two-factor is ACTIVE, password change, account deletion and
farm-ownership transfer must prove the second factor (a current authenticator
code or an unused recovery code) beside the current password. These cases aim
at what the implementer's own tests leave out:

- refusals that come AFTER the code was checked (a wrong password, a rejected
  new password, the owner-delete block, an ineligible successor) must neither
  spend the authenticator step nor claim the recovery code;
- codes that belong to another account, codes spent by sign-in or by another
  identity operation, and recovery codes retired by a regeneration;
- the re-check under the final User lock for deletion and transfer (the
  implementer exercised it for change-password only);
- a stored secret that cannot be read (503, nothing changed, no guess charged);
- the guess budget: a missing code is not a guess, wrong recovery codes are,
  and a completed step-up clears it;
- tenancy: a transfer of a farm the caller does not own is 404 before any
  second-factor question;
- a factor that was switched off no longer asks for a code.

TOTP verification is pinned to a fixed instant so every authenticator code
below is deterministic whatever the wall clock says.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
import pytest
from sqlalchemy import delete, func, select, update

from app.api import auth as auth_api
from app.audit import drain_transient_security_signals
from app.core.config import Settings, get_settings
from app.db import get_sessionmaker
from app.models import Farm, SecurityEvent, TotpRecoveryCode, User
from app.ratelimit import auth_limiter, drain_throttle_rejections
from app.security import (
    TOTP_ENVELOPE_PREFIX,
    TOTP_STEP_SECONDS,
    _totp_code_for_step,
    encrypt_totp_secret,
    generate_totp_secret_b32,
    verify_password,
    verify_totp_code,
)

from .conftest import OWNER_PW, login_and_rotate, owner_with_farm, register
from .test_session_privacy import _password_worker
from .test_totp import stable_totp_key  # noqa: F401
from .type_helpers import json_int, json_object, json_string

pytestmark = pytest.mark.usefixtures("stable_totp_key")

type Operation = Literal["change-password", "account-delete", "transfer-ownership"]
OPERATIONS: tuple[Operation, ...] = ("change-password", "account-delete", "transfer-ownership")

NEW_PW = "independent-new-pass-42"
CODE_REQUIRED = "Enter the code from your authenticator app."
CODE_INVALID = "That code is not valid right now."
FACTOR_CHANGED = "Two-factor state changed; try again."
PASSWORD_WRONG = "Current password is incorrect."
STEP_UP_SCOPE = "totp-step-up"

# Every TOTP check in the auth routes runs at this instant (see the fixture).
PINNED_AT = datetime(2026, 12, 11, 6, 0, 10)
PINNED_STEP = int(PINNED_AT.replace(tzinfo=UTC).timestamp() // TOTP_STEP_SECONDS)

_OPERATION_EVENT: dict[Operation, str] = {
    "change-password": "auth.password.changed",
    "account-delete": "auth.account.deleted",
    "transfer-ownership": "auth.farm.ownership_transferred",
}
_PURPOSE: dict[Operation, str] = {
    "change-password": "password_change",
    "account-delete": "account_delete",
    "transfer-ownership": "ownership_transfer",
}


@pytest.fixture(autouse=True)
def _fresh_limiter() -> Iterator[None]:
    auth_limiter.clear()
    drain_throttle_rejections()
    drain_transient_security_signals()
    yield
    auth_limiter.clear()


@pytest.fixture(autouse=True)
def _pinned_totp_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every route in the auth module verifies codes at PINNED_AT."""
    real = verify_totp_code

    def pinned(
        secret_b32: str, code: str, *, at: datetime, last_used_step: int | None
    ) -> int | None:
        del at
        return real(secret_b32, code, at=PINNED_AT, last_used_step=last_used_step)

    monkeypatch.setattr(auth_api, "verify_totp_code", pinned)


def _configure(monkeypatch: pytest.MonkeyPatch, **values: object) -> None:
    configured = Settings.model_validate(get_settings().model_dump() | values)
    for name in values:
        monkeypatch.setattr(get_settings(), name, getattr(configured, name))


def _rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    # The password budget is set high so only the step-up budget can refuse.
    _configure(monkeypatch, auth_rate_limit_enabled=True, auth_rate_limit_max_attempts=50)


def _code(secret: str, offset: int) -> str:
    """The authenticator code for PINNED_STEP + offset."""
    return _totp_code_for_step(secret, PINNED_STEP + offset)


def _invalid_code(*secrets: str) -> str:
    """Six digits no given secret accepts anywhere in the pinned window."""
    window = [
        _totp_code_for_step(secret, PINNED_STEP + offset)
        for secret in secrets
        for offset in (-1, 0, 1)
    ]
    for number in range(1000):
        candidate = f"{number:06d}"
        if candidate not in window:
            return candidate
    raise AssertionError("no invalid code found")


def _browser(client: httpx.AsyncClient, *, ip: str) -> httpx.AsyncClient:
    """A second client on the same app with its own cookie jar and address."""
    transport = client._transport
    assert isinstance(transport, httpx.ASGITransport)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=transport.app, client=(ip, 42104), raise_app_exceptions=False
        ),
        base_url="http://test",
    )


@dataclass(frozen=True)
class Actor:
    email: str
    headers: dict[str, str]
    user_id: int
    secret: str
    recovery_codes: list[str]
    farm_id: int | None = None
    membership_id: int | None = None
    successor_id: int | None = None


async def _enroll(client: httpx.AsyncClient, headers: dict[str, str]) -> tuple[str, list[str]]:
    """Activate two-factor at PINNED_STEP - 1, leaving PINNED_STEP and
    PINNED_STEP + 1 as the two unspent authenticator steps."""
    enroll = await client.post(
        "/api/auth/totp/enroll", json={"current_password": OWNER_PW}, headers=headers
    )
    assert enroll.status_code == 200, enroll.text
    secret = json_string(json_object(enroll.json())["secret"])
    confirm = await client.post(
        "/api/auth/totp/confirm", json={"code": _code(secret, -1)}, headers=headers
    )
    assert confirm.status_code == 200, confirm.text
    codes = [json_string(code) for code in json_object(confirm.json())["codes"]]
    assert len(codes) == 10
    return secret, codes


async def _user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    me = await client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    return json_int(json_object(me.json())["id"])


async def _actor(
    client: httpx.AsyncClient, op: Operation, label: str, *, owner: bool = False
) -> Actor:
    """A two-factor account for ``op``. A transfer needs an owner and a rotated
    password member; ``owner`` also gives the other operations a farm."""
    email = f"s04i-{label}-{op}@farm.in"
    farm_id = membership_id = successor_id = None
    if op == "transfer-ownership":
        owned = await owner_with_farm(client, email)
        farm_id = int(owned["X-Farm-Id"])
        successor_email = f"s04i-{label}-successor@farm.in"
        worker = await _password_worker(client, owned, successor_email)
        membership_id = json_int(worker["id"])
        successor_id = json_int(worker["user_id"])
        async with _browser(client, ip="127.0.0.2") as successor_browser:
            await login_and_rotate(successor_browser, successor_email, "workerpass123")
        headers = {"Authorization": owned["Authorization"]}
    elif owner:
        owned = await owner_with_farm(client, email)
        farm_id = int(owned["X-Farm-Id"])
        headers = {"Authorization": owned["Authorization"]}
    else:
        headers = await register(client, email)
    user_id = await _user_id(client, headers)
    secret, codes = await _enroll(client, headers)
    return Actor(email, headers, user_id, secret, codes, farm_id, membership_id, successor_id)


async def _attempt(
    browser: httpx.AsyncClient,
    op: Operation,
    actor: Actor,
    *,
    code: str | None = None,
    password: str = OWNER_PW,
    new_password: str = NEW_PW,
    headers: dict[str, str] | None = None,
    farm_id: int | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"current_password": password}
    if code is not None:
        body["code"] = code
    sent = actor.headers if headers is None else headers
    if op == "change-password":
        body["new_password"] = new_password
        return await browser.post("/api/auth/change-password", headers=sent, json=body)
    if op == "account-delete":
        return await browser.request("DELETE", "/api/auth/account", headers=sent, json=body)
    body["membership_id"] = actor.membership_id
    target = actor.farm_id if farm_id is None else farm_id
    return await browser.post(
        f"/api/auth/farms/{target}/transfer-ownership", headers=sent, json=body
    )


def _succeeded(op: Operation, response: httpx.Response) -> bool:
    return response.status_code == (204 if op == "account-delete" else 200)


@dataclass(frozen=True)
class AccountState:
    token_version: int
    deleted: bool
    password_is_new: bool
    totp_state: str | None
    totp_last_step: int | None
    unused_recovery: int
    farm_owner_id: int | None


async def _state(actor: Actor) -> AccountState:
    async with get_sessionmaker()() as db:
        user = await db.get(User, actor.user_id)
        assert user is not None
        unused = await db.scalar(
            select(func.count())
            .select_from(TotpRecoveryCode)
            .where(TotpRecoveryCode.user_id == actor.user_id, TotpRecoveryCode.used_at.is_(None))
        )
        owner_id = None
        if actor.farm_id is not None:
            farm = await db.get(Farm, actor.farm_id)
            assert farm is not None
            owner_id = farm.owner_id
        return AccountState(
            token_version=user.token_version,
            deleted=user.deleted_at is not None,
            password_is_new=verify_password(NEW_PW, user.password_hash)[0],
            totp_state=user.totp_state,
            totp_last_step=user.totp_last_step,
            unused_recovery=int(unused or 0),
            farm_owner_id=owner_id,
        )


def _took_effect(op: Operation, actor: Actor, state: AccountState) -> bool:
    if op == "change-password":
        return state.password_is_new
    if op == "account-delete":
        return state.deleted
    return state.farm_owner_id == actor.successor_id


async def _events(name: str) -> list[dict[str, Any]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(SecurityEvent.targets)
                .where(SecurityEvent.event == name)
                .order_by(SecurityEvent.id)
            )
        ).scalars()
        return [dict(row) for row in rows]


def _step_up_charged(user_id: int) -> bool:
    window = get_settings().auth_rate_limit_window_seconds
    return auth_limiter.is_blocked(STEP_UP_SCOPE, str(user_id), 1, window)


async def _recovery_used(user_id: int, code: str) -> bool:
    """Whether ``code`` (one of the account's recovery codes) is spent."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(TotpRecoveryCode.code_hash, TotpRecoveryCode.used_at).where(
                    TotpRecoveryCode.user_id == user_id
                )
            )
        ).all()
    for code_hash, used_at in rows:
        if verify_password(code.upper(), code_hash)[0]:
            return used_at is not None
    raise AssertionError("recovery code not found on the account")


# ---------------------------------------------------------------------------
# Refusals after the code was checked spend nothing.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("op", OPERATIONS)
async def test_wrong_password_with_a_valid_code_spends_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, op: Operation
) -> None:
    """A mistyped password must not burn the authenticator step the owner
    typed beside it, nor count as a wrong code."""
    actor = await _actor(client, op, "wrongpw")
    _rate_limited(monkeypatch)
    before = await _state(actor)
    code = _code(actor.secret, 0)
    denied = await _attempt(client, op, actor, code=code, password="not-the-password-1")
    assert denied.status_code == 400, denied.text
    assert denied.json()["detail"] == PASSWORD_WRONG
    assert await _state(actor) == before
    assert not _step_up_charged(actor.user_id)
    assert drain_transient_security_signals().get("auth.totp.step_up_failed") is None
    # The same code then completes the operation with the right password.
    done = await _attempt(client, op, actor, code=code)
    assert _succeeded(op, done), done.text
    after = await _state(actor)
    assert _took_effect(op, actor, after)
    if op != "account-delete":
        assert after.totp_last_step == PINNED_STEP


@pytest.mark.parametrize("factor", ["totp", "recovery"])
async def test_rejected_new_password_does_not_spend_the_code(
    client: httpx.AsyncClient, factor: str
) -> None:
    actor = await _actor(client, "change-password", f"newpw-{factor}")
    code = _code(actor.secret, 0) if factor == "totp" else actor.recovery_codes[3]
    before = await _state(actor)
    same = await _attempt(client, "change-password", actor, code=code, new_password=OWNER_PW)
    assert same.status_code == 400, same.text
    assert same.json()["detail"] == "New password must be different from the current password."
    weak = await _attempt(client, "change-password", actor, code=code, new_password="short")
    assert weak.status_code == 400, weak.text
    assert await _state(actor) == before
    assert await _events("auth.totp.recovery_code_used") == []
    done = await _attempt(client, "change-password", actor, code=code)
    assert done.status_code == 200, done.text
    assert (await _state(actor)).password_is_new


@pytest.mark.parametrize("factor", ["totp", "recovery"])
async def test_an_owner_refused_deletion_keeps_the_code_unspent(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, factor: str
) -> None:
    """Deletion is refused (409 OWNER_DELETE_BLOCKED) while the account owns a
    farm. The code checked on the way must stay usable for the transfer the
    refusal tells the owner to make first."""
    actor = await _actor(client, "account-delete", f"owner-{factor}", owner=True)
    _rate_limited(monkeypatch)
    code = _code(actor.secret, 0) if factor == "totp" else actor.recovery_codes[0]
    before = await _state(actor)
    refused = await _attempt(client, "account-delete", actor, code=code)
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "OWNER_DELETE_BLOCKED"
    after = await _state(actor)
    assert after == before
    assert not after.deleted
    assert not _step_up_charged(actor.user_id)
    assert await _events("auth.totp.recovery_code_used") == []
    assert await _events("auth.account.deleted") == []
    if factor == "recovery":
        assert not await _recovery_used(actor.user_id, code)


async def test_a_refused_transfer_keeps_the_recovery_code_unused(
    client: httpx.AsyncClient,
) -> None:
    actor = await _actor(client, "transfer-ownership", "refused-recovery")
    recovery = actor.recovery_codes[4]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User).where(User.id == actor.successor_id).values(must_change_password=True)
        )
        await db.commit()
    refused = await _attempt(client, "transfer-ownership", actor, code=recovery)
    assert refused.status_code == 409, refused.text
    assert not await _recovery_used(actor.user_id, recovery)
    assert await _events("auth.totp.recovery_code_used") == []
    assert (await _state(actor)).farm_owner_id == actor.user_id
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User).where(User.id == actor.successor_id).values(must_change_password=False)
        )
        await db.commit()
    done = await _attempt(client, "transfer-ownership", actor, code=recovery)
    assert done.status_code == 200, done.text
    assert await _recovery_used(actor.user_id, recovery)
    assert await _events("auth.totp.recovery_code_used") == [
        {"user_id": actor.user_id, "purpose": "ownership_transfer"}
    ]
    events = await _events("auth.farm.ownership_transferred")
    assert len(events) == 1 and events[0]["second_factor"] == "recovery_code"


# ---------------------------------------------------------------------------
# Codes that are not this account's, or are already spent.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("op", OPERATIONS)
async def test_another_accounts_recovery_code_is_refused(
    client: httpx.AsyncClient, op: Operation
) -> None:
    actor = await _actor(client, op, "victim")
    other = await _actor(client, "change-password", f"other-{op}")
    borrowed = other.recovery_codes[0]
    before = await _state(actor)
    denied = await _attempt(client, op, actor, code=borrowed)
    assert denied.status_code == 400, denied.text
    assert denied.json()["detail"] == CODE_INVALID
    assert await _state(actor) == before
    assert not await _recovery_used(other.user_id, borrowed)
    assert (await _state(other)).unused_recovery == 10
    assert await _events("auth.totp.recovery_code_used") == []


@pytest.mark.parametrize("op", OPERATIONS)
async def test_another_accounts_authenticator_code_is_refused(
    client: httpx.AsyncClient, op: Operation
) -> None:
    actor = await _actor(client, op, "victim-totp")
    other = await _actor(client, "change-password", f"other-totp-{op}")
    own_window = {_code(actor.secret, offset) for offset in (-1, 0, 1)}
    borrowed = next(
        code for code in (_code(other.secret, 0), _code(other.secret, 1)) if code not in own_window
    )
    before = await _state(actor)
    denied = await _attempt(client, op, actor, code=borrowed)
    assert denied.status_code == 400, denied.text
    assert denied.json()["detail"] == CODE_INVALID
    assert await _state(actor) == before
    assert not _took_effect(op, actor, await _state(actor))


@pytest.mark.parametrize("op", OPERATIONS)
async def test_a_recovery_code_spent_on_sign_in_cannot_authorize_the_operation(
    client: httpx.AsyncClient, op: Operation
) -> None:
    actor = await _actor(client, op, "signin-recovery")
    spent = actor.recovery_codes[2]
    login = await client.post("/api/auth/login", json={"email": actor.email, "password": OWNER_PW})
    assert login.status_code == 200, login.text
    challenge = await client.post(
        "/api/auth/totp/challenge",
        json={"mfa_token": login.json()["mfa_token"], "code": spent},
    )
    assert challenge.status_code == 200, challenge.text
    before = await _state(actor)
    denied = await _attempt(client, op, actor, code=spent)
    assert denied.status_code == 400, denied.text
    assert denied.json()["detail"] == CODE_INVALID
    assert await _state(actor) == before
    # A different unused recovery code still works.
    done = await _attempt(client, op, actor, code=actor.recovery_codes[5])
    assert _succeeded(op, done), done.text


async def test_a_recovery_code_spent_on_one_operation_cannot_authorize_another(
    client: httpx.AsyncClient,
) -> None:
    """The owner changes the password with recovery code R; R cannot then move
    the farm, even through the fresh session."""
    actor = await _actor(client, "transfer-ownership", "cross-op")
    recovery = actor.recovery_codes[1]
    changed = await _attempt(client, "change-password", actor, code=recovery)
    assert changed.status_code == 200, changed.text
    fresh = {"Authorization": f"Bearer {changed.json()['access_token']}"}
    denied = await _attempt(
        client, "transfer-ownership", actor, code=recovery, password=NEW_PW, headers=fresh
    )
    assert denied.status_code == 400, denied.text
    assert denied.json()["detail"] == CODE_INVALID
    assert (await _state(actor)).farm_owner_id == actor.user_id
    assert await _events("auth.farm.ownership_transferred") == []
    done = await _attempt(
        client,
        "transfer-ownership",
        actor,
        code=actor.recovery_codes[7],
        password=NEW_PW,
        headers=fresh,
    )
    assert done.status_code == 200, done.text
    assert await _events("auth.totp.recovery_code_used") == [
        {"user_id": actor.user_id, "purpose": "password_change"},
        {"user_id": actor.user_id, "purpose": "ownership_transfer"},
    ]


async def test_an_authenticator_step_spent_by_a_password_change_cannot_sign_in(
    client: httpx.AsyncClient,
) -> None:
    """The reverse of the sign-in replay: a code the step-up spent is dead for
    the login challenge too (the high-water mark is shared)."""
    actor = await _actor(client, "change-password", "reverse-replay")
    code = _code(actor.secret, 1)
    changed = await _attempt(client, "change-password", actor, code=code)
    assert changed.status_code == 200, changed.text
    assert (await _state(actor)).totp_last_step == PINNED_STEP + 1
    login = await client.post("/api/auth/login", json={"email": actor.email, "password": NEW_PW})
    assert login.status_code == 200, login.text
    token = login.json()["mfa_token"]
    assert token
    for replay in (code, _code(actor.secret, 0)):
        refused = await client.post(
            "/api/auth/totp/challenge", json={"mfa_token": token, "code": replay}
        )
        assert refused.status_code == 401, refused.text


async def test_regenerated_recovery_codes_retire_the_old_ones(client: httpx.AsyncClient) -> None:
    actor = await _actor(client, "change-password", "regen")
    regenerated = await client.post(
        "/api/auth/totp/recovery/regenerate",
        headers=actor.headers,
        json={"current_password": OWNER_PW, "code": _code(actor.secret, 0)},
    )
    assert regenerated.status_code == 200, regenerated.text
    fresh_codes = [json_string(code) for code in json_object(regenerated.json())["codes"]]
    old = actor.recovery_codes[0]
    denied = await _attempt(client, "change-password", actor, code=old)
    assert denied.status_code == 400, denied.text
    assert denied.json()["detail"] == CODE_INVALID
    done = await _attempt(client, "change-password", actor, code=fresh_codes[0])
    assert done.status_code == 200, done.text


# ---------------------------------------------------------------------------
# Re-check under the final lock, for deletion and transfer.
# ---------------------------------------------------------------------------

type Interference = Callable[[Actor], Awaitable[None]]


async def _spend_current_step(actor: Actor) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User).where(User.id == actor.user_id).values(totp_last_step=PINNED_STEP)
        )
        await db.commit()


async def _re_enroll(actor: Actor) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User)
            .where(User.id == actor.user_id)
            .values(
                totp_secret_enc=encrypt_totp_secret(generate_totp_secret_b32()),
                totp_state="ACTIVE",
                totp_last_step=None,
            )
        )
        await db.commit()


async def _disable(actor: Actor) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(delete(TotpRecoveryCode).where(TotpRecoveryCode.user_id == actor.user_id))
        await db.execute(
            update(User)
            .where(User.id == actor.user_id)
            .values(totp_secret_enc=None, totp_state=None, totp_last_step=None)
        )
        await db.commit()


async def _retire_recovery_codes(actor: Actor) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(delete(TotpRecoveryCode).where(TotpRecoveryCode.user_id == actor.user_id))
        await db.commit()


@pytest.mark.parametrize("op", ["account-delete", "transfer-ownership"])
@pytest.mark.parametrize(
    ("interference", "factor", "status", "detail"),
    [
        (_spend_current_step, "totp", 400, CODE_INVALID),
        (_re_enroll, "totp", 409, FACTOR_CHANGED),
        (_disable, "totp", 409, FACTOR_CHANGED),
        (_retire_recovery_codes, "recovery", 400, CODE_INVALID),
        (_disable, "recovery", 409, FACTOR_CHANGED),
    ],
    ids=["step-spent", "re-enrolled", "disabled", "codes-retired", "disabled-recovery"],
)
async def test_deletion_and_transfer_recheck_the_factor_under_the_lock(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    op: Operation,
    interference: Interference,
    factor: str,
    status: int,
    detail: str,
) -> None:
    """The code is verified without a lock; a change that lands between the
    verification and the route's final User lock must decide the request."""
    actor = await _actor(client, op, f"lock-{interference.__name__}-{factor}")
    code = _code(actor.secret, 0) if factor == "totp" else actor.recovery_codes[0]
    real_prove = auth_api._prove_step_up_second_factor

    async def prove_then_interfere(*args: Any, **kwargs: Any) -> Any:
        proof = await real_prove(*args, **kwargs)
        await interference(actor)
        return proof

    monkeypatch.setattr(auth_api, "_prove_step_up_second_factor", prove_then_interfere)
    raced = await _attempt(client, op, actor, code=code)
    assert raced.status_code == status, raced.text
    assert raced.json()["detail"] == detail
    after = await _state(actor)
    assert not after.deleted
    if actor.farm_id is not None:
        assert after.farm_owner_id == actor.user_id
    assert await _events(_OPERATION_EVENT[op]) == []
    assert await _events("auth.totp.recovery_code_used") == []


async def test_a_code_raced_between_sign_in_and_password_change_succeeds_once(
    client: httpx.AsyncClient,
) -> None:
    """The same authenticator code presented at the same moment to the login
    challenge and to a password change: exactly one of them may use it."""
    actor = await _actor(client, "change-password", "race")
    login = await client.post("/api/auth/login", json={"email": actor.email, "password": OWNER_PW})
    assert login.status_code == 200, login.text
    token = login.json()["mfa_token"]
    code = _code(actor.secret, 0)
    async with (
        _browser(client, ip="198.51.100.7") as signer,
        _browser(client, ip="198.51.100.8") as changer,
    ):
        challenge, change = await asyncio.gather(
            signer.post("/api/auth/totp/challenge", json={"mfa_token": token, "code": code}),
            _attempt(changer, "change-password", actor, code=code),
        )
    outcomes = sorted([challenge.status_code, change.status_code])
    assert outcomes.count(200) == 1, (challenge.text, change.text)
    after = await _state(actor)
    assert after.totp_last_step == PINNED_STEP
    assert after.password_is_new == (change.status_code == 200)


# ---------------------------------------------------------------------------
# An unreadable stored secret.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("op", OPERATIONS)
async def test_an_unreadable_secret_answers_503_and_changes_nothing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, op: Operation
) -> None:
    actor = await _actor(client, op, "unreadable")
    _rate_limited(monkeypatch)
    unreadable = TOTP_ENVELOPE_PREFIX + bytes(12) + bytes(range(32))
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User).where(User.id == actor.user_id).values(totp_secret_enc=unreadable)
        )
        await db.commit()
    before = await _state(actor)
    answered = await _attempt(client, op, actor, code=_code(actor.secret, 0))
    assert answered.status_code == 503, answered.text
    assert await _state(actor) == before
    assert not _took_effect(op, actor, before)
    # A server-side fault is not a guess.
    assert not _step_up_charged(actor.user_id)
    assert await _events(_OPERATION_EVENT[op]) == []


# ---------------------------------------------------------------------------
# The guess budget.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("op", OPERATIONS)
async def test_a_missing_code_is_not_a_guess(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, op: Operation
) -> None:
    """A dialog that sends no code (stale two-factor state) is told to send one;
    repeating that must not lock the owner out of the real attempt."""
    actor = await _actor(client, op, "missing")
    _rate_limited(monkeypatch)
    for _ in range(auth_api.TOTP_CHALLENGE_MAX_ATTEMPTS + 2):
        denied = await _attempt(client, op, actor)
        assert denied.status_code == 400, denied.text
        assert denied.json()["reason"] == "SECOND_FACTOR_REQUIRED"
    assert not _step_up_charged(actor.user_id)
    done = await _attempt(client, op, actor, code=_code(actor.secret, 0))
    assert _succeeded(op, done), done.text


async def test_wrong_recovery_codes_charge_the_same_budget(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = await _actor(client, "transfer-ownership", "recovery-guess")
    _rate_limited(monkeypatch)
    for attempt in range(auth_api.TOTP_CHALLENGE_MAX_ATTEMPTS):
        async with _browser(client, ip=f"203.0.113.{attempt + 10}") as browser:
            denied = await _attempt(
                browser, "transfer-ownership", actor, code=f"ZZZZZ-ZZZZ{attempt + 2}"
            )
        assert denied.status_code == 400, denied.text
        assert denied.json()["detail"] == CODE_INVALID
    before = await _state(actor)
    blocked = await _attempt(client, "change-password", actor, code=_code(actor.secret, 0))
    assert blocked.status_code == 429, blocked.text
    blocked_recovery = await _attempt(
        client, "transfer-ownership", actor, code=actor.recovery_codes[0]
    )
    assert blocked_recovery.status_code == 429, blocked_recovery.text
    assert await _state(actor) == before


async def test_a_completed_step_up_clears_the_budget(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = await _actor(client, "transfer-ownership", "clears")
    _rate_limited(monkeypatch)
    wrong = _invalid_code(actor.secret)
    for _ in range(auth_api.TOTP_CHALLENGE_MAX_ATTEMPTS - 1):
        denied = await _attempt(client, "change-password", actor, code=wrong)
        assert denied.status_code == 400, denied.text
    assert _step_up_charged(actor.user_id)
    changed = await _attempt(client, "change-password", actor, code=_code(actor.secret, 0))
    assert changed.status_code == 200, changed.text
    assert not _step_up_charged(actor.user_id)
    window = get_settings().auth_rate_limit_window_seconds
    assert not auth_limiter.is_blocked(STEP_UP_SCOPE, f"127.0.0.1|{actor.user_id}", 1, window)


# ---------------------------------------------------------------------------
# Tenancy and accounts without an ACTIVE factor.
# ---------------------------------------------------------------------------


async def test_a_transfer_of_someone_elses_farm_is_404_before_any_code_question(
    client: httpx.AsyncClient,
) -> None:
    actor = await _actor(client, "transfer-ownership", "tenant")
    other = await owner_with_farm(client, "s04i-tenant-other@farm.in", "Other Farm")
    other_farm = int(other["X-Farm-Id"])
    before = await _state(actor)
    for code in (None, _code(actor.secret, 0), actor.recovery_codes[0]):
        answer = await _attempt(client, "transfer-ownership", actor, code=code, farm_id=other_farm)
        assert answer.status_code == 404, answer.text
    out_of_range = await _attempt(
        client, "transfer-ownership", actor, code=_code(actor.secret, 0), farm_id=2**31
    )
    assert out_of_range.status_code == 404, out_of_range.text
    assert await _state(actor) == before
    assert not _step_up_charged(actor.user_id)
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, other_farm)
        assert farm is not None
        assert farm.owner_id != actor.user_id


@pytest.mark.parametrize("op", OPERATIONS)
async def test_without_two_factor_a_recovery_shaped_code_is_ignored(
    client: httpx.AsyncClient, op: Operation
) -> None:
    email = f"s04i-plain-{op}@farm.in"
    farm_id = membership_id = successor_id = None
    if op == "transfer-ownership":
        owned = await owner_with_farm(client, email)
        farm_id = int(owned["X-Farm-Id"])
        worker = await _password_worker(client, owned, f"s04i-plain-successor-{op}@farm.in")
        membership_id = json_int(worker["id"])
        successor_id = json_int(worker["user_id"])
        async with _browser(client, ip="127.0.0.3") as successor_browser:
            await login_and_rotate(
                successor_browser, f"s04i-plain-successor-{op}@farm.in", "workerpass123"
            )
        headers = {"Authorization": owned["Authorization"]}
    else:
        headers = await register(client, email)
    actor = Actor(
        email,
        headers,
        await _user_id(client, headers),
        "",
        [],
        farm_id,
        membership_id,
        successor_id,
    )
    done = await _attempt(client, op, actor, code="ABCDE-FGHJK")
    assert _succeeded(op, done), done.text
    assert _took_effect(op, actor, await _state(actor))
    events = await _events(_OPERATION_EVENT[op])
    assert len(events) == 1 and events[0]["second_factor"] is None
    assert await _events("auth.totp.recovery_code_used") == []


async def test_a_switched_off_factor_no_longer_asks_for_a_code(
    client: httpx.AsyncClient,
) -> None:
    actor = await _actor(client, "change-password", "switched-off")
    disabled = await client.post(
        "/api/auth/totp/disable",
        headers=actor.headers,
        json={"current_password": OWNER_PW, "code": _code(actor.secret, 0)},
    )
    assert disabled.status_code == 204, disabled.text
    done = await _attempt(client, "change-password", actor)
    assert done.status_code == 200, done.text
    events = await _events("auth.password.changed")
    assert len(events) == 1 and events[0]["second_factor"] is None


@pytest.mark.parametrize("op", OPERATIONS)
async def test_the_refusal_names_its_reason_and_sets_no_cookie(
    client: httpx.AsyncClient, op: Operation
) -> None:
    """The wrong-code answer is a plain 400 (no reason, so the dialogs keep
    the field and show the wording), and no refusal ever sets a cookie."""
    actor = await _actor(client, op, "shape")
    wrong = await _attempt(client, op, actor, code=_invalid_code(actor.secret))
    assert wrong.status_code == 400, wrong.text
    assert wrong.json().get("reason") is None
    assert "set-cookie" not in wrong.headers
    missing = await _attempt(client, op, actor)
    assert missing.status_code == 400, missing.text
    body = json_object(missing.json())
    assert (body["detail"], body["reason"]) == (CODE_REQUIRED, "SECOND_FACTOR_REQUIRED")
    assert "set-cookie" not in missing.headers
