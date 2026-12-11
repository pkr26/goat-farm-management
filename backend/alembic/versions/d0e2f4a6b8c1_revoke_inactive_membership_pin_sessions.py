"""revoke the tablet (PIN) sessions of memberships deactivated before this release

Revision ID: d0e2f4a6b8c1
Revises: c6e8a0b2d4f7
Create Date: 2026-12-11 00:00:00.000000+00:00

security-13 (be-team-owner-7). Deactivating a farm membership used to flip
is_active only. Its PIN refresh families stayed unrevoked: refresh and every
request refuse them while the membership is inactive, but a reactivation
(say the day after a shed tablet was stolen, PIN unchanged) signed that
tablet straight back in under the worker's name. The API now revokes a
membership's PIN families when it is deactivated. A membership deactivated
before this release still holds them, so this revision revokes exactly those.

Upgrade touches only rows in that precise state: session_origin 'PIN', not
yet revoked, whose (farm_id, membership_id) membership is inactive. Each gets
revoked_at = now (naive UTC, like every stored timestamp). Consumed rows of
such a family are revoked too, as the API's own helper does, so a replay is
refused as revoked. Password rows, PIN rows of active memberships and rows
already revoked are never touched, and a rerun changes nothing. The worker
signs in again with the same PIN after a reactivation.

Downgrade changes nothing. A revoked session is valid under every release,
which rows this revision revoked is not recorded, and un-revoking them would
reopen the hole this closes (the security-07 revision c6e8a0b2d4f7 takes the
same stance).
"""

from collections.abc import Sequence

from sqlalchemy import text

from alembic import op

revision: str = "d0e2f4a6b8c1"
down_revision: str | Sequence[str] | None = "c6e8a0b2d4f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        text(
            """
            UPDATE refresh_sessions AS rs
            SET revoked_at = timezone('UTC', now())
            FROM farm_memberships AS fm
            WHERE rs.session_origin = 'PIN'
              AND rs.revoked_at IS NULL
              AND rs.farm_id = fm.farm_id
              AND rs.membership_id = fm.id
              AND fm.is_active = false
            """
        )
    )


def downgrade() -> None:
    # Deliberately a no-op: see the module docstring.
    pass
