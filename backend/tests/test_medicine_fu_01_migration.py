"""medicine-fu-01: revision a1c3e5f7b9d2 both ways, its frozen literals and
its guarded data step (test matrix T45).

The data step marks an older row that gave an antibiotic, NSAID, tick fever
medicine or refused drug SELLER when dated before its animal's purchase date
and MISSING otherwise, so the prescription CHECKs validate. The downgrade
logs each loss, strips the new codes and marks, deletes ingredient rows of
the new codes and drops the new tables and columns; withdrawal_until stays.
"""

import logging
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

from app.db import get_engine
from app.models import medicine_reference as ref
from app.models.enums import Bucket
from app.utils import today

from .conftest import owner_with_farm
from .medicine_fu_01_helpers import CYPERMETHRIN, counted, farm_checks, recheck
from .medicine_register_helpers import days_ago, make_goat, record
from .test_breeding_unrecorded_service import buy_batch

BACKEND_DIR = Path(__file__).resolve().parent.parent
MIGRATION_FILE = "a1c3e5f7b9d2_medicine_stewardship_and_tick_checks.py"


def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("medicine_fu_01_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def test_t45_the_frozen_literals_are_the_references() -> None:
    module = _migration()
    assert module.RECORDABLE_AFTER == ref.RECORDABLE_SUBSTANCES
    assert module.PROHIBITED_AFTER == ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES
    assert module.INDIA_ANIMAL_USE_BANS == ref.INDIA_ANIMAL_USE_BANS
    assert module.ALL_AFTER == ref.ALL_SUBSTANCES
    assert module.KINDS_AFTER == ref.STORED_CAUTION_KINDS
    assert module.PAPERWORK == ref.PAPERWORK_SUBSTANCES
    assert module.RESERVE == ref.RESERVE_CODES
    assert module.CEPHALOSPORINS_3RD_4TH == ref.CEPHALOSPORINS_3RD_4TH
    assert module.INHIBITORS == ref.BETA_LACTAMASE_INHIBITORS
    assert module.PRESCRIPTION_STATES == ref.PRESCRIPTION_STATES
    assert module.JUSTIFICATION_KINDS == ref.JUSTIFICATION_KINDS
    assert module.ACARICIDES == ref.ACARICIDES
    assert module.ACARICIDE_CLASSES == ref.ACARICIDE_CLASSES
    assert module.TICK_CHECK_ANSWERS == ref.TICK_CHECK_ANSWERS
    assert module.RECHECKED_ANSWERS == ref.RECHECKED_TICK_ANSWERS
    assert module.TICK_RESULTS == ref.TICK_RESULTS
    assert module.TICK_UNCLEAR_REASONS == ref.TICK_UNCLEAR_REASONS
    assert tuple(bucket.value for bucket in Bucket) == module.BUCKETS
    assert module.TICK_CHECK_GOATS == ref.TICK_CHECK_GOATS
    assert module.TICK_COUNT_MAX == ref.TICK_COUNT_MAX
    assert module.MAX_WITHDRAWAL_DAYS == ref.PROHIBITED_GIVEN_HOLD_DAYS
    # The BEFORE lists are the previous revisions' own.
    before = tuple(code for code in ref.ALL_SUBSTANCES if code not in module.NEW_CODES)
    assert before == module.ALL_BEFORE
    assert len(module.NEW_CODES) == 39
    assert module.down_revision == "c7e9a1b3d5f0"
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert '"a1c3e5f7b9d2"' in floor
    docs = (BACKEND_DIR.parent / "docs" / "migrations.md").read_text(encoding="utf-8")
    assert "(`a1c3e5f7b9d2`)" in docs


async def _scalar(connection: object, sql: str, **params: object) -> object:
    result = await connection.execute(text(sql), params)  # type: ignore[attr-defined]
    return result.scalar_one()


async def test_t45_the_data_step_and_the_round_trip(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = (await make_goat(client, owner, "MG-1", purchase_date=days_ago(3).isoformat()))["id"]
    herd = (await make_goat(client, owner, "MG-2"))["id"]
    caplog.set_level(logging.INFO, logger="alembic.runtime.migration")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_apply, "downgrade")
            seed = (
                "INSERT INTO health_events (farm_id, animal_id, date, type, substances, "
                "withdrawal_until, suspected_scheduled_disease) VALUES (:farm, :animal, :day, "
                "'TREATMENT', CAST(:substances AS jsonb), :until, false) RETURNING id"
            )
            seller = await _scalar(
                connection,
                seed,
                farm=farm_id,
                animal=bought,
                day=days_ago(10),
                substances='["oxytetracycline"]',
                until=days_ago(10),
            )
            missing = await _scalar(
                connection,
                seed,
                farm=farm_id,
                animal=herd,
                day=days_ago(1),
                substances='["enrofloxacin"]',
                until=days_ago(1),
            )
            plain = await _scalar(
                connection,
                seed,
                farm=farm_id,
                animal=herd,
                day=days_ago(1),
                substances='["fenbendazole"]',
                until=days_ago(1),
            )
            await connection.run_sync(_apply, "upgrade")
            states = {
                row[0]: row[1]
                for row in (
                    await connection.execute(
                        text(
                            "SELECT id, prescription_state FROM health_events "
                            "WHERE id IN (:a, :b, :c)"
                        ),
                        {"a": seller, "b": missing, "c": plain},
                    )
                ).all()
            }
            assert states == {seller: "SELLER", missing: "MISSING", plain: None}
            assert "1 record(s) of a seller's dose marked SELLER" in caplog.text
            # New-shape rows the downgrade must carry back.
            product = await _scalar(
                connection,
                "INSERT INTO medicine_products (farm_id, name, name_key, kind, route, "
                "composition) VALUES (:farm, 'Imizol', 'imizol', 'MEDICINE', 'SC', "
                "'Imidocarb 12%') RETURNING id",
                farm=farm_id,
            )
            await connection.execute(
                text(
                    "INSERT INTO medicine_product_substances (product_id, substance, farm_id) "
                    "VALUES (:p, 'imidocarb', :farm)"
                ),
                {"p": product, "farm": farm_id},
            )
            banned = await _scalar(
                connection,
                "INSERT INTO health_events (farm_id, animal_id, date, type, substances, "
                "withdrawal_until, medicine_cautions, prescription_state, "
                "suspected_scheduled_disease) VALUES (:farm, :animal, current_date, 'TREATMENT', "
                "'[\"diclofenac\"]', current_date + 730, '[\"PROHIBITED_GIVEN\"]', 'MISSING', "
                "false) RETURNING id",
                farm=farm_id,
                animal=herd,
            )
            marked = await _scalar(
                connection,
                "INSERT INTO health_events (farm_id, animal_id, date, type, substances, "
                "withdrawal_until, medicine_cautions, suspected_scheduled_disease) VALUES "
                "(:farm, :animal, current_date, 'TREATMENT', '[\"deltamethrin\"]', "
                "current_date + 20, '[\"ACARICIDE_FAILED\"]', false) RETURNING id",
                farm=farm_id,
                animal=herd,
            )
            check = await _scalar(
                connection,
                "INSERT INTO tick_checks (farm_id, entry_id, bucket, treated_on, substances, "
                "classes, answer) VALUES (:farm, :entry, 'FOUNDATION', current_date, "
                "'[\"deltamethrin\"]', '[\"PYRETHROID\"]', 'NO_TICKS') RETURNING id",
                farm=farm_id,
                entry=marked,
            )
            await connection.execute(
                text(
                    "INSERT INTO tick_check_goats (check_id, position, farm_id, animal_id, "
                    "health_event_id) VALUES (:check, 1, :farm, :animal, :event)"
                ),
                {"check": check, "farm": farm_id, "animal": herd, "event": marked},
            )
            await connection.execute(
                text(
                    "INSERT INTO tick_check_audit (farm_id, check_id, action, old_values, reason) "
                    "VALUES (:farm, :check, 'VOID_RECHECK', '{}', 'test')"
                ),
                {"farm": farm_id, "check": check},
            )
            await connection.run_sync(_apply, "downgrade")
            assert "downgrade drops 1 tick check(s)" in caplog.text
            assert "deletes 1 product ingredient row(s)" in caplog.text
            assert (
                await _scalar(
                    connection,
                    "SELECT substances::text FROM health_events WHERE id = :id",
                    id=banned,
                )
            ) == "[]"
            assert (
                await _scalar(
                    connection,
                    "SELECT medicine_cautions::text FROM health_events WHERE id = :id",
                    id=banned,
                )
            ) == '["PROHIBITED_GIVEN"]'
            assert (
                await _scalar(
                    connection,
                    "SELECT medicine_cautions::text FROM health_events WHERE id = :id",
                    id=marked,
                )
            ) == "[]"
            assert (
                await _scalar(
                    connection,
                    "SELECT withdrawal_until - date FROM health_events WHERE id = :id",
                    id=banned,
                )
            ) == 730
            assert (await _scalar(connection, "SELECT to_regclass('tick_checks') IS NULL")) is True
            await connection.run_sync(_apply, "upgrade")
        finally:
            await transaction.rollback()


async def test_m1_a_downgrade_keeps_batch_tick_duties_as_plain_duties(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    """medicine-fu-01 repair: the downgrade's promise that recheck duties
    'stay on the board as plain duties' holds for a quarantine batch too:
    no tick duty carries the batch link, so the older release finds only
    its protocol."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    plain_batch, plain_goats = await buy_batch(client, owner, today() - timedelta(days=10))
    failed_batch, failed_goats = await buy_batch(
        client, owner, today() - timedelta(days=10), count=2
    )
    for batch_id, goats_, answer, treated in (
        (plain_batch, plain_goats, {"answer": "NOT_COUNTED"}, days_ago(1)),
        (failed_batch, failed_goats, counted(failed_goats, [15, 15]), days_ago(6)),
    ):
        await record(
            client,
            owner,
            201,
            scope="batch",
            purchase_batch_id=batch_id,
            expected_animal_ids=sorted(goats_),
            date=treated,
            tick_check=answer,
            type="TREATMENT",
            product_name=CYPERMETHRIN,
            route="TOPICAL",
        )
    check = (await farm_checks(farm_id))[1]
    assert check.purchase_batch_id == failed_batch
    failed = await recheck(
        client,
        owner,
        check.id,
        [(goat_id, 8) for goat_id in failed_goats],
        failure_confirmed=True,
        application_ok=True,
    )
    assert failed.json()["result"] == "FAILED"
    caplog.set_level(logging.INFO, logger="alembic.runtime.migration")
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_apply, "downgrade")
            rows = (
                await connection.execute(
                    text(
                        "SELECT title_key, purchase_batch_id, status FROM tasks "
                        "WHERE farm_id = :farm AND title_key IN ('tick_recheck', 'tick_retreat')"
                    ),
                    {"farm": farm_id},
                )
            ).all()
            assert sorted((key, link, status) for key, link, status in rows) == [
                ("tick_recheck", None, "DONE"),
                ("tick_recheck", None, "PENDING"),
                ("tick_retreat", None, "PENDING"),
            ]
            linked = (
                await connection.execute(
                    text(
                        "SELECT purchase_batch_id, count(*) FROM tasks WHERE farm_id = :farm "
                        "AND purchase_batch_id IS NOT NULL GROUP BY purchase_batch_id"
                    ),
                    {"farm": farm_id},
                )
            ).all()
            assert {int(row[0]): int(row[1]) for row in linked} == {
                # quarantine-v2 re-baseline: the protocol v2's 14 steps.
                plain_batch: 14,
                failed_batch: 14,
            }
            await connection.run_sync(_apply, "upgrade")
        finally:
            await transaction.rollback()
