"""re-derive the seeded per-bucket rations on a dry-matter basis

Revision ID: a2d4f6b8c0e1
Revises: ff6a7b8c9d01
Create Date: 2026-11-24 00:00:00.000000+00:00

The seeded bucket_definitions.daily_kg_per_head rates were set as kg of the
wet, as-fed TMR (30-45% fresh Super Napier, so only 60-70% dry matter), and
delivered just 2.2-2.8% of body weight as dry matter. They are now sized on
dry matter: reference body weight x dry-matter intake % / the primary
recipe's dry-matter fraction (app.models.feed_rules), for example BREEDING
30 kg x 3.0% / 0.6015 = 1.50 kg. seed_reference_data inserts ON CONFLICT DO
NOTHING by design, so every already-seeded database needs this explicit data
migration.

Each UPDATE is guarded on the row still holding the old seeded value, so a
deliberately hand-tuned global rate is never overwritten. Farm
bucket_feed_settings overrides are not touched here, and feeding_records are
not backfilled: they record what was actually fed. The downgrade restores
the old values under the inverse guard (only rows still at the new value).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a2d4f6b8c0e1"
down_revision: str | Sequence[str] | None = "ff6a7b8c9d01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (bucket code, old as-fed seeded kg, new dry-matter-derived kg). Frozen
# literals: a migration never imports application constants.
_RATIONS: tuple[tuple[str, str, str], ...] = (
    ("QUARANTINE", "1.1", "1.25"),
    ("FOUNDATION", "1.2", "1.05"),
    ("BREEDING", "1.2", "1.5"),
    ("PREGNANCY_EARLY", "1.2", "1.6"),
    ("PREGNANCY_LATE", "1.4", "1.8"),
    ("DELIVERY", "1.5", "1.85"),
    ("RECOVERY", "1.5", "1.9"),
    ("RESTING", "1.2", "1.5"),
    ("MALE_KIDS", "1.0", "0.85"),
    ("FEMALE_KIDS", "1.0", "0.75"),
)

_GUARDED_UPDATE = sa.text(
    "UPDATE bucket_definitions SET daily_kg_per_head = CAST(:target AS numeric) "
    "WHERE code = :code AND daily_kg_per_head = CAST(:expected AS numeric)"
)


def upgrade() -> None:
    for code, old_kg, new_kg in _RATIONS:
        op.execute(_GUARDED_UPDATE.bindparams(code=code, expected=old_kg, target=new_kg))


def downgrade() -> None:
    for code, old_kg, new_kg in _RATIONS:
        op.execute(_GUARDED_UPDATE.bindparams(code=code, expected=new_kg, target=old_kg))
