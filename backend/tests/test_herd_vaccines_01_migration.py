"""herd-vaccines-01-cadence: revision c9e1a3b5d7f0 (the needle rule in the
template notes, the HS triggers and a 500-character note column).

HV-B30: in a throwaway database the upgrade widens vaccine_templates
.timing_note to varchar(500) and rewrites only the notes still holding their
earlier seeded text (a note edited by hand stays, both ways); the downgrade
restores them and narrows the column, and refuses, changing nothing, while
a note is longer than 255 characters; offline (--sql) emits the statements.
HV-B30b: the chain of notes revisions (a7c9e1b3d5f8, b9d1f3a5c7e2, this one)
hands each name's note from one revision to the next, and the latest equals
seed.py and the model's length.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType

import asyncpg
from sqlalchemy import String

from app.models import TIMING_NOTE_MAX_LENGTH, VaccineTemplate
from app.seed import VACCINE_TEMPLATES

from .conftest import ADMIN_URL, BACKEND_DIR, TEST_DB, database_direct_url

REVISION = "c9e1a3b5d7f0"
PARENT = "b9d1f3a5c7e2"
CHAIN = (
    "a7c9e1b3d5f8_programme_tiers_and_template_values.py",
    "b9d1f3a5c7e2_dated_repeats_template_notes_and_season.py",
    "c9e1a3b5d7f0_vaccine_note_needle_rule.py",
)


def _module(file: str) -> ModuleType:
    spec = spec_from_file_location(
        file.removesuffix(".py"), BACKEND_DIR / "alembic" / "versions" / file
    )
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _migration() -> ModuleType:
    return _module(CHAIN[-1])


def test_the_revision_chains_on_the_head_and_is_registered() -> None:
    module = _migration()
    assert module.revision == REVISION
    assert module.down_revision == PARENT
    assert module.WIDE == TIMING_NOTE_MAX_LENGTH == 500
    assert module.NARROW == 255
    column_type = VaccineTemplate.__table__.c.timing_note.type
    assert isinstance(column_type, String) and column_type.length == TIMING_NOTE_MAX_LENGTH
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert floor.index(f'"{PARENT}"') < floor.index(f'"{REVISION}"')
    docs = (BACKEND_DIR.parent / "docs" / "migrations.md").read_text(encoding="utf-8")
    assert f"(`{REVISION}`)" in docs


def test_the_notes_chain_hands_each_note_to_the_next_revision_and_ends_at_the_seed() -> None:
    """HV-B30b (I11): for each name, a revision's earlier note is the
    previous revision's new one (the first seed's note when none rewrote
    it), and the latest new note is seed.py's, within the column."""
    seeded = {name: note for name, *_values, note in VACCINE_TEMPLATES}
    latest: dict[str, str] = {}
    for file in CHAIN:
        for name, (earlier, new) in _module(file).NOTES.items():
            if name in latest:
                assert earlier == latest[name], (file, name)
            latest[name] = new
    for name, note in latest.items():
        assert seeded[name] == note, name
        assert len(note) <= TIMING_NOTE_MAX_LENGTH, name
    # The pre-kidding note was never rewritten before: its earlier note is
    # the first seed's.
    assert _migration().NOTES["ET + TT pre-kidding"][0] == (
        "4–6 weeks before kidding; two doses 15 days apart; each pregnancy"
    )


def _throwaway() -> str:
    database = f"{TEST_DB}_hv01_mig"
    assert re.fullmatch(r"[A-Za-z0-9_]+", database)
    assert "_test" in database
    return database


async def _admin(sql: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


async def _alembic(database: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    url = database_direct_url(database).replace("postgresql://", "postgresql+asyncpg://", 1)
    env["GOATFARM_DATABASE_URL"] = url
    env["GOATFARM_MIGRATION_DATABASE_URL"] = url
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    return await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


async def _notes(connection: asyncpg.Connection) -> dict[str, str]:
    rows = await connection.fetch("SELECT name, timing_note FROM vaccine_templates")
    return {row["name"]: row["timing_note"] for row in rows}


async def _width(connection: asyncpg.Connection) -> int:
    value = await connection.fetchval(
        "SELECT character_maximum_length FROM information_schema.columns "
        "WHERE table_name = 'vaccine_templates' AND column_name = 'timing_note'"
    )
    return int(value)


async def test_the_notes_move_only_from_their_guarded_notes_and_the_downgrade_never_cuts() -> None:
    """HV-B30 (I14): (a) upgrade rewrites the seven guarded notes and widens
    the column; (b) a PPR note edited by hand stays both ways; downgrade
    restores the others and narrows the column; (c) with a note lengthened
    past 255 characters after the upgrade, the downgrade refuses and changes
    nothing; (d) offline --sql emits the statements."""
    module = _migration()
    database = _throwaway()
    await _admin(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    await _admin(f'CREATE DATABASE "{database}"')
    url = database_direct_url(database)
    try:
        result = await _alembic(database, "upgrade", PARENT)
        assert result.returncode == 0, result.stdout + result.stderr
        connection = await asyncpg.connect(url)
        try:
            for name, (earlier, _new) in module.NOTES.items():
                note = "Our vet's own PPR note" if name == "PPR" else earlier
                await connection.execute(
                    "INSERT INTO vaccine_templates (name, timing_note) VALUES ($1, $2)", name, note
                )
            assert await _width(connection) == 255
        finally:
            await connection.close()

        result = await _alembic(database, "upgrade", REVISION)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "rewrote 6 vaccine template note(s)" in result.stdout + result.stderr
        connection = await asyncpg.connect(url)
        try:
            notes = await _notes(connection)
            assert await _width(connection) == 500
            for name, (_earlier, new) in module.NOTES.items():
                if name == "PPR":
                    assert notes[name] == "Our vet's own PPR note"
                else:
                    assert notes[name] == new, name
        finally:
            await connection.close()

        result = await _alembic(database, "downgrade", PARENT)
        assert result.returncode == 0, result.stdout + result.stderr
        connection = await asyncpg.connect(url)
        try:
            notes = await _notes(connection)
            assert await _width(connection) == 255
            for name, (earlier, _new) in module.NOTES.items():
                expected = "Our vet's own PPR note" if name == "PPR" else earlier
                assert notes[name] == expected, name
        finally:
            await connection.close()

        result = await _alembic(database, "upgrade", REVISION)
        assert result.returncode == 0, result.stdout + result.stderr
        long_note = "A long owner note. " * 20
        assert len(long_note) > 255
        connection = await asyncpg.connect(url)
        try:
            await connection.execute(
                "UPDATE vaccine_templates SET timing_note = $1 WHERE name = 'Anthrax'", long_note
            )
            before = await _notes(connection)
        finally:
            await connection.close()
        refused = await _alembic(database, "downgrade", PARENT)
        assert refused.returncode != 0
        assert "downgrade refused" in refused.stdout + refused.stderr
        assert "Anthrax" in refused.stdout + refused.stderr
        connection = await asyncpg.connect(url)
        try:
            assert await _notes(connection) == before
            assert await _width(connection) == 500
            current = await connection.fetchval("SELECT version_num FROM alembic_version")
            assert current == REVISION
        finally:
            await connection.close()

        offline = await _alembic(database, "upgrade", f"{PARENT}:{REVISION}", "--sql")
        assert offline.returncode == 0, offline.stdout + offline.stderr
        assert "ALTER TABLE vaccine_templates ALTER COLUMN timing_note TYPE VARCHAR(500)" in (
            offline.stdout
        )
        assert "a new needle for every goat" in offline.stdout
        assert "rewrote" not in offline.stdout + offline.stderr
    finally:
        await _admin(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
