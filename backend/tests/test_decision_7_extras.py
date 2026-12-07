"""decision-7-extras (UI decision 7): the 14-day 60:40 step-up for males moved
into Male kids, and the "kept for breeding" flag.

D1. Since animals-01 the day-45 release sends every bought male to MALE_KIDS,
where a male over 90 days old (an unknown age reads as 999) went straight from
the quarantine 75:25 at 3.0% DMI to the 50:50 finisher at 3.5%: for a 25 kg
Bakrid male, about 0.31 kg of concentrate on day 44 and 0.62 kg on day 46,
doubled overnight. Decision 7 asks for 60:40 for his first 14 days.

D2. The dashboard suggested selling every male in MALE_KIDS of 8 months and
24 kg, and the Bakrid advisory counted every finishing male, sires included;
nothing in the schema could say "kept for breeding".

D3. The ops simulation released every bought animal to FOUNDATION, graduated
sires only out of FOUNDATION and sold every male kid.

Every date in these tests is pinned: either a fixed calendar date, or one
derived from the release date the app itself recorded.
"""

from __future__ import annotations

from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select, text
from sqlalchemy.exc import IntegrityError

from app.db import get_engine, get_sessionmaker
from app.models import Animal, BucketMove, Farm, PurchaseBatch, WeightRecord
from app.models.feed_rules import (
    MALE_KIDS_STEP_UP_DAYS,
    male_kids_step_up,
    recipe_for_context,
)
from app.seed import BUCKET_DEFINITIONS
from app.services.feeding import feeding_plan
from app.simulation.daily_ops import (
    AnimalStartSpec,
    DailyOpsInput,
    DailyOpsParams,
    run_daily_ops,
)
from app.utils import add_months, today

from .conftest import BACKEND_DIR, owner_with_farm, provisioned_worker_login
from .test_animals_01_release_by_sex import batch_animals, finish_prerequisites
from .type_helpers import JsonObject, json_int, json_object, json_objects

MALE_KIDS = "MALE_KIDS"
LACTATING = "LACTATING_60_40"
FATTENING = "FATTENING_50_50"
STEP_UP_LINE = "MALE_KIDS:LACTATING_60_40:stepup"
SHARED_ALLOCATION = "MALE_KIDS:LACTATING_60_40"
MIGRATION_FILE = "a9c1e3f5b7d2_kept_for_breeding_and_release_exit_rule.py"
OLD_EXIT_RULE = "45-day protocol complete → FOUNDATION"
NEW_EXIT_RULE = (
    "45-day protocol complete → females to FOUNDATION, males to MALE_KIDS "
    "(pregnant does to their pregnancy pen)"
)
KEPT_REASON = "Kept for breeding: sire-ready (≥12 mo, ≥25 kg)"
FEMALE_REFUSAL = "Only a male can be kept for breeding."
SIRE_BATCH_REFUSAL = "Only a batch of males can be bought as breeding bucks."


# ---------------------------------------------------------------------------
# 1. The pure rule
# ---------------------------------------------------------------------------
def test_a_male_over_90_days_moved_in_eats_60_40_for_14_days() -> None:
    ref = date(2026, 6, 1)
    eight_months = add_months(ref, -8)
    for dob in (eight_months, None):
        for bucket_days in range(MALE_KIDS_STEP_UP_DAYS):
            assert (
                recipe_for_context(MALE_KIDS, dob, ref, bucket_days, moved_in=True) == LACTATING
            ), (dob, bucket_days)
        assert (
            recipe_for_context(MALE_KIDS, dob, ref, MALE_KIDS_STEP_UP_DAYS, moved_in=True)
            == FATTENING
        ), dob
        # An import's own placement is no move in: a grower entered at
        # go-live is already on the finisher.
        assert recipe_for_context(MALE_KIDS, dob, ref, 0, moved_in=False) == FATTENING, dob
    # A 70-day kid moved in 2 days ago stays on 60:40 by age, as before.
    assert recipe_for_context(MALE_KIDS, ref - timedelta(days=70), ref, 2) == LACTATING
    assert recipe_for_context(MALE_KIDS, ref - timedelta(days=70), ref, 2, moved_in=False) == (
        LACTATING
    )
    assert MALE_KIDS_STEP_UP_DAYS == 14


