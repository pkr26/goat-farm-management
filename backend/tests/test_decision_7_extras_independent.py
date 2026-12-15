"""decision-7-extras, independent verification (round 1).

The implementer's own tests drive the day-45 release, a 50-case pure/SQL
parity grid, the purchase purpose, the PATCH and the dashboard. These cases
aim at what they leave out:

* every other real move in (the FOUNDATION clean-up move by hand, an orphan
  weaning when the dam dies, a late weaning that crosses day 91), through the
  API where the app records the move;
* the step-up line under a fixed farm ration and on the unweighed default;
  no other pen ever gets a STEP_UP line;
* a BREEDING_SIRE batch end to end: released, stepped up, never suggested for
  sale and never counted for the Bakrid hold while still in quarantine;
* the purchase purpose's validation, listing and idempotent replay;
* PATCH tenancy, permissions and strict booleans; the flag survives a move;
* the dashboard's sire rule against a pen it must not read, a weight recorded
  after the dashboard date, and a caller without breeding.view;
* the migration over pre-existing rows (flags, a sire batch, a NULL rule,
  other pens' rules) and in offline (--sql) mode;
* the ops simulation for a kept and an unkept bought male, and a grower
  imported straight into Male kids.

Every date is pinned: a fixed calendar date, or one derived from the date the
app itself recorded on a move or a batch.
"""

from __future__ import annotations

import io
from datetime import date, datetime, time, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, select, text

from app.db import get_engine, get_sessionmaker
from app.models import Animal, BucketMove, Farm, PurchaseBatch, WeightRecord
from app.models.feed_rules import MALE_KIDS_STEP_UP_DAYS, recipe_for_context, seeded_flat_kg
from app.services.feeding import feeding_plan, recipe_for_animal
from app.simulation.daily_ops import (
    AnimalStartSpec,
    DailyOpsInput,
    DailyOpsParams,
    run_daily_ops,
)
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm, provisioned_worker_login
from .test_animals_01_release_by_sex import batch_animals, finish_prerequisites
from .type_helpers import JsonObject, json_int, json_object, json_objects

MALE_KIDS = "MALE_KIDS"
LACTATING = "LACTATING_60_40"
FATTENING = "FATTENING_50_50"
MIGRATION_FILE = "a9c1e3f5b7d2_kept_for_breeding_and_release_exit_rule.py"
OLD_EXIT_RULE = "45-day protocol complete → FOUNDATION"
NEW_EXIT_RULE = (
    "45-day protocol complete → females to FOUNDATION, males to MALE_KIDS "
    "(pregnant does to their pregnancy pen)"
)
KEPT_REASON = "Kept for breeding: sire-ready (≥12 mo, ≥25 kg)"
SIRE_BATCH_REFUSAL = "Only a batch of males can be bought as breeding bucks."
FIXED_REF = date(2026, 6, 1)


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------
async def _seed_animal(
    farm_id: int,
    tag: str,
    *,
    sex: str = "M",
    bucket: str = MALE_KIDS,
    dob: date | None,
    from_bucket: str | None,
    moved_on: date,
    weight_kg: float | None = None,
    weighed_on: date | None = None,
    dam_id: int | None = None,
    source: str = "PURCHASED",
) -> int:
    """One ACTIVE animal whose latest (only) BucketMove placed it in
    ``bucket`` on ``moved_on`` from ``from_bucket`` (None: its own entry)."""
    async with get_sessionmaker()() as db:
        animal = Animal(
            farm_id=farm_id,
            tag_number=tag,
            breed="Osmanabadi",
            sex=sex,
            source=source,
            current_bucket=bucket,
            status="ACTIVE",
            date_of_birth=dob,
            dam_id=dam_id,
        )
        db.add(animal)
        await db.flush()
        db.add(
            BucketMove(
                animal_id=animal.id,
                from_bucket=from_bucket,
                to_bucket=bucket,
                effective_date=moved_on,
                reason="independent fixture",
            )
        )
        if weight_kg is not None:
            db.add(
                WeightRecord(
                    farm_id=farm_id,
                    animal_id=animal.id,
                    date=weighed_on or moved_on,
                    weight_kg=weight_kg,
                )
            )
        await db.commit()
        return animal.id


async def _plan(farm_id: int, ref: date) -> list[dict[str, Any]]:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return await feeding_plan(db, farm, ref)


def _lines_of(lines: list[dict[str, Any]], bucket: str) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (str(line["recipe_code"]), str(line["segment"])): line
        for line in lines
        if line["bucket"] == bucket
    }


async def _move_date(animal_id: int, to_bucket: str) -> date:
    """The effective date the app recorded on the animal's move into
    ``to_bucket``."""
    async with get_sessionmaker()() as db:
        moves = list(
            (
                await db.execute(
                    select(BucketMove).where(
                        BucketMove.animal_id == animal_id, BucketMove.to_bucket == to_bucket
                    )
                )
            ).scalars()
        )
    assert len(moves) == 1, moves
    assert moves[0].effective_date is not None
    return moves[0].effective_date


