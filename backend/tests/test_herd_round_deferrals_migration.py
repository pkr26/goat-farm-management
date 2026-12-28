"""herd-round-deferrals-and-spacing: revision d4f6a8c0e2b5 (test matrix M1-M7).

vaccine_fitness_marks and vaccine_deferrals with their CHECKs, keys,
append-only and contract triggers and the actor attribution; the
given-anyway reasons on health_events; the exclusion kinds; the downgrade
that logs what it drops; the restore floor and the migrations page.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import get_engine
from app.models import DeferralReason, ExclusionKind, FitnessSign
from app.services import vaccine_deferrals as rule

from .conftest import owner_with_farm, register
from .medicine_register_helpers import make_goat
from .test_breeding_unrecorded_service import buy_batch
from .type_helpers import json_int

BACKEND_DIR = Path(__file__).resolve().parent.parent
MIGRATION_FILE = "d4f6a8c0e2b5_vaccine_deferrals_and_fitness_marks.py"


def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("herd_round_deferrals_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def test_the_frozen_literals_are_the_enums_and_the_revision_is_registered() -> None:
    """Approved test matrix scenario.

    matrix: HRDS-M5
    """
    module = _migration()
    # dated-repeats-and-young-stock-guards re-baseline: revision b9d1f3a5c7e2
    # widened the reasons by JUVENILE_SECOND_DOSE_SEASON (the owed second
    # dose's June-September block); this revision's frozen list is the rest.
    # quarantine-v2 re-baseline: revision e7a9c1d3f5b8 widened them again by
    # QUARANTINE_DRENCH_SPACING and RELEASED_TODAY.
    assert tuple(reason.value for reason in DeferralReason) == (
        *module.DEFERRAL_REASONS,
        DeferralReason.JUVENILE_SECOND_DOSE_SEASON.value,
        DeferralReason.QUARANTINE_DRENCH_SPACING.value,
        DeferralReason.RELEASED_TODAY.value,
    )
    assert tuple(sign.value for sign in FitnessSign) == module.FITNESS_SIGNS
    assert tuple(kind.value for kind in ExclusionKind) == module.EXCLUSION_KINDS
    assert float(module.FEVER_THRESHOLD_C) == rule.FEVER_THRESHOLD_C
    assert module.down_revision == "a1c3e5f7b9d2"
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert '"d4f6a8c0e2b5"' in floor
    docs = (BACKEND_DIR.parent / "docs" / "migrations.md").read_text(encoding="utf-8")
    assert "(`d4f6a8c0e2b5`)" in docs


@dataclass
class World:
    farm_id: int
    owner_id: int
    other_user_id: int
    goat: int
    goat_2: int
    batch_animal: int
    other_batch_animal: int
    round_task: int
    deworm_round_task: int
    batch_task: int
    own_task: int


async def _scalar(connection: AsyncConnection, sql: str, **params: object) -> object:
    return (await connection.execute(text(sql), params)).scalar_one()


async def _task(
    connection: AsyncConnection,
    farm_id: int,
    category: str,
    *,
    animal_id: int | None = None,
    batch_id: int | None = None,
) -> int:
    return json_int(
        await _scalar(
            connection,
            "INSERT INTO tasks (farm_id, title, due_date, category, status, title_args, "
            "auto_generated, animal_id, purchase_batch_id) VALUES (:farm, 'T', :day, :category, "
            "'PENDING', '{}'::jsonb, true, :animal, :batch) RETURNING id",
            farm=farm_id,
            day=date(2027, 3, 1),
            category=category,
            animal=animal_id,
            batch=batch_id,
        )
    )


async def _round(
    connection: AsyncConnection, farm_id: int, task_id: int, components: str, animals: list[int]
) -> None:
    await connection.execute(
        text(
            "INSERT INTO health_rounds (farm_id, task_id, required_components) "
            "VALUES (:farm, :task, CAST(:components AS jsonb))"
        ),
        {"farm": farm_id, "task": task_id, "components": components},
    )
    for animal in animals:
        await connection.execute(
            text(
                "INSERT INTO health_round_targets (farm_id, task_id, animal_id) "
                "VALUES (:farm, :task, :animal)"
            ),
            {"farm": farm_id, "task": task_id, "animal": animal},
        )


async def _world(client: httpx.AsyncClient, connection: AsyncConnection) -> World:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    stranger = await register(client, "stranger@farm.in")
    me = (await client.get("/api/auth/me", headers=owner)).json()
    other = (await client.get("/api/auth/me", headers=stranger)).json()
    goat = json_int((await make_goat(client, owner, "MIG-1"))["id"])
    goat_2 = json_int((await make_goat(client, owner, "MIG-2"))["id"])
    batch_id, batch_animals = await buy_batch(client, owner, date(2026, 12, 1))
    _other_batch, other_animals = await buy_batch(client, owner, date(2026, 12, 2))
    round_task = await _task(connection, farm_id, "VACCINE")
    await _round(connection, farm_id, round_task, '["FMD", "PPR"]', [goat])
    deworm = await _task(connection, farm_id, "DEWORMING")
    await _round(connection, farm_id, deworm, '["Deworming"]', [goat])
    batch_task = await _task(connection, farm_id, "VACCINE", batch_id=batch_id)
    own_task = await _task(connection, farm_id, "VACCINE", animal_id=goat)
    return World(
        farm_id=farm_id,
        owner_id=json_int(me["id"]),
        other_user_id=json_int(other["id"]),
        goat=goat,
        goat_2=goat_2,
        batch_animal=batch_animals[0],
        other_batch_animal=other_animals[0],
        round_task=round_task,
        deworm_round_task=deworm,
        batch_task=batch_task,
        own_task=own_task,
    )


@asynccontextmanager
async def _rolled_back() -> AsyncIterator[AsyncConnection]:
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()


async def _refused(
    connection: AsyncConnection, sql: str, needle: str | tuple[str, ...], **params: object
) -> None:
    savepoint = await connection.begin_nested()
    with pytest.raises(DBAPIError) as caught:
        await connection.execute(text(sql), params)
    await savepoint.rollback()
    needles = (needle,) if isinstance(needle, str) else needle
    assert any(item in str(caught.value) for item in needles), str(caught.value)


MARK = (
    "INSERT INTO vaccine_fitness_marks (farm_id, task_id, animal_id, marked_on, signs, "
    "temperature_c, note, recorded_by_id) VALUES (:farm, :task, :animal, :day, "
    "CAST(:signs AS jsonb), :temperature, :note, :user) RETURNING id"
)
ROW = (
    "INSERT INTO vaccine_deferrals (farm_id, task_id, round_task_id, animal_id, programme, "
    "reason, deferred_on, give_from, detail) VALUES (:farm, :task, :round, :animal, "
    ":programme, :reason, :day, :give, CAST(:detail AS jsonb)) RETURNING id"
)


def _mark(world: World, **changes: object) -> dict[str, object]:
    values: dict[str, object] = {
        "farm": world.farm_id,
        "task": world.round_task,
        "animal": world.goat,
        "day": date(2027, 3, 1),
        "signs": '["FEVER"]',
        "temperature": 40.3,
        "note": None,
        "user": world.owner_id,
    }
    values.update(changes)
    return values


def _row(world: World, **changes: object) -> dict[str, object]:
    values: dict[str, object] = {
        "farm": world.farm_id,
        "task": world.round_task,
        "round": world.round_task,
        "animal": world.goat,
        "programme": "FMD",
        "reason": "QUIET_PERIOD",
        "day": date(2027, 3, 1),
        "give": date(2027, 3, 24),
        "detail": "{}",
    }
    values.update(changes)
    return values


async def test_m1_valid_rows_are_stored_and_each_check_refuses_its_violation(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-M1
    """
    async with _rolled_back() as connection:
        world = await _world(client, connection)
        # dated-repeats-and-young-stock-guards re-baseline: a thirteenth reason
        # (JUVENILE_SECOND_DOSE_SEASON, an owed list's row) gets its own round.
        owed_round = await _task(connection, world.farm_id, "VACCINE")
        await _round(connection, world.farm_id, owed_round, '["PPR"]', [world.goat])
        # quarantine-v2 re-baseline: two more reasons (QUARANTINE_DRENCH_SPACING,
        # RELEASED_TODAY), each a row of its own round.
        later_round = await _task(connection, world.farm_id, "VACCINE")
        await _round(connection, world.farm_id, later_round, '["PPR", "FMD"]', [world.goat])
        units = [
            (world.round_task, world.round_task, world.goat, "FMD"),
            (world.round_task, world.round_task, world.goat, "PPR"),
            *(
                (world.batch_task, None, world.batch_animal, programme)
                for programme in (
                    "PPR",
                    "Goat Pox",
                    "FMD",
                    "Enterotoxaemia (ET)",
                    "Tetanus (TT)",
                    "Anthrax",
                    "CCPP",
                    "Black Quarter",
                    "Johne's Disease",
                    "Haemorrhagic Septicaemia (HS)",
                )
            ),
            (owed_round, owed_round, world.goat, "PPR"),
            (later_round, later_round, world.goat, "PPR"),
            (later_round, later_round, world.goat, "FMD"),
        ]
        for (task, round_task, animal, programme), reason in zip(
            units, DeferralReason, strict=True
        ):
            await connection.execute(
                text(ROW),
                _row(
                    world,
                    task=task,
                    round=round_task,
                    animal=animal,
                    programme=programme,
                    reason=reason.value,
                    give=None if reason == DeferralReason.DISEASE_HOLD else date(2027, 3, 24),
                ),
            )
        await connection.execute(text(MARK), _mark(world))
        await connection.execute(
            text(MARK), _mark(world, signs='["FAMACHA_4_5", "BCS_UNDER_2"]', temperature=None)
        )
        for values, needle in (
            # The contract trigger runs before the CHECK: either refuses it.
            (
                _row(
                    world,
                    task=world.batch_task,
                    round=None,
                    animal=world.batch_animal,
                    programme=" ",
                ),
                ("ck_vaccine_deferrals_programme", "a vaccine deferral names"),
            ),
            (_row(world, reason="SOMETHING"), "ck_vaccine_deferrals_reason"),
            (_row(world, give=date(2027, 3, 1)), "ck_vaccine_deferrals_give_from"),
            (_row(world, detail="[]"), "ck_vaccine_deferrals_detail"),
            (_row(world), "uq_vaccine_deferrals_unit"),
        ):
            await _refused(connection, ROW, needle, **values)
        for values, needle in (
            (_mark(world, signs="[]", temperature=None), "ck_vaccine_fitness_marks_signs"),
            (_mark(world, signs='["COUGH"]', temperature=None), "ck_vaccine_fitness_marks_signs"),
            (_mark(world, signs='{"FEVER": 1}', temperature=None), "ck_vaccine_fitness_marks"),
            (_mark(world, temperature=46.0), "ck_vaccine_fitness_marks_temperature"),
            (_mark(world, signs='["ILL"]', temperature=40.5), "ck_vaccine_fitness_marks_fever"),
            (_mark(world, temperature=39.0), "ck_vaccine_fitness_marks_fever"),
            (_mark(world, note="  "), "ck_vaccine_fitness_marks_note"),
        ):
            await _refused(connection, MARK, needle, **values)
        await _refused(
            connection,
            "INSERT INTO vaccine_fitness_marks (farm_id, animal_id, marked_on, signs, "
            "recorded_by_id, voided_at) VALUES (:farm, :animal, :day, '[\"ILL\"]'::jsonb, :user, "
            "now())",
            "ck_vaccine_fitness_marks_void_state",
            farm=world.farm_id,
            animal=world.goat,
            day=date(2027, 3, 1),
            user=world.owner_id,
        )