def test_the_step_up_helper_is_the_three_conditions() -> None:
    assert male_kids_step_up(91, 0, True)
    assert male_kids_step_up(999, 13, True)
    assert not male_kids_step_up(90, 0, True)  # on 60:40 by age, no step-up line
    assert not male_kids_step_up(91, 14, True)
    assert not male_kids_step_up(91, 0, False)
    # No other bucket steps up.
    ref = date(2026, 6, 1)
    assert recipe_for_context("FOUNDATION", None, ref, 0) == LACTATING
    assert recipe_for_context("BREEDING", None, ref, 0) == "MAINTENANCE_75_25"


# ---------------------------------------------------------------------------
# 2-4. The live plan
# ---------------------------------------------------------------------------
def _pinned_plan_date(monkeypatch: pytest.MonkeyPatch, plan_date: date) -> None:
    monkeypatch.setattr("app.api.feeding.today", lambda _timezone: plan_date)


async def _plan_lines(client: httpx.AsyncClient, headers: dict[str, str]) -> list[JsonObject]:
    resp = await client.get("/api/feeding/plan", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_objects(json_object(resp.json())["lines"])


def _male_kids(lines: list[JsonObject]) -> dict[tuple[object, object], JsonObject]:
    return {
        (line["recipe_code"], line["segment"]): line
        for line in lines
        if line["bucket"] == MALE_KIDS
    }


async def _bought_male_batch(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    """Three 8-month Bakrid males, 25 kg each on arrival, bought 44 days ago
    so the day-45 release is due today."""
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": (today() - timedelta(days=44)).isoformat(),
            "supplier": "Nizamabad Bakrid market",
            "count": 3,
            "sex": "M",
            "avg_age_months": 8,
            "individual_weights_kg": [25, 25, 25],
            "create_animals": True,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_int(json_object(resp.json())["id"])


async def _release(client: httpx.AsyncClient, headers: dict[str, str], batch_id: int) -> date:
    """Complete the batch's day-45 release; returns the release date the app
    recorded on the males' moves."""
    release_id = await finish_prerequisites(batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=headers)
    assert done.status_code == 200, done.text
    animals = await batch_animals(batch_id)
    assert {animal.current_bucket for animal in animals} == {MALE_KIDS}
    async with get_sessionmaker()() as db:
        moves = list(
            (
                await db.execute(
                    select(BucketMove).where(
                        BucketMove.animal_id.in_([animal.id for animal in animals]),
                        BucketMove.to_bucket == MALE_KIDS,
                    )
                )
            ).scalars()
        )
    assert len(moves) == 3
    assert {move.from_bucket for move in moves} == {"QUARANTINE"}
    (released_on,) = {move.effective_date for move in moves}
    assert released_on is not None
    return released_on


async def _weaned_kid(farm_id: int, *, age_on: date, age_days: int, moved_on: date) -> None:
    """A home-born male kid weaned into MALE_KIDS on ``moved_on``, ``age_days``
    old on ``age_on``, weighed at 14 kg the day before he moved."""
    async with get_sessionmaker()() as db:
        kid = Animal(
            farm_id=farm_id,
            tag_number="KID-70",
            breed="Osmanabadi",
            sex="M",
            source="BORN",
            current_bucket=MALE_KIDS,
            status="ACTIVE",
            date_of_birth=age_on - timedelta(days=age_days),
        )
        db.add(kid)
        await db.flush()
        db.add_all(
            [
                BucketMove(
                    animal_id=kid.id,
                    from_bucket="RECOVERY",
                    to_bucket=MALE_KIDS,
                    effective_date=moved_on,
                    reason="Weaning",
                ),
                WeightRecord(
                    farm_id=farm_id,
                    animal_id=kid.id,
                    date=moved_on - timedelta(days=1),
                    weight_kg=14.0,
                ),
            ]
        )
        await db.commit()


async def test_released_males_step_up_on_their_own_line_then_take_the_finisher(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id = await _bought_male_batch(client, headers)
    released_on = await _release(client, headers, batch_id)
    # A 70-day home kid weaned into the pen the day before the release.
    await _weaned_kid(
        farm_id,
        age_on=released_on + timedelta(days=1),
        age_days=70,
        moved_on=released_on - timedelta(days=1),
    )

    for day in (1, MALE_KIDS_STEP_UP_DAYS - 1):
        _pinned_plan_date(monkeypatch, released_on + timedelta(days=day))
        lines = _male_kids(await _plan_lines(client, headers))
        assert set(lines) == {(LACTATING, "STEP_UP"), (LACTATING, "ALL")}, (day, lines)
        males = lines[(LACTATING, "STEP_UP")]
        assert males["line_id"] == STEP_UP_LINE
        assert males["allocation_id"] == SHARED_ALLOCATION
        assert males["heads"] == 3
        assert males["mean_weight_kg"] == pytest.approx(25.0)
        assert males["basis"] == "weight"
        # 25 kg x 3.5% = 0.875 kg DM / 0.6612 (60:40 DM) = 1.323 -> 1.30 kg.
        assert males["kg_per_head"] == pytest.approx(1.30)
        assert males["dmi_target_kg_per_head"] == pytest.approx(0.875)
        assert males["editable"] is True
        kid = lines[(LACTATING, "ALL")]
        assert kid["line_id"] == "MALE_KIDS:LACTATING_60_40:all"
        assert kid["allocation_id"] == SHARED_ALLOCATION
        assert kid["heads"] == 1
        # The kid prices his own line: 14 kg x 3.5% = 0.49 / 0.6612 -> 0.75 kg.
        assert kid["mean_weight_kg"] == pytest.approx(14.0)
        assert kid["kg_per_head"] == pytest.approx(0.75)

    _pinned_plan_date(monkeypatch, released_on + timedelta(days=MALE_KIDS_STEP_UP_DAYS))
    lines = _male_kids(await _plan_lines(client, headers))
    assert set(lines) == {(FATTENING, "ALL"), (LACTATING, "ALL")}, lines
    finisher = lines[(FATTENING, "ALL")]
    assert finisher["heads"] == 3
    # 0.875 kg DM / 0.7010 (50:50 DM) = 1.248 -> 1.25 kg.
    assert finisher["kg_per_head"] == pytest.approx(1.25)
    assert lines[(LACTATING, "ALL")]["heads"] == 1


async def test_a_grower_imported_into_male_kids_is_on_the_finisher_from_day_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    entered_on = today()
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": "GROWER-1",
            "sex": "M",
            "source": "PURCHASED",
            "current_bucket": MALE_KIDS,
            "date_of_birth": add_months(entered_on, -8).isoformat(),
            "purchase_date": entered_on.isoformat(),
            "weight_kg": 22.0,
            "weight_date": entered_on.isoformat(),
            "historical_import_reason": "Go-live herd entry",
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    async with get_sessionmaker()() as db:
        (move,) = (
            await db.execute(
                select(BucketMove).where(BucketMove.animal_id == json_int(resp.json()["id"]))
            )
        ).scalars()
    assert move.from_bucket is None and move.effective_date == entered_on

    _pinned_plan_date(monkeypatch, entered_on + timedelta(days=1))
    lines = _male_kids(await _plan_lines(client, headers))
    assert set(lines) == {(FATTENING, "ALL")}, lines


async def test_the_sql_plan_and_the_pure_rule_agree_on_every_step_up_case(
    client: httpx.AsyncClient,
) -> None:
    """For every (days in the pen, age, moved in or not) the SQL plan puts each
    male on the recipe the pure rule gives, and the step-up males (and only
    they) on the STEP_UP segment."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    ref = date(2026, 6, 1)
    ages: tuple[int | None, ...] = (70, 90, 91, 240, None)
    bucket_days_cases = (0, 1, 13, 14, 30)
    expected: dict[tuple[str, str], int] = {}
    async with get_sessionmaker()() as db:
        for age in ages:
            for bucket_days in bucket_days_cases:
                for moved_in in (False, True):
                    tag = f"P-{age}-{bucket_days}-{int(moved_in)}"
                    dob = None if age is None else ref - timedelta(days=age)
                    animal = Animal(
                        farm_id=farm_id,
                        tag_number=tag,
                        breed="Osmanabadi",
                        sex="M",
                        source="BORN" if dob is not None else "PURCHASED",
                        current_bucket=MALE_KIDS,
                        status="ACTIVE",
                        date_of_birth=dob,
                    )
                    db.add(animal)
                    await db.flush()
                    db.add(
                        BucketMove(
                            animal_id=animal.id,
                            from_bucket="FOUNDATION" if moved_in else None,
                            to_bucket=MALE_KIDS,
                            effective_date=ref - timedelta(days=bucket_days),
                            reason="parity fixture",
                        )
                    )
                    recipe = recipe_for_context(MALE_KIDS, dob, ref, bucket_days, moved_in=moved_in)
                    age_days = age if age is not None else 999
                    segment = (
                        "STEP_UP" if male_kids_step_up(age_days, bucket_days, moved_in) else "ALL"
                    )
                    expected[(recipe, segment)] = expected.get((recipe, segment), 0) + 1
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        lines = await feeding_plan(db, farm, ref)
    actual = {
        (str(line["recipe_code"]), str(line["segment"])): int(line["heads"]) for line in lines
    }
    assert actual == expected
    assert expected[(LACTATING, "STEP_UP")] > 0


# ---------------------------------------------------------------------------
# 5. A batch bought as breeding bucks
# ---------------------------------------------------------------------------
async def _new_batch(
    client: httpx.AsyncClient, headers: dict[str, str], *, sex: str, **extra: object
) -> httpx.Response:
    return await client.post(
        "/api/purchases/new",
        json={
            "date": today().isoformat(),
            "count": 2,
            "sex": sex,
            "avg_age_months": 7,
            "create_animals": True,
            **extra,
        },
        headers=headers,
    )


async def test_a_breeding_sire_batch_is_males_only_and_keeps_its_animals(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    refused = await _new_batch(client, headers, sex="F", purpose="BREEDING_SIRE")
    assert refused.status_code == 422, refused.text
    assert SIRE_BATCH_REFUSAL in refused.text

    sires = await _new_batch(client, headers, sex="M", purpose="BREEDING_SIRE")
    assert sires.status_code == 201, sires.text
    assert sires.json()["purpose"] == "BREEDING_SIRE"
    sire_animals = await batch_animals(json_int(sires.json()["id"]))
    assert len(sire_animals) == 2 and all(animal.retain_as_sire for animal in sire_animals)

    fattening = await _new_batch(client, headers, sex="M")
    assert fattening.status_code == 201, fattening.text
    assert fattening.json()["purpose"] == "FATTENING"
    assert not any(
        animal.retain_as_sire for animal in await batch_animals(json_int(fattening.json()["id"]))
    )

    detail = await client.get(f"/api/purchases/{sires.json()['id']}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["batch"]["purpose"] == "BREEDING_SIRE"
    assert {row["retain_as_sire"] for row in detail.json()["animals"]} == {True}


# ---------------------------------------------------------------------------
# 6. The per-animal flag
# ---------------------------------------------------------------------------
async def _import(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    tag: str,
    *,
    sex: str,
    date_of_birth: date,
    bucket: str | None = None,
) -> JsonObject:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            "current_bucket": bucket or (MALE_KIDS if sex == "M" else "FOUNDATION"),
            "date_of_birth": date_of_birth.isoformat(),
            "historical_import_reason": "decision-7-extras fixture",
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def test_patch_keeps_a_live_male_for_breeding_and_refuses_a_female(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    born = date(2026, 1, 10)
    doe = await _import(client, headers, "KEEP-DOE", sex="F", date_of_birth=born)
    buck = await _import(client, headers, "KEEP-BUCK", sex="M", date_of_birth=born)
    assert buck["retain_as_sire"] is False

    refused = await client.patch(
        f"/api/animals/{doe['id']}", json={"retain_as_sire": True}, headers=headers
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == FEMALE_REFUSAL

    null = await client.patch(
        f"/api/animals/{buck['id']}", json={"retain_as_sire": None}, headers=headers
    )
    assert null.status_code == 422, null.text

    kept = await client.patch(
        f"/api/animals/{buck['id']}", json={"retain_as_sire": True}, headers=headers
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["retain_as_sire"] is True
    # Omitted leaves it unchanged.
    phenotype = await client.patch(
        f"/api/animals/{buck['id']}", json={"horned": True}, headers=headers
    )
    assert phenotype.status_code == 200, phenotype.text
    assert phenotype.json()["retain_as_sire"] is True
    profile = await client.get(f"/api/animals/{buck['id']}", headers=headers)
    assert profile.json()["animal"]["retain_as_sire"] is True
    listed = await client.get("/api/animals", headers=headers)
    rows = {row["tag_number"]: row for row in listed.json()["animals"]}
    assert rows["KEEP-BUCK"]["retain_as_sire"] is True
    assert rows["KEEP-DOE"]["retain_as_sire"] is False

    sold = await client.post(
        f"/api/animals/{buck['id']}/status",
        json={"new_status": "SOLD", "date": today().isoformat(), "sale_price": 9000.0},
        headers=headers,
    )
    assert sold.status_code == 200, sold.text
    after_sale = await client.patch(
        f"/api/animals/{buck['id']}", json={"retain_as_sire": False}, headers=headers
    )
    assert after_sale.status_code == 409, after_sale.text


# ---------------------------------------------------------------------------
# 7. The dashboard
# ---------------------------------------------------------------------------
FROZEN = date(2026, 3, 1)  # next Bakrid 2026-05-28; hold window from 2026-03-28


@pytest.fixture()
def frozen_dashboard_date(monkeypatch: pytest.MonkeyPatch) -> date:
    monkeypatch.setattr("app.services.dashboard.today", lambda _timezone: FROZEN)
    return FROZEN


async def _weigh(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: object, kg: float
) -> None:
    resp = await client.post(
        f"/api/animals/{animal_id}/weight",
        json={"weight_kg": kg, "date": date(2026, 2, 20).isoformat()},
        headers=headers,
    )
    assert resp.status_code in (200, 201), resp.text


async def _keep(client: httpx.AsyncClient, headers: dict[str, str], animal_id: object) -> None:
    resp = await client.patch(
        f"/api/animals/{animal_id}", json={"retain_as_sire": True}, headers=headers
    )
    assert resp.status_code == 200, resp.text


async def _dashboard(client: httpx.AsyncClient, headers: dict[str, str]) -> JsonObject:
    resp = await client.get("/api/dashboard", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def _suggested(dashboard: JsonObject) -> dict[str, tuple[Any, Any]]:
    return {
        row["animal"]["tag_number"]: (row["to"], row["reason"])
        for row in json_objects(dashboard["suggestions"])
    }


async def test_a_kept_finisher_is_neither_for_sale_nor_counted_for_bakrid(
    client: httpx.AsyncClient, frozen_dashboard_date: date
) -> None:
    headers = await owner_with_farm(client)
    # 8 months old on 2026-03-01 (finish 2026-03-30, inside the hold window),
    # 26 kg: a market-ready finisher by age and weight.
    born = date(2025, 6, 30)
    control = await _import(client, headers, "FIN-SELL", sex="M", date_of_birth=born)
    kept = await _import(client, headers, "FIN-KEEP", sex="M", date_of_birth=born)
    for animal in (control, kept):
        await _weigh(client, headers, animal["id"], 26.0)

    before = await _dashboard(client, headers)
    assert set(_suggested(before)) == {"FIN-SELL", "FIN-KEEP"}
    assert {to for to, _reason in _suggested(before).values()} == {"SELL"}
    assert before["advisory"]["args"]["count"] == 2

    await _keep(client, headers, kept["id"])
    after = await _dashboard(client, headers)
    assert set(_suggested(after)) == {"FIN-SELL"}
    assert after["suggestions_total"] == 1
    assert after["advisory"]["args"]["count"] == 1


async def test_a_kept_male_at_the_sire_gate_is_suggested_for_breeding(
    client: httpx.AsyncClient, frozen_dashboard_date: date
) -> None:
    headers = await owner_with_farm(client)
    sire = await _import(client, headers, "SIRE-12", sex="M", date_of_birth=date(2025, 3, 1))
    light = await _import(client, headers, "SIRE-LIGHT", sex="M", date_of_birth=date(2025, 3, 1))
    young = await _import(client, headers, "SIRE-YOUNG", sex="M", date_of_birth=date(2025, 3, 2))
    await _weigh(client, headers, sire["id"], 25.0)
    await _weigh(client, headers, light["id"], 24.9)
    await _weigh(client, headers, young["id"], 30.0)
    for animal in (sire, light, young):
        await _keep(client, headers, animal["id"])
    # A kept male still in FOUNDATION (released there before release by sex).
    legacy = await _import(client, headers, "SIRE-FDN", sex="M", date_of_birth=date(2025, 1, 1))
    await _weigh(client, headers, legacy["id"], 27.0)
    await _keep(client, headers, legacy["id"])
    async with get_sessionmaker()() as db:
        await db.execute(
            text("UPDATE animals SET current_bucket = 'FOUNDATION' WHERE id = :id"),
            {"id": legacy["id"]},
        )
        await db.commit()

    owner_view = _suggested(await _dashboard(client, headers))
    assert owner_view == {
        "SIRE-12": ("BREEDING", KEPT_REASON),
        "SIRE-FDN": ("BREEDING", KEPT_REASON),
    }

    # The Animal Mover sees animals but holds no breeding.view.
    team = await client.get("/api/team", headers=headers)
    assert team.status_code == 200, team.text
    (mover,) = [row for row in team.json()["roles"] if row["code"] == "MOVER"]
    assert "animals.view" in mover["permissions"]
    assert "breeding.view" not in mover["permissions"]
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Mover",
            "email": "mover-d7@farm.in",
            "password": "workerpass123",
            "role_id": mover["id"],
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    worker, _ = await provisioned_worker_login(client, "mover-d7@farm.in", "workerpass123")
    mover_view = await _dashboard(client, worker | {"X-Farm-Id": headers["X-Farm-Id"]})
    assert _suggested(mover_view) == {}
    assert mover_view["suggestions_total"] == 0


# ---------------------------------------------------------------------------
# 8. The migration, both directions
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("decision_7_extras_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _exit_rule(connection: Connection) -> str:
    return str(
        connection.execute(
            text("SELECT exit_rule FROM bucket_definitions WHERE code = 'QUARANTINE'")
        ).scalar_one()
    )


def _set_exit_rule(connection: Connection, value: str) -> None:
    connection.execute(
        text("UPDATE bucket_definitions SET exit_rule = :value WHERE code = 'QUARANTINE'"),
        {"value": value},
    )


def _refused(connection: Connection, sql: str, params: dict[str, object]) -> bool:
    savepoint = connection.begin_nested()
    try:
        connection.execute(text(sql), params)
    except IntegrityError:
        savepoint.rollback()
        return True
    savepoint.rollback()
    return False


def _columns(connection: Connection) -> set[tuple[str, str]]:
    return {
        (str(table), str(column))
        for table, column in connection.execute(
            text(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE (table_name, column_name) IN "
                "(('animals', 'retain_as_sire'), ('purchase_batches', 'purpose'))"
            )
        ).all()
    }


async def test_the_revision_adds_the_flags_and_rewrites_only_the_seeded_exit_rule(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await _import(client, headers, "MIG-DOE", sex="F", date_of_birth=date(2025, 1, 1))
    female_batch = await _new_batch(client, headers, sex="F")
    assert female_batch.status_code == 201, female_batch.text
    seeded = next(row for row in BUCKET_DEFINITIONS if row[0].value == "QUARANTINE")
    assert seeded[3] == NEW_EXIT_RULE

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            # The database is at head: the new seeded text.
            assert await connection.run_sync(_exit_rule) == NEW_EXIT_RULE
            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_columns) == set()
            assert await connection.run_sync(_exit_rule) == OLD_EXIT_RULE

            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_columns) == {
                ("animals", "retain_as_sire"),
                ("purchase_batches", "purpose"),
            }
            assert await connection.run_sync(_exit_rule) == NEW_EXIT_RULE
            flags = (
                await connection.execute(
                    text("SELECT retain_as_sire FROM animals WHERE farm_id = :farm"),
                    {"farm": farm_id},
                )
            ).scalars()
            assert set(flags) == {False}
            purposes = (
                await connection.execute(
                    text("SELECT purpose FROM purchase_batches WHERE farm_id = :farm"),
                    {"farm": farm_id},
                )
            ).scalars()
            assert set(purposes) == {"FATTENING"}
            assert await connection.run_sync(
                _refused,
                "UPDATE animals SET retain_as_sire = true WHERE id = :id",
                {"id": doe["id"]},
            )
            assert await connection.run_sync(
                _refused,
                "UPDATE purchase_batches SET purpose = 'BREEDING_SIRE' WHERE id = :id",
                {"id": female_batch.json()["id"]},
            )
            assert await connection.run_sync(
                _refused,
                "UPDATE purchase_batches SET purpose = 'BREEDING' WHERE id = :id",
                {"id": female_batch.json()["id"]},
            )

            # An owner-edited rule is left alone both ways.
            await connection.run_sync(_set_exit_rule, "Vet clears each goat → FOUNDATION")
            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_exit_rule) == "Vet clears each goat → FOUNDATION"
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_exit_rule) == "Vet clears each goat → FOUNDATION"
        finally:
            await transaction.rollback()


def test_the_revision_chains_onto_the_previous_head() -> None:
    migration = _load_migration()
    assert migration.revision == "a9c1e3f5b7d2"
    assert migration.down_revision == "f2a4c6e8b0d3"


def test_restore_floor_knows_the_new_revision() -> None:
    import subprocess

    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    allowed = subprocess.run(
        ["bash", str(script), "a9c1e3f5b7d2"], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr


async def test_the_database_refuses_a_kept_female_and_a_female_sire_batch(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        db.add(
            Animal(
                farm_id=farm_id,
                tag_number="CK-DOE",
                sex="F",
                source="PURCHASED",
                current_bucket="FOUNDATION",
                status="ACTIVE",
                retain_as_sire=True,
            )
        )
        with pytest.raises(IntegrityError, match="ck_animals_retain_as_sire_male"):
            await db.commit()
    async with get_sessionmaker()() as db:
        db.add(PurchaseBatch(farm_id=farm_id, count=1, sex="F", purpose="BREEDING_SIRE"))
        with pytest.raises(IntegrityError, match="ck_purchase_batches_purpose"):
            await db.commit()


# ---------------------------------------------------------------------------
# 9. The ops simulation
# ---------------------------------------------------------------------------
_CALM = DailyOpsParams(
    conception_rate=1.0,
    stillbirth_rate=0.0,
    abortion_rate=0.0,
    kid_pre_weaning_mortality=0.0,
    kid_post_weaning_mortality=0.0,
    grower_annual_mortality=0.0,
    adult_annual_mortality=0.0,
)


def _male_kids_recipes(result: Any, day: int) -> set[str]:
    record = result.days[day - 1]
    return {
        line.recipe for line in record.feeding if line.building == MALE_KIDS and line.heads >= 1
    }


def test_a_bought_male_is_released_to_male_kids_and_stepped_up_for_14_days() -> None:
    # Arrived 40 days before day 1: protocol day 45 is day 5.
    payload = DailyOpsInput(
        start_date=date(2026, 3, 1),
        horizon_days=30,
        animals=[
            AnimalStartSpec(
                tag="Q-M", sex="M", bucket="QUARANTINE", age_months=7, days_in_bucket=40
            ),
            AnimalStartSpec(
                tag="Q-F", sex="F", bucket="QUARANTINE", age_months=7, days_in_bucket=40
            ),
        ],
        params=_CALM,
    )
    result = run_daily_ops(payload)
    moves = {
        (move.tag, move.to_bucket, move.context) for record in result.days for move in record.moves
    }
    assert ("Q-M", MALE_KIDS, "quarantine_release") in moves
    assert ("Q-F", "FOUNDATION", "quarantine_release") in moves
    release_day = next(
        record.day for record in result.days for move in record.moves if move.tag == "Q-M"
    )
    assert release_day == 5
    titles = [task.headline for task in result.days[release_day - 1].tasks]
    assert (
        "Release Q-M to MALE_KIDS — Day 45: 10% zinc sulfate footbath → release to MALE_KIDS"
        in titles
    ), titles
    assert (
        "Release Q-F to FOUNDATION — Day 45: 10% zinc sulfate footbath → release to FOUNDATION"
        in titles
    ), titles
    # Released on day 5 after the morning feed: days 6..18 are his first 13
    # full days (bucket days 1..13); day 19 is his 14th day in the pen.
    for day in range(release_day + 1, release_day + MALE_KIDS_STEP_UP_DAYS):
        assert _male_kids_recipes(result, day) == {LACTATING}, day
    assert _male_kids_recipes(result, release_day + MALE_KIDS_STEP_UP_DAYS) == {FATTENING}
    assert any("a male to MALE_KIDS" in note for note in result.notes), result.notes


def test_a_kept_male_kid_is_not_sold_and_graduates_to_breeding_at_12_months() -> None:
    payload = DailyOpsInput(
        start_date=date(2026, 3, 1),
        horizon_days=200,
        animals=[
            AnimalStartSpec(
                tag="SIRE", sex="M", bucket="MALE_KIDS", age_months=7, retain_as_sire=True
            ),
            AnimalStartSpec(tag="MEAT", sex="M", bucket="MALE_KIDS", age_months=7),
        ],
        params=_CALM,
    )
    result = run_daily_ops(payload)
    journeys = {journey.tag: journey for journey in result.journeys}
    meat, sire = journeys["MEAT"], journeys["SIRE"]
    assert meat.final_status == "SOLD"
    assert sire.final_status == "ACTIVE" and sire.final_bucket == "BREEDING"
    (hop,) = sire.hops
    assert (hop.from_bucket, hop.to_bucket, hop.context) == (MALE_KIDS, "BREEDING", "manual")
    # 12 months from a 7-month start (dob = day 1 - round(7 x 30.4375)).
    assert hop.day == 154
    assert sire.exit_kind is None
    assert all("Home-born males are sold" not in note for note in result.notes)
    assert any("No buck stood in BREEDING at the start" in note for note in result.notes)


def test_a_start_male_in_foundation_or_a_kept_female_is_refused() -> None:
    with pytest.raises(ValueError, match="Only female animals may start in FOUNDATION"):
        AnimalStartSpec(tag="M-FDN", sex="M", bucket="FOUNDATION", age_months=11)
    with pytest.raises(ValueError, match="Only a male can be kept for breeding"):
        AnimalStartSpec(
            tag="F-KEEP", sex="F", bucket="FOUNDATION", age_months=8, retain_as_sire=True
        )


def test_an_unkept_bought_male_is_no_future_sire() -> None:
    payload = DailyOpsInput(
        start_date=date(2026, 3, 1),
        horizon_days=7,
        animals=[AnimalStartSpec(tag="Q-M", sex="M", bucket="QUARANTINE", age_months=11)],
        params=_CALM,
    )
    result = run_daily_ops(payload)
    assert any("No buck in this herd" in note for note in result.notes)
    assert any("Home-born males are sold at the meat age" in note for note in result.notes)

    kept = DailyOpsInput(
        start_date=date(2026, 3, 1),
        horizon_days=7,
        animals=[
            AnimalStartSpec(
                tag="Q-M", sex="M", bucket="QUARANTINE", age_months=11, retain_as_sire=True
            )
        ],
        params=_CALM,
    )
    kept_notes = run_daily_ops(kept).notes
    assert any("No buck stood in BREEDING at the start" in note for note in kept_notes)
    assert all("Home-born males are sold" not in note for note in kept_notes)
