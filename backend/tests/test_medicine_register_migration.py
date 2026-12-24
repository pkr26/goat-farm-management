"""medicine-register: revision d2f4a6c8e0b3, both ways, its frozen literals and
the CHECKs it installs (test matrix T02.3, T45, T46).

No backfill (the farm holds no records from before the release): an older row
keeps '[]', NULL and false. The downgrade logs what it loses and keeps
withdrawal_until, so every hold the release set still blocks a sale.
"""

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

from .conftest import owner_with_farm
from .medicine_register_helpers import make_goat, record, register_product

BACKEND_DIR = Path(__file__).resolve().parent.parent
MIGRATION_FILE = "d2f4a6c8e0b3_medicine_register.py"


def _migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("medicine_register_migration", path)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(connection: Connection, direction: str) -> None:
    module = _migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(module, direction)()


def _columns(connection: Connection, table: str) -> set[str]:
    return {
        str(name)
        for (name,) in connection.execute(
            text("SELECT column_name FROM information_schema.columns WHERE table_name = :table"),
            {"table": table},
        )
    }


def _tables(connection: Connection) -> set[str]:
    return {
        str(name)
        for (name,) in connection.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
        )
    }


NEW_COLUMNS = {
    "substances",
    "withdrawal_rule_until",
    "withdrawal_rule",
    "withdrawal_authority",
    "course_days",
    "manure_heap_until",
    "medicine_cautions",
    "dosed_on",
    "no_medicine_given",
}
NEW_TABLES = {"medicine_products", "medicine_product_substances", "health_event_products"}


def _without_later_codes(codes: tuple[str, ...]) -> tuple[str, ...]:
    """The reference's codes less those revision a1c3e5f7b9d2 (medicine-fu-01)
    added: this revision's frozen literals are its own release's."""
    path = BACKEND_DIR / "alembic" / "versions"
    path /= "a1c3e5f7b9d2_medicine_stewardship_and_tick_checks.py"
    spec = spec_from_file_location("medicine_fu_01_migration_for_t02", path)
    assert spec is not None and spec.loader is not None
    later = module_from_spec(spec)
    spec.loader.exec_module(later)
    return tuple(code for code in codes if code not in later.NEW_CODES)


def test_t02_the_frozen_literals_are_the_references() -> None:
    module = _migration()
    # medicine-fu-01: the reference has grown since; this revision's literals
    # are the reference less the codes a1c3e5f7b9d2 added.
    assert _without_later_codes(ref.RECORDABLE_SUBSTANCES) == module.RECORDABLE_SUBSTANCES
    assert (
        _without_later_codes(ref.PROHIBITED_FOOD_ANIMAL_SUBSTANCES) == module.PROHIBITED_SUBSTANCES
    )
    assert _without_later_codes(ref.ALL_SUBSTANCES) == module.ALL_SUBSTANCES
    # The round-5 repair's revision c7e9a1b3d5f0 widens the stored cautions by
    # DOUBLE_DOSE (tests/test_medicine_register_repair5.py ties its literals),
    # and medicine-fu-01's a1c3e5f7b9d2 by four more kinds.
    later_kinds = {
        "DOUBLE_DOSE",
        "ACARICIDE_FAILED",
        "IMIDOCARB_SAME_DAY",
        "TICK_FEVER_PREGNANCY",
        "GOAT_FATAL",
    }
    assert (
        tuple(kind for kind in ref.STORED_CAUTION_KINDS if kind not in later_kinds)
        == module.STORED_CAUTION_KINDS
    )
    assert module.WITHDRAWAL_RULES == ref.WITHDRAWAL_RULES
    assert module.MAX_COURSE_DAYS == ref.MAX_COURSE_DAYS
    assert module.DOSED_ON_MAX_LAG_DAYS == ref.DOSED_ON_MAX_LAG_DAYS
    assert module.MAX_LABEL_DAYS == ref.MAX_LABEL_WITHDRAWAL_DAYS
    assert module.NO_MEDICINE_EVENT_TYPE == "TREATMENT"
    assert module.down_revision == "e5a7c9b1d3f6"
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert '"d2f4a6c8e0b3"' in floor
    docs = (BACKEND_DIR.parent / "docs" / "migrations.md").read_text(encoding="utf-8")
    assert "(`d2f4a6c8e0b3`)" in docs


async def test_t45_the_migration_round_trip(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "MIG-1")
    product = await register_product(
        client, owner, "Fenbendazole 2.5%", ingredients=[("fenbendazole", 25)]
    )
    (event,) = (
        await record(
            client, owner, animal_id=goat["id"], type="DEWORMING", product_ids=[product["id"]]
        )
    ).json()
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(_apply, "downgrade")
            assert not NEW_COLUMNS & await connection.run_sync(_columns, "health_events")
            assert not NEW_TABLES & await connection.run_sync(_tables)
            kept = (
                await connection.execute(
                    text("SELECT withdrawal_until FROM health_events WHERE id = :id"),
                    {"id": event["id"]},
                )
            ).scalar_one()
            assert kept is not None
            await connection.run_sync(_apply, "upgrade")
            assert await connection.run_sync(_columns, "health_events") >= NEW_COLUMNS
            assert await connection.run_sync(_tables) >= NEW_TABLES
            row = (
                await connection.execute(
                    text(
                        "SELECT substances, medicine_cautions, no_medicine_given, "
                        "withdrawal_rule FROM health_events WHERE id = :id"
                    ),
                    {"id": event["id"]},
                )
            ).one()
            assert tuple(row) == ([], [], False, None)
        finally:
            await transaction.rollback()


