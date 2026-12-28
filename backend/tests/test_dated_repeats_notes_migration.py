"""dated-repeats-and-young-stock-guards: revision b9d1f3a5c7e2 (T60).

The Enterotoxaemia (ET), PPR and Goat Pox timing notes change only where a
row still holds health-07's seeded note, and go back only where the new note
stands; the deferral reason CHECKs widen to JUVENILE_SECOND_DOSE_SEASON and
narrow again on the way down (its rows deleted, the reason dropped from the
given-anyway reasons). seed.py carries the same notes, each at most 255
characters; the revision is on the restore floor and the migrations page.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import get_engine
from app.models import DeferralReason
from app.seed import VACCINE_TEMPLATES

BACKEND_DIR = Path(__file__).resolve().parent.parent
MIGRATION_FILE = "b9d1f3a5c7e2_dated_repeats_template_notes_and_season.py"
LATER_MIGRATION_FILE = "c9e1a3b5d7f0_vaccine_note_needle_rule.py"


def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("dated_repeats_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _later_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / LATER_MIGRATION_FILE
    spec = spec_from_file_location("needle_rule_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str, module: ModuleType | None = None) -> None:
    module = module or _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _apply_later_down(connection: Connection) -> None:
    """herd-vaccines-01-cadence: the database is at head, past this
    revision; step c9e1a3b5d7f0 down first, so the notes stand as this
    revision left them."""
    _apply(connection, "downgrade", _later_migration())


@asynccontextmanager
async def _rolled_back() -> AsyncIterator[AsyncConnection]:
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()


async def _note(connection: AsyncConnection, name: str) -> str | None:
    value = (
        await connection.execute(
            text("SELECT timing_note FROM vaccine_templates WHERE name = :name"), {"name": name}
        )
    ).scalar_one()
    return None if value is None else str(value)


def test_the_frozen_literals_are_the_seed_and_the_enum_and_the_revision_is_registered() -> None:
    """The new notes are the next revision's earlier notes (each at most 255
    characters: herd-vaccines-01-cadence's c9e1a3b5d7f0 rewrote them again,
    and the seed holds its notes; the whole chain is
    tests/test_herd_vaccines_01_migration.py); the widened reasons equal the
    enum; the revision chains on d4f6a8c0e2b5 and is on the restore floor and
    the migrations page."""
    module = _migration()
    later = _later_migration().NOTES
    for name, (_earlier, new) in module.NOTES.items():
        assert later[name][0] == new, name
        assert len(new) <= 255, (name, len(new))
    assert {name for name, *_values in VACCINE_TEMPLATES} >= set(module.NOTES)
    # quarantine-v2 re-baseline: revision e7a9c1d3f5b8 appends two reasons.
    assert tuple(reason.value for reason in DeferralReason) == (
        *module.DEFERRAL_REASONS,
        DeferralReason.QUARANTINE_DRENCH_SPACING.value,
        DeferralReason.RELEASED_TODAY.value,
    )
    assert DeferralReason.JUVENILE_SECOND_DOSE_SEASON.value == module.SEASON_REASON
    assert module.down_revision == "d4f6a8c0e2b5"
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert '"b9d1f3a5c7e2"' in floor
    docs = (BACKEND_DIR.parent / "docs" / "migrations.md").read_text(encoding="utf-8")
    assert "(`b9d1f3a5c7e2`)" in docs


async def test_the_notes_change_only_where_the_earlier_note_stands_both_ways() -> None:
    """T60: down then up again from the migrated database (the seeded
    notes): down restores health-07's notes; with the ET note edited by hand
    in between, up rewrites PPR and Goat Pox and leaves the edited ET note,
    and down again leaves it too."""
    module = _migration()
    async with _rolled_back() as connection:
        await connection.run_sync(_apply_later_down)
        for name, (_earlier, new) in module.NOTES.items():
            assert await _note(connection, name) == new
        await connection.run_sync(_apply, "downgrade")
        for name, (earlier, _new) in module.NOTES.items():
            assert await _note(connection, name) == earlier
        await connection.execute(
            text("UPDATE vaccine_templates SET timing_note = 'Owner note' WHERE name = :name"),
            {"name": "Enterotoxaemia (ET)"},
        )
        await connection.run_sync(_apply, "upgrade")
        assert await _note(connection, "Enterotoxaemia (ET)") == "Owner note"
        assert await _note(connection, "PPR") == module.NOTES["PPR"][1]
        assert await _note(connection, "Goat Pox") == module.NOTES["Goat Pox"][1]
        await connection.run_sync(_apply, "downgrade")
        assert await _note(connection, "Enterotoxaemia (ET)") == "Owner note"
        assert await _note(connection, "PPR") == module.NOTES["PPR"][0]


async def test_the_reason_check_widens_and_narrows() -> None:
    """The migrated CHECKs name the new reason; the downgrade narrows both
    and the upgrade widens them again."""
    async with _rolled_back() as connection:
        definition = str(
            (
                await connection.execute(
                    text(
                        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                        "WHERE conname = 'ck_vaccine_deferrals_reason'"
                    )
                )
            ).scalar_one()
        )
        assert "JUVENILE_SECOND_DOSE_SEASON" in definition
        await connection.run_sync(_apply, "downgrade")
        narrowed = str(
            (
                await connection.execute(
                    text(
                        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                        "WHERE conname = 'ck_vaccine_deferrals_reason'"
                    )
                )
            ).scalar_one()
        )
        assert "JUVENILE_SECOND_DOSE_SEASON" not in narrowed
        given = str(
            (
                await connection.execute(
                    text(
                        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                        "WHERE conname = 'ck_health_events_deferral_reasons'"
                    )
                )
            ).scalar_one()
        )
        assert "JUVENILE_SECOND_DOSE_SEASON" not in given
        await connection.run_sync(_apply, "upgrade")
        widened = str(
            (
                await connection.execute(
                    text(
                        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                        "WHERE conname = 'ck_health_events_deferral_reasons'"
                    )
                )
            ).scalar_one()
        )
        assert "JUVENILE_SECOND_DOSE_SEASON" in widened
