"""vaccine template notes: the needle rule, the HS triggers and a 500-character column

Revision ID: c9e1a3b5d7f0
Revises: b9d1f3a5c7e2
Create Date: 2026-12-26 00:00:00.000000+00:00

herd-vaccines-01-cadence (pa-23 part 1; the owner's research register of
18 December 2026, Q5, Q17, CAL-ET-HS, CAL-GOAT-POX). Every timing note of a
vaccine the crew gives names 'a new needle for every goat' (the IIL labels:
fresh sterile needles for every sheep and goat); the PPR and Goat Pox notes
the chilled diluent; the ET note the neck and the ET + TT vial; the HS note
the register's triggers (type B or E P. multocida confirmed in goats or sheep
in the five districts, the AHD's list or goat HS vaccination, cattle,
buffalo or sheep-flock contact, a farm post-mortem). Seeding is insert-only,
so an installed database gets the notes here (app/seed.py seeds the same
values on a new one).

Upgrade:

1. vaccine_templates.timing_note widens from varchar(255) to varchar(500)
   (TIMING_NOTE_MAX_LENGTH): the notes keep their clinical content with the
   needle rule. Widening a varchar is a catalog-only change in PostgreSQL;
   no API schema carries the length.
2. The seven notes change only where a row still holds its earlier seeded
   note (ET, PPR and Goat Pox: b9d1f3a5c7e2's; HS, Anthrax and Tetanus (TT):
   a7c9e1b3d5f8's; ET + TT pre-kidding: the first seed's): a note the owner
   edited stays as it is. Black Quarter, Johne's Disease and CCPP are not
   given on this farm (seed.NO_FARM_INJECTION) and FMD already names the
   rule, so their notes stay. The number of rows rewritten is logged.

Downgrade: the notes go back only where a row still holds the new note
(logged); then, if any note is still longer than 255 characters (one edited
by hand after the upgrade), the downgrade refuses with an error and changes
nothing (the run is one transaction), never truncating a note; else the
column narrows back to varchar(255). Offline (--sql) it emits the same
statements with no counts and no refusal check.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c9e1a3b5d7f0"
down_revision: str | Sequence[str] | None = "b9d1f3a5c7e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

LOG = "herd-vaccines-01-cadence"
TABLE = "vaccine_templates"
# Frozen literals: a migration never imports application constants
# (tests/test_herd_vaccines_01_migration.py ties them to the model and seed).
WIDE = 500
NARROW = 255

# name -> (earlier seeded timing note, new seeded timing note).
NOTES: dict[str, tuple[str, str]] = {
    "Enterotoxaemia (ET)": (
        "Kids at 2 months, booster 4 weeks later (kids of a doe with no ET before kidding: "
        "first week, 4 weeks later, again at 2 months). Meat males 3 months on, then every 4; "
        "females in the kid and foundation pens every 4. Herd round in May. 2 ml under the "
        "skin.",
        "Kids at 2 months, booster 4 weeks later (kids of a doe with no ET before kidding: "
        "first week, 4 weeks later, again at 2 months). Meat males 3 months on, then every 4; "
        "females in the kid and foundation pens every 4. Herd round in May. 2 ml under the "
        "skin of the neck, from the ET + TT vial; a new needle for every goat.",
    ),
    "PPR": (
        "Live vaccine. Kids at 4 months with Goat Pox (other side of the neck); again at 7 "
        "months if the first was under 6 months, never June-September. Adults every 3 years. "
        "1 ml under the skin; mix on site, on ice, use within 1 hour. Record every camp dose.",
        "Live vaccine. Kids at 4 months with Goat Pox (other side of the neck); again at 7 "
        "months if the first was under 6 months, never June-September. Adults every 3 years. "
        "1 ml under the skin; mix with its chilled diluent on site, keep on ice, use within 1 "
        "hour; a new needle for every goat. Record every camp dose.",
    ),
    "Goat Pox": (
        "Live vaccine (Uttarkashi strain). Kids at 4 months with PPR (other side of neck); "
        "again at 7 months if first dosed under 6 months, never June-September. Adults every "
        "3 years. 1 ml under the skin, on ice, within 1 hour. Never to a doe that may be in kid.",
        "Live vaccine (Uttarkashi strain). Kids at 4 months with PPR (other side of neck); "
        "again at 7 months if first dosed under 6 months, never June-September. Adults every "
        "3 years. 1 ml under the skin; mix with its chilled diluent on site, keep on ice, use "
        "within 1 hour; a new needle for every goat. Never to a doe that may be in kid.",
    ),
    "Haemorrhagic Septicaemia (HS)": (
        "Conditional, off unless enabled: cattle, buffalo or sheep-flock contact; the AHD's HS "
        "village list; HS confirmed by a lab in Nizamabad or a neighbouring district, or by a "
        "farm post-mortem. Then 4 months, booster 4 weeks, yearly in May.",
        "Conditional, off unless enabled: cattle, buffalo or sheep-flock contact; the farm's "
        "village on the AHD's HS list, or the AHD vaccinating goats against HS there; HS "
        "(P. multocida type B or E) lab-confirmed in goats or sheep in Nizamabad, Nirmal, "
        "Jagtial, Kamareddy or Nanded, or found at a post-mortem on the farm. Then 4 months, "
        "booster 4 weeks, yearly in May; a new needle for every goat.",
    ),
    "Anthrax": (
        "Conditional: only when the AHD vaccinates the village or mandal, or anthrax is "
        "confirmed within 5 km. AHD or vet only; 0.5 ml under the skin of the tail; never to a "
        "pregnant doe or within 3 weeks of slaughter; no antibiotics 7–10 days either side.",
        "Conditional: only when the AHD vaccinates the village or mandal, or anthrax is "
        "confirmed within 5 km. AHD or vet only; 0.5 ml under the skin of the tail; never to a "
        "pregnant doe or within 3 weeks of slaughter; no antibiotics 7–10 days either side; a "
        "new needle for every goat.",
    ),
    "Tetanus (TT)": (
        "Triggered: after a deep wound, surgery or a hard kidding, when the last tetanus dose "
        "(ET + TT counts) is over 6 months old.",
        "Triggered: after a deep wound, surgery or a hard kidding, when the last tetanus dose "
        "(ET + TT counts) is over 6 months old. A new needle for every goat.",
    ),
    "ET + TT pre-kidding": (
        "4–6 weeks before kidding; two doses 15 days apart; each pregnancy",
        "4–6 weeks before kidding; two doses 15 days apart; each pregnancy; a new needle for "
        "every goat",
    ),
}


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _offline() -> bool:
    return bool(op.get_context().as_sql)


def _rewrite_notes(*, upgrade: bool) -> None:
    """Each note moves only from the exact value it is guarded on; the rows
    moved are counted and logged (online only)."""
    moved = 0
    for name, (earlier, new) in NOTES.items():
        from_note, to_note = (earlier, new) if upgrade else (new, earlier)
        sql = (
            f"UPDATE {TABLE} SET timing_note = {_literal(to_note)} "
            f"WHERE name = {_literal(name)} AND timing_note = {_literal(from_note)}"
        )
        if _offline():
            op.execute(sql)
            continue
        moved += int(op.get_bind().execute(sa.text(sql)).rowcount or 0)
    if not _offline():
        logger.warning(
            "%s: %s rewrote %d vaccine template note(s); a note edited by hand stays as it is",
            LOG,
            "upgrade" if upgrade else "downgrade",
            moved,
        )


def upgrade() -> None:
    op.alter_column(
        TABLE,
        "timing_note",
        existing_type=sa.String(length=NARROW),
        type_=sa.String(length=WIDE),
        existing_nullable=True,
    )
    _rewrite_notes(upgrade=True)


def downgrade() -> None:
    _rewrite_notes(upgrade=False)
    if not _offline():
        longest = (
            op.get_bind()
            .execute(
                sa.text(
                    f"SELECT name, length(timing_note) FROM {TABLE} "
                    f"WHERE length(timing_note) > {NARROW} ORDER BY name"
                )
            )
            .all()
        )
        if longest:
            names = ", ".join(f"{name} ({length})" for name, length in longest)
            raise RuntimeError(
                f"{LOG}: downgrade refused: these vaccine template notes are longer than "
                f"{NARROW} characters and would not fit the older column: {names}. Shorten "
                "them by hand first; no note is truncated."
            )
    op.alter_column(
        TABLE,
        "timing_note",
        existing_type=sa.String(length=WIDE),
        type_=sa.String(length=NARROW),
        existing_nullable=True,
    )