CHECK_FAILURES = (
    (
        "UPDATE health_events SET substances = '[\"aspirin\"]' WHERE id = :id",
        "ck_health_events_substances",
    ),
    (
        # medicine-fu-01: a refused drug's row carries its prescription state
        # (ck_health_events_prescription_needed), so the hold is what fails.
        "UPDATE health_events SET substances = '[\"colistin\"]', withdrawal_until = date + 10, "
        "prescription_state = 'MISSING' WHERE id = :id",
        "ck_health_events_prohibited_hold",
    ),
    (
        "UPDATE health_events SET withdrawal_rule_until = NULL WHERE id = :id",
        "ck_health_events_withdrawal_rule_pair",
    ),
    ("UPDATE health_events SET course_days = 1 WHERE id = :id", "ck_health_events_course_days"),
    ("UPDATE health_events SET course_days = 31 WHERE id = :id", "ck_health_events_course_days"),
    (
        "UPDATE health_events SET manure_heap_until = date WHERE id = :id",
        "ck_health_events_manure_heap",
    ),
    (
        "UPDATE health_events SET medicine_cautions = '[\"X\"]' WHERE id = :id",
        "ck_health_events_medicine_cautions",
    ),
    ("UPDATE health_events SET dosed_on = date WHERE id = :id", "ck_health_events_dosed_on"),
    ("UPDATE health_events SET dosed_on = date + 31 WHERE id = :id", "ck_health_events_dosed_on"),
    (
        "UPDATE health_events SET no_medicine_given = true WHERE id = :id",
        "ck_health_events_no_medicine_given",
    ),
)


@pytest.mark.parametrize(("statement", "constraint"), CHECK_FAILURES)
async def test_t46_the_checks_refuse_impossible_rows(
    client: httpx.AsyncClient, statement: str, constraint: str
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_goat(client, owner, "CHK-DB")
    (event,) = (
        await record(
            client, owner, animal_id=goat["id"], type="DEWORMING", product_name="Fenbendazole"
        )
    ).json()
    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            with pytest.raises(Exception, match=constraint):
                await connection.execute(text(statement), {"id": event["id"]})
        finally:
            await transaction.rollback()


async def test_t46_product_checks(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    product = await register_product(client, owner, "Panacur", ingredients=[("fenbendazole", 25)])
    own_goat = await make_goat(client, owner, "O-1")
    (own_event,) = (
        await record(
            client, owner, animal_id=own_goat["id"], type="DEWORMING", product_name="Fenbendazole"
        )
    ).json()
    other = await owner_with_farm(client, email="other@farm.in", farm_name="Other")
    goat = await make_goat(client, other, "X-1")
    (foreign_event,) = (
        await record(
            client, other, animal_id=goat["id"], type="DEWORMING", product_name="Fenbendazole"
        )
    ).json()
    foreign_product = await register_product(
        client, other, "Their Panacur", ingredients=[("fenbendazole", 25)]
    )
    failures = (
        (
            "INSERT INTO medicine_products (farm_id, name, name_key, kind, route) "
            "VALUES (:f, 'M', 'm', 'MEDICINE', 'XX')",
            "ck_medicine_products",
        ),
        (
            "INSERT INTO medicine_products (farm_id, name, name_key, kind, label_goat_meat_days) "
            "VALUES (:f, 'V', 'v', 'VACCINE', 366)",
            "ck_medicine_products_label_goat_days",
        ),
        (
            "INSERT INTO medicine_products (farm_id, name, name_key, kind, route, composition) "
            "VALUES (:f, 'Panacur', 'panacur', 'MEDICINE', 'ORAL', 'x')",
            "uq_medicine_products_farm_active_name",
        ),
        (
            "INSERT INTO medicine_products (farm_id, name, name_key, kind, route, composition, "
            "programmes) VALUES (:f, 'P', 'p', 'MEDICINE', 'ORAL', 'x', '[\"FMD\"]')",
            "ck_medicine_products_programmes",
        ),
        (
            "INSERT INTO medicine_products (farm_id, name, name_key, kind) "
            "VALUES (:f, 'Wrong Key', 'wrong', 'VACCINE')",
            "ck_medicine_products_name_key",
        ),
        (
            "INSERT INTO health_event_products (health_event_id, product_id, farm_id, position) "
            f"VALUES ({foreign_event['id']}, :p, :f, 1)",
            "fk_health_event_products_farm_event",
        ),
        # T48: a farm's record never links another farm's product, and a
        # product's contents never belong to another farm.
        (
            "INSERT INTO health_event_products (health_event_id, product_id, farm_id, position) "
            f"VALUES ({own_event['id']}, {foreign_product['id']}, :f, 1)",
            "fk_health_event_products_farm_product",
        ),
        (
            "INSERT INTO medicine_product_substances (product_id, substance, farm_id) "
            f"VALUES ({foreign_product['id']}, 'albendazole', :f)",
            "fk_medicine_product_substances_farm_product",
        ),
    )
    async with get_engine().connect() as connection:
        for statement, constraint in failures:
            transaction = await connection.begin()
            try:
                with pytest.raises(Exception, match=constraint):
                    await connection.execute(text(statement), {"f": farm_id, "p": product["id"]})
            finally:
                await transaction.rollback()
        transaction = await connection.begin()
        try:
            await connection.execute(
                text("UPDATE medicine_products SET archived_at = now() WHERE id = :p"),
                {"p": product["id"]},
            )
            await connection.execute(
                text(
                    "INSERT INTO medicine_products (farm_id, name, name_key, kind, route, "
                    "composition) VALUES (:f, 'Panacur', 'panacur', 'MEDICINE', 'ORAL', 'x')"
                ),
                {"f": farm_id},
            )
        finally:
            await transaction.rollback()