async def _mover_headers(client: httpx.AsyncClient, owner: dict[str, str]) -> dict[str, str]:
    """A provisioned Animal Mover (animals.view, no animals.create, no
    breeding.view) on the owner's farm."""
    team = await client.get("/api/team", headers=owner)
    assert team.status_code == 200, team.text
    (mover,) = [row for row in team.json()["roles"] if row["code"] == "MOVER"]
    assert "animals.create" not in mover["permissions"]
    assert "breeding.view" not in mover["permissions"]
    created = await client.post(
        "/api/team/workers",
        json={
            "name": "Mover",
            "email": "mover-d7-indep@farm.in",
            "password": "workerpass123",
            "role_id": mover["id"],
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    worker, _ = await provisioned_worker_login(client, "mover-d7-indep@farm.in", "workerpass123")
    return worker | {"X-Farm-Id": owner["X-Farm-Id"]}


# ---------------------------------------------------------------------------
# 1. Every real move in starts the step-up (through the app's own move paths)
# ---------------------------------------------------------------------------
async def test_a_male_moved_out_of_foundation_by_hand_steps_up_on_his_own_line(
    client: httpx.AsyncClient,
) -> None:
    """The FOUNDATION -> MALE_KIDS clean-up move (a bought male released
    before release by sex) is a real move in: 60:40 on the STEP_UP line for
    14 days, sized on his own weight, then the finisher."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    start = today()
    buck = await _seed_animal(
        farm_id,
        "FDN-BUCK",
        bucket="FOUNDATION",
        dob=start - timedelta(days=300),
        from_bucket="QUARANTINE",
        moved_on=start - timedelta(days=60),
        weight_kg=27.0,
        weighed_on=start - timedelta(days=1),
    )
    moved = await client.post(
        f"/api/animals/{buck}/move", json={"to_bucket": MALE_KIDS}, headers=owner
    )
    assert moved.status_code == 200, moved.text
    moved_on = await _move_date(buck, MALE_KIDS)

    for day in (0, MALE_KIDS_STEP_UP_DAYS - 1):
        lines = _lines_of(await _plan(farm_id, moved_on + timedelta(days=day)), MALE_KIDS)
        assert set(lines) == {(LACTATING, "STEP_UP")}, (day, lines)
        line = lines[(LACTATING, "STEP_UP")]
        assert line["heads"] == 1
        assert line["mean_weight_kg"] == pytest.approx(27.0)
        # 27 kg x 3.5% DMI = 0.945 kg dry matter.
        assert line["dmi_target_kg_per_head"] == pytest.approx(0.945)
        assert line["line_id"] == "MALE_KIDS:LACTATING_60_40:stepup"
    lines = _lines_of(
        await _plan(farm_id, moved_on + timedelta(days=MALE_KIDS_STEP_UP_DAYS)), MALE_KIDS
    )
    assert set(lines) == {(FATTENING, "ALL")}, lines


async def test_an_orphan_weaned_male_over_90_days_steps_up(client: httpx.AsyncClient) -> None:
    """A 100-day kid still with his dam in RECOVERY is early-weaned into
    MALE_KIDS when she dies (the status route's orphan move): a real move in,
    so he is not doubled straight onto the finisher."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    start = today()
    dam = await _seed_animal(
        farm_id,
        "DAM-1",
        sex="F",
        bucket="RECOVERY",
        dob=start - timedelta(days=3 * 365),
        from_bucket=None,
        moved_on=start - timedelta(days=100),
        source="BORN",
    )
    kid = await _seed_animal(
        farm_id,
        "KID-100",
        bucket="RECOVERY",
        dob=start - timedelta(days=100),
        from_bucket=None,
        moved_on=start - timedelta(days=100),
        dam_id=dam,
        weight_kg=16.0,
        weighed_on=start - timedelta(days=2),
        source="BORN",
    )
    died = await client.post(
        f"/api/animals/{dam}/status", json={"new_status": "DEAD"}, headers=owner
    )
    assert died.status_code == 200, died.text
    moved_on = await _move_date(kid, MALE_KIDS)
    async with get_sessionmaker()() as db:
        (move,) = (
            await db.execute(
                select(BucketMove).where(
                    BucketMove.animal_id == kid, BucketMove.to_bucket == MALE_KIDS
                )
            )
        ).scalars()
        assert move.from_bucket == "RECOVERY"

    for day in (1, MALE_KIDS_STEP_UP_DAYS - 1):
        lines = _lines_of(await _plan(farm_id, moved_on + timedelta(days=day)), MALE_KIDS)
        assert set(lines) == {(LACTATING, "STEP_UP")}, (day, lines)
        assert lines[(LACTATING, "STEP_UP")]["mean_weight_kg"] == pytest.approx(16.0)
    lines = _lines_of(
        await _plan(farm_id, moved_on + timedelta(days=MALE_KIDS_STEP_UP_DAYS)), MALE_KIDS
    )
    assert set(lines) == {(FATTENING, "ALL")}, lines


async def test_a_kid_weaned_at_85_days_crosses_onto_the_step_up_line_at_day_91(
    client: httpx.AsyncClient,
) -> None:
    """Boundary of the spec's rule (age > 90 AND moved in AND < 14 days in
    the pen): a kid weaned late at 85 days is on 60:40 by age to day 90 (ALL
    line), on the STEP_UP line from day 91 to his 13th day in the pen, and on
    the finisher from his 14th. The pure rule says the same."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    weaned_on = FIXED_REF
    dob = weaned_on - timedelta(days=85)
    await _seed_animal(
        farm_id,
        "LATE-WEAN",
        dob=dob,
        from_bucket="RECOVERY",
        moved_on=weaned_on,
        weight_kg=15.0,
        weighed_on=weaned_on,
        source="BORN",
    )
    expected = {
        5: (LACTATING, "ALL"),  # day 90 of age
        6: (LACTATING, "STEP_UP"),  # day 91 of age, 6 days in the pen
        13: (LACTATING, "STEP_UP"),
        14: (FATTENING, "ALL"),
    }
    for days_in_pen, key in expected.items():
        ref = weaned_on + timedelta(days=days_in_pen)
        lines = _lines_of(await _plan(farm_id, ref), MALE_KIDS)
        assert set(lines) == {key}, (days_in_pen, lines)
        assert recipe_for_context(MALE_KIDS, dob, ref, days_in_pen, moved_in=True) == key[0]


async def test_a_fixed_male_kids_ration_feeds_the_step_up_line_too(
    client: httpx.AsyncClient,
) -> None:
    """A farm ration fixed for MALE_KIDS replaces the automatic amount on the
    STEP_UP line as on the ALL lines; the line stays editable and still
    reports its own weighed need."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ref = FIXED_REF
    await _seed_animal(
        farm_id,
        "STEP-25",
        dob=ref - timedelta(days=240),
        from_bucket="QUARANTINE",
        moved_on=ref - timedelta(days=2),
        weight_kg=25.0,
        weighed_on=ref - timedelta(days=3),
    )
    await _seed_animal(
        farm_id,
        "FIN-25",
        dob=ref - timedelta(days=240),
        from_bucket="QUARANTINE",
        moved_on=ref - timedelta(days=40),
        weight_kg=25.0,
        weighed_on=ref - timedelta(days=3),
    )
    automatic = _lines_of(await _plan(farm_id, ref), MALE_KIDS)
    assert set(automatic) == {(LACTATING, "STEP_UP"), (FATTENING, "ALL")}, automatic
    auto_step = automatic[(LACTATING, "STEP_UP")]
    assert auto_step["setting_source"] == "default"
    assert auto_step["basis"] == "weight"

    saved = await client.post(
        "/api/feeding/settings",
        json={"bucket": MALE_KIDS, "daily_kg_per_head": 1.1},
        headers=owner,
    )
    assert saved.status_code == 204, saved.text
    fixed = _lines_of(await _plan(farm_id, ref), MALE_KIDS)
    step = fixed[(LACTATING, "STEP_UP")]
    assert step["kg_per_head"] == pytest.approx(1.1)
    assert step["setting_source"] == "override"
    assert step["setting_kg_per_head"] == pytest.approx(1.1)
    assert step["basis"] == "flat"
    assert step["editable"] is True
    assert step["automatic_kg_per_head"] == pytest.approx(auto_step["kg_per_head"])
    assert step["mean_weight_kg"] == pytest.approx(25.0)
    assert step["dmi_target_kg_per_head"] == pytest.approx(0.875)
    assert step["daily_kg"] == pytest.approx(1.1)
    assert fixed[(FATTENING, "ALL")]["kg_per_head"] == pytest.approx(1.1)


async def test_unweighed_step_up_males_get_the_frame_builder_default_at_equal_dry_matter(
    client: httpx.AsyncClient,
) -> None:
    """With no scale reading the STEP_UP line takes the same amount as the
    61-90-day kids' 60:40 line: the MALE_KIDS seeded default re-expressed at
    equal dry matter, not the finisher's as-fed kg."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ref = FIXED_REF
    await _seed_animal(
        farm_id,
        "STEP-NW",
        dob=None,
        from_bucket="QUARANTINE",
        moved_on=ref - timedelta(days=1),
    )
    await _seed_animal(
        farm_id,
        "KID-NW",
        dob=ref - timedelta(days=70),
        from_bucket="RECOVERY",
        moved_on=ref - timedelta(days=10),
        source="BORN",
    )
    await _seed_animal(
        farm_id,
        "FIN-NW",
        dob=ref - timedelta(days=300),
        from_bucket=None,
        moved_on=ref - timedelta(days=100),
    )
    lines = _lines_of(await _plan(farm_id, ref), MALE_KIDS)
    assert set(lines) == {(LACTATING, "STEP_UP"), (LACTATING, "ALL"), (FATTENING, "ALL")}
    step, kid, finisher = (
        lines[(LACTATING, "STEP_UP")],
        lines[(LACTATING, "ALL")],
        lines[(FATTENING, "ALL")],
    )
    for line in (step, kid, finisher):
        assert line["basis"] == "flat"
        assert line["heads"] == 1
        assert line["mean_weight_kg"] is None
    assert step["kg_per_head"] == pytest.approx(kid["kg_per_head"])
    assert step["kg_per_head"] == pytest.approx(seeded_flat_kg(MALE_KIDS, LACTATING))
    assert finisher["kg_per_head"] == pytest.approx(seeded_flat_kg(MALE_KIDS, FATTENING))
    # Equal dry matter, within the 0.05 kg as-fed grid.
    assert step["dm_kg_per_head"] == pytest.approx(finisher["dm_kg_per_head"], abs=0.04)
    # One ration to dispense: both 60:40 lines share the allocation.
    assert step["allocation_id"] == kid["allocation_id"] == "MALE_KIDS:LACTATING_60_40"


async def test_no_pen_but_male_kids_ever_gets_a_step_up_line(client: httpx.AsyncClient) -> None:
    """A female released to FOUNDATION yesterday, a doeling weaned into
    FEMALE_KIDS at 100 days, a buck graduated into BREEDING yesterday and a
    male still in QUARANTINE are all moved in recently and over 90 days: none
    is on a STEP_UP line, and their recipes are unchanged."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    ref = FIXED_REF
    await _seed_animal(
        farm_id,
        "F-FDN",
        sex="F",
        bucket="FOUNDATION",
        dob=ref - timedelta(days=240),
        from_bucket="QUARANTINE",
        moved_on=ref - timedelta(days=1),
        weight_kg=22.0,
    )
    await _seed_animal(
        farm_id,
        "F-FK",
        sex="F",
        bucket="FEMALE_KIDS",
        dob=ref - timedelta(days=100),
        from_bucket="RECOVERY",
        moved_on=ref - timedelta(days=1),
        source="BORN",
    )
    await _seed_animal(
        farm_id,
        "M-BRD",
        bucket="BREEDING",
        dob=ref - timedelta(days=400),
        from_bucket=MALE_KIDS,
        moved_on=ref - timedelta(days=1),
        weight_kg=30.0,
    )
    await _seed_animal(
        farm_id,
        "M-QUA",
        bucket="QUARANTINE",
        dob=ref - timedelta(days=240),
        from_bucket=None,
        moved_on=ref - timedelta(days=10),
    )
    lines = await _plan(farm_id, ref)
    assert all(line["segment"] != "STEP_UP" for line in lines), lines
    by_bucket = {
        str(line["bucket"]): (str(line["recipe_code"]), str(line["segment"])) for line in lines
    }
    assert by_bucket == {
        "FOUNDATION": (LACTATING, "ALL"),
        "FEMALE_KIDS": (LACTATING, "ALL"),
        "BREEDING": ("MAINTENANCE_75_25", "MALE"),
        "QUARANTINE": ("MAINTENANCE_75_25", "ALL"),
    }


# ---------------------------------------------------------------------------
# 2. A batch bought as breeding bucks, end to end
# ---------------------------------------------------------------------------
async def _male_batch(
    client: httpx.AsyncClient,
    owner: dict[str, str],
    *,
    bought_on: date,
    purpose: str | None,
    count: int,
    avg_age_months: float = 8,
    weights: list[float] | None = None,
) -> int:
    body: dict[str, object] = {
        "date": bought_on.isoformat(),
        "supplier": "Nizamabad Bakrid market",
        "count": count,
        "sex": "M",
        "avg_age_months": avg_age_months,
        "create_animals": True,
    }
    if weights is not None:
        body["individual_weights_kg"] = weights
    if purpose is not None:
        body["purpose"] = purpose
    resp = await client.post("/api/purchases/new", json=body, headers=owner)
    assert resp.status_code == 201, resp.text
    return json_int(json_object(resp.json())["id"])


async def _release(client: httpx.AsyncClient, owner: dict[str, str], batch_id: int) -> date:
    release_id = await finish_prerequisites(batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    animals = await batch_animals(batch_id)
    assert {animal.current_bucket for animal in animals} == {MALE_KIDS}
    dates = {await _move_date(animal.id, MALE_KIDS) for animal in animals}
    (released_on,) = dates
    return released_on


async def test_a_released_sire_batch_steps_up_but_is_never_suggested_for_sale(
    client: httpx.AsyncClient,
) -> None:
    """Two male batches of 8-month, 25 kg Bakrid-market goats, one for
    fattening and one bought as breeding bucks, released on day 45. Both step
    up on the one STEP_UP line; the dashboard suggests selling only the
    fattening males, each kept male stays flagged after the release."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought_on = today() - timedelta(days=44)
    meat = await _male_batch(
        client, owner, bought_on=bought_on, purpose=None, count=3, weights=[25, 25, 25]
    )
    sires = await _male_batch(
        client, owner, bought_on=bought_on, purpose="BREEDING_SIRE", count=2, weights=[25, 25]
    )
    released = {await _release(client, owner, meat), await _release(client, owner, sires)}
    (released_on,) = released
    kept = await batch_animals(sires)
    assert all(animal.retain_as_sire for animal in kept)
    assert not any(animal.retain_as_sire for animal in await batch_animals(meat))

    lines = _lines_of(await _plan(farm_id, released_on + timedelta(days=1)), MALE_KIDS)
    assert set(lines) == {(LACTATING, "STEP_UP")}, lines
    assert lines[(LACTATING, "STEP_UP")]["heads"] == 5

    dashboard = await client.get("/api/dashboard", headers=owner)
    assert dashboard.status_code == 200, dashboard.text
    suggested = {
        row["animal"]["id"]: row["to"] for row in json_objects(dashboard.json()["suggestions"])
    }
    meat_ids = {animal.id for animal in await batch_animals(meat)}
    assert suggested == dict.fromkeys(meat_ids, "SELL"), suggested
    assert dashboard.json()["suggestions_total"] == 3


FROZEN = date(2026, 3, 1)  # next Bakrid 2026-05-28; the hold window opens 2026-03-28


@pytest.fixture()
def frozen_dashboard(monkeypatch: pytest.MonkeyPatch) -> date:
    monkeypatch.setattr("app.services.dashboard.today", lambda _timezone: FROZEN)
    return FROZEN


async def test_a_sire_batch_in_quarantine_is_not_counted_for_the_bakrid_hold(
    client: httpx.AsyncClient, frozen_dashboard: date
) -> None:
    """The Bakrid advisory counts males in any pen but BREEDING, quarantine
    included. A batch bought as breeding bucks is kept from the day it
    arrives, so its males never swell the festival count; the fattening batch
    bought the same day is counted (control). Since planning-02 these
    finishers, about 11 months old on Bakrid day, count as too young for
    Qurbani (bakrid_too_young), not as males to hold for the festival."""
    owner = await owner_with_farm(client)
    bought_on = date(2026, 2, 1)
    meat = await _male_batch(
        client, owner, bought_on=bought_on, purpose="FATTENING", count=3, avg_age_months=7
    )
    sires = await _male_batch(
        client, owner, bought_on=bought_on, purpose="BREEDING_SIRE", count=2, avg_age_months=7
    )
    for batch_id in (meat, sires):
        for animal in await batch_animals(batch_id):
            assert animal.current_bucket == "QUARANTINE"
            # 7 months on 2026-02-01: born about 2025-07-01, so they finish
            # (9 months, about 2026-04-01) before Bakrid but are under 12 on
            # the day.
            assert animal.estimated_dob is not None
            assert date(2025, 6, 2) <= animal.estimated_dob <= date(2025, 7, 28)
    resp = await client.get("/api/dashboard", headers=owner)
    assert resp.status_code == 200, resp.text
    advisory = json_object(resp.json()["advisory"])
    assert advisory["key"] == "bakrid_too_young"
    assert advisory["args"]["count"] == 3


# ---------------------------------------------------------------------------
# 3. The purchase purpose: validation, listing, replay
# ---------------------------------------------------------------------------
async def test_the_purchase_purpose_is_validated_and_listed(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    base: dict[str, object] = {"date": FROZEN.isoformat(), "count": 2, "create_animals": False}

    for bad in ({"sex": "M", "purpose": "BREEDING"}, {"sex": "M", "purpose": None}):
        refused = await client.post("/api/purchases/new", json=base | bad, headers=owner)
        assert refused.status_code == 422, (bad, refused.text)
    # Sex defaults to F: a sire batch must say it is males.
    no_sex = await client.post(
        "/api/purchases/new", json=base | {"purpose": "BREEDING_SIRE"}, headers=owner
    )
    assert no_sex.status_code == 422, no_sex.text
    assert SIRE_BATCH_REFUSAL in no_sex.text

    # A sire batch recorded without stubs keeps its purpose (nothing to flag).
    sires = await client.post(
        "/api/purchases/new",
        json=base | {"sex": "M", "purpose": "BREEDING_SIRE"},
        headers=owner,
    )
    assert sires.status_code == 201, sires.text
    assert sires.json()["purpose"] == "BREEDING_SIRE"
    assert sires.json()["animals_created"] == 0
    does = await client.post("/api/purchases/new", json=base | {"sex": "F"}, headers=owner)
    assert does.status_code == 201, does.text
    assert does.json()["purpose"] == "FATTENING"

    listed = await client.get("/api/purchases", headers=owner)
    assert listed.status_code == 200, listed.text
    purposes = {row["id"]: row["purpose"] for row in json_objects(listed.json()["batches"])}
    assert purposes == {sires.json()["id"]: "BREEDING_SIRE", does.json()["id"]: "FATTENING"}


async def test_a_replayed_purchase_key_with_another_purpose_is_not_a_silent_replay(
    client: httpx.AsyncClient,
) -> None:
    """The idempotency fingerprint covers the purpose: reusing a key for the
    same batch bought as breeding bucks must not hand back the fattening
    batch (whose goats would then be suggested for sale)."""
    owner = await owner_with_farm(client)
    body: dict[str, object] = {
        "date": FROZEN.isoformat(),
        "count": 1,
        "sex": "M",
        "avg_age_months": 7,
        "create_animals": True,
    }
    key = {"Idempotency-Key": "d7-indep-replay-0001"}
    first = await client.post("/api/purchases/new", json=body, headers=owner | key)
    assert first.status_code == 201, first.text
    same = await client.post("/api/purchases/new", json=body, headers=owner | key)
    assert same.status_code == 201, same.text
    assert same.json()["id"] == first.json()["id"]
    changed = await client.post(
        "/api/purchases/new", json=body | {"purpose": "BREEDING_SIRE"}, headers=owner | key
    )
    assert changed.status_code in (409, 422), changed.text
    async with get_sessionmaker()() as db:
        batches = list(
            (
                await db.execute(
                    select(PurchaseBatch).where(PurchaseBatch.farm_id == int(owner["X-Farm-Id"]))
                )
            ).scalars()
        )
    assert [(batch.id, batch.purpose) for batch in batches] == [(first.json()["id"], "FATTENING")]


# ---------------------------------------------------------------------------
# 4. PATCH: tenancy, permissions, strict booleans, the flag after a move
# ---------------------------------------------------------------------------
async def _import(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    tag: str,
    *,
    sex: str,
    born: date,
    bucket: str | None = None,
) -> JsonObject:
    resp = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            "current_bucket": bucket or (MALE_KIDS if sex == "M" else "FOUNDATION"),
            "date_of_birth": born.isoformat(),
            "historical_import_reason": "decision-7-extras independent fixture",
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def _weigh(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: object, kg: float, on: date
) -> None:
    resp = await client.post(
        f"/api/animals/{animal_id}/weight",
        json={"weight_kg": kg, "date": on.isoformat()},
        headers=headers,
    )
    assert resp.status_code in (200, 201), resp.text


async def _patch(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: object, body: object
) -> httpx.Response:
    return await client.patch(f"/api/animals/{animal_id}", json=body, headers=headers)


async def test_patch_is_farm_scoped_permissioned_and_strict(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    buck = await _import(client, owner, "P-BUCK", sex="M", born=date(2025, 6, 1))
    doe = await _import(client, owner, "P-DOE", sex="F", born=date(2025, 6, 1))

    # Another farm's owner cannot reach it.
    stranger = await owner_with_farm(client, email="stranger@farm.in", farm_name="Beta Farm")
    foreign = await _patch(client, stranger, buck["id"], {"retain_as_sire": True})
    assert foreign.status_code == 404, foreign.text

    # The Animal Mover holds no animals.create.
    mover = await _mover_headers(client, owner)
    refused = await _patch(client, mover, buck["id"], {"retain_as_sire": True})
    assert refused.status_code == 403, refused.text

    for loose in ("true", 1, 0, "yes"):
        resp = await _patch(client, owner, buck["id"], {"retain_as_sire": loose})
        assert resp.status_code == 422, (loose, resp.text)
    unknown = await _patch(client, owner, buck["id"], {"keep_for_breeding": True})
    assert unknown.status_code == 422, unknown.text

    # False on a female is a harmless no-op, never a refusal.
    doe_false = await _patch(client, owner, doe["id"], {"retain_as_sire": False})
    assert doe_false.status_code == 200, doe_false.text
    assert doe_false.json()["retain_as_sire"] is False

    async with get_sessionmaker()() as db:
        stored = await db.get(Animal, json_int(buck["id"]))
        assert stored is not None and stored.retain_as_sire is False

    # A dead male answers with the lifecycle conflict and stays unflagged.
    died = await client.post(
        f"/api/animals/{buck['id']}/status", json={"new_status": "DEAD"}, headers=owner
    )
    assert died.status_code == 200, died.text
    dead = await _patch(client, owner, buck["id"], {"retain_as_sire": True})
    assert dead.status_code == 409, dead.text
    async with get_sessionmaker()() as db:
        stored = await db.get(Animal, json_int(buck["id"]))
        assert stored is not None and stored.retain_as_sire is False


async def test_the_flag_stays_with_a_sire_moved_to_breeding(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    sire = await _import(client, owner, "S-MOVE", sex="M", born=date(2025, 1, 1))
    await _weigh(client, owner, sire["id"], 27.0, date(2026, 2, 20))
    kept = await _patch(client, owner, sire["id"], {"retain_as_sire": True})
    assert kept.status_code == 200, kept.text
    moved = await client.post(
        f"/api/animals/{sire['id']}/move", json={"to_bucket": "BREEDING"}, headers=owner
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["current_bucket"] == "BREEDING"
    assert moved.json()["retain_as_sire"] is True
    profile = await client.get(f"/api/animals/{sire['id']}", headers=owner)
    assert profile.status_code == 200, profile.text
    assert profile.json()["animal"]["retain_as_sire"] is True


# ---------------------------------------------------------------------------
# 5. The dashboard's sire rule at its edges
# ---------------------------------------------------------------------------
def _suggested(payload: JsonObject) -> dict[str, tuple[Any, Any]]:
    return {
        row["animal"]["tag_number"]: (row["to"], row["reason"])
        for row in json_objects(payload["suggestions"])
    }


async def test_the_sire_rule_reads_only_male_kids_and_foundation_and_dated_weights(
    client: httpx.AsyncClient, frozen_dashboard: date
) -> None:
    """On 2026-03-01: a kept male in QUARANTINE (no sire move from there), a
    kept male whose 26 kg weighing is dated after the dashboard date (20 kg
    as of today), a kept sire-ready male and an unkept 14-month male of 25 kg.
    The owner sees one BREEDING and one SELL suggestion; a caller without
    breeding.view sees only the SELL, with a matching total."""
    owner = await owner_with_farm(client)
    born = date(2025, 1, 1)
    quarantined = await _import(client, owner, "KEPT-QUA", sex="M", born=born, bucket="QUARANTINE")
    future = await _import(client, owner, "KEPT-FUT", sex="M", born=born)
    ready = await _import(client, owner, "KEPT-OK", sex="M", born=born)
    meat = await _import(client, owner, "SELL-14", sex="M", born=born)
    await _weigh(client, owner, quarantined["id"], 30.0, date(2026, 2, 20))
    await _weigh(client, owner, future["id"], 20.0, date(2026, 2, 20))
    await _weigh(client, owner, future["id"], 26.0, date(2026, 3, 5))
    await _weigh(client, owner, ready["id"], 25.5, date(2026, 2, 20))
    await _weigh(client, owner, meat["id"], 25.0, date(2026, 2, 20))
    for animal in (quarantined, future, ready):
        kept = await _patch(client, owner, animal["id"], {"retain_as_sire": True})
        assert kept.status_code == 200, kept.text

    owner_view = await client.get("/api/dashboard", headers=owner)
    assert owner_view.status_code == 200, owner_view.text
    assert _suggested(owner_view.json()) == {
        "KEPT-OK": ("BREEDING", KEPT_REASON),
        "SELL-14": ("SELL", _suggested(owner_view.json())["SELL-14"][1]),
    }
    assert _suggested(owner_view.json())["SELL-14"][0] == "SELL"
    assert owner_view.json()["suggestions_total"] == 2

    mover = await _mover_headers(client, owner)
    mover_view = await client.get("/api/dashboard", headers=mover)
    assert mover_view.status_code == 200, mover_view.text
    assert set(_suggested(mover_view.json())) == {"SELL-14"}
    assert mover_view.json()["suggestions_total"] == 1


async def test_unflagging_a_kept_male_puts_him_back_on_sale_and_in_the_bakrid_count(
    client: httpx.AsyncClient, frozen_dashboard: date
) -> None:
    owner = await owner_with_farm(client)
    finisher = await _import(client, owner, "FLIP", sex="M", born=date(2025, 6, 30))
    await _weigh(client, owner, finisher["id"], 26.0, date(2026, 2, 20))
    for flag, expected_sale, expected_count in ((True, set(), None), (False, {"FLIP"}, 1)):
        resp = await _patch(client, owner, finisher["id"], {"retain_as_sire": flag})
        assert resp.status_code == 200, resp.text
        dashboard = await client.get("/api/dashboard", headers=owner)
        assert dashboard.status_code == 200, dashboard.text
        assert set(_suggested(dashboard.json())) == expected_sale
        advisory = dashboard.json()["advisory"]
        assert (advisory["args"]["count"] if advisory else None) == expected_count


# ---------------------------------------------------------------------------
# 6. The migration over pre-existing rows, and offline
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("decision_7_extras_migration_independent", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _rules(connection: Connection) -> dict[str, str | None]:
    return {
        str(code): (None if rule is None else str(rule))
        for code, rule in connection.execute(
            text("SELECT code, exit_rule FROM bucket_definitions")
        ).all()
    }


def _set_quarantine_rule(connection: Connection, value: str | None) -> None:
    connection.execute(
        text("UPDATE bucket_definitions SET exit_rule = :value WHERE code = 'QUARANTINE'"),
        {"value": value},
    )


async def test_the_revision_round_trips_over_flagged_rows_and_leaves_other_rules_alone(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    buck = await _import(client, owner, "MIG-BUCK", sex="M", born=date(2025, 1, 1))
    kept = await _patch(client, owner, buck["id"], {"retain_as_sire": True})
    assert kept.status_code == 200, kept.text
    sires = await client.post(
        "/api/purchases/new",
        json={
            "date": FROZEN.isoformat(),
            "count": 1,
            "sex": "M",
            "purpose": "BREEDING_SIRE",
            "create_animals": True,
        },
        headers=owner,
    )
    assert sires.status_code == 201, sires.text

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            at_head = await connection.run_sync(_rules)
            assert at_head["QUARANTINE"] == NEW_EXIT_RULE
            await connection.run_sync(_run, "downgrade")
            downgraded = await connection.run_sync(_rules)
            assert downgraded == at_head | {"QUARANTINE": OLD_EXIT_RULE}
            columns = (
                await connection.execute(
                    text(
                        "SELECT count(*) FROM information_schema.columns WHERE "
                        "(table_name = 'animals' AND column_name = 'retain_as_sire') OR "
                        "(table_name = 'purchase_batches' AND column_name = 'purpose')"
                    )
                )
            ).scalar_one()
            assert columns == 0

            # A NULL rule is no seeded rule: untouched both ways.
            await connection.run_sync(_set_quarantine_rule, None)
            await connection.run_sync(_run, "upgrade")
            upgraded = await connection.run_sync(_rules)
            assert upgraded == at_head | {"QUARANTINE": None}
            await connection.run_sync(_run, "downgrade")
            assert (await connection.run_sync(_rules))["QUARANTINE"] is None
            await connection.run_sync(_set_quarantine_rule, OLD_EXIT_RULE)
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_rules) == at_head

            # No backfill: the flag and the purpose start at their defaults.
            flags = (
                await connection.execute(
                    text("SELECT DISTINCT retain_as_sire FROM animals WHERE farm_id = :farm"),
                    {"farm": farm_id},
                )
            ).scalars()
            assert set(flags) == {False}
            purposes = (
                await connection.execute(
                    text("SELECT DISTINCT purpose FROM purchase_batches WHERE farm_id = :farm"),
                    {"farm": farm_id},
                )
            ).scalars()
            assert set(purposes) == {"FATTENING"}
            # A male may be flagged and a male batch bought as sires again.
            await connection.execute(
                text("UPDATE animals SET retain_as_sire = true WHERE id = :id"),
                {"id": buck["id"]},
            )
            await connection.execute(
                text("UPDATE purchase_batches SET purpose = 'BREEDING_SIRE' WHERE id = :id"),
                {"id": sires.json()["id"]},
            )
        finally:
            await transaction.rollback()


def test_the_revision_runs_offline_and_guards_its_rewrite() -> None:
    """``alembic upgrade --sql`` (and downgrade) must not query the database:
    the guarded rewrite is emitted as SQL, the count logging is skipped."""
    migration = _load_migration()
    for direction, guard, target in (
        ("upgrade", OLD_EXIT_RULE, NEW_EXIT_RULE),
        ("downgrade", NEW_EXIT_RULE, OLD_EXIT_RULE),
    ):
        buffer = io.StringIO()
        context = MigrationContext.configure(
            dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer}
        )
        with Operations.context(context):
            getattr(migration, direction)()
        sql = buffer.getvalue()
        assert (
            f"UPDATE bucket_definitions SET exit_rule = '{target}' "
            f"WHERE code = 'QUARANTINE' AND exit_rule = '{guard}'"
        ) in sql, sql
        assert "SELECT count(*)" not in sql


# ---------------------------------------------------------------------------
# 7. The ops simulation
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
    return {
        line.recipe
        for line in result.days[day - 1].feeding
        if line.building == MALE_KIDS and line.heads >= 1
    }


def test_a_kept_bought_male_is_released_stepped_up_never_sold_and_graduates() -> None:
    payload = DailyOpsInput(
        start_date=date(2026, 3, 1),
        horizon_days=200,
        animals=[
            AnimalStartSpec(
                tag="KEEP",
                sex="M",
                bucket="QUARANTINE",
                age_months=7,
                days_in_bucket=40,
                retain_as_sire=True,
            ),
        ],
        params=_CALM,
    )
    result = run_daily_ops(payload)
    (journey,) = [journey for journey in result.journeys if journey.tag == "KEEP"]
    assert [(hop.from_bucket, hop.to_bucket, hop.context) for hop in journey.hops] == [
        ("QUARANTINE", MALE_KIDS, "quarantine_release"),
        (MALE_KIDS, "BREEDING", "manual"),
    ]
    release_day, graduation_day = (hop.day for hop in journey.hops)
    assert release_day == 5
    assert journey.final_status == "ACTIVE" and journey.final_bucket == "BREEDING"
    for day in range(release_day + 1, release_day + MALE_KIDS_STEP_UP_DAYS):
        assert _male_kids_recipes(result, day) == {LACTATING}, day
    # Past the meat age (8 months) in Male kids, still on the finisher, unsold.
    for day in range(release_day + MALE_KIDS_STEP_UP_DAYS, graduation_day):
        assert _male_kids_recipes(result, day) == {FATTENING}, day
    assert not any(exit.tag == "KEEP" for record in result.days for exit in record.exits)
    assert all("FOUNDATION" not in (hop.from_bucket, hop.to_bucket) for hop in journey.hops)


def test_an_unkept_bought_male_past_the_meat_age_is_sold_never_made_a_sire() -> None:
    payload = DailyOpsInput(
        start_date=date(2026, 3, 1),
        horizon_days=120,
        animals=[
            AnimalStartSpec(
                tag="MEAT", sex="M", bucket="QUARANTINE", age_months=9, days_in_bucket=40
            ),
        ],
        params=_CALM,
    )
    result = run_daily_ops(payload)
    (journey,) = result.journeys
    assert journey.final_status == "SOLD"
    assert [(hop.from_bucket, hop.to_bucket) for hop in journey.hops] == [("QUARANTINE", MALE_KIDS)]


def test_a_grower_started_in_male_kids_is_on_the_finisher_from_day_one() -> None:
    """A start animal is an import, its own placement no move in: a 5-month
    grower is on the finisher from day 1, like the live plan's go-live
    grower."""
    payload = DailyOpsInput(
        start_date=date(2026, 3, 1),
        horizon_days=10,
        animals=[
            AnimalStartSpec(tag="GROW", sex="M", bucket="MALE_KIDS", age_months=5, days_in_bucket=0)
        ],
        params=_CALM,
    )
    result = run_daily_ops(payload)
    for day in range(1, 11):
        assert _male_kids_recipes(result, day) == {FATTENING}, day


# ---------------------------------------------------------------------------
# 8. The test-only pure caller reads the same facts
# ---------------------------------------------------------------------------
def test_recipe_for_animal_reads_the_latest_move_for_the_step_up() -> None:
    """recipe_for_animal derives MALE_KIDS' days in the pen and "moved in"
    from the loaded latest BucketMove, like the SQL plan."""
    ref = FIXED_REF

    def male(from_bucket: str | None, moved_on: date, dob: date | None) -> Animal:
        animal = Animal(
            tag_number="PURE",
            breed="Osmanabadi",
            sex="M",
            source="PURCHASED",
            current_bucket=MALE_KIDS,
            status="ACTIVE",
            date_of_birth=dob,
        )
        animal.bucket_moves = [
            BucketMove(
                id=1,
                from_bucket=from_bucket,
                to_bucket=MALE_KIDS,
                effective_date=moved_on,
                moved_at=datetime.combine(moved_on, time(6, 0)),
            )
        ]
        return animal

    grown = ref - timedelta(days=240)
    for dob in (grown, None):
        assert recipe_for_animal(male("QUARANTINE", ref - timedelta(days=3), dob), ref) == LACTATING
        assert recipe_for_animal(male("QUARANTINE", ref - timedelta(days=13), dob), ref) == (
            LACTATING
        )
        assert recipe_for_animal(male("QUARANTINE", ref - timedelta(days=14), dob), ref) == (
            FATTENING
        )
        assert recipe_for_animal(male(None, ref - timedelta(days=3), dob), ref) == FATTENING
    # A caller's SQL-derived days in the pen win over the loaded history.
    assert (
        recipe_for_animal(male("QUARANTINE", ref - timedelta(days=3), grown), ref, bucket_days=20)
        == FATTENING
    )
