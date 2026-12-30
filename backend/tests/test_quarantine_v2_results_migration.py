"""quarantine-v2 round B: revision f9b1d3e5a7c2 (test samples and results,
inspections, findings, breeding bars and brucellosis investigations).

It chains on round A's revision, is on the restore floor and the migrations
page, freezes the models' vocabularies, keeps its tables append-only, widens
the mortality-cause CHECK by PUT_DOWN and CCPP_SUSPECTED, and downgrades
(dropping its tables, remapping the two causes to OTHER with their words
kept) and upgrades again in one transaction (QV-M01, round B's half).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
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
from app.models import MortalityCause, PregnancyConfirmedBy
from app.models import quarantine_results as vocab
from app.models.medicine_reference import ANTHELMINTIC_CLASSES
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_unrecorded_service import buy_batch

BACKEND_DIR = Path(__file__).resolve().parent.parent
MIGRATION_FILE = "f9b1d3e5a7c2_quarantine_v2_results.py"
TABLES = (
    "animal_test_samples",
    "animal_test_results",
    "quarantine_inspections",
    "quarantine_goat_checks",
    "quarantine_findings",
    "animal_breeding_bars",
    "brucellosis_investigations",
)


def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("quarantine_v2_results_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


@asynccontextmanager
async def _rolled_back() -> AsyncIterator[AsyncConnection]:
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            await transaction.rollback()


async def _tables(connection: AsyncConnection) -> set[str]:
    rows = await connection.execute(
        text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
    )
    return {str(row[0]) for row in rows}


def test_the_revision_chains_on_round_a_and_is_registered() -> None:
    module = _migration()
    assert module.revision == "f9b1d3e5a7c2"
    assert module.down_revision == "e7a9c1d3f5b8"
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert floor.index('"e7a9c1d3f5b8"') < floor.index('"f9b1d3e5a7c2"')
    docs = (BACKEND_DIR.parent / "docs" / "migrations.md").read_text(encoding="utf-8")
    assert "(`f9b1d3e5a7c2`)" in docs


def test_the_frozen_vocabularies_are_the_models() -> None:
    module = _migration()
    assert tuple(module.SAMPLE_KINDS) == vocab.SAMPLE_KINDS
    assert tuple(module.TEST_CODES) == vocab.TEST_CODES
    assert tuple(module.LAB_RESULTS) == vocab.LAB_RESULTS
    assert tuple(module.FEC_RESULTS) == vocab.FEC_RESULTS
    assert tuple(module.SCAN_RESULTS) == vocab.SCAN_RESULTS
    assert tuple(module.FEC_METHODS) == vocab.FEC_METHODS
    assert tuple(module.SCAN_ROUTES) == vocab.SCAN_ROUTES
    assert tuple(module.INSPECTION_KINDS) == vocab.INSPECTION_KINDS
    assert tuple(module.HOLD_SIGNS) == vocab.HOLD_SIGNS
    assert tuple(module.FINDING_KINDS) == vocab.FINDING_KINDS
    assert tuple(module.CLEARANCE_KINDS) == vocab.CLEARANCE_KINDS
    assert tuple(module.BAR_REASONS) == vocab.BAR_REASONS
    assert tuple(module.SLAUGHTER_ONLY_BARS) == vocab.SLAUGHTER_ONLY_BARS
    assert tuple(module.INVESTIGATION_KINDS) == vocab.INVESTIGATION_KINDS
    assert tuple(module.INVESTIGATION_STATUSES) == vocab.INVESTIGATION_STATUSES
    assert module.VOID_STATE == vocab._VOID_STATE
    assert (*module.MORTALITY_BEFORE, *module.MORTALITY_NEW) == tuple(
        cause.value for cause in MortalityCause
    )


async def test_a_round_trip_keeps_the_schema_and_remaps_the_new_causes(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    _batch_id, animals = await buy_batch(client, owner, today() - timedelta(days=40), count=2)
    async with _rolled_back() as connection:
        assert set(TABLES) <= await _tables(connection)
        # A put-down death is a cause the CHECK now admits.
        await connection.execute(
            text(
                "UPDATE animals SET status = 'DEAD', status_date = CURRENT_DATE, "
                "mortality_cause_code = 'PUT_DOWN' WHERE id = :id"
            ),
            {"id": animals[0]},
        )
        user_id = (
            await connection.execute(
                text("SELECT owner_id FROM farms WHERE id = :farm"), {"farm": farm_id}
            )
        ).scalar_one()
        sample_id = (
            await connection.execute(
                text(
                    "INSERT INTO animal_test_samples (farm_id, animal_id, kind, sampled_on, "
                    "tests_requested, recorded_by_id) VALUES (:farm, :animal, 'SERUM', "
                    "CURRENT_DATE, '[\"RBPT\"]'::jsonb, :user) RETURNING id"
                ),
                {"farm": farm_id, "animal": animals[1], "user": user_id},
            )
        ).scalar_one()
        await connection.execute(
            text(
                "INSERT INTO animal_test_results (farm_id, sample_id, test, result, resulted_on, "
                "recorded_by_id) VALUES (:farm, :sample, 'RBPT', 'NEGATIVE', CURRENT_DATE, :user)"
            ),
            {"farm": farm_id, "sample": sample_id, "user": user_id},
        )
        savepoint = await connection.begin_nested()
        with pytest.raises(DBAPIError) as caught:
            await connection.execute(
                text("UPDATE animal_test_results SET result = 'POSITIVE' WHERE sample_id = :s"),
                {"s": sample_id},
            )
        await savepoint.rollback()
        assert "append-only" in str(caught.value)
        caplog.set_level(logging.WARNING)
        await connection.run_sync(_apply, "downgrade")
        assert not set(TABLES) & await _tables(connection)
        code, words = (
            await connection.execute(
                text("SELECT mortality_cause_code, mortality_cause FROM animals WHERE id = :id"),
                {"id": animals[0]},
            )
        ).one()
        assert (code, words) == ("OTHER", "Put down")
        assert any("PUT_DOWN" in record.getMessage() for record in caplog.records)
        await connection.run_sync(_apply, "upgrade")
        assert set(TABLES) <= await _tables(connection)


def test_rb41_the_smear_organisms_are_the_models() -> None:
    """Repair 1 (RB-41): the frozen smear organisms tie to the model."""
    assert tuple(_migration().SMEAR_ORGANISMS) == vocab.SMEAR_ORGANISMS


async def _columns(connection: AsyncConnection, table: str) -> set[str]:
    rows = await connection.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :table"
        ),
        {"table": table},
    )
    return {str(row[0]) for row in rows}


async def test_rb41_the_amended_revision_round_trips_and_refuses_bad_rows(
    client: httpx.AsyncClient,
) -> None:
    """Repair 1 (RB-41, IR10, IR11): the pool trigger, the smear organism,
    the goat check's and the weight record's confirmation and the weight's
    goat-check link round-trip over rows, and the database refuses a pool
    naming another farm's goat, an organism on a non-smear result and a
    weight linked to another farm's goat check."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, animals = await buy_batch(client, owner, today() - timedelta(days=40), count=2)
    other = await owner_with_farm(client, email="rb41-other@farm.in", farm_name="Other Farm")
    other_farm = int(other["X-Farm-Id"])
    _other_batch, theirs = await buy_batch(client, other, today() - timedelta(days=40), count=1)
    async with _rolled_back() as connection:
        user_id = (
            await connection.execute(
                text("SELECT owner_id FROM farms WHERE id = :farm"), {"farm": farm_id}
            )
        ).scalar_one()
        other_user = (
            await connection.execute(
                text("SELECT owner_id FROM farms WHERE id = :farm"), {"farm": other_farm}
            )
        ).scalar_one()

        async def refused(sql: str, values: dict[str, object]) -> str:
            savepoint = await connection.begin_nested()
            with pytest.raises(DBAPIError) as caught:
                await connection.execute(text(sql), values)
            await savepoint.rollback()
            return str(caught.value)

        pool_sql = (
            "INSERT INTO animal_test_samples (farm_id, purchase_batch_id, kind, sampled_on, "
            "pool_animal_ids, tests_requested, recorded_by_id) VALUES (:farm, :batch, "
            "'JOHNES_FAECES', CURRENT_DATE, CAST(:pool AS jsonb), "
            "'[\"JOHNES_PCR\"]'::jsonb, :user) RETURNING id"
        )
        assert "own farm and batch" in await refused(
            pool_sql,
            {
                "farm": farm_id,
                "batch": batch_id,
                "pool": str([animals[0], theirs[0]]),
                "user": user_id,
            },
        )
        await connection.execute(
            text(pool_sql),
            {"farm": farm_id, "batch": batch_id, "pool": str(animals), "user": user_id},
        )
        serum = (
            await connection.execute(
                text(
                    "INSERT INTO animal_test_samples (farm_id, animal_id, kind, sampled_on, "
                    "tests_requested, recorded_by_id) VALUES (:farm, :animal, 'SERUM', "
                    "CURRENT_DATE, '[\"RBPT\"]'::jsonb, :user) RETURNING id"
                ),
                {"farm": farm_id, "animal": animals[0], "user": user_id},
            )
        ).scalar_one()
        assert "ck_animal_test_results_smear_organism" in await refused(
            "INSERT INTO animal_test_results (farm_id, sample_id, test, result, resulted_on, "
            "smear_organism, recorded_by_id) VALUES (:farm, :sample, 'RBPT', 'NEGATIVE', "
            "CURRENT_DATE, 'BABESIA', :user)",
            {"farm": farm_id, "sample": serum, "user": user_id},
        )
        smear = (
            await connection.execute(
                text(
                    "INSERT INTO animal_test_samples (farm_id, animal_id, kind, sampled_on, "
                    "tests_requested, recorded_by_id) VALUES (:farm, :animal, 'BLOOD_SMEAR', "
                    "CURRENT_DATE, '[\"BLOOD_SMEAR\"]'::jsonb, :user) RETURNING id"
                ),
                {"farm": farm_id, "animal": animals[0], "user": user_id},
            )
        ).scalar_one()
        await connection.execute(
            text(
                "INSERT INTO animal_test_results (farm_id, sample_id, test, result, resulted_on, "
                "smear_organism, recorded_by_id) VALUES (:farm, :sample, 'BLOOD_SMEAR', "
                "'POSITIVE', CURRENT_DATE, 'ANAPLASMA', :user)"
            ),
            {"farm": farm_id, "sample": smear, "user": user_id},
        )
        inspection = (
            await connection.execute(
                text(
                    "INSERT INTO quarantine_inspections (farm_id, purchase_batch_id, kind, "
                    "inspected_on, footbath_done, sexes_apart, recorded_by_id) VALUES (:farm, "
                    ":batch, 'ARRIVAL', CURRENT_DATE, true, true, :user) RETURNING id"
                ),
                {"farm": farm_id, "batch": batch_id, "user": user_id},
            )
        ).scalar_one()
        check = (
            await connection.execute(
                text(
                    "INSERT INTO quarantine_goat_checks (farm_id, inspection_id, animal_id, "
                    "weight_kg, weight_confirmed) VALUES (:farm, :inspection, :animal, 95, true) "
                    "RETURNING id"
                ),
                {"farm": farm_id, "inspection": inspection, "animal": animals[0]},
            )
        ).scalar_one()
        await connection.execute(
            text(
                "INSERT INTO weight_records (farm_id, animal_id, date, weight_kg, "
                "quarantine_goat_check_id, weight_confirmed) VALUES (:farm, :animal, "
                "CURRENT_DATE, 95, :check, true)"
            ),
            {"farm": farm_id, "animal": animals[0], "check": check},
        )
        assert "fk_weight_records_quarantine_goat_check" in await refused(
            "INSERT INTO weight_records (farm_id, animal_id, date, weight_kg, "
            "quarantine_goat_check_id) VALUES (:farm, :animal, CURRENT_DATE, 20, :check)",
            {"farm": other_farm, "animal": theirs[0], "check": check},
        )
        del other_user
        await connection.run_sync(_apply, "downgrade")
        assert "quarantine_goat_check_id" not in await _columns(connection, "weight_records")
        assert "weight_confirmed" not in await _columns(connection, "weight_records")
        await connection.run_sync(_apply, "upgrade")
        assert {"quarantine_goat_check_id", "weight_confirmed"} <= await _columns(
            connection, "weight_records"
        )
        assert "smear_organism" in await _columns(connection, "animal_test_results")
        assert "weight_confirmed" in await _columns(connection, "quarantine_goat_checks")
        assert "own farm and batch" in await refused(
            pool_sql,
            {
                "farm": farm_id,
                "batch": batch_id,
                "pool": str([animals[0], theirs[0]]),
                "user": user_id,
            },
        )


