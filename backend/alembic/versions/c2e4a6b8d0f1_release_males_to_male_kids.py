"""a male purchase batch's pending day-45 release duty names MALE_KIDS

Revision ID: c2e4a6b8d0f1
Revises: b3d5f7a9c1e4
Create Date: 2026-12-05 00:00:00.000000+00:00

animals-01 / UI-057 (UI decision 7). The day-45 quarantine release moved
every bought goat to FOUNDATION, the pen of the 6-7-month purchased doelings,
so a batch of bought Bakrid males went in with them, onto the doeling ration,
and FOUNDATION's only manual exit was BREEDING. The release now moves a male
to MALE_KIDS and a female to FOUNDATION (services/tasks.py), and a male batch's
release duty is generated with the title key 'quarantine_release_males' and
the English text '... → release to MALE_KIDS' (models/helpers.py
quarantine_schedule). The owner's history override checks a pristine batch
protocol against exactly that schedule, so a pending duty must match it.

Upgrade (data only; no schema change): a PENDING, auto-generated BUCKET_MOVE
release duty of a batch whose sex is 'M', still exactly as the previous
release wrote it (title_key 'quarantine_release' and a title ending in
'Day 45: 10% zinc sulfate footbath → release to FOUNDATION'), takes the new
key, and its title's ending becomes '... → release to MALE_KIDS'. Whatever
prefix the title carries ('[Batch #12] ', or a legacy supplier prefix) is
kept. A completed or skipped duty is history and is left alone, as is every
female or sexless batch.

A release duty generated before b7c1d5e9f3a2 has no title key (that revision
added the column without a backfill) and title_args '{}', and the release
moves its batch by sex all the same (services.tasks recognises the release by
its shape, not its key). A PENDING one of a male batch with the exact old
ending therefore gets the MALE_KIDS ending too, so its English title (shown
as written by the client, and sent in the duty digest SMS) stops sending the
males to FOUNDATION. It stays keyless: without the batch_id/day/due_date
args the client's template could not render its batch prefix.

Males that a release already put in FOUNDATION are not moved: one may be a
planned breeding buck. docs/field-workflows.md lists them for the owner, who
moves each one by hand (FOUNDATION -> MALE_KIDS, or on to BREEDING).

Downgrade: the inverse, guarded the same way. A PENDING release duty with the
new key and the exact new ending returns to 'quarantine_release' and the
FOUNDATION text, since the older release moves every bought goat there and
checks a pristine protocol against that text; a keyless one with the exact
new ending returns to the FOUNDATION text, still keyless. Completed duties
keep the key and text of the release that actually ran (the older client
renders an unknown key from its English title, which names MALE_KIDS
truthfully).
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "c2e4a6b8d0f1"
down_revision: str | Sequence[str] | None = "b3d5f7a9c1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# Frozen literals: a migration never imports application constants.
FEMALE_KEY = "quarantine_release"
MALE_KEY = "quarantine_release_males"
STEP = "Day 45: 10% zinc sulfate footbath → "
FOUNDATION_ENDING = f"{STEP}release to FOUNDATION"
MALE_KIDS_ENDING = f"{STEP}release to MALE_KIDS"


def _switch(key_clause: str, set_key: str, from_ending: str, to_ending: str) -> str:
    # right(title, n) = ending is the exact-suffix guard; the prefix before it
    # (left(title, length(title) - n)) is kept byte for byte. The endings are
    # constants, so the statement renders identically online and offline.
    n = len(from_ending)
    return (
        f"UPDATE tasks SET {set_key}"
        f"title = left(title, length(title) - {n}) || '{to_ending}' "
        f"WHERE status = 'PENDING' AND category = 'BUCKET_MOVE' AND auto_generated "
        f"AND {key_clause} AND right(title, {n}) = '{from_ending}' "
        "AND purchase_batch_id IN (SELECT id FROM purchase_batches WHERE sex = 'M')"
    )


def _apply(what: str, sql: str) -> None:
    """Run one guarded data statement and log how many rows it changed
    (offline --sql rendering emits the statement unchanged)."""
    if op.get_context().as_sql:
        op.execute(sql)
        return
    result = op.get_bind().execute(sa.text(sql))
    logger.info(
        "animals-01: %s: %d row%s", what, result.rowcount, "" if result.rowcount == 1 else "s"
    )


def upgrade() -> None:
    _apply(
        "pending release duties of male batches name MALE_KIDS",
        _switch(
            f"title_key = '{FEMALE_KEY}'",
            f"title_key = '{MALE_KEY}', ",
            FOUNDATION_ENDING,
            MALE_KIDS_ENDING,
        ),
    )
    _apply(
        "keyless pending release duties of male batches name MALE_KIDS",
        _switch("title_key IS NULL", "", FOUNDATION_ENDING, MALE_KIDS_ENDING),
    )


def downgrade() -> None:
    _apply(
        "pending release duties of male batches back to the FOUNDATION text",
        _switch(
            f"title_key = '{MALE_KEY}'",
            f"title_key = '{FEMALE_KEY}', ",
            MALE_KIDS_ENDING,
            FOUNDATION_ENDING,
        ),
    )
    _apply(
        "keyless pending release duties of male batches back to the FOUNDATION text",
        _switch("title_key IS NULL", "", MALE_KIDS_ENDING, FOUNDATION_ENDING),
    )
