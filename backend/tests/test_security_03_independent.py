"""security-03 independent verification (be-auth-api-1, ops-backup-recovery-5).

The operator break-glass TOTP reset must sign out EVERY refresh family of the
one account (and only that account), write exactly one durable
``auth.totp.breakglass_reset`` event in the same transaction, and refuse to run
without a short ticket reference. These cases aim at what the implementer's
own tests leave out: races with a concurrent refresh, collateral damage to
other accounts, row states other than "live", PIN (tablet) sessions, repeat
runs, atomicity when the event cannot be written, the ticket format's edges
and the real command line.
"""

from __future__ import annotations

import asyncio
import logging
import os
import runpy
import sys
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.api import auth as auth_api
from app.audit import security_event as real_security_event
from app.core.config import get_settings
from app.db import get_sessionmaker
from app.models import FarmMembership, RefreshSession, SecurityEvent, TotpRecoveryCode, User
from app.ratelimit import auth_limiter
from app.security import hash_password_async
from app.utils import utcnow

from .conftest import OWNER_PW, owner_with_farm, register
from .test_totp import _enroll_and_activate, _mfa_login, _redeem

_SCRIPT = str(Path(__file__).resolve().parents[1] / "scripts" / "totp_breakglass.py")
_EVENT = "auth.totp.breakglass_reset"
_TICKET = "INC-2026-0042"
_COOKIE = get_settings().refresh_cookie_name
# A fixed instant for rows written directly: an earlier logout and a long-dead
# token. Both are in the past whatever the wall clock says.
_LOGGED_OUT_AT = datetime(2026, 12, 1, 6, 30, 0)
_LONG_EXPIRED_AT = datetime(2020, 1, 1, 0, 0, 0)


@pytest.fixture(autouse=True)
def _fresh_limits() -> Iterator[None]:
    auth_limiter.clear()
    yield
    auth_limiter.clear()


def _load() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="totp_breakglass_independent")


def _script_globals(script: dict[str, Any]) -> dict[str, Any]:
    # run_path returns a COPY of the module globals; patch the live ones.
    live: dict[str, Any] = script["_breakglass"].__globals__
    return live


async def _user(email: str) -> User:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(User).where(User.email == email))).scalar_one()


async def _events() -> list[SecurityEvent]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(SecurityEvent)
                    .where(SecurityEvent.event == _EVENT)
                    .order_by(SecurityEvent.id)
                )
            )
            .scalars()
            .all()
        )


async def _all_event_count() -> int:
    async with get_sessionmaker()() as db:
        return (await db.execute(select(func.count()).select_from(SecurityEvent))).scalar_one()


async def _rows(user_id: int) -> list[RefreshSession]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(RefreshSession)
                    .where(RefreshSession.user_id == user_id)
                    .order_by(RefreshSession.id)
                )
            )
            .scalars()
            .all()
        )


async def _unused_codes(user_id: int) -> int:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(func.count())
                .select_from(TotpRecoveryCode)
                .where(TotpRecoveryCode.user_id == user_id, TotpRecoveryCode.used_at.is_(None))
            )
        ).scalar_one()


async def _refresh_with(client: httpx.AsyncClient, token: str) -> httpx.Response:
    """Present exactly one refresh cookie, as a separate device would."""
    client.cookies.clear()
    return await client.post("/api/auth/refresh", headers={"Cookie": f"{_COOKIE}={token}"})


def _cookie(response: httpx.Response) -> str:
    value = response.cookies.get(_COOKIE)
    assert value, f"no refresh cookie on {response.request.url}: {response.text}"
    return value


async def _register_with_cookie(
    client: httpx.AsyncClient, email: str
) -> tuple[dict[str, str], str]:
    client.cookies.clear()
    headers = await register(client, email)
    cookie = client.cookies.get(_COOKIE)
    assert cookie
    return headers, cookie


