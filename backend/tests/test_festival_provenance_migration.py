"""Data revision b8d0f2a4c6e1: stored Bakrid lists learn the start month they
were derived for (planning-01).

A document's sales.festival_sale_months counts from its own start month. The
application reads a document stored before festival_months_anchor existed
narrowly (its own start month's chain, or the preset's 2026-08 chain), so a
list from "Use farm records" (anchored to the farm's month at that moment)
whose start month the owner moved later stays on the wrong months. The
revision tags such lists, and every other keyless calendar list, with the
candidate start month (2026-08 to 2026-12) whose whole Bakrid chain, cut to
the document's own horizon, the list is, when that cut holds at least 4
months and the document starts in 2026-08 or later. It leaves the owner's own
lists alone, the annual and lunisolar ones that look like the first two or
three Bakrids of some start month (Dasara) and the Hijri ones in a plan set
back before 2026-08 (Ramzan) included, and so empty lists, confirmed dates,
short or pruned lists and documents that carry the key; bumps the revision
only where the tag changes what the document means; reruns as a no-op; and
its downgrade removes the key from every row, because the previous release
forbids it.

The module-level tests run the revision inside one connection transaction
that is rolled back; the suite's per-test TRUNCATE cleans up.
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
from importlib.util import module_from_spec, spec_from_file_location
from itertools import pairwise
from types import ModuleType
from typing import Any

import httpx
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

from app.db import get_engine
from app.simulation.assumptions import SimulationAssumptions
from app.simulation.defaults import get_preset
from app.simulation.market import bakrid_festival_months
from tests.conftest import BACKEND_DIR, owner_with_farm

REVISION = "b8d0f2a4c6e1"
PARENT = "f6b8d0a2c4e9"
MIGRATION = BACKEND_DIR / "alembic" / "versions" / f"{REVISION}_festival_months_provenance.py"


def _load() -> ModuleType:
    spec = spec_from_file_location("festival_months_provenance", MIGRATION)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _migrate(connection: Connection, direction: str) -> None:
    migration = _load()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def test_the_revision_chains_onto_the_previous_head_and_is_restorable() -> None:
    script = ScriptDirectory(str(BACKEND_DIR / "alembic"))
    heads = script.get_heads()
    assert len(heads) == 1, heads
    assert REVISION in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    assert script.get_revision(REVISION).down_revision == PARENT
    restore_floor = BACKEND_DIR / "scripts" / "restore_floor.sh"
    listed = re.findall(r'^\s+"([0-9a-f]{12})"$', restore_floor.read_text(), flags=re.MULTILINE)
    start = listed.index(PARENT)
    assert listed[start : start + 2] == [PARENT, REVISION]
    allowed = subprocess.run(
        ["bash", str(restore_floor), REVISION], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


def test_the_frozen_calendar_is_the_applications_calendar_today() -> None:
    """The revision never imports app code; its frozen copy must still give
    every candidate start month the chain the application derives."""
    migration = _load()
    # The preset's 2026-08, then every month a calibration can have used
    # before this release.
    assert migration.CANDIDATE_ANCHORS == ("2026-08", "2026-09", "2026-10", "2026-11", "2026-12")
    assert min(migration.CANDIDATE_ANCHORS) == migration.EARLIEST_START
    assert migration.MIN_CHAIN_MONTHS == 4
    for anchor in migration.CANDIDATE_ANCHORS:
        assert migration.frozen_chain(anchor) == bakrid_festival_months(anchor, 240), anchor
        # May 2027, May 2028, Apr 2029, Apr 2030: 12, 11 and 12 months apart,
        # about 11 days earlier three years running. A lunisolar festival
        # never does (an intercalary month comes within every three years and
        # moves it about 19 days later), nor does one typed for the same
        # calendar month every year, so a match of MIN_CHAIN_MONTHS months is
        # never one of those.
        opening = migration.frozen_chain(anchor)[: migration.MIN_CHAIN_MONTHS]
        steps = [later - earlier for earlier, later in pairwise(opening)]
        assert steps == [12, 11, 12], anchor
    # The first Bakrid month alone tells the chains apart, so a list can
    # match at most one of them.
    firsts = [migration.frozen_chain(anchor)[0] for anchor in migration.CANDIDATE_ANCHORS]
    assert len(set(firsts)) == len(firsts)


def _document(start: str, months: Any, horizon: int = 120, **sales: Any) -> dict[str, Any]:
    """A document as a pre-planning-01 release stored it: no anchor key."""
    document = get_preset("osmanabadi").model_dump(mode="json")
    document["meta"]["start_year_month"] = start
    document["meta"]["horizon_months"] = horizon
    del document["sales"]["festival_months_anchor"]
    document["sales"]["festival_sale_months"] = months
    document["sales"].update(sales)
    return document


PRESET = bakrid_festival_months("2026-08", 120)
# "Use farm records" in November 2026: [7, 19, 30, ...] (May 2027, May 2028,
# Apr 2029, ...).
CALIBRATED = bakrid_festival_months("2026-11", 120)
# (name, document): what the upgrade must do with each is in EXPECTED.
CASES: dict[str, dict[str, Any]] = {
    # The Planner's default save: the preset's list under the farm's month.
    "preset_moved": _document("2026-11", PRESET),
    # The preset at its own start, pruned by the 5-year horizon.
    "preset_short": _document("2026-08", bakrid_festival_months("2026-08", 60), horizon=60),
    # "Use farm records" in November 2026, start moved to 2026-09 later:
    # the case the application cannot infer without the tag.
    "calibration_moved": _document("2026-09", CALIBRATED),
    # A calibration whose start month never moved.
    "calibration_kept": _document("2026-11", CALIBRATED),
    # The same under a 48-month horizon: [7, 19, 30, 42], four Bakrids.
    "calibration_moved_short": _document(
        "2026-09", bakrid_festival_months("2026-11", 48), horizon=48
    ),
    # Under a 36-month horizon only three: [7, 19, 30] is also the owner's own
    # Dasara 2026-2028 from a 2026-04 start (below), so it is left alone.
    "calibration_moved_three": _document(
        "2026-09", bakrid_festival_months("2026-11", 36), horizon=36
    ),
    # Dasara (20 Oct 2026, 9 Oct 2027, 27 Sep 2028) in a three-year plan
    # started in April 2026: exactly the 2026-11 chain cut to 36 months.
    "dasara_april": _document("2026-04", [7, 19, 30], horizon=36),
    # Ramzan (Eid al-Fitr) 2026-2030 in a five-year plan started in September
    # 2025: Mar 2026, Mar 2027, Feb 2028, Feb 2029 and Feb 2030 step like
    # Bakrid and are exactly the 2026-11 chain cut to 60 months.
    "ramzan_backdated": _document("2025-09", [7, 19, 30, 42, 54], horizon=60),
    # A calibration list whose start was set back before any release made a
    # list: left alone for the application to read (the owner's, named).
    "calibration_backdated": _document("2026-07", CALIBRATED),
    # A start month the engine cannot place (it orders after 2026-08 as
    # text): never tagged.
    "start_malformed": _document("2026-13", CALIBRATED),
    # Dasara from a 2026-08 start, three years running: Oct 2026, Oct 2027
    # and (late September) Sep 2028 step 12 then 11 months, like Bakrid, and
    # are exactly the 2027-03 chain cut to 36 months. 2027 is no candidate.
    "dasara_three": _document("2026-08", [3, 15, 26], horizon=36),
    # Pruned by a 60-month horizon after the move, then extended to 120
    # again: no longer the whole chain for its horizon, so the application's
    # own rule reads it (the owner's, with the calendar months named).
    "calibration_pruned": _document("2026-09", bakrid_festival_months("2026-11", 60)),
    # A 24-month calibration keeps two Bakrids, [7, 19]: also what an owner
    # types for one festival two years running, so it is left alone.
    "two_bakrids": _document("2026-09", bakrid_festival_months("2026-11", 24), horizon=24),
    # The owner's own lists, and the explicit "no festival months".
    "own_month": _document("2026-11", [3]),
    "own_months": _document("2026-11", [7, 20]),
    # Dasara two years running (Oct 2027, Oct 2028 from 2027-02) in a
    # two-year plan: exactly the 2026-09 chain cut to 24 months, but only two
    # months.
    "dasara_short": _document("2027-02", [9, 21], horizon=24),
    # A festival in October every year from 2027-01 (Oct 2027, 2028, 2029):
    # the preset's chain cut to 36 months is [10, 22, 33].
    "annual_three": _document("2027-01", [10, 22, 34], horizon=36),
    # The whole chain of a start month no release can have derived a list
    # for (before the repository began).
    "before_repository": _document("2026-11", bakrid_festival_months("2026-03", 120)),
    "duplicates": _document("2026-08", [*PRESET, PRESET[0]]),
    "fractional": _document("2026-08", [PRESET[0], PRESET[1] + 0.5, *PRESET[2:]]),
    "single_bakrid": _document("2026-11", [10]),
    "empty": _document("2026-11", []),
    "auto": _document("2026-11", None),
    "dates": _document("2026-08", PRESET, festival_date_overrides=["2027-05-17"]),
}
# A row written by this release keeps its key whatever its list says.
KEYED = copy.deepcopy(CASES["preset_moved"])
KEYED["sales"]["festival_months_anchor"] = None
CASES["keyed_null"] = KEYED
# name -> (anchor tagged by the upgrade or None, revision bumped)
EXPECTED: dict[str, tuple[str | None, bool]] = {
    "preset_moved": ("2026-08", False),
    "preset_short": ("2026-08", False),
    "calibration_moved": ("2026-11", True),
    "calibration_kept": ("2026-11", False),
    "calibration_moved_short": ("2026-11", True),
    "calibration_moved_three": (None, False),
    "dasara_april": (None, False),
    "ramzan_backdated": (None, False),
    "calibration_backdated": (None, False),
    "start_malformed": (None, False),
    "dasara_three": (None, False),
    "calibration_pruned": (None, False),
    "two_bakrids": (None, False),
    "own_month": (None, False),
    "own_months": (None, False),
    "dasara_short": (None, False),
    "annual_three": (None, False),
    "before_repository": (None, False),
    "duplicates": (None, False),
    "fractional": (None, False),
    "single_bakrid": (None, False),
    "empty": (None, False),
    "auto": (None, False),
    "dates": (None, False),
    "keyed_null": (None, False),
}
assert set(EXPECTED) == set(CASES)


def _rows(connection: Connection, table: str) -> dict[str, tuple[dict[str, Any], int]]:
    rows = connection.execute(text(f"SELECT name, assumptions::text, revision FROM {table}"))
    return {str(name): (json.loads(document), int(rev)) for name, document, rev in rows}


async def test_upgrade_tags_calendar_lists_and_downgrade_strips_the_key(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="festival-provenance@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            for name, document in CASES.items():
                for table, extra in (
                    ("simulation_scenarios", {}),
                    ("planner_plans", {"start": document["meta"]["start_year_month"]}),
                ):
                    columns = "farm_id, name, notes, assumptions, revision" + (
                        ", start_year_month, targets" if extra else ""
                    )
                    values = ":farm, :name, '', CAST(:doc AS jsonb), 3" + (
                        ", :start, '[]'::jsonb" if extra else ""
                    )
                    await connection.execute(
                        text(f"INSERT INTO {table} ({columns}) VALUES ({values})"),
                        {"farm": farm_id, "name": name, "doc": json.dumps(document), **extra},
                    )
            await connection.run_sync(_migrate, "upgrade")
            for table in ("simulation_scenarios", "planner_plans"):
                rows = await connection.run_sync(_rows, table)
                for name, (anchor, bumped) in EXPECTED.items():
                    stored, rev = rows[name]
                    expected_doc = copy.deepcopy(CASES[name])
                    if anchor is not None:
                        expected_doc["sales"]["festival_months_anchor"] = anchor
                    # Only the key moves; every other value stays as stored.
                    assert stored == expected_doc, (table, name)
                    assert rev == (4 if bumped else 3), (table, name)

            # What the application now reads from the tagged documents.
            rows = await connection.run_sync(_rows, "simulation_scenarios")
            read = {
                name: SimulationAssumptions.model_validate(rows[name][0]).sales
                for name in (
                    "calibration_moved",
                    "calibration_moved_short",
                    "preset_moved",
                    "own_months",
                    "two_bakrids",
                    "dasara_short",
                    "dasara_three",
                    "dasara_april",
                    "ramzan_backdated",
                )
            }
            assert read["calibration_moved"].festival_sale_months == bakrid_festival_months(
                "2026-09", 120
            )
            assert read["calibration_moved"].festival_months_anchor == "2026-09"
            # May 2027, May 2028, Apr 2029, Apr 2030 counted from 2026-09.
            assert read["calibration_moved_short"].festival_sale_months == [9, 21, 32, 44]
            assert read["preset_moved"].festival_sale_months == bakrid_festival_months(
                "2026-11", 120
            )
            for name, months in (
                ("own_months", [7, 20]),
                ("two_bakrids", [7, 19]),
                ("dasara_short", [9, 21]),
                ("dasara_three", [3, 15, 26]),
                ("dasara_april", [7, 19, 30]),
                ("ramzan_backdated", [7, 19, 30, 42, 54]),
            ):
                assert read[name].festival_sale_months == months, name
                assert read[name].festival_months_anchor is None, name

            # A rerun changes nothing.
            before = await connection.run_sync(_rows, "planner_plans")
            await connection.run_sync(_migrate, "upgrade")
            assert await connection.run_sync(_rows, "planner_plans") == before

            # The downgrade strips the key from every row, the rows this
            # release wrote (keyed_null) included; nothing else moves.
            await connection.run_sync(_migrate, "downgrade")
            for table in ("simulation_scenarios", "planner_plans"):
                rows = await connection.run_sync(_rows, table)
                for name, document in CASES.items():
                    stripped = copy.deepcopy(document)
                    stripped["sales"].pop("festival_months_anchor", None)
                    stored, rev = rows[name]
                    assert stored == stripped, (table, name)
                    assert "festival_months_anchor" not in stored["sales"], (table, name)
                    assert rev == (4 if EXPECTED[name][1] else 3), (table, name)
        finally:
            await transaction.rollback()


def test_the_revision_renders_offline() -> None:
    """``alembic upgrade --sql`` over just this revision emits the guarded
    statements for both tables, both ways, without a database."""
    env = os.environ.copy()
    for direction, arguments, needle in (
        ("upgrade", [f"{PARENT}:{REVISION}"], "jsonb_set(t.assumptions"),
        ("downgrade", [f"{REVISION}:{PARENT}"], "#- '{sales,festival_months_anchor}'"),
    ):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", direction, "--sql", *arguments],
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        for table in ("simulation_scenarios", "planner_plans"):
            assert f"UPDATE {table}" in result.stdout, (direction, table)
        assert needle in result.stdout, direction