async def test_m2_rows_and_marks_are_append_only_and_leave_with_their_parent(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-M2
    """
    async with _rolled_back() as connection:
        world = await _world(client, connection)
        row = await _scalar(connection, ROW, **_row(world))
        mark = await _scalar(connection, MARK, **_mark(world))
        loose = await _scalar(connection, MARK, **_mark(world, task=None, animal=world.goat_2))
        for sql in (
            "UPDATE vaccine_deferrals SET give_from = give_from + 1 WHERE id = :id",
            "DELETE FROM vaccine_deferrals WHERE id = :id",
        ):
            await _refused(connection, sql, "vaccine_deferrals is append-only", id=row)
        for sql in (
            "UPDATE vaccine_fitness_marks SET marked_on = marked_on - 1 WHERE id = :id",
            "DELETE FROM vaccine_fitness_marks WHERE id = :id",
        ):
            await _refused(connection, sql, "vaccine_fitness_marks is append-only", id=mark)
        void = (
            "UPDATE vaccine_fitness_marks SET voided_at = now(), voided_by_id = :user, "
            "void_reason = :reason WHERE id = :id"
        )
        await connection.execute(
            text(void), {"user": world.owner_id, "reason": "Wrong goat", "id": mark}
        )
        await _refused(
            connection,
            void,
            "append-only",
            user=world.owner_id,
            reason="Again",
            id=mark,
        )
        # The duty's delete takes its rows and marks; a task-less mark goes
        # with its goat.
        await connection.execute(text("DELETE FROM tasks WHERE id = :id"), {"id": world.round_task})
        assert (
            await _scalar(
                connection, "SELECT count(*) FROM vaccine_deferrals WHERE id = :id", id=row
            )
        ) == 0
        assert (
            await _scalar(
                connection, "SELECT count(*) FROM vaccine_fitness_marks WHERE id = :id", id=mark
            )
        ) == 0
        # (No route deletes an animal; here its pen history goes first.)
        await connection.execute(
            text("DELETE FROM bucket_moves WHERE animal_id = :id"), {"id": world.goat_2}
        )
        await connection.execute(text("DELETE FROM animals WHERE id = :id"), {"id": world.goat_2})
        assert (
            await _scalar(
                connection, "SELECT count(*) FROM vaccine_fitness_marks WHERE id = :id", id=loose
            )
        ) == 0


async def test_m3_the_contract_triggers_keep_rows_and_marks_on_their_lists(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-M3
    """
    async with _rolled_back() as connection:
        world = await _world(client, connection)
        needle = "a vaccine deferral names"
        for values in (
            _row(world, programme="Goat Pox"),
            _row(
                world,
                task=world.deworm_round_task,
                round=world.deworm_round_task,
                programme="Deworming",
            ),
            _row(
                world,
                task=world.batch_task,
                round=None,
                animal=world.other_batch_animal,
                programme="PPR",
            ),
            _row(
                world,
                task=world.batch_task,
                round=None,
                animal=world.batch_animal,
                programme="Deworming",
            ),
            _row(world, round=None),
        ):
            await _refused(connection, ROW, needle, **values)
        await _refused(
            connection, ROW, "fk_vaccine_deferrals_round_target", **_row(world, animal=world.goat_2)
        )
        for values, message in (
            (_mark(world, animal=world.goat_2), "a fitness mark names its duty"),
            (_mark(world, task=world.deworm_round_task), "a fitness mark names a vaccine duty"),
            (
                _mark(world, task=world.batch_task, animal=world.other_batch_animal),
                "a fitness mark names its duty",
            ),
            (
                _mark(world, task=world.own_task, animal=world.goat_2),
                "a fitness mark names its duty",
            ),
            (_mark(world, user=world.other_user_id), "has no current or retained affiliation"),
        ):
            await _refused(connection, MARK, message, **values)


async def test_m4_the_given_anyway_reasons(client: httpx.AsyncClient) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-M4
    """
    async with _rolled_back() as connection:
        world = await _world(client, connection)
        insert = (
            "INSERT INTO health_events (farm_id, animal_id, purchase_batch_id, date, type, "
            "suspected_scheduled_disease, deferral_reasons) VALUES (:farm, :animal, :batch, :day, "
            ":type, false, CAST(:reasons AS jsonb)) RETURNING deferral_reasons"
        )
        default = await _scalar(
            connection,
            "INSERT INTO health_events (farm_id, animal_id, date, type, "
            "suspected_scheduled_disease) VALUES (:farm, :animal, :day, 'VACCINE', false) "
            "RETURNING deferral_reasons",
            farm=world.farm_id,
            animal=world.goat,
            day=date(2027, 3, 1),
        )
        assert default == []
        given = await _scalar(
            connection,
            insert,
            farm=world.farm_id,
            animal=world.goat,
            batch=None,
            day=date(2027, 3, 1),
            type="VACCINE",
            reasons='["QUIET_PERIOD"]',
        )
        assert given == ["QUIET_PERIOD"]
        batch_id = await _scalar(
            connection,
            "SELECT purchase_batch_id FROM animals WHERE id = :id",
            id=world.batch_animal,
        )
        for values in (
            {"animal": world.goat, "batch": None, "type": "VACCINE", "reasons": '["WHATEVER"]'},
            {"animal": world.goat, "batch": None, "type": "DEWORMING", "reasons": '["FITNESS"]'},
            {"animal": None, "batch": batch_id, "type": "VACCINE", "reasons": '["FITNESS"]'},
        ):
            await _refused(
                connection,
                insert,
                "ck_health_events_deferral_reasons",
                farm=world.farm_id,
                day=date(2027, 3, 1),
                **values,
            )


async def test_m5_m6_the_round_trip_logs_its_losses_and_the_exclusion_kinds(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-M5, HRDS-M6
    """
    caplog.set_level(logging.INFO, logger="alembic.runtime.migration")
    async with _rolled_back() as connection:
        world = await _world(client, connection)
        await connection.execute(text(ROW), _row(world))
        mark = await _scalar(connection, MARK, **_mark(world))
        await connection.execute(
            text(
                "UPDATE vaccine_fitness_marks SET voided_at = now(), voided_by_id = :user, "
                "void_reason = 'Wrong goat' WHERE id = :id"
            ),
            {"user": world.owner_id, "id": mark},
        )
        exclusion = (
            "INSERT INTO health_round_exclusions (farm_id, task_id, animal_id, reason, "
            "recorded_by_id{kind_column}) VALUES (:farm, :task, :animal, 'Sick', "
            ":user{kind_value}) RETURNING exclusion_kind"
        )
        kind = await _scalar(
            connection,
            exclusion.format(kind_column="", kind_value=""),
            farm=world.farm_id,
            task=world.round_task,
            animal=world.goat,
            user=world.owner_id,
        )
        assert kind == "OTHER"
        await _refused(
            connection,
            exclusion.format(kind_column=", exclusion_kind", kind_value=", 'WHENEVER'"),
            "ck_health_round_exclusions_kind",
            farm=world.farm_id,
            task=world.deworm_round_task,
            animal=world.goat,
            user=world.owner_id,
        )
        # Exclusions are append-only (health-round evidence): the kind is
        # written with the row.
        await connection.execute(
            text(exclusion.format(kind_column=", exclusion_kind", kind_value=", 'NOT_ELIGIBLE'")),
            {
                "farm": world.farm_id,
                "task": world.deworm_round_task,
                "animal": world.goat,
                "user": world.owner_id,
            },
        )
        await connection.execute(
            text(
                "INSERT INTO health_events (farm_id, animal_id, date, type, "
                "suspected_scheduled_disease, deferral_reasons) VALUES (:farm, :animal, :day, "
                "'VACCINE', false, '[\"FITNESS\"]'::jsonb)"
            ),
            {"farm": world.farm_id, "animal": world.goat, "day": date(2027, 3, 1)},
        )
        await connection.run_sync(_apply, "downgrade")
        messages = "\n".join(record.getMessage() for record in caplog.records)
        assert "1 'Not fit today' mark(s), 1 of them voided" in messages
        assert "QUIET_PERIOD 1" in messages
        assert "given-anyway reasons of 1 vaccine record(s)" in messages
        assert "NOT_ELIGIBLE 1" in messages
        for table in ("vaccine_deferrals", "vaccine_fitness_marks"):
            assert await _scalar(connection, f"SELECT to_regclass('{table}') IS NULL") is True
        await connection.run_sync(_apply, "upgrade")
        assert (
            await _scalar(
                connection,
                "SELECT count(*) FROM health_round_exclusions WHERE exclusion_kind = 'OTHER' "
                "AND task_id = :task",
                task=world.round_task,
            )
        ) == 1


async def test_m7_a_task_less_mark_and_a_mark_on_her_own_duty(client: httpx.AsyncClient) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-M7
    """
    async with _rolled_back() as connection:
        world = await _world(client, connection)
        await connection.execute(text(MARK), _mark(world, task=None))
        await connection.execute(text(MARK), _mark(world, task=world.own_task))
        await connection.execute(
            text(MARK), _mark(world, task=world.batch_task, animal=world.batch_animal)
        )