async def _wait_for_lock_waiters(minimum: int = 1) -> None:
    """Block until a backend of this test database waits on a row lock."""
    for _ in range(400):
        async with get_sessionmaker()() as db:
            waiting = (
                await db.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if waiting >= minimum:
            return
        await asyncio.sleep(0.025)
    raise AssertionError("no backend ever waited on the lock")


def _projections(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith(f"security_event event={_EVENT!r}")
    ]


async def _run_cli(*args: str, cwd: Path) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        _SCRIPT,
        *args,
        cwd=cwd,
        env=dict(os.environ),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    raw_out, raw_err = await asyncio.wait_for(process.communicate(), timeout=120)
    assert process.returncode is not None
    return process.returncode, raw_out.decode(), raw_err.decode()


async def _assert_untouched(email: str, before: User, *, codes: int = 10) -> None:
    after = await _user(email)
    assert after.totp_state == before.totp_state
    assert after.totp_secret_enc == before.totp_secret_enc
    assert after.totp_last_step == before.totp_last_step
    assert after.token_version == before.token_version
    assert await _unused_codes(after.id) == codes
    assert all(row.revoked_at is None for row in await _rows(after.id))


# ---------------------------------------------------------------------------
# Races with a concurrent refresh (the thief's PWA refreshes on every 401).
# ---------------------------------------------------------------------------


async def test_refresh_that_queues_behind_the_reset_is_refused(
    client: httpx.AsyncClient,
) -> None:
    """A stolen phone's refresh that arrives while the reset holds the account
    lock must wait for it and then find its row revoked: 401, never a fresh
    access token at the bumped version."""
    script = _load()
    email = "race-waits@farm.in"
    headers, phone_cookie = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    # Enrollment kept the same refresh family; the registered cookie is live.
    pending: list[asyncio.Task[httpx.Response]] = []
    live = _script_globals(script)
    real_revoke = live["revoke_all_refresh_sessions"]

    async def revoke_while_a_refresh_waits(db: Any, user_id: int) -> Any:
        pending.append(asyncio.create_task(_refresh_with(client, phone_cookie)))
        await _wait_for_lock_waiters()
        return await real_revoke(db, user_id)

    live["revoke_all_refresh_sessions"] = revoke_while_a_refresh_waits
    try:
        rc = await script["_breakglass"](email, apply=True, ticket=_TICKET)
    finally:
        live["revoke_all_refresh_sessions"] = real_revoke

    assert rc == 0
    assert len(pending) == 1
    refreshed = await pending[0]
    assert refreshed.status_code == 401, refreshed.text
    events = await _events()
    assert len(events) == 1
    assert events[0].targets["revoked_sessions"] == 1
    assert events[0].targets["revoked_session_rows"] == 1


async def test_refresh_mid_rotation_when_the_reset_starts_has_its_successor_revoked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other interleaving: the thief's refresh already holds the account
    lock and is minting a successor when the operator runs the reset. The
    reset must wait, then revoke the successor that refresh committed, so the
    cookie the thief just received is dead too."""
    script = _load()
    email = "race-rotates@farm.in"
    headers, phone_cookie = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)

    minted = asyncio.Event()
    release = asyncio.Event()
    real_issue = auth_api._issue_tokens

    async def paused_issue(*args: Any, **kwargs: Any) -> Any:
        out = await real_issue(*args, **kwargs)
        minted.set()
        await release.wait()
        return out

    monkeypatch.setattr(auth_api, "_issue_tokens", paused_issue)
    refresh_task = asyncio.create_task(_refresh_with(client, phone_cookie))
    await asyncio.wait_for(minted.wait(), timeout=30)
    reset_task = asyncio.create_task(script["_breakglass"](email, apply=True, ticket=_TICKET))
    await _wait_for_lock_waiters()
    release.set()
    rotated = await asyncio.wait_for(refresh_task, timeout=30)
    rc = await asyncio.wait_for(reset_task, timeout=30)
    monkeypatch.setattr(auth_api, "_issue_tokens", real_issue)

    assert rotated.status_code == 200, rotated.text
    successor = _cookie(rotated)
    assert successor != phone_cookie
    assert rc == 0
    user = await _user(email)
    rows = await _rows(user.id)
    assert len(rows) == 2
    assert all(row.revoked_at is not None for row in rows)
    events = await _events()
    assert len(events) == 1
    assert events[0].targets["revoked_sessions"] == 1
    assert events[0].targets["revoked_session_rows"] == 2
    # The freshly minted cookie and its consumed predecessor (still inside the
    # reuse grace) are both refused.
    assert (await _refresh_with(client, successor)).status_code == 401
    assert (await _refresh_with(client, phone_cookie)).status_code == 401


# ---------------------------------------------------------------------------
# Scope: only the one account, and every kind of its sessions.
# ---------------------------------------------------------------------------


async def test_reset_signs_out_only_the_target_account(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Another TOTP owner and a plain account keep their sessions, factors and
    token versions; the one event names only the target and carries no email."""
    script = _load()
    target = "scope-target@farm.in"
    other_totp = "scope-other-totp@farm.in"
    other_plain = "scope-other-plain@farm.in"
    target_headers, target_cookie = await _register_with_cookie(client, target)
    await _enroll_and_activate(client, target_headers)
    totp_headers, totp_cookie = await _register_with_cookie(client, other_totp)
    await _enroll_and_activate(client, totp_headers)
    _plain_headers, plain_cookie = await _register_with_cookie(client, other_plain)
    totp_before = await _user(other_totp)
    plain_before = await _user(other_plain)

    with caplog.at_level(logging.INFO, logger="goatfarm.audit"):
        rc = await script["_breakglass"](target, apply=True, ticket=_TICKET)

    assert rc == 0
    assert (await _refresh_with(client, target_cookie)).status_code == 401
    # The other accounts are untouched and still signed in.
    await _assert_untouched(other_totp, totp_before)
    await _assert_untouched(other_plain, plain_before, codes=0)
    assert (await _refresh_with(client, totp_cookie)).status_code == 200
    assert (await _refresh_with(client, plain_cookie)).status_code == 200

    target_user = await _user(target)
    events = await _events()
    assert len(events) == 1
    assert events[0].targets["user_id"] == target_user.id
    assert set(events[0].targets) == {
        "user_id",
        "totp_state_before",
        "revoked_sessions",
        "revoked_session_rows",
        "recovery_codes_deleted",
        "ticket",
    }
    projected = _projections(caplog)
    assert len(projected) == 1
    # Only ids, counts and the reference reach the append-only row and the
    # SIEM line: never the email address.
    assert target not in projected[0]
    assert "@" not in projected[0]
    assert all("@" not in str(value) for value in events[0].targets.values())


async def test_dead_rows_are_not_rewritten_and_counts_follow_live_families(
    client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """A family that was logged out earlier keeps its original revoked_at (the
    forensic record of WHEN it ended). An expired, never-revoked row and a
    consumed rotation are revoked too, but they are not signed-in sessions:
    the dry run's live_sessions and the event's revoked_sessions count live
    families only, and revoked_session_rows counts only rows changed now."""
    script = _load()
    email = "rows-states@farm.in"
    headers, _first = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    rotated = await client.post("/api/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    user = await _user(email)
    async with get_sessionmaker()() as db:
        db.add_all(
            [
                RefreshSession(
                    user_id=user.id,
                    session_origin="PASSWORD",
                    jti="independent-logged-out-jti",
                    family_id="independent-logged-out-family",
                    expires_at=utcnow() + timedelta(days=10),
                    revoked_at=_LOGGED_OUT_AT,
                    created_at=_LOGGED_OUT_AT - timedelta(days=1),
                ),
                RefreshSession(
                    user_id=user.id,
                    session_origin="PASSWORD",
                    jti="independent-expired-jti",
                    family_id="independent-expired-family",
                    expires_at=_LONG_EXPIRED_AT,
                    created_at=_LONG_EXPIRED_AT - timedelta(days=14),
                ),
            ]
        )
        await db.commit()
    capsys.readouterr()

    assert await script["_breakglass"](email, apply=False) == 2
    assert "live_sessions=1" in capsys.readouterr().out

    assert await script["_breakglass"](email, apply=True, ticket=_TICKET) == 0
    out = capsys.readouterr().out
    assert "sessions signed out=1" in out
    assert "refresh-token rows revoked=3" in out
    rows = {row.jti: row for row in await _rows(user.id)}
    assert rows["independent-logged-out-jti"].revoked_at == _LOGGED_OUT_AT
    assert rows["independent-expired-jti"].revoked_at is not None
    assert all(row.revoked_at is not None for row in rows.values())
    events = await _events()
    assert len(events) == 1
    assert events[0].targets["revoked_sessions"] == 1
    assert events[0].targets["revoked_session_rows"] == 3


async def test_tablet_pin_session_is_revoked_not_resurrected(
    client: httpx.AsyncClient,
) -> None:
    """A PIN (tablet) refresh family opened before the account turned on TOTP
    is refused while TOTP is ACTIVE. Dropping the factor without revoking it
    would bring that dormant tablet session back to life; the reset must end
    it with the rest."""
    script = _load()
    owner = await owner_with_farm(client, email="pin-farm-owner@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    role = await client.post(
        "/api/team/roles",
        json={"name": "Tablet role", "permissions": ["tasks.view", "tasks.complete"]},
        headers=owner,
    )
    assert role.status_code == 201, role.text
    email = "pin-and-totp@farm.in"
    headers, _password_cookie = await _register_with_cookie(client, email)
    member = await _user(email)
    async with get_sessionmaker()() as db:
        membership = FarmMembership(
            farm_id=farm_id, user_id=member.id, role_id=role.json()["id"], is_active=True
        )
        db.add(membership)
        await db.flush()
        membership.pin_hash = await hash_password_async("4321")
        membership_id = membership.id
        await db.commit()
    client.cookies.clear()
    tablet = await client.post(
        "/api/auth/worker-login",
        json={"farm_id": farm_id, "membership_id": membership_id, "pin": "4321"},
    )
    assert tablet.status_code == 200, tablet.text
    tablet_cookie = _cookie(tablet)
    await _enroll_and_activate(client, headers)
    # While the factor is ACTIVE the tablet family cannot refresh…
    dormant = await _refresh_with(client, tablet_cookie)
    assert dormant.status_code == 401, dormant.text

    assert await script["_breakglass"](email, apply=True, ticket=_TICKET) == 0

    # …and after the reset it must stay dead (pre-fix: 200).
    resurrected = await _refresh_with(client, tablet_cookie)
    assert resurrected.status_code == 401, resurrected.text
    rows = await _rows(member.id)
    assert any(row.session_origin == "PIN" for row in rows)
    assert all(row.revoked_at is not None for row in rows)


# ---------------------------------------------------------------------------
# Repeat runs, dry runs and atomicity.
# ---------------------------------------------------------------------------


async def test_rerun_after_recovery_changes_nothing_and_keeps_the_owner_signed_in(
    client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """After the reset the owner signs in again. The thief's replay of the old
    cookie is refused without touching the owner's new family, and an
    operator re-running the same command neither writes a second event nor
    signs the recovered owner out."""
    script = _load()
    email = "rerun-owner@farm.in"
    headers, thief_cookie = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    assert await script["_breakglass"](email, apply=True, ticket=_TICKET) == 0

    client.cookies.clear()
    fresh = await client.post("/api/auth/login", json={"email": email, "password": OWNER_PW})
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["mfa_token"] is None
    owner_cookie = _cookie(fresh)

    assert (await _refresh_with(client, thief_cookie)).status_code == 401
    rotated = await _refresh_with(client, owner_cookie)
    assert rotated.status_code == 200, rotated.text
    owner_cookie = _cookie(rotated)
    capsys.readouterr()

    assert await script["_breakglass"](email, apply=True, ticket="INC-2026-0043") == 0
    assert "No second factor present" in capsys.readouterr().out
    assert len(await _events()) == 1
    again = await _refresh_with(client, owner_cookie)
    assert again.status_code == 200, again.text


async def test_dry_run_with_a_valid_ticket_still_changes_nothing(
    client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """--ticket without --apply is still a dry run: no reset, no event."""
    script = _load()
    email = "dry-with-ticket@farm.in"
    headers, cookie = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    before = await _user(email)
    capsys.readouterr()

    assert await script["_breakglass"](email, apply=False, ticket=_TICKET) == 2

    err = capsys.readouterr().err
    assert "--apply" in err
    await _assert_untouched(email, before)
    assert await _events() == []
    assert (await _refresh_with(client, cookie)).status_code == 200


async def test_a_reset_whose_event_cannot_be_written_rolls_back_entirely(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """The event is written in the SAME transaction as the reset: if the
    append-only row is refused, the factor, the codes, token_version and the
    sessions all stay as they were, and no projection line claims a reset."""
    script = _load()
    email = "atomic-reset@farm.in"
    headers, cookie = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    before = await _user(email)
    events_before = await _all_event_count()
    live = _script_globals(script)

    def blank_event(event: str, summary: str, *, session: Any, **targets: Any) -> None:
        # A blank event name violates ck_security_events_event_nonblank at
        # flush, inside the reset's commit.
        real_security_event("   ", summary, session=session, **targets)

    original = live["security_event"]
    live["security_event"] = blank_event
    caplog.clear()
    try:
        with (
            caplog.at_level(logging.INFO, logger="goatfarm.audit"),
            pytest.raises(IntegrityError),
        ):
            await script["_breakglass"](email, apply=True, ticket=_TICKET)
    finally:
        live["security_event"] = original

    await _assert_untouched(email, before)
    assert not [r for r in caplog.records if "security_event event=" in r.getMessage()]
    assert await _all_event_count() == events_before
    assert (await _refresh_with(client, cookie)).status_code == 200


async def test_pending_enrollment_is_reset_and_recorded_as_pending(
    client: httpx.AsyncClient,
) -> None:
    """An enrollment that was started but never confirmed is still a second
    factor to break; the event records its state and that no codes existed."""
    script = _load()
    email = "pending-factor@farm.in"
    headers, cookie = await _register_with_cookie(client, email)
    enroll = await client.post(
        "/api/auth/totp/enroll", json={"current_password": OWNER_PW}, headers=headers
    )
    assert enroll.status_code == 200, enroll.text
    assert (await _user(email)).totp_state == "PENDING"

    assert await script["_breakglass"](email, apply=True, ticket=_TICKET) == 0

    after = await _user(email)
    assert after.totp_state is None
    assert after.totp_secret_enc is None
    events = await _events()
    assert len(events) == 1
    assert events[0].targets["totp_state_before"] == "PENDING"
    assert events[0].targets["recovery_codes_deleted"] == 0
    assert events[0].targets["revoked_sessions"] == 1
    assert (await _refresh_with(client, cookie)).status_code == 401


async def test_case_variant_twin_accounts_refuse_and_change_nothing(
    client: httpx.AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two live accounts whose emails differ only by case make the match
    ambiguous: refuse with exit 2 before anything is revoked or recorded."""
    script = _load()
    email = "twin-owner@farm.in"
    headers, cookie = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    before = await _user(email)
    async with get_sessionmaker()() as db:
        db.add(User(email="TWIN-OWNER@farm.in", password_hash="not-a-usable-hash"))
        await db.commit()
    capsys.readouterr()

    assert await script["_breakglass"](email, apply=True, ticket=_TICKET) == 2

    assert "Multiple live accounts" in capsys.readouterr().err
    await _assert_untouched(email, before)
    assert await _events() == []
    assert (await _refresh_with(client, cookie)).status_code == 200


async def test_recovery_code_login_device_is_signed_out_too(
    client: httpx.AsyncClient,
) -> None:
    """The phone that signed in with a recovery code (no authenticator proof)
    is a session like any other: its cookie is dead after the reset, and the
    used code is deleted along with the unused ones."""
    script = _load()
    email = "recovery-device@farm.in"
    headers, browser_cookie = await _register_with_cookie(client, email)
    _secret, codes = await _enroll_and_activate(client, headers)
    client.cookies.clear()
    mfa_token = await _mfa_login(client, email)
    phone = await _redeem(client, email, mfa_token, codes[3])
    assert phone.status_code == 200, phone.text
    phone_cookie = _cookie(phone)

    assert await script["_breakglass"](email, apply=True, ticket=_TICKET) == 0

    events = await _events()
    assert events[0].targets["revoked_sessions"] == 2
    assert events[0].targets["recovery_codes_deleted"] == 10
    assert (await _refresh_with(client, browser_cookie)).status_code == 401
    assert (await _refresh_with(client, phone_cookie)).status_code == 401
    user = await _user(email)
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(
                select(func.count())
                .select_from(TotpRecoveryCode)
                .where(TotpRecoveryCode.user_id == user.id)
            )
        ).scalar_one() == 0


# ---------------------------------------------------------------------------
# The ticket reference.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ticket",
    [
        "A12",
        "123",
        "a" * 64,
        "INC-2026-0042",
        "ops:2026.12_10-a",
        "SEC.7",
    ],
)
def test_well_formed_ticket_references_are_accepted(ticket: str) -> None:
    script = _load()
    assert script["valid_ticket"](ticket) == ticket


@pytest.mark.parametrize(
    "ticket",
    [
        "A1",
        "a" * 65,
        " INC-42",
        "INC-42 ",
        "INC\t42",
        "INC-42\r",
        "INC-42\r\n",
        "INC\x0042",
        "١٢٣٤",  # Arabic-Indic digits are not ASCII digits
        "౧౨౩",  # Telugu digits
        "ＩＮＣ-42",  # full-width letters
        "+919848012345",
        "INC/42",
        "INC#42",
        "INC,42",
        "INC'42",
        "INC;42",
        "_INC42",
        ".INC42",
        ":INC42",
        "రైతు",
    ],
)
def test_malformed_ticket_references_are_refused(ticket: str) -> None:
    script = _load()
    assert script["valid_ticket"](ticket) is None


async def test_longest_ticket_is_stored_exactly(client: httpx.AsyncClient) -> None:
    script = _load()
    email = "long-ticket@farm.in"
    headers, _cookie_value = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    ticket = "INC-" + "9" * 60
    assert len(ticket) == 64

    assert await script["_breakglass"](email, apply=True, ticket=ticket) == 0

    events = await _events()
    assert len(events) == 1
    assert events[0].targets["ticket"] == ticket


# ---------------------------------------------------------------------------
# The real command line, run by path from a foreign working directory.
# ---------------------------------------------------------------------------


async def test_cli_refusals_and_dry_run_change_nothing(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    """--apply with no, an empty or a malformed --ticket exits 2 with the rule
    and no projection; --ticket alone is a dry run. None of them changes the
    account or writes an event."""
    email = "cli-refusals@farm.in"
    headers, cookie = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    before = await _user(email)

    refusals: list[tuple[str, ...]] = [
        ("--email", email, "--apply"),
        ("--email", email, "--apply", "--ticket", ""),
        ("--email", email, "--apply", "--ticket", "INC 42"),
        ("--email", email, "--apply", "--ticket=owner@example.in"),
    ]
    for args in refusals:
        rc, out, err = await _run_cli(*args, cwd=tmp_path)
        assert rc == 2, (args, out, err)
        assert "--ticket" in err, (args, err)
        assert "Nothing was changed" in err, (args, err)
        assert "security_event" not in out, (args, out)
        assert "Traceback" not in err, (args, err)

    rc, out, err = await _run_cli("--email", email, "--ticket", _TICKET, cwd=tmp_path)
    assert rc == 2, (out, err)
    assert "live_sessions=1" in out
    assert "Dry run only" in err
    assert "security_event" not in out

    await _assert_untouched(email, before)
    assert await _events() == []
    assert (await _refresh_with(client, cookie)).status_code == 200


async def test_cli_apply_prints_one_projection_line_with_the_counts(
    client: httpx.AsyncClient, tmp_path: Path
) -> None:
    """The operator's copy for the ticket: exactly one projection line (ids,
    counts and the reference; no email) and the applied summary."""
    email = "cli-apply@farm.in"
    headers, cookie = await _register_with_cookie(client, email)
    await _enroll_and_activate(client, headers)
    user = await _user(email)

    rc, out, err = await _run_cli("--email", email, "--apply", "--ticket", _TICKET, cwd=tmp_path)

    assert rc == 0, err
    lines = [line for line in out.splitlines() if line.startswith("security_event ")]
    assert len(lines) == 1, out
    assert f"event={_EVENT!r}" in lines[0]
    assert f"user_id={user.id!r}" in lines[0]
    assert f"ticket={_TICKET!r}" in lines[0]
    assert "revoked_sessions=1" in lines[0]
    assert "recovery_codes_deleted=10" in lines[0]
    assert email not in lines[0]
    assert f"applied (ticket={_TICKET})" in out
    assert (await _refresh_with(client, cookie)).status_code == 401
