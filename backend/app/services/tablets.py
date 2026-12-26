"""Enrolled shared tablets: the device token, its cookie and the live-device rule.

security-02 (be-auth-api-5, x-tenancy-platform-2). A manager enrols the farm's
shared tablet at "Set up this tablet"; the tablet keeps a random 256-bit token
in an httpOnly, SameSite=Strict cookie and the server keeps only its SHA-256.
The worker roster (api/auth.py) lets a live device of the farm skip the
anonymous budgets. The same cookie also gives PIN sign-in on that tablet
(worker_login, tab-fu-01) budgets of its own, of the anonymous ones' sizes, so
wrong PINs sent from anywhere else never lock its workers out. It unlocks
nothing without the PIN: it is no session and grants no permission. The Team
routes (api/team.py) enrol, list and revoke.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta

from fastapi import Request, Response
from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import get_settings
from ..models import TabletDevice
from ..utils import utcnow

# secrets.token_urlsafe(32): 256 random bits, 43 base64url characters.
TABLET_TOKEN_BYTES = 32
_TABLET_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
# The roster records a device's use, and renews its cookie, at most this often.
TABLET_TOUCH_INTERVAL = timedelta(hours=1)


def mint_tablet_token() -> str:
    return secrets.token_urlsafe(TABLET_TOKEN_BYTES)


def tablet_token_digest(token: str) -> str:
    """The stored form: lowercase hex SHA-256. A fast hash is enough for a
    256-bit random token (there is no password to guess offline)."""
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def presented_tablet_token(request: Request) -> str | None:
    """Exactly one well-formed device cookie, or None.

    Two cookies of the name (a parent-domain duplicate on a non-__Host-
    deployment) are ambiguous and count as none, like the refresh cookie;
    so does anything that is not a minted token's shape, which keeps junk
    off the database.
    """
    name = get_settings().tablet_cookie_name
    count = 0
    for header in request.headers.getlist("cookie"):
        for pair in header.split(";"):
            cookie_name, separator, _value = pair.strip().partition("=")
            if separator and cookie_name == name:
                count += 1
                if count > 1:
                    return None
    if count != 1:
        return None
    value = request.cookies.get(name)
    if value is None or not _TABLET_TOKEN_PATTERN.fullmatch(value):
        return None
    return value


def live_tablet_clause(now: datetime) -> ColumnElement[bool]:
    """Not revoked, and used (or enrolled) within the device TTL."""
    ttl = timedelta(seconds=get_settings().tablet_device_ttl_seconds)
    return and_(
        TabletDevice.revoked_at.is_(None),
        func.coalesce(TabletDevice.last_seen_at, TabletDevice.created_at) > now - ttl,
    )


async def live_tablet_device(
    db: AsyncSession, farm_id: int, token: str | None
) -> TabletDevice | None:
    """The live device of this farm the token belongs to, or None.

    A missing, malformed, unknown, revoked or idle-expired token, and a live
    token of another farm, all answer None: the caller takes the anonymous
    path, exactly as before devices existed.
    """
    if token is None:
        return None
    return (
        await db.execute(
            select(TabletDevice).where(
                TabletDevice.token_sha256 == tablet_token_digest(token),
                TabletDevice.farm_id == farm_id,
                live_tablet_clause(utcnow()),
            )
        )
    ).scalar_one_or_none()


async def touch_tablet_device(db: AsyncSession, device_id: int) -> bool:
    """Record a roster use at most once per TABLET_TOUCH_INTERVAL.

    True when this call recorded it (the caller then renews the cookie and
    commits). A concurrent use waits on the row and then finds it fresh.
    """
    now = utcnow()
    touched = (
        await db.execute(
            update(TabletDevice)
            .where(
                TabletDevice.id == device_id,
                TabletDevice.revoked_at.is_(None),
                or_(
                    TabletDevice.last_seen_at.is_(None),
                    TabletDevice.last_seen_at < now - TABLET_TOUCH_INTERVAL,
                ),
            )
            .values(last_seen_at=now)
            .returning(TabletDevice.id)
        )
    ).scalar_one_or_none()
    return touched is not None


def set_tablet_cookie(response: Response, token: str) -> None:
    """httpOnly, SameSite=Strict, Path=/ and no Domain (so the production
    __Host- name holds), Secure behind HTTPS, Max-Age the device TTL."""
    settings = get_settings()
    response.set_cookie(
        settings.tablet_cookie_name,
        token,
        max_age=settings.tablet_device_ttl_seconds,
        httponly=True,
        samesite="strict",
        secure=settings.cookie_secure,
        path="/",
    )
