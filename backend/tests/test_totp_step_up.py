"""security-04 (be-auth-api-2): identity operations on a two-factor account prove the factor.

Before this change, password change, account deletion and farm-ownership
transfer on a TOTP-active account checked only the current password. Someone
holding a live access token (an unlocked farm-office PC) and a phished password,
but not the authenticator, could change the password (every session revoked,
a fresh refresh family minted on their own client), delete the account or move
the farm to an account they control. Enrollment and recovery-code regeneration
already refused that actor; these three routes now do too.

When the account's second factor is ACTIVE each of the three routes needs
``code``: a current 6-digit authenticator code or an unused recovery code.
Accounts without two-factor behave exactly as before.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any, Literal

import httpx
import pytest
from sqlalchemy import func, select, update

from app.api import auth as auth_api
from app.audit import drain_transient_security_signals
from app.core.config import Settings, get_settings
from app.db import get_sessionmaker
from app.main import create_app
from app.models import Farm, RefreshSession, SecurityEvent, TotpRecoveryCode, User
from app.ratelimit import auth_limiter, drain_throttle_rejections
from app.security import (
    encrypt_totp_secret,
    generate_totp_secret_b32,
    hash_password_async,
    verify_password,
    verify_password_async,
    verify_totp_code,
)
from app.utils import utcnow

from .conftest import OWNER_PW, login_and_rotate, owner_with_farm, register
from .test_session_privacy import _password_worker
from .test_totp import _current_code, _enroll_and_activate, stable_totp_key  # noqa: F401
from .type_helpers import json_int, json_object, json_string

pytestmark = pytest.mark.usefixtures("stable_totp_key")

type Operation = Literal["change-password", "account-delete", "transfer-ownership"]
OPERATIONS: tuple[Operation, ...] = ("change-password", "account-delete", "transfer-ownership")

NEW_PW = "replacement-pass-123"
CODE_REQUIRED = "Enter the code from your authenticator app."
CODE_INVALID = "That code is not valid right now."
STEP_UP_SCOPE = "totp-step-up"


@pytest.fixture(autouse=True)
def _fresh_limiter() -> Iterator[None]:
    auth_limiter.clear()
    drain_throttle_rejections()
    drain_transient_security_signals()
    yield
    auth_limiter.clear()


def _configure(monkeypatch: pytest.MonkeyPatch, **values: object) -> None:
    configured = Settings.model_validate(get_settings().model_dump() | values)
    for name in values:
        monkeypatch.setattr(get_settings(), name, getattr(configured, name))


def _browser(client: httpx.AsyncClient, *, ip: str = "127.0.0.1") -> httpx.AsyncClient:
    """A second client on the same app with its own (empty) cookie jar."""
    transport = client._transport
    assert isinstance(transport, httpx.ASGITransport)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=transport.app, client=(ip, 42004), raise_app_exceptions=False
        ),
        base_url="http://test",
    )


@dataclass(frozen=True)
class Actor:
    email: str
    headers: dict[str, str]
    user_id: int
    secret: str | None
    recovery_codes: list[str]
    farm_id: int | None = None
    membership_id: int | None = None
    successor_id: int | None = None


async def _actor(
    client: httpx.AsyncClient, op: Operation, label: str, *, totp: bool = True
) -> Actor:
    """The account that runs ``op``: deletion needs an account that owns no
    farm; a transfer needs an owner and a rotated password-enabled member."""
    email = f"step-up-{label}-{op}@farm.in"
    farm_id = membership_id = successor_id = None
    if op == "transfer-ownership":
        headers = await owner_with_farm(client, email)
        farm_id = int(headers["X-Farm-Id"])
        worker = await _password_worker(client, headers, f"step-up-{label}-successor@farm.in")
        membership_id = json_int(worker["id"])
        successor_id = json_int(worker["user_id"])
        # Rotate the successor in a separate jar: the owner's refresh cookie
        # in ``client`` is the victim's session the tests check.
        async with _browser(client) as successor_browser:
            await login_and_rotate(
                successor_browser, f"step-up-{label}-successor@farm.in", "workerpass123"
            )
        headers = {"Authorization": headers["Authorization"]}
    else:
        headers = await register(client, email)
    me = await client.get("/api/auth/me", headers=headers)
    user_id = json_int(json_object(me.json())["id"])
    secret: str | None = None
    codes: list[str] = []
    if totp:
        secret, codes = await _enroll_and_activate(client, headers)
    return Actor(email, headers, user_id, secret, codes, farm_id, membership_id, successor_id)


async def _attempt(
    browser: httpx.AsyncClient,
    op: Operation,
    actor: Actor,
    *,
    code: str | None = None,
    password: str = OWNER_PW,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    body: dict[str, Any] = {"current_password": password}
    if code is not None:
        body["code"] = code
    sent = actor.headers if headers is None else headers
    if op == "change-password":
        body["new_password"] = NEW_PW
        return await browser.post("/api/auth/change-password", headers=sent, json=body)
    if op == "account-delete":
        return await browser.request("DELETE", "/api/auth/account", headers=sent, json=body)
    body["membership_id"] = actor.membership_id
    return await browser.post(
        f"/api/auth/farms/{actor.farm_id}/transfer-ownership", headers=sent, json=body
    )


def _succeeded(op: Operation, response: httpx.Response) -> bool:
    return response.status_code == (204 if op == "account-delete" else 200)


@dataclass(frozen=True)
class AccountState:
    token_version: int
    deleted: bool
    password_is_new: bool
    live_sessions: int
    totp_last_step: int | None
    farm_owner_id: int | None


async def _state(actor: Actor) -> AccountState:
    async with get_sessionmaker()() as db:
        user = await db.get(User, actor.user_id)
        assert user is not None
        live = await db.scalar(
            select(func.count())
            .select_from(RefreshSession)
            .where(RefreshSession.user_id == actor.user_id, RefreshSession.revoked_at.is_(None))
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
            live_sessions=int(live or 0),
            totp_last_step=user.totp_last_step,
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


_OPERATION_EVENT: dict[Operation, str] = {
    "change-password": "auth.password.changed",
    "account-delete": "auth.account.deleted",
    "transfer-ownership": "auth.farm.ownership_transferred",
}


def _invalid_code(secret: str) -> str:
    for number in range(100):
        code = f"{number:06d}"
        if verify_totp_code(secret, code, at=utcnow(), last_used_step=None) is None:
            return code
    raise AssertionError("Unable to choose an invalid authenticator code")


def _secret(actor: Actor) -> str:
    assert actor.secret is not None
    return actor.secret


# ---------------------------------------------------------------------------
# The audit's probe: a bearer token and the password, without the authenticator.
# ---------------------------------------------------------------------------


async def test_probe_bearer_and_password_alone_cannot_change_the_password(
    client: httpx.AsyncClient,
) -> None:
    """be-auth-api-2's failure scenario. A second client holding only the
    victim's bearer and phished password used to get 200 plus a fresh refresh
    family, while the victim's own refresh died. Now it gets 400, no cookie,
    and the victim stays signed in with the unchanged password."""
    actor = await _actor(client, "change-password", "probe")
    before = await _state(actor)
    async with _browser(client, ip="203.0.113.9") as attacker:
        denied = await _attempt(attacker, "change-password", actor)
        assert denied.status_code == 400, denied.text
        assert denied.json()["detail"] == CODE_REQUIRED
        assert "set-cookie" not in denied.headers
        assert attacker.cookies.get(get_settings().refresh_cookie_name) is None
    # The victim's own refresh cookie (in ``client``) still refreshes.
    victim_refresh = await client.post("/api/auth/refresh")
    assert victim_refresh.status_code == 200, victim_refresh.text
    after = await _state(actor)
    assert after.token_version == before.token_version
    assert not after.password_is_new
    login = await client.post("/api/auth/login", json={"email": actor.email, "password": OWNER_PW})
    assert login.status_code == 200 and login.json()["mfa_token"], login.text
    assert await _events("auth.password.changed") == []


async def test_probe_bearer_and_password_alone_cannot_transfer_the_farm(
    client: httpx.AsyncClient,
) -> None:
    actor = await _actor(client, "transfer-ownership", "probe")
    async with _browser(client, ip="203.0.113.9") as attacker:
        denied = await _attempt(attacker, "transfer-ownership", actor)
    assert denied.status_code == 400, denied.text
    assert denied.json()["detail"] == CODE_REQUIRED
    after = await _state(actor)
    assert after.farm_owner_id == actor.user_id
    assert (
        await client.get("/api/team", headers=actor.headers | {"X-Farm-Id": str(actor.farm_id)})
    ).status_code == 200
    assert await _events("auth.farm.ownership_transferred") == []


# ---------------------------------------------------------------------------
# Every route, parametrized.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("op", OPERATIONS)
async def test_no_code_on_a_two_factor_account_is_refused_and_changes_nothing(
    client: httpx.AsyncClient, op: Operation
) -> None:
    actor = await _actor(client, op, "nocode")
    before = await _state(actor)
    denied = await _attempt(client, op, actor)
    assert denied.status_code == 400, denied.text
    body = denied.json()
    assert body["detail"] == CODE_REQUIRED
    assert body["reason"] == "SECOND_FACTOR_REQUIRED"
    assert "set-cookie" not in denied.headers
    after = await _state(actor)
    assert after == before
    assert not _took_effect(op, actor, after)
    assert await _events(_OPERATION_EVENT[op]) == []
    # The session and its cookie are untouched.
    assert (await client.post("/api/auth/refresh")).status_code == 200


@pytest.mark.parametrize("op", OPERATIONS)
async def test_wrong_code_is_refused_and_charges_the_step_up_budget(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, op: Operation
) -> None:
    actor = await _actor(client, op, "wrong")
    _configure(monkeypatch, auth_rate_limit_enabled=True, auth_rate_limit_max_attempts=50)
    before = await _state(actor)
    denied = await _attempt(client, op, actor, code=_invalid_code(_secret(actor)))
    assert denied.status_code == 400, denied.text
    assert denied.json()["detail"] == CODE_INVALID
    after = await _state(actor)
    assert after == before and not _took_effect(op, actor, after)
    window = get_settings().auth_rate_limit_window_seconds
    # One recorded guess on both the account key and the (IP, account) key.
    assert auth_limiter.is_blocked(STEP_UP_SCOPE, str(actor.user_id), 1, window)
    assert auth_limiter.is_blocked(STEP_UP_SCOPE, f"127.0.0.1|{actor.user_id}", 1, window)
    assert drain_transient_security_signals().get("auth.totp.step_up_failed") == 1
    assert await _events(_OPERATION_EVENT[op]) == []


@pytest.mark.parametrize("op", OPERATIONS)
async def test_valid_authenticator_code_completes_and_advances_the_replay_mark(
    client: httpx.AsyncClient, op: Operation
) -> None:
    actor = await _actor(client, op, "valid")
    code, step = _current_code(_secret(actor), drift=1)
    done = await _attempt(client, op, actor, code=code)
    assert _succeeded(op, done), done.text
    after = await _state(actor)
    assert _took_effect(op, actor, after)
    if op != "account-delete":
        # Deletion clears the factor; the others keep it and spend this step.
        assert after.totp_last_step == step
    events = await _events(_OPERATION_EVENT[op])
    assert len(events) == 1 and events[0]["second_factor"] == "totp"
    assert await _events("auth.totp.recovery_code_used") == []


@pytest.mark.parametrize("op", OPERATIONS)
async def test_a_code_already_used_to_sign_in_cannot_be_used_again(
    client: httpx.AsyncClient, op: Operation
) -> None:
    actor = await _actor(client, op, "spent")
    code, _step = _current_code(_secret(actor), drift=1)
    login = await client.post("/api/auth/login", json={"email": actor.email, "password": OWNER_PW})
    challenge = await client.post(
        "/api/auth/totp/challenge", json={"mfa_token": login.json()["mfa_token"], "code": code}
    )
    assert challenge.status_code == 200, challenge.text
    before = await _state(actor)
    replay = await _attempt(client, op, actor, code=code)
    assert replay.status_code == 400, replay.text
    assert replay.json()["detail"] == CODE_INVALID
    after = await _state(actor)
    assert after.token_version == before.token_version
    assert not _took_effect(op, actor, after)


async def test_the_same_step_cannot_authorize_two_password_changes(
    client: httpx.AsyncClient,
) -> None:
    actor = await _actor(client, "change-password", "replay")
    code, step = _current_code(_secret(actor), drift=1)
    first = await _attempt(client, "change-password", actor, code=code)
    assert first.status_code == 200, first.text
    fresh = {"Authorization": f"Bearer {first.json()['access_token']}"}
    again = await client.post(
        "/api/auth/change-password",
        headers=fresh,
        json={"current_password": NEW_PW, "new_password": "another-pass-1234", "code": code},
    )
    assert again.status_code == 400, again.text
    assert again.json()["detail"] == CODE_INVALID
    assert (await _state(actor)).totp_last_step == step


@pytest.mark.parametrize("op", OPERATIONS)
async def test_a_recovery_code_completes_once_and_is_recorded(
    client: httpx.AsyncClient, op: Operation
) -> None:
    actor = await _actor(client, op, "recovery")
    recovery = actor.recovery_codes[0]
    before = await _state(actor)
    # Case-insensitive, like the login challenge.
    done = await _attempt(client, op, actor, code=recovery.lower())
    assert _succeeded(op, done), done.text
    after = await _state(actor)
    assert _took_effect(op, actor, after)
    if op != "account-delete":
        # A recovery code is not an authenticator step: the mark is unchanged.
        assert after.totp_last_step == before.totp_last_step
    async with get_sessionmaker()() as db:
        used = (
            await db.execute(
                select(func.count())
                .select_from(TotpRecoveryCode)
                .where(
                    TotpRecoveryCode.user_id == actor.user_id,
                    TotpRecoveryCode.used_at.is_not(None),
                )
            )
        ).scalar_one()
    assert used == 1
    purpose = {
        "change-password": "password_change",
        "account-delete": "account_delete",
        "transfer-ownership": "ownership_transfer",
    }[op]
    assert await _events("auth.totp.recovery_code_used") == [
        {"user_id": actor.user_id, "purpose": purpose}
    ]
    events = await _events(_OPERATION_EVENT[op])
    assert len(events) == 1 and events[0]["second_factor"] == "recovery_code"
    if op == "change-password":
        fresh = {"Authorization": f"Bearer {done.json()['access_token']}"}
        reused = await client.post(
            "/api/auth/change-password",
            headers=fresh,
            json={
                "current_password": NEW_PW,
                "new_password": "another-pass-1234",
                "code": recovery,
            },
        )
        assert reused.status_code == 400, reused.text
        assert reused.json()["detail"] == CODE_INVALID


@pytest.mark.parametrize("op", OPERATIONS)
async def test_step_up_budget_is_shared_and_exhaustion_answers_429(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, op: Operation
) -> None:
    """Five wrong codes on change-password exhaust the account's step-up
    budget for all three routes: switching endpoints adds no guesses, and the
    correct code is refused too until the window slides."""
    actor = await _actor(client, op, "budget")
    secret = _secret(actor)
    _configure(monkeypatch, auth_rate_limit_enabled=True, auth_rate_limit_max_attempts=50)
    wrong = _invalid_code(secret)
    for attempt in range(auth_api.TOTP_CHALLENGE_MAX_ATTEMPTS):
        # Rotating source addresses: the account-wide key alone must refuse.
        async with _browser(client, ip=f"198.51.100.{attempt + 1}") as browser:
            denied = await browser.post(
                "/api/auth/change-password",
                headers=actor.headers,
                json={"current_password": OWNER_PW, "new_password": NEW_PW, "code": wrong},
            )
        assert denied.status_code == 400, denied.text
    drain_throttle_rejections()
    before = await _state(actor)
    code, _step = _current_code(secret, drift=1)
    async with _browser(client, ip="198.51.100.99") as browser:
        blocked = await _attempt(browser, op, actor, code=code)
    assert blocked.status_code == 429, blocked.text
    assert int(blocked.headers["Retry-After"]) > 0
    assert drain_throttle_rejections().get(STEP_UP_SCOPE, 0) >= 1
    after = await _state(actor)
    assert after == before and not _took_effect(op, actor, after)


@pytest.mark.parametrize("op", OPERATIONS)
@pytest.mark.parametrize("code", [None, "123456"], ids=["no-code", "ignored-code"])
async def test_accounts_without_two_factor_behave_as_before(
    client: httpx.AsyncClient, op: Operation, code: str | None
) -> None:
    actor = await _actor(client, op, f"plain-{code is None}", totp=False)
    done = await _attempt(client, op, actor, code=code)
    assert _succeeded(op, done), done.text
    assert _took_effect(op, actor, await _state(actor))
    events = await _events(_OPERATION_EVENT[op])
    assert len(events) == 1 and events[0]["second_factor"] is None


async def test_a_pending_enrollment_does_not_require_a_code(client: httpx.AsyncClient) -> None:
    """Only an ACTIVE factor is demanded at login, so only an ACTIVE factor is
    demanded here: a started but unconfirmed enrollment changes nothing."""
    actor = await _actor(client, "change-password", "pending", totp=False)
    enrolled = await client.post(
        "/api/auth/totp/enroll", headers=actor.headers, json={"current_password": OWNER_PW}
    )
    assert enrolled.status_code == 200, enrolled.text
    done = await _attempt(client, "change-password", actor)
    assert done.status_code == 200, done.text


@pytest.mark.parametrize("op", OPERATIONS)
@pytest.mark.parametrize("code", ["12345", "1234567", "ABCDE-FGHI", "abcdef"])
async def test_a_malformed_code_is_a_validation_error(
    client: httpx.AsyncClient, op: Operation, code: str
) -> None:
    actor = await _actor(client, op, f"malformed-{len(code)}-{code[:2]}")
    before = await _state(actor)
    rejected = await _attempt(client, op, actor, code=code)
    assert rejected.status_code == 422, rejected.text
    assert await _state(actor) == before


def test_the_contract_adds_only_an_optional_code() -> None:
    schemas = create_app().openapi()["components"]["schemas"]
    for name in ("ChangePasswordIn", "AccountDeleteIn", "FarmOwnershipTransferIn"):
        schema = schemas[name]
        assert "code" in schema["properties"], name
        assert "code" not in schema.get("required", []), name


# ---------------------------------------------------------------------------
# The decision is re-taken under the route's final User lock.
# ---------------------------------------------------------------------------

type Interference = Callable[[int, int], Awaitable[None]]


async def _enable_factor(user_id: int, _step: int) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User)
            .where(User.id == user_id)
            .values(
                totp_secret_enc=encrypt_totp_secret(generate_totp_secret_b32()),
                totp_state="ACTIVE",
                totp_last_step=None,
            )
        )
        await db.commit()


async def _spend_step(user_id: int, step: int) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(User).where(User.id == user_id).values(totp_last_step=step))
        await db.commit()


async def _disable_factor(user_id: int, _step: int) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User)
            .where(User.id == user_id)
            .values(totp_secret_enc=None, totp_state=None, totp_last_step=None)
        )
        await db.commit()


async def _spend_recovery_codes(user_id: int, _step: int) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(TotpRecoveryCode)
            .where(TotpRecoveryCode.user_id == user_id)
            .values(used_at=utcnow())
        )
        await db.commit()


@pytest.mark.parametrize(
    ("interference", "totp", "factor", "status", "detail"),
    [
        (_enable_factor, False, None, 400, CODE_REQUIRED),
        (_spend_step, True, "totp", 400, CODE_INVALID),
        (_disable_factor, True, "totp", 409, "Two-factor state changed; try again."),
        (_spend_recovery_codes, True, "recovery", 400, CODE_INVALID),
    ],
    ids=["enabled-meanwhile", "step-spent-meanwhile", "disabled-meanwhile", "recovery-spent"],
)
async def test_the_factor_is_rechecked_under_the_final_lock(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    interference: Interference,
    totp: bool,
    factor: str | None,
    status: int,
    detail: str,
) -> None:
    """The password and code proofs run without a lock (Argon2 never holds
    one); a change that lands meanwhile must decide the request, not the
    snapshot it authenticated with."""
    actor = await _actor(client, "change-password", f"race-{interference.__name__}", totp=totp)
    code: str | None = None
    step = 0
    if factor == "totp":
        code, step = _current_code(_secret(actor), drift=1)
    elif factor == "recovery":
        code = actor.recovery_codes[0]
    real_hash = hash_password_async

    async def hash_after_interference(password: str) -> str:
        await interference(actor.user_id, step)
        return await real_hash(password)

    monkeypatch.setattr(auth_api, "hash_password_async", hash_after_interference)
    raced = await _attempt(client, "change-password", actor, code=code)
    assert raced.status_code == status, raced.text
    assert raced.json()["detail"] == detail
    after = await _state(actor)
    assert not after.password_is_new
    assert await _events("auth.password.changed") == []
    assert await _events("auth.totp.recovery_code_used") == []


@pytest.mark.parametrize("op", OPERATIONS)
async def test_recovery_code_verification_holds_the_account_password_reservation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, op: Operation
) -> None:
    """Up to ten Argon2 verifies of a recovery code run under the account's
    one-at-a-time password reservation, like the password verify itself."""
    actor = await _actor(client, op, "reservation")
    scope = auth_api.ACCOUNT_PASSWORD_RESERVATION_SCOPE
    real_verify = verify_password_async
    unreserved: list[str] = []
    calls = 0

    async def verify_checking_reservation(password: str, encoded: str) -> tuple[bool, bool]:
        nonlocal calls
        calls += 1
        if auth_limiter.try_reserve(scope, str(actor.user_id)):
            auth_limiter.release(scope, str(actor.user_id))
            unreserved.append(password)
        return await real_verify(password, encoded)

    monkeypatch.setattr(auth_api, "verify_password_async", verify_checking_reservation)
    # The last code: its hash is checked after the nine before it.
    done = await _attempt(client, op, actor, code=actor.recovery_codes[-1])
    assert _succeeded(op, done), done.text
    assert calls >= 2  # the password, then at least one recovery hash
    assert unreserved == []


async def test_a_refused_transfer_does_not_spend_the_code(client: httpx.AsyncClient) -> None:
    """A transfer refused after the code was checked (the member is no longer
    eligible) rolls back: the step is not spent and the code still works."""
    actor = await _actor(client, "transfer-ownership", "refused")
    code, step = _current_code(_secret(actor), drift=1)
    before = await _state(actor)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User).where(User.id == actor.successor_id).values(must_change_password=True)
        )
        await db.commit()
    refused = await _attempt(client, "transfer-ownership", actor, code=code)
    assert refused.status_code == 409, refused.text
    assert (await _state(actor)).totp_last_step == before.totp_last_step
    async with get_sessionmaker()() as db:
        await db.execute(
            update(User).where(User.id == actor.successor_id).values(must_change_password=False)
        )
        await db.commit()
    done = await _attempt(client, "transfer-ownership", actor, code=code)
    assert done.status_code == 200, done.text
    assert (await _state(actor)).totp_last_step == step


async def test_change_password_with_the_factor_keeps_this_device_signed_in(
    client: httpx.AsyncClient,
) -> None:
    """The proven change still revokes every other session and signs this
    client in with a fresh family, as before."""
    actor = await _actor(client, "change-password", "session")
    code, _step = _current_code(_secret(actor), drift=1)
    done = await _attempt(client, "change-password", actor, code=code)
    assert done.status_code == 200, done.text
    assert json_string(json_object(done.json())["access_token"])
    assert "set-cookie" in done.headers
    refreshed = await client.post("/api/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    stale = await client.get("/api/auth/me", headers=actor.headers)
    assert stale.status_code == 401
