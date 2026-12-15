"""Shared helpers for the operator break-glass scripts (security-03).

``totp_breakglass.py`` uses them, and the owner password reset planned as
security-15 is meant to reuse them, so every break-glass path opens the
database the same way, locks exactly one live account, signs out every
session and records the same kind of ticket reference. They import only the
migration settings, the database TLS helper, the models and ``app.audit`` —
never the API settings — so a one-shot maintenance container needs no cookie
or JWT secrets.

The entry script puts the backend root on ``sys.path`` before importing this
module, the same way it reaches ``app``. The production image copies this
file next to the scripts that import it (Dockerfile and .dockerignore).
"""

from __future__ import annotations

import logging
import re
import sys
from dataclasses import dataclass

from sqlalchemy import distinct, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.audit import audit_log
from app.core.config import MigrationSettings
from app.db import database_ssl_connect_arg
from app.models import RefreshSession, User
from app.utils import utcnow

# A ticket reference lands in append-only security_events rows and in the
# SIEM projection, so it is a short reference and nothing else: no spaces,
# no "@" (no email address), no free text. It starts with a letter or digit
# so that it can never be mistaken for a command-line option.
TICKET_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{2,63}")
TICKET_RULE = (
    "--ticket must be given with --apply, as a short reference: the reference of the "
    "ticket that records who asked, how their identity was verified out of band and "
    "who ran the reset, for example INC-2026-0042. Use 3-64 characters (letters, "
    "digits, '.', '_', ':' or '-', starting with a letter or digit). Never put a name, "
    "email address, phone number or free text there: it is stored in append-only "
    "security events. Nothing was changed."
)


class BreakglassRefused(Exception):
    """An operator-actionable refusal: print it, exit 2, change nothing."""


def migration_engine(settings: MigrationSettings) -> AsyncEngine:
    """Mirror alembic/env.py's engine: the privileged URL plus wire TLS.

    No API settings are imported — like the Alembic release job, this is a
    one-shot maintenance process that must not need cookie/JWT secrets.
    """
    return create_async_engine(
        settings.migration_database_url or settings.database_url,
        connect_args={
            "ssl": database_ssl_connect_arg(settings),
            "server_settings": {"statement_timeout": str(settings.migration_statement_timeout_ms)},
        },
    )


def valid_ticket(ticket: str | None) -> str | None:
    """Return ``ticket`` when it is a well-formed reference, otherwise None."""
    if ticket is None or TICKET_REFERENCE.fullmatch(ticket) is None:
        return None
    return ticket


async def lock_single_live_account(db: AsyncSession, email: str) -> User:
    """Lock and return the one live account whose email matches, ignoring case.

    The rows are locked before anything is decided: break-glass runs during a
    live incident, and a concurrent disable, re-enroll, password change or
    refresh must order against the reset (they all take this User lock
    first) rather than interleave with it. Unknown, tombstoned-only and
    ambiguous matches raise ``BreakglassRefused``.
    """
    normalized = email.strip().lower()
    matches = list(
        (
            await db.execute(
                select(User)
                .where(func.lower(User.email) == normalized)
                .order_by(User.id)
                .with_for_update(of=User)
            )
        )
        .scalars()
        .all()
    )
    live = [user for user in matches if user.deleted_at is None]
    if not live:
        raise BreakglassRefused(f"No account matches email {email!r}.")
    if len(live) > 1:
        ids = ", ".join(str(user.id) for user in live)
        raise BreakglassRefused(
            f"Multiple live accounts match {email!r} (user ids {ids}); refusing an ambiguous reset."
        )
    return live[0]


async def count_live_sessions(db: AsyncSession, user_id: int) -> int:
    """Signed-in sessions: refresh families holding a presentable token.

    A family's newest row is the unconsumed one; older rows are consumed
    rotations. A family whose newest token is revoked or expired can no
    longer refresh.
    """
    return (
        await db.execute(
            select(func.count(distinct(RefreshSession.family_id))).where(
                RefreshSession.user_id == user_id,
                RefreshSession.revoked_at.is_(None),
                RefreshSession.consumed_at.is_(None),
                RefreshSession.expires_at > utcnow(),
            )
        )
    ).scalar_one()


@dataclass(frozen=True)
class RevokedSessions:
    """What ``revoke_all_refresh_sessions`` changed."""

    # Signed-in sessions (live refresh families) that were ended.
    sessions: int
    # refresh_sessions rows marked revoked, consumed rotations included.
    rows: int


async def revoke_all_refresh_sessions(db: AsyncSession, user_id: int) -> RevokedSessions:
    """Revoke every refresh session the account holds. The caller commits.

    The same statement as ``app.deps.revoke_user_sessions`` (password change,
    worker reset), written here because importing ``app.deps`` would pull in
    the API settings. Bumping ``users.token_version`` alone is not enough:
    /api/auth/refresh authorizes from these rows only and mints its new
    access token at the bumped version, so any surviving cookie would keep
    the account signed in. Hold the account's User lock first (the lock
    order every session mutation uses), so a concurrent refresh either
    finishes before this and has its successor revoked here, or waits and
    then finds its row revoked.
    """
    now = utcnow()
    revoked = (
        await db.execute(
            update(RefreshSession)
            .where(RefreshSession.user_id == user_id, RefreshSession.revoked_at.is_(None))
            .values(revoked_at=now)
            .returning(
                RefreshSession.family_id, RefreshSession.consumed_at, RefreshSession.expires_at
            )
        )
    ).all()
    live_families = {
        family_id
        for family_id, consumed_at, expires_at in revoked
        if consumed_at is None and expires_at > now
    }
    return RevokedSessions(sessions=len(live_families), rows=len(revoked))


def configure_operator_logging() -> None:
    """Print the committed ``security_event`` projection line on stdout.

    ``app.audit`` logs it at INFO on ``goatfarm.audit`` after the commit. A
    maintenance script installs no logging of its own, and Python's
    last-resort handler prints only WARNING and above, so without this the
    line the SIEM parser and the operator's ticket rely on would be dropped.
    Everything else stays at WARNING.
    """
    logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format="%(message)s")
    audit_log.setLevel(logging.INFO)