def test_p567_the_repair_5_vocabularies_are_the_models() -> None:
    """Repair 5 (P5-67): the frozen words tie to the models."""
    module = _migration()
    assert tuple(module.CONFIRMED_BY) == tuple(word.value for word in PregnancyConfirmedBy)
    assert set(module.DRENCH_CLASSES) == set(ANTHELMINTIC_CLASSES)


async def test_p567_the_repair_5_columns_round_trip_over_rows(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Repair 5 (P5-67, R84): a row in each new column and CHECK survives a
    downgrade and an upgrade. An estimated pregnancy closed as never assessed
    is deleted by the downgrade (counted in the log), its duty kept without
    the link; a result is linked to its pregnancy once and never re-pointed."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, animals = await buy_batch(client, owner, today() - timedelta(days=40), count=2)
    async with _rolled_back() as connection:
        user_id = (
            await connection.execute(
                text("SELECT owner_id FROM farms WHERE id = :farm"), {"farm": farm_id}
            )
        ).scalar_one()

        async def one(sql: str, **values: object) -> int:
            return int((await connection.execute(text(sql), values)).scalar_one())

        async def refused(sql: str, **values: object) -> str:
            savepoint = await connection.begin_nested()
            with pytest.raises(DBAPIError) as caught:
                await connection.execute(text(sql), values)
            await savepoint.rollback()
            return str(caught.value)

        record = (
            "INSERT INTO breeding_records (farm_id, doe_id, service_origin, "
            "service_date_estimated, breeding_date, method, heat_cycle_number, ultrasound_done, "
            "pregnant, expected_kidding_date, outcome, confirmed_by) VALUES (:farm, :doe, "
            "'EXTERNAL', true, CURRENT_DATE - 60, 'NATURAL', 1, :scanned, :pregnant, "
            "CURRENT_DATE + CAST(:due AS integer), :outcome, :word) RETURNING id"
        )
        live = {"scanned": True, "pregnant": True, "due": 90, "outcome": "CONFIRMED_PREGNANT"}
        assert "ck_breeding_records_confirmed_by" in await refused(
            record, farm=farm_id, doe=animals[0], word="HEARSAY", **live
        )
        kept = await one(record, farm=farm_id, doe=animals[0], word="SCAN", **live)
        closed = await one(
            record,
            farm=farm_id,
            doe=animals[1],
            word="SCAN",
            scanned=False,
            pregnant=None,
            due=None,
            outcome="UNASSESSED",
        )
        duty = await one(
            "INSERT INTO tasks (farm_id, title, due_date, category, status, breeding_record_id, "
            "auto_generated, title_args) VALUES (:farm, 'Kidding watch', CURRENT_DATE, "
            "'HEALTH_CHECK', 'PENDING', :record, true, '{}'::jsonb) RETURNING id",
            farm=farm_id,
            record=closed,
        )
        scan = await one(
            "INSERT INTO animal_test_samples (farm_id, animal_id, kind, sampled_on, "
            "tests_requested, recorded_by_id) VALUES (:farm, :animal, 'PREGNANCY_SCAN', "
            "CURRENT_DATE, '[\"PREGNANCY_SCAN\"]'::jsonb, :user) RETURNING id",
            farm=farm_id,
            animal=animals[0],
            user=user_id,
        )
        reading = (
            "INSERT INTO animal_test_results (farm_id, sample_id, test, result, resulted_on, "
            "scan_route, gestation_day, gestation_confirmed, recorded_by_id) VALUES (:farm, "
            ":sample, 'PREGNANCY_SCAN', :result, CURRENT_DATE, 'TRANSRECTAL', :day, true, :user) "
            "RETURNING id"
        )
        assert "ck_animal_test_results_pregnancy_link" in await refused(
            reading, farm=farm_id, sample=scan, result="OPEN", day=None, user=user_id
        )
        result = await one(
            reading, farm=farm_id, sample=scan, result="PREGNANT", day=60, user=user_id
        )
        link = "UPDATE animal_test_results SET breeding_record_id = :record WHERE id = :result"
        await connection.execute(text(link), {"record": kept, "result": result})
        assert "append-only" in await refused(link, record=closed, result=result)
        assert "ck_animal_test_samples_before_drench" in await refused(
            "INSERT INTO animal_test_samples (farm_id, animal_id, kind, sampled_on, "
            "tests_requested, before_drench, recorded_by_id) VALUES (:farm, :animal, 'FEC', "
            "CURRENT_DATE, '[\"FEC\"]'::jsonb, true, :user)",
            farm=farm_id,
            animal=animals[0],
            user=user_id,
        )
        await one(
            "INSERT INTO animal_test_samples (farm_id, purchase_batch_id, kind, sampled_on, "
            "pool_animal_ids, tests_requested, before_drench, recorded_by_id) VALUES (:farm, "
            ":batch, 'FEC_POOLED', CURRENT_DATE, CAST(:pool AS jsonb), '[\"FEC\"]'::jsonb, true, "
            ":user) RETURNING id",
            farm=farm_id,
            batch=batch_id,
            pool=str(animals),
            user=user_id,
        )
        drench = (
            "INSERT INTO health_events "
            "(farm_id, animal_id, date, type, suspected_scheduled_disease, withheld_classes) "
            "VALUES (:farm, :animal, CURRENT_DATE, 'DEWORMING', false, CAST(:groups AS jsonb)) "
            "RETURNING id"
        )
        assert "ck_health_events_withheld_classes" in await refused(
            drench, farm=farm_id, animal=animals[0], groups='["ANTIBIOTIC"]'
        )
        event = await one(drench, farm=farm_id, animal=animals[0], groups='["IMIDAZOTHIAZOLE"]')
        assert "ck_health_events_void_asks_again" in await refused(
            "UPDATE health_events SET void_asks_again = false WHERE id = :event", event=event
        )
        caplog.set_level(logging.WARNING)
        await connection.run_sync(_apply, "downgrade")
        assert "confirmed_by" not in await _columns(connection, "breeding_records")
        assert not {"withheld_classes", "void_asks_again"} & await _columns(
            connection, "health_events"
        )
        left = (await connection.execute(text("SELECT id FROM breeding_records"))).scalars().all()
        assert kept in left and closed not in left
        linked = (
            await connection.execute(
                text("SELECT breeding_record_id FROM tasks WHERE id = :duty"), {"duty": duty}
            )
        ).scalar_one()
        assert linked is None
        assert any(
            "1 estimated pregnancy record(s) closed as never assessed" in record_.getMessage()
            for record_ in caplog.records
        )
        await connection.run_sync(_apply, "upgrade")
        assert "confirmed_by" in await _columns(connection, "breeding_records")
        assert {"before_drench"} <= await _columns(connection, "animal_test_samples")
        assert {"gestation_confirmed", "breeding_record_id"} <= await _columns(
            connection, "animal_test_results"
        )
        assert "own_age_recorded_before" in await _columns(connection, "quarantine_goat_checks")
