"""cap live worker PIN refresh sessions at one shift (12 hours)

Revision ID: c6e8a0b2d4f7
Revises: b5d7f9a1c3e6
Create Date: 2026-12-10 00:00:00.000000+00:00

security-07 (fe-worker-offline-1). A worker's End shift on a shared tablet
with no signal never reached the server, so the worker's httpOnly refresh
cookie stayed live for the full 14-day refresh TTL and the next online launch
silently signed that worker back in. The API now issues PIN refresh sessions
for one shift (GOATFARM_WORKER_PIN_REFRESH_TTL_SECONDS, default 12 hours) and
the tablet keeps a durable pending revocation. Sessions issued before this
release still carry 14 days, so this revision caps every live one.

Upgrade touches only rows in that exact state: session_origin 'PIN', not
revoked, and expiring more than 12 hours from now. Each gets expires_at =
now + 12 hours (naive UTC, like every stored timestamp). The server checks the
row's expires_at on every refresh and logout, so the row is authoritative even
though an old cookie's signed exp and Max-Age still say 14 days. Password
sessions, revoked rows and rows already inside 12 hours are never touched,
and a rerun changes nothing. The cap is the shipped default: a deployment that
configures a longer shift gets that length from the next rotation on.

Downgrade changes nothing. A shorter expiry is valid under every release, the
original expiries are not recorded, and lengthening them again would reopen
the hole this closes.
"""

from collections.abc import Sequence

from sqlalchemy import text

from alembic import op

revision: str = "c6e8a0b2d4f7"
down_revision: str | Sequence[str] | None = "b5d7f9a1c3e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Frozen literal (the shipped default): a migration never imports
    # application settings.
    op.execute(
        text(
            """
            UPDATE refresh_sessions
            SET expires_at = timezone('UTC', now()) + interval '12 hours'
            WHERE session_origin = 'PIN'
              AND revoked_at IS NULL
              AND expires_at > timezone('UTC', now()) + interval '12 hours'
            """
        )
    )


def downgrade() -> None:
    # Deliberately a no-op: see the module docstring.
    pass
