"""pregnancies from off-farm or unrecorded services (estimated service dates)

Revision ID: b3d5f7a9c1e4
Revises: e9c1a3b5d7f2
Create Date: 2026-11-30 00:00:00.000000+00:00

breeding-01 (be-breeding-kidding-1, domain-osmanabadi-telangana-4). A doe
bought already in kid, or covered by the seller's or a neighbour's buck,
could not be recorded pregnant: every breeding record had to be a NATURAL
service by one of the farm's own bucks dated on or after her purchase. The
application now records such a pregnancy directly as CONFIRMED_PREGNANT from
an estimated service date (POST /api/breeding/unrecorded-service).

Upgrade (schema only; every existing row is an ordinary herd service, which
the column defaults describe, so nothing is backfilled):

1. breeding_records.service_origin VARCHAR(10) NOT NULL DEFAULT 'HERD',
   CHECK IN ('HERD', 'EXTERNAL'): who served her. EXTERNAL is the seller's
   or a neighbour's buck, never a herd animal.
2. breeding_records.service_date_estimated BOOLEAN NOT NULL DEFAULT false:
   the breeding_date is an estimate, not an observed service.
3. breeding_records.external_sire_note VARCHAR(120) and
   external_sire_breed VARCHAR(80): what is known about an off-farm buck.
4. ck_breeding_records_sire_identity is replaced: an EXTERNAL row is a
   NATURAL service with no herd buck and no semen buck, and only an EXTERNAL
   row may carry the off-farm sire note or breed. A HERD row keeps the old
   rule exactly.
5. ck_breeding_records_estimated_origin: an EXTERNAL row's date is always an
   estimate.
6. ck_breeding_records_estimated_outcome: an estimated row starts confirmed,
   so it is only ever CONFIRMED_PREGNANT or, after a loss, ABORTED (never a
   PENDING service waiting for a scan, a FAILED scan or an UNASSESSED close).

Downgrade fails closed while any EXTERNAL or estimated row exists: the older
release would read them as ordinary herd services (a NATURAL service with no
buck breaks its sire rule outright, and an estimated date would enter its
conception KPIs, cull streak and purchase-date chronology). Close or remove
them first. Otherwise the CHECKs and columns are dropped and the old sire
rule restored.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b3d5f7a9c1e4"
down_revision: str | Sequence[str] | None = "e9c1a3b5d7f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen literals: a migration never imports application constants.
LEGACY_SIRE_IDENTITY = (
    "(method <> 'NATURAL' OR (buck_id IS NOT NULL AND semen_sire_name IS NULL)) "
    "AND (semen_sire_name IS NULL OR method IN ('AI', 'AI_SEXED'))"
)
SIRE_IDENTITY = (
    "(service_origin = 'EXTERNAL' AND method = 'NATURAL' AND buck_id IS NULL "
    "AND semen_sire_name IS NULL) OR "
    "(service_origin = 'HERD' AND external_sire_note IS NULL "
    "AND external_sire_breed IS NULL "
    "AND (method <> 'NATURAL' OR (buck_id IS NOT NULL AND semen_sire_name IS NULL)) "
    "AND (semen_sire_name IS NULL OR method IN ('AI', 'AI_SEXED')))"
)


def upgrade() -> None:
    op.add_column(
        "breeding_records",
        sa.Column(
            "service_origin",
            sa.String(length=10),
            nullable=False,
            server_default=sa.text("'HERD'"),
        ),
    )
    op.add_column(
        "breeding_records",
        sa.Column(
            "service_date_estimated",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "breeding_records",
        sa.Column("external_sire_note", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "breeding_records",
        sa.Column("external_sire_breed", sa.String(length=80), nullable=True),
    )
    op.create_check_constraint(
        "ck_breeding_records_service_origin",
        "breeding_records",
        "service_origin IN ('HERD', 'EXTERNAL')",
    )
    op.drop_constraint("ck_breeding_records_sire_identity", "breeding_records", type_="check")
    op.create_check_constraint(
        "ck_breeding_records_sire_identity", "breeding_records", SIRE_IDENTITY
    )
    op.create_check_constraint(
        "ck_breeding_records_estimated_origin",
        "breeding_records",
        "service_origin = 'HERD' OR service_date_estimated IS TRUE",
    )
    op.create_check_constraint(
        "ck_breeding_records_estimated_outcome",
        "breeding_records",
        "service_date_estimated IS FALSE OR outcome IN ('CONFIRMED_PREGNANT', 'ABORTED')",
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM breeding_records
                WHERE service_origin <> 'HERD' OR service_date_estimated
            ) THEN
                RAISE EXCEPTION 'breeding_records holds pregnancies from off-farm or '
                    'unrecorded services (estimated service dates), which the older '
                    'release would read as ordinary herd services; close or remove '
                    'them before downgrading';
            END IF;
        END $$
        """
    )
    op.drop_constraint("ck_breeding_records_estimated_outcome", "breeding_records", type_="check")
    op.drop_constraint("ck_breeding_records_estimated_origin", "breeding_records", type_="check")
    op.drop_constraint("ck_breeding_records_sire_identity", "breeding_records", type_="check")
    op.create_check_constraint(
        "ck_breeding_records_sire_identity", "breeding_records", LEGACY_SIRE_IDENTITY
    )
    op.drop_constraint("ck_breeding_records_service_origin", "breeding_records", type_="check")
    op.drop_column("breeding_records", "external_sire_breed")
    op.drop_column("breeding_records", "external_sire_note")
    op.drop_column("breeding_records", "service_date_estimated")
    op.drop_column("breeding_records", "service_origin")
