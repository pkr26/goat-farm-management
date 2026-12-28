"""health-06 independent verification (tester, round 1).

Written from the findings be-animals-G1, be-health-cadence-2 and
be-health-cadence-4 and the health-06 plan, not from the implementer's tests.
Each case aims at a seam those tests leave open:

* the one blank rule at its edges (other dashes, full-width Latin, Indic and
  Arabic digits, accented Latin, a zero-width non-joiner) and every pure
  reader that shares it;
* a real young-stock first-dose round of three vaccines (server-owned
  components): a Telugu or dash target covers only the vaccine chosen for
  it, never the whole course;
* the ET + HS round's other half (ET typed in Telugu), a deworming round and
  a quarantine deworming duty (canonicalised under DEWORMING too), a void's
  ET + TT catch-up round taking one vaccine at a time;
* unlinked records keep exactly what was typed (no canonical target, no
  note);
* the safety guards that read a record's components: the ET repeat guard no
  longer fires on an HS record typed in Telugu, and still fires on a
  pre-kidding dose confirmed by its ticks;
* an explicit schedule template is no confirmation of a combined dose, and a
  partly readable target never closes a combined duty;
* a voided day-20 dose typed in Telugu and confirmed by its ticks is owed
  back as both vaccines;
* schedule_components schema edges, idempotent replay, and tenancy.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    Animal,
    BreedingRecord,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    MovementRestrictionAction,
    Task,
)
from app.services.health import (
    COMBINED_TARGET_UNREADABLE_DETAIL,
    ET_REPEAT_WINDOW_DAYS,
    combined_product_components,
    preferred_template_for_target,
    record_programme_names,
    target_is_blank,
    target_matches_programme,
    target_matches_task,
    target_matches_template,
)
from app.services.health_rounds import (
    ensure_round_snapshot,
    is_herd_round,
    recorded_components,
)
from app.utils import today

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import deferral_rows, owed_listing, owed_rounds
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import age_farm_creation, freeze_business_date, round_target_ids, run_ensure
from .test_health_event_void import adult, ago, record_pen, voided_ok
from .test_health_extended import (
    _backdated_batch_with_tasks,
    get_schedule,
    iso,
    make_animal,
    post_event,
    record_event,
    row_by_name,
)
from .test_health_safety import _seed_herd_round_task, preview
from .test_kidding_husbandry import post_kidding
from .test_young_stock_course import (
    BOOSTER,
    FOUR_MONTH,
    components_of,
    farm_with_kids,
    first_dose_rounds,
    young_stock_rounds,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
HS = "Haemorrhagic Septicaemia (HS)"
PRE_KIDDING = "ET + TT pre-kidding"
ET_TT_TARGET = "Enterotoxaemia (ET) + Tetanus (TT)"
ET_HS_ROUND = "ET + HS pre-monsoon round (2026) — all animals"
DEWORMING_ROUND = "Deworming round (June 2026) — adults; kids 1–6 months every 3 months"
DAY_20_TITLE = "[Batch #4] Day 20: vaccinate ET + Tetanus (toxoid, SC)"
PRE_KIDDING_TITLE = "Pre-kidding ET+TT vaccine: OSM-9"
PRE_KIDDING_BOOSTER_TITLE = "Pre-kidding ET+TT vaccine booster: OSM-9"

# What a Telangana worker may type: ET ("chituku rogam"), HS ("gontuvapu"),
# PPR, goat pox ("mekala mashuchi"), deworming ("nulipurugula mandu").
TELUGU_ET = "చిటుకు రోగం"
TELUGU_HS = "గొంతువాపు"
TELUGU_PPR = "పీపీఆర్"
TELUGU_GOAT_POX = "మేకల మశూచి"
TELUGU_DEWORMING = "నులిపురుగుల మందు"
TELUGU_ET_TT = "చిటుకు రోగం + ధనుర్వాతం"

COMBINED_TARGET_UNREADABLE = (
    "This duty's vaccine gives ET and Tetanus (TT) in one dose, and the disease target names "
    "neither: write both (for example 'ET + TT'), leave it blank, or confirm both in "
    "schedule_components"
)
ROUND_TARGET_UNREADABLE = (
    "The disease target names none of this round's vaccines: say which vaccine this record "
    "gives (schedule_template_name or schedule_components)"
)
COMPONENTS_UNKNOWN = "schedule_components may name only the vaccines this duty asks for"
COMPONENTS_ONE_VACCINE = (
    "Record each vaccine of this round on its own: only a combined ET + Tetanus vial covers "
    "two of its vaccines in one record"
)
TARGET_NOT_THE_TASK = "Disease target does not match the linked task"
NOT_COMPATIBLE = "Linked health task is not pending or compatible"
SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)
MAX_NOTES = 4_000

# Non-empty targets with no run of ASCII letters or digits: blank by the one rule.
UNREADABLE_TARGETS = [
    "-",
    "—",
    "–",
    "...",
    "+",
    "()",
    "ＥＴ + ＴＴ",  # full-width Latin letters are not [a-z]
    "١٢",  # Arabic-Indic digits are not [0-9]
    "౨౦",  # Telugu digits
    "é",
    "‌",  # zero-width non-joiner, common in Telugu typing
    "ఈటీ + టీటీ",
    TELUGU_ET_TT,
]
# Targets with at least one recognised token: never blank.
READABLE_TARGETS = ["2", "ET", "tt.", "HS-2026", "Tétanos", "ET టీకా", "x"]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def _coverage(task_id: int) -> dict[tuple[int, str], int]:
    """(animal, component) -> the health event the coverage cites."""
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(
                HealthRoundCoverage.animal_id,
                HealthRoundCoverage.component,
                HealthRoundCoverage.health_event_id,
            ).where(HealthRoundCoverage.task_id == task_id)
        )
        return {
            (int(animal_id), str(component)): int(event_id)
            for animal_id, component, event_id in rows.all()
        }


async def _farm_event_ids(farm_id: int) -> list[int]:
    """The farm's health records but the day-4 drenches seeded before a
    batch's vaccines (quarantine-v2 re-baseline: tests/quarantine_v2_legacy)."""
    async with get_sessionmaker()() as db:
        return sorted(
            int(event_id)
            for event_id in (
                await db.execute(
                    select(HealthEvent.id).where(
                        HealthEvent.farm_id == farm_id, HealthEvent.type != "DEWORMING"
                    )
                )
            ).scalars()
        )


async def _event(event_id: int) -> HealthEvent:
    async with get_sessionmaker()() as db:
        event = await db.get(HealthEvent, event_id)
        assert event is not None
        return event


async def _seed_round(headers: Headers, title: str, category: str) -> int:
    """A herd-level round of ``category`` (no animal, no batch), snapshotted."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=int(headers["X-Farm-Id"]),
            title=title,
            due_date=today(),
            status="PENDING",
            category=category,
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task)
        await db.commit()
        return task.id


async def _seed_pre_kidding_booster(headers: Headers, doe_id: int, tag: str) -> int:
    """The doe's pre-kidding booster duty, due today."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=int(headers["X-Farm-Id"]),
            title=f"Pre-kidding ET+TT vaccine booster: {tag}",
            title_key="pre_kidding_vaccine_booster",
            title_args={"tag": tag},
            due_date=today(),
            status="PENDING",
            category="VACCINE",
            auto_generated=True,
            animal_id=doe_id,
        )
        db.add(task)
        await db.commit()
        return task.id


async def _pen_record(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    *,
    bucket: str = "FOUNDATION",
    record_type: str = "VACCINE",
    on: date | None = None,
    key: str | None = None,
    **fields: object,
) -> httpx.Response:
    """One reviewed pen record linked to a herd round."""
    reviewed = await preview(client, headers, scope="bucket", bucket=bucket)
    assert reviewed.status_code == 200, reviewed.text
    body: dict[str, object] = {
        "scope": "bucket",
        "bucket": bucket,
        "expected_animal_ids": reviewed.json()["target_animal_ids"],
        "type": record_type,
        "task_id": task_id,
    }
    if on is not None:
        body["date"] = on.isoformat()
    extra = {"Idempotency-Key": key} if key is not None else {}
    return await client.post("/api/health/events", json=body | fields, headers=headers | extra)


async def _pregnant_doe_with_duty(
    client: httpx.AsyncClient, headers: Headers, tag: str
) -> tuple[int, int]:
    """A doe confirmed pregnant 120 days after service: (doe id, her
    pre-kidding ET + TT duty id, due today)."""
    doe = await make_animal(
        client,
        headers,
        tag=tag,
        date_of_birth=iso(today() - timedelta(days=800)),
        weight_kg=26.0,
        weight_date=iso(today() - timedelta(days=800)),
        current_bucket="BREEDING",
    )
    buck = await make_animal(
        client,
        headers,
        tag=f"{tag}-BUCK",
        sex="M",
        date_of_birth=iso(today() - timedelta(days=800)),
        weight_kg=30.0,
        weight_date=iso(today() - timedelta(days=800)),
        current_bucket="BREEDING",
    )
    created = await client.post(
        "/api/breeding",
        json={
            "doe_id": doe["id"],
            "buck_id": buck["id"],
            "breeding_date": iso(today() - timedelta(days=120)),
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    confirmed = await client.post(
        f"/api/breeding/{created.json()['id']}/ultrasound",
        json={"pregnant": True, "kid_count": 1, "date": created.json()["ultrasound_date"]},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    tabs = (await client.get("/api/tasks", headers=headers)).json()
    duties = tabs["today"] + tabs["overdue"]
    duty = next(t for t in duties if t["title"] == f"Pre-kidding ET+TT vaccine: {tag}")
    return json_int(doe["id"]), json_int(duty["id"])


def _duty(detail: JsonObject, predicate: str) -> JsonObject:
    return json_object(next(t for t in detail["tasks"] if predicate in t["title"]))


async def _record_each_goat(
    client: httpx.AsyncClient, owner: Headers, batch_id: int, **payload: object
) -> list[JsonObject]:
    """One unlinked record per goat of the batch, as the guide's one-vaccine
    case records it. quarantine-v2 round A, repair 1 re-baseline (S13): an
    unlinked batch-scope VACCINE record is refused while the batch has goats
    in QUARANTINE (their vaccines come from their steps); one goat at a time
    stays allowed."""
    async with get_sessionmaker()() as db:
        goats = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    events: list[JsonObject] = []
    for goat in goats:
        events.extend(await record_event(client, owner, scope="animal", animal_id=goat, **payload))
    return events


# ---------------------------------------------------------------------------
# The one blank rule, at its edges (pure)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("target", UNREADABLE_TARGETS)
def test_an_unreadable_target_is_blank_for_every_reader(target: str) -> None:
    """be-health-cadence-2: one definition of blank. A target with no ASCII
    letter or digit names no programme: it matches whatever the record is
    linked to, covers only the round component chosen for it, and fails
    closed on a combined ET + TT duty (it cannot say both were given)."""
    assert target_is_blank(target)
    # It names nothing, so it matches the record's own link...
    for template in (ET, TT, HS, "PPR", "FMD", "Goat Pox", "CCPP", "Deworming", PRE_KIDDING):
        assert target_matches_template(target, template), template
    assert preferred_template_for_target(target, (ET, HS)) == ET
    # ...but a combined-product duty cannot be read from it.
    for title in (DAY_20_TITLE, PRE_KIDDING_TITLE, PRE_KIDDING_BOOSTER_TITLE):
        assert combined_product_components(title, "VACCINE") == (ET, TT), title
        assert not target_matches_task(target, title, "VACCINE"), title
        duty = Task(farm_id=1, title=title, category="VACCINE", animal_id=9)
        assert not target_matches_programme(target, duty), title
    # A single-vaccine duty and a round decide by their own programme.
    assert target_matches_task(
        target, "[Batch #4] Day 10: vaccinate PPR (live viral, SC)", "VACCINE"
    )
    assert target_matches_task(target, ET_HS_ROUND, "VACCINE")
    # A round of three vaccines: only the chosen one, never all three.
    course = HealthRound(task_id=1, farm_id=1, required_components=["FMD", "PPR", "Goat Pox"])
    assert recorded_components(course, target, "PPR") == ["PPR"]
    with pytest.raises(ValueError, match="required round component"):
        recorded_components(course, target, None)
    # The evidence rule never reads a programme into it.
    assert (
        record_programme_names(
            linked=None,
            event_type="VACCINE",
            schedule_template_name=None,
            product_name=None,
            disease_target=target,
            programmes=[],
            seller_unverified=False,
        )
        == ()
    )


@pytest.mark.parametrize("target", READABLE_TARGETS)
def test_a_target_with_one_recognised_token_is_never_blank(target: str) -> None:
    assert not target_is_blank(target)


# The same titles the health form reads (page.health-06.independent.test.tsx):
# (title, category, animal duty, batch duty, combined).
PARITY_TITLES: list[tuple[str, str, bool, bool, bool]] = [
    ("[Batch #4] Day 20: vaccinate ET + Tetanus (toxoid, SC)", "VACCINE", False, True, True),
    (
        "[Kurnool Traders #3] Day 20: vaccinate ET + Tetanus (toxoid, SC)",
        "VACCINE",
        False,
        True,
        True,
    ),
    ("[A]B Traders #3] Day 20: vaccinate ET + Tetanus (toxoid, SC)", "VACCINE", False, True, True),
    ("[Batch #5] Day 20: vaccinate Enterotoxemia + tetanus toxoid", "VACCINE", False, True, True),
    ("Pre-kidding ET+TT vaccine: TT-07", "VACCINE", True, False, True),
    ("Pre-kidding ET+TT vaccine booster: G-007", "VACCINE", True, False, True),
    ("[TT Traders #4] Day 10: vaccinate PPR (live viral, SC)", "VACCINE", False, True, False),
    ("[ET Agencies #4] Day 30: vaccinate Goat Pox", "VACCINE", False, True, False),
    ("[Batch #5] Day 20: vaccinate ET", "VACCINE", False, True, False),
    ("[Batch #5] Day 4: deworm ET TT", "DEWORMING", False, True, False),
    ("Catch-up: ET + TT for voided records", "VACCINE", False, False, False),
    ("[Batch #5] Day 20: settle attest", "VACCINE", False, True, False),
]


@pytest.mark.parametrize(("title", "category", "animal", "batch", "combined"), PARITY_TITLES)
def test_the_server_reads_a_combined_duty_as_the_health_form_does(
    title: str, category: str, animal: bool, batch: bool, combined: bool
) -> None:
    """The route reads a duty as combined by combined_product_components,
    never for a herd round; the form's ticks (task-prefill.ts
    isCombinedProductDuty) must agree on every title, or the form would send
    no ticks for a duty the server then refuses."""
    task = Task(
        farm_id=1,
        title=title,
        category=category,
        animal_id=7 if animal else None,
        purchase_batch_id=4 if batch else None,
    )
    read = () if is_herd_round(task) else combined_product_components(title, category)
    assert read == ((ET, TT) if combined else ())


def test_an_empty_target_still_stands_for_the_whole_combined_duty() -> None:
    """The plan: a blank (empty) target records the full combined dose; only
    non-empty unreadable text fails closed."""
    for title in (DAY_20_TITLE, PRE_KIDDING_TITLE, PRE_KIDDING_BOOSTER_TITLE):
        assert target_matches_task("", title, "VACCINE")
        assert target_matches_task("ET + TT", title, "VACCINE")
        assert target_matches_task("enterotoxaemia and tetanus toxoid", title, "VACCINE")
        assert not target_matches_task("ET", title, "VACCINE")
        assert not target_matches_task("Tetanus", title, "VACCINE")
    # A tag or supplier naming tetanus never makes a duty combined.
    assert combined_product_components("[TT Traders #4] Day 10: vaccinate PPR", "VACCINE") == ()
    assert combined_product_components("Pre-kidding ET+TT vaccine: TT-07", "VACCINE") == (ET, TT)
    assert combined_product_components(DAY_20_TITLE, "DEWORMING") == ()


# ---------------------------------------------------------------------------
# A real young-stock round of three vaccines (server-owned components)
# ---------------------------------------------------------------------------
async def test_kids_first_dose_round_never_closes_from_an_unreadable_target(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """be-health-cadence-2 on a young-stock round (FMD, PPR, Goat Pox at 4
    months since health-07). Before, a PPR record typed '-' covered every
    first dose of the kid and the round could close with FMD and Goat Pox
    never given. Now it covers only the chosen vaccine; with no choice it is
    refused."""
    headers, farm_id, buckling, _doeling = await farm_with_kids(client, date(2025, 7, 26))
    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    (course,) = await first_dose_rounds(farm_id, FOUR_MONTH)
    on = date(2025, 12, 2)
    kid = json_int(buckling["id"])

    for unreadable in ("-", TELUGU_PPR):
        refused = await _pen_record(
            client, headers, course.id, bucket="MALE_KIDS", on=on, disease_target=unreadable
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == ROUND_TARGET_UNREADABLE
    assert await _farm_event_ids(farm_id) == []
    assert await _coverage(course.id) == {}

    ppr = await _pen_record(
        client,
        headers,
        course.id,
        bucket="MALE_KIDS",
        on=on,
        disease_target="-",
        schedule_template_name="PPR",
    )
    assert ppr.status_code == 201, ppr.text
    (ppr_event,) = json_objects(ppr.json())
    assert (ppr_event["schedule_template_name"], ppr_event["disease_target"]) == ("PPR", "PPR")
    assert ppr_event["notes"] == "Target as entered: -"
    assert set(await _coverage(course.id)) == {(kid, "PPR")}

    pox = await _pen_record(
        client,
        headers,
        course.id,
        bucket="MALE_KIDS",
        on=on,
        disease_target=TELUGU_GOAT_POX,
        schedule_components=["Goat Pox"],
    )
    assert pox.status_code == 201, pox.text
    (pox_event,) = json_objects(pox.json())
    assert (pox_event["schedule_template_name"], pox_event["disease_target"]) == (
        "Goat Pox",
        "Goat Pox",
    )
    assert pox_event["notes"] == f"Target as entered: {TELUGU_GOAT_POX}"
    assert set(await _coverage(course.id)) == {(kid, "PPR"), (kid, "Goat Pox")}

    two_at_once = await _pen_record(
        client,
        headers,
        course.id,
        bucket="MALE_KIDS",
        on=on,
        disease_target=TELUGU_PPR,
        schedule_components=["FMD", "PPR"],
    )
    assert two_at_once.status_code == 422, two_at_once.text
    assert two_at_once.json()["detail"] == COMPONENTS_ONE_VACCINE
    # A vaccine the course does not ask at 3 months is no confirmation.
    not_asked = await _pen_record(
        client,
        headers,
        course.id,
        bucket="MALE_KIDS",
        on=on,
        disease_target=TELUGU_ET,
        schedule_components=[ET],
    )
    assert not_asked.status_code == 422, not_asked.text
    assert not_asked.json()["detail"] == COMPONENTS_UNKNOWN
    # FMD is still asked of the buckling, and the doeling has had nothing.
    assert set(await _coverage(course.id)) == {(kid, "PPR"), (kid, "Goat Pox")}
    assert (await _task(course.id)).status == "PENDING"


# ---------------------------------------------------------------------------
# The ET + HS round: the ET half typed in Telugu
# ---------------------------------------------------------------------------
async def test_et_half_typed_in_telugu_covers_et_only_and_hs_finishes_the_round(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = json_int((await make_animal(client, owner, tag="ETHS-TE-ET"))["id"])
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)

    et = await _pen_record(
        client, owner, task_id, disease_target=TELUGU_ET, schedule_template_name=ET
    )
    assert et.status_code == 201, et.text
    (et_event,) = json_objects(et.json())
    assert (et_event["schedule_template_name"], et_event["disease_target"]) == (ET, ET)
    assert et_event["notes"] == f"Target as entered: {TELUGU_ET}"
    assert set(await _coverage(task_id)) == {(goat, ET)}
    assert (await _task(task_id)).status == "PENDING"
    schedule = await get_schedule(client, owner, goat)
    assert row_by_name(schedule, ET)["last_done"] == iso(today())
    assert row_by_name(schedule, HS)["last_done"] is None

    hs = await _pen_record(client, owner, task_id, disease_target="HS", schedule_template_name=HS)
    assert hs.status_code == 201, hs.text
    (hs_event,) = json_objects(hs.json())
    # A readable target is kept as typed, with no note.
    assert (hs_event["disease_target"], hs_event["notes"]) == ("HS", None)
    assert set(await _coverage(task_id)) == {(goat, ET), (goat, HS)}
    assert (await _task(task_id)).status == "DONE"


async def test_an_hs_record_typed_in_telugu_is_no_et_dose_for_the_repeat_guard(
    client: httpx.AsyncClient,
) -> None:
    """health-fu-03's ET repeat guard reads the components a record covers.
    An HS record typed in Telugu used to cover ET as well, so a goat given
    ET five days earlier was refused (or the round said ET was already
    recorded). It is an HS dose only: saved, and no ET credit cites it."""
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "ETHS-REPEAT")
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    earlier = await record_event(
        client,
        owner,
        animal_id=goat,
        type="VACCINE",
        disease_target="ET",
        schedule_template_name=ET,
        date=ago(5).isoformat(),
    )
    hs = await _pen_record(
        client, owner, task_id, disease_target=TELUGU_HS, schedule_template_name=HS
    )
    assert hs.status_code == 201, hs.text
    (hs_event,) = json_objects(hs.json())
    assert hs_event["schedule_template_name"] == HS
    coverage = await _coverage(task_id)
    assert coverage[(goat, HS)] == json_int(hs_event["id"])
    # Any ET credit cites the earlier ET dose, never the HS record.
    assert coverage.get((goat, ET)) in (None, json_int(earlier[0]["id"]))


async def test_a_suspicion_on_a_round_record_typed_in_telugu_keeps_its_words(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = json_int((await make_animal(client, owner, tag="ETHS-SUSP"))["id"])
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    recorded = await _pen_record(
        client,
        owner,
        task_id,
        disease_target=TELUGU_HS,
        schedule_template_name=HS,
        suspected_scheduled_disease=True,
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = json_objects(recorded.json())
    assert (event["disease_target"], event["suspected_scheduled_disease"]) == (HS, True)
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, goat)
        assert animal is not None
        assert animal.movement_restricted is True
        assert animal.suspected_disease == TELUGU_HS
        placed = (
            await db.execute(
                select(MovementRestrictionAction.disease_target).where(
                    MovementRestrictionAction.animal_id == goat
                )
            )
        ).scalar_one()
    assert placed == TELUGU_HS


# ---------------------------------------------------------------------------
# DEWORMING: a herd round and a quarantine duty
# ---------------------------------------------------------------------------
async def test_deworming_round_and_batch_duty_store_their_programme_for_a_telugu_target(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = json_int((await make_animal(client, owner, tag="DW-TE"))["id"])
    round_id = await _seed_round(owner, DEWORMING_ROUND, "DEWORMING")
    recorded = await _pen_record(
        client,
        owner,
        round_id,
        record_type="DEWORMING",
        product_name="Fenbendazole",
        disease_target=TELUGU_DEWORMING,
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = json_objects(recorded.json())
    assert (event["schedule_template_name"], event["disease_target"]) == (
        "Deworming",
        "Deworming",
    )
    assert event["notes"] == f"Target as entered: {TELUGU_DEWORMING}"
    assert set(await _coverage(round_id)) == {(goat, "Deworming")}
    assert (await _task(round_id)).status == "DONE"
    assert row_by_name(await get_schedule(client, owner, goat), "Deworming")["last_done"] == iso(
        today()
    )

    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    deworm = json_object(next(t for t in detail["tasks"] if t["category"] == "DEWORMING"))
    events = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=detail["batch"]["id"],
        type="DEWORMING",
        product_name="Fenbendazole",
        disease_target=TELUGU_DEWORMING,
        task_id=deworm["id"],
    )
    assert [(e["schedule_template_name"], e["disease_target"]) for e in events] == [
        ("Deworming", "Deworming")
    ]
    assert events[0]["notes"] == f"Target as entered: {TELUGU_DEWORMING}"
    assert (await _task(json_int(deworm["id"]))).status == "DONE"


# ---------------------------------------------------------------------------
# Unlinked records keep what was typed
# ---------------------------------------------------------------------------
async def test_unlinked_records_keep_the_target_as_typed_and_get_no_note(
    client: httpx.AsyncClient,
) -> None:
    """The canonical target and the 'Target as entered' note are for a record
    linked to a duty. An unlinked record is stored exactly as before."""
    owner = await owner_with_farm(client)
    goat = json_int((await make_animal(client, owner, tag="LOOSE-TE"))["id"])
    with_template = await record_event(
        client,
        owner,
        animal_id=goat,
        type="VACCINE",
        disease_target=TELUGU_HS,
        schedule_template_name=HS,
        notes="Camp dose",
    )
    assert with_template[0]["disease_target"] == TELUGU_HS
    assert with_template[0]["schedule_template_name"] == HS
    assert with_template[0]["notes"] == "Camp dose"
    dash = await record_event(client, owner, animal_id=goat, type="VACCINE", disease_target="-")
    assert (dash[0]["disease_target"], dash[0]["schedule_template_name"], dash[0]["notes"]) == (
        "-",
        None,
        None,
    )
    pen = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="DEWORMING",
        product_name="Fenbendazole",
        disease_target=TELUGU_DEWORMING,
    )
    assert (pen[0]["disease_target"], pen[0]["notes"]) == (TELUGU_DEWORMING, None)
    schedule = await get_schedule(client, owner, goat)
    # The linked template still credits HS; the dash names nothing.
    assert row_by_name(schedule, HS)["last_done"] == iso(today())
    assert row_by_name(schedule, ET)["last_done"] is None


# ---------------------------------------------------------------------------
# Combined ET + TT duties: what closes them
# ---------------------------------------------------------------------------
async def test_an_explicit_schedule_template_is_no_confirmation_of_a_combined_dose(
    client: httpx.AsyncClient,
) -> None:
    """Choosing the ET template (the day-20 duty's own) or the pre-kidding
    course in the advanced section says nothing about tetanus: a Telugu ET
    target with it is refused like without it. The ticks are the
    confirmation."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe, duty = await _pregnant_doe_with_duty(client, owner, "PK-TPL")
    refused = await post_event(
        client,
        owner,
        animal_id=doe,
        type="VACCINE",
        disease_target=TELUGU_ET,
        schedule_template_name=PRE_KIDDING,
        task_id=duty,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == COMBINED_TARGET_UNREADABLE
    assert (await _task(duty)).status == "PENDING"

    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    day_20 = _duty(detail, "ET + TT dose 1")
    batch_id = detail["batch"]["id"]
    refused = await post_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=batch_id,
        type="VACCINE",
        disease_target=TELUGU_ET,
        schedule_template_name=ET,
        task_id=day_20["id"],
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == COMBINED_TARGET_UNREADABLE
    assert await _farm_event_ids(farm_id) == []

    events = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=batch_id,
        type="VACCINE",
        disease_target=TELUGU_ET,
        schedule_template_name=ET,
        schedule_components=[ET, TT],
        task_id=day_20["id"],
    )
    assert {(e["schedule_template_name"], e["disease_target"]) for e in events} == {
        (ET, ET_TT_TARGET)
    }
    assert (await _task(json_int(day_20["id"]))).status == "DONE"
    for event in events:
        schedule = await get_schedule(client, owner, json_int(event["animal_id"]))
        tetanus = row_by_name(schedule, TT)
        assert tetanus["last_done"] == iso(today())
        assert tetanus["status"] != "OVERDUE"


async def test_symbol_only_and_digit_targets_on_the_day_20_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    day_20 = _duty(detail, "ET + TT dose 1")

    async def attempt(target: str) -> httpx.Response:
        return await post_event(
            client,
            owner,
            scope="batch",
            purchase_batch_id=detail["batch"]["id"],
            type="VACCINE",
            disease_target=target,
            task_id=day_20["id"],
        )

    for unreadable in ("—", "ＥＴ + ＴＴ", "‌", "౨౦"):
        response = await attempt(unreadable)
        assert response.status_code == 422, (unreadable, response.text)
        assert response.json()["detail"] == COMBINED_TARGET_UNREADABLE, unreadable
    # A lone digit is a recognised token naming neither vaccine.
    response = await attempt("2")
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == TARGET_NOT_THE_TASK
    assert await _farm_event_ids(farm_id) == []
    # Spaces only are an empty target: the whole combined dose, no note.
    response = await attempt("   ")
    assert response.status_code == 201, response.text
    (event,) = json_objects(response.json())
    assert (event["disease_target"], event["notes"]) == (ET_TT_TARGET, None)
    assert (await _task(json_int(day_20["id"]))).status == "DONE"


async def test_a_partly_readable_target_never_closes_a_combined_duty(
    client: httpx.AsyncClient,
) -> None:
    """'ET + <tetanus in Telugu>' names ET in a way the server reads and
    nothing else: even with both ticks the readable text must agree with the
    duty, so it fails closed and nothing is recorded."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    day_20 = _duty(detail, "ET + TT dose 1")
    for components in (None, [ET, TT]):
        fields: dict[str, object] = {"schedule_components": components} if components else {}
        response = await post_event(
            client,
            owner,
            scope="batch",
            purchase_batch_id=detail["batch"]["id"],
            type="VACCINE",
            disease_target="ET + ధనుర్వాతం",
            task_id=day_20["id"],
            **fields,
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"] == TARGET_NOT_THE_TASK
    assert await _farm_event_ids(farm_id) == []
    assert (await _task(json_int(day_20["id"]))).status == "PENDING"


async def test_the_pre_kidding_booster_duty_fails_closed_too(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe = await make_animal(
        client,
        owner,
        tag="PK-BOOST",
        date_of_birth=iso(today() - timedelta(days=800)),
        weight_kg=26.0,
        weight_date=iso(today() - timedelta(days=800)),
        current_bucket="BREEDING",
    )
    booster = await _seed_pre_kidding_booster(owner, json_int(doe["id"]), "PK-BOOST")
    for unreadable in (TELUGU_ET, "-"):
        refused = await post_event(
            client,
            owner,
            animal_id=doe["id"],
            type="VACCINE",
            disease_target=unreadable,
            task_id=booster,
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == COMBINED_TARGET_UNREADABLE
    assert await _farm_event_ids(farm_id) == []
    events = await record_event(
        client,
        owner,
        animal_id=doe["id"],
        type="VACCINE",
        disease_target=TELUGU_ET_TT,
        schedule_components=[TT, ET],
        task_id=booster,
    )
    assert (events[0]["schedule_template_name"], events[0]["disease_target"]) == (
        PRE_KIDDING,
        ET_TT_TARGET,
    )
    assert events[0]["notes"] == f"Target as entered: {TELUGU_ET_TT}"
    assert (await _task(booster)).status == "DONE"
    # hfu-08 re-baseline (register Q4: the pre-kidding dose counts as ET and
    # TT everywhere): the annual ET and TT rows show it. Before, neither
    # moved.
    schedule = await get_schedule(client, owner, json_int(doe["id"]))
    assert row_by_name(schedule, ET)["last_done"] == events[0]["date"]
    assert row_by_name(schedule, TT)["last_done"] == events[0]["date"]


async def test_a_pre_kidding_dose_confirmed_by_its_ticks_is_still_an_et_dose(
    client: httpx.AsyncClient,
) -> None:
    """health-fu-03 reads the canonicalised record: a doe given ET five days
    earlier is refused a pre-kidding ET + TT dose typed in Telugu (both
    ticked) until the vet's word is recorded."""
    owner = await owner_with_farm(client)
    doe, duty = await _pregnant_doe_with_duty(client, owner, "PK-REP")
    await record_event(
        client,
        owner,
        animal_id=doe,
        type="VACCINE",
        disease_target="ET",
        schedule_template_name=ET,
        date=(today() - timedelta(days=5)).isoformat(),
    )
    payload: dict[str, object] = {
        "animal_id": doe,
        "type": "VACCINE",
        "disease_target": TELUGU_ET_TT,
        "schedule_components": [ET, TT],
        "task_id": duty,
    }
    refused = await post_event(client, owner, **payload)
    assert refused.status_code == 409, refused.text
    assert "Already had an ET dose" in refused.json()["detail"]
    assert (await _task(duty)).status == "PENDING"
    events = await record_event(client, owner, **payload, et_repeat_acknowledged=True)
    assert (events[0]["schedule_template_name"], events[0]["disease_target"]) == (
        PRE_KIDDING,
        ET_TT_TARGET,
    )
    assert (await _task(duty)).status == "DONE"


async def test_a_voided_day_20_dose_typed_in_telugu_takes_away_both_vaccines(
    client: httpx.AsyncClient,
) -> None:
    """hfu-09's void reads the stored record by the evidence rule. The day-20
    dose typed in Telugu and confirmed by its ticks is stored under the
    combined target, so voiding it takes away both vaccines, not only the ET
    its template names: neither shows on her schedule. ET is owed back on a
    catch-up; tetanus, TRIGGERED since health-07 (register H07-TIERS), is
    asked by no schedule."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    day_20 = _duty(detail, "ET + TT dose 1")
    (event,) = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=detail["batch"]["id"],
        type="VACCINE",
        disease_target=TELUGU_ET_TT,
        schedule_components=[ET, TT],
        task_id=day_20["id"],
    )
    goat = json_int(event["animal_id"])
    body = await voided_ok(client, owner, json_int(event["id"]), scope="entry")
    asked = [
        (sorted(str(component) for component in row["components"]), list(row["animal_ids"]))
        for row in body["catch_ups"]
    ]
    assert asked == [([ET], [goat])], body
    assert body["unasked"] == []
    schedule = await get_schedule(client, owner, goat)
    assert row_by_name(schedule, TT)["last_done"] is None
    assert row_by_name(schedule, ET)["last_done"] is None


async def test_a_void_catch_up_of_an_et_and_tt_entry_asks_et_alone(
    client: httpx.AsyncClient,
) -> None:
    """Since health-07 tetanus is TRIGGERED, so the catch-up of a voided
    'ET + TT' entry asks ET alone: a record confirmed as tetanus is refused
    as a vaccine the duty does not ask, and the ET dose closes it."""
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "ETTT-ONE")
    rows = await record_pen(
        client,
        owner,
        "FOUNDATION",
        type="VACCINE",
        disease_target="ET + TT",
        product_name="Wrong date",
        date=ago(30).isoformat(),
    )
    body = await voided_ok(client, owner, json_int(rows[0]["id"]), scope="entry")
    task_id = json_int(body["catch_up_task_id"])
    tetanus = await _pen_record(
        client, owner, task_id, disease_target="-", schedule_components=[TT]
    )
    assert tetanus.status_code == 422, tetanus.text
    assert tetanus.json()["detail"] == COMPONENTS_UNKNOWN
    assert await _coverage(task_id) == {}
    assert (await _task(task_id)).status == "PENDING"
    et = await _pen_record(
        client, owner, task_id, disease_target=TELUGU_ET, schedule_template_name=ET
    )
    assert et.status_code == 201, et.text
    assert set(await _coverage(task_id)) == {(goat, ET)}
    assert (await _task(task_id)).status == "DONE"


# ---------------------------------------------------------------------------
# schedule_components: schema edges, replay, tenancy
# ---------------------------------------------------------------------------
async def test_schedule_components_shape_edges(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    batch_id = detail["batch"]["id"]
    await seed_quarantine_drench(detail["batch"]["id"])  # quarantine-v2 (R11)
    ppr = _duty(detail, "PPR")

    async def attempt(**fields: object) -> httpx.Response:
        return await post_event(
            client,
            owner,
            scope="batch",
            purchase_batch_id=batch_id,
            type="VACCINE",
            task_id=ppr["id"],
            **fields,
        )

    for components in ([], ["x" * 121], ["PPR", "FMD", "CCPP", "HS", "Goat Pox"], [""]):
        response = await attempt(disease_target=TELUGU_PPR, schedule_components=components)
        assert response.status_code == 422, (components, response.text)
    lowercase = await attempt(disease_target=TELUGU_PPR, schedule_components=["ppr"])
    assert lowercase.status_code == 422, lowercase.text
    assert lowercase.json()["detail"] == COMPONENTS_UNKNOWN
    assert await _farm_event_ids(farm_id) == []
    # An explicit null is no confirmation at all: the old contract.
    recorded = await attempt(disease_target="PPR", schedule_components=None)
    assert recorded.status_code == 201, recorded.text
    (event,) = json_objects(recorded.json())
    assert (event["disease_target"], event["notes"]) == ("PPR", None)


async def test_an_idempotent_retry_keeps_one_record_and_one_note(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    await seed_quarantine_drench(detail["batch"]["id"])  # quarantine-v2 (R11)
    ppr = _duty(detail, "PPR")
    reviewed = await preview(client, owner, scope="batch", purchase_batch_id=detail["batch"]["id"])
    assert reviewed.status_code == 200, reviewed.text
    payload: dict[str, Any] = {
        "scope": "batch",
        "purchase_batch_id": detail["batch"]["id"],
        "expected_animal_ids": reviewed.json()["target_animal_ids"],
        "type": "VACCINE",
        "disease_target": TELUGU_PPR,
        "schedule_components": ["PPR"],
        "notes": "Given at noon",
        "task_id": ppr["id"],
    }
    headers = owner | {"Idempotency-Key": "health-06-independent-retry"}
    first = await client.post("/api/health/events", json=payload, headers=headers)
    assert first.status_code == 201, first.text
    again = await client.post("/api/health/events", json=payload, headers=headers)
    assert again.status_code == 201, again.text
    assert again.headers.get("Idempotency-Replayed") == "true"
    assert [e["id"] for e in again.json()] == [e["id"] for e in first.json()]
    ids = await _farm_event_ids(farm_id)
    assert ids == sorted(json_int(e["id"]) for e in first.json())
    for event_id in ids:
        stored = await _event(event_id)
        assert stored.notes == f"Given at noon\nTarget as entered: {TELUGU_PPR}"
        assert stored.disease_target == "PPR"
    changed = await client.post(
        "/api/health/events",
        json={key: value for key, value in payload.items() if key != "schedule_components"},
        headers=headers,
    )
    assert changed.status_code in (409, 422), changed.text
    assert await _farm_event_ids(farm_id) == ids


async def test_schedule_components_on_another_farms_duty_record_nothing_there(
    client: httpx.AsyncClient,
) -> None:
    alpha = await owner_with_farm(client, email="alpha@farm.in", farm_name="Alpha")
    beta = await owner_with_farm(client, email="beta@farm.in", farm_name="Beta")
    beta_detail = await _backdated_batch_with_tasks(client, beta, days=50, count=1)
    beta_duty = _duty(beta_detail, "ET + TT dose 1")
    goat = json_int((await make_animal(client, alpha, tag="ALPHA-1"))["id"])
    response = await post_event(
        client,
        alpha,
        animal_id=goat,
        type="VACCINE",
        disease_target=TELUGU_ET_TT,
        schedule_components=[ET, TT],
        task_id=beta_duty["id"],
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == NOT_COMPATIBLE
    assert await _farm_event_ids(int(alpha["X-Farm-Id"])) == []
    assert await _farm_event_ids(int(beta["X-Farm-Id"])) == []
    assert (await _task(json_int(beta_duty["id"]))).status == "PENDING"


async def test_a_note_at_its_limit_still_records_the_entered_target(
    client: httpx.AsyncClient,
) -> None:
    """The kept text is appended after the operator's notes, so a full note
    (the schema's 4,000 characters) plus the line runs past that limit: the
    record must still save (the column is unbounded text) and keep both."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    await seed_quarantine_drench(detail["batch"]["id"])  # quarantine-v2 (R11)
    ppr = _duty(detail, "PPR")
    full = "n" * MAX_NOTES
    (event,) = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=detail["batch"]["id"],
        type="VACCINE",
        disease_target=TELUGU_PPR,
        notes=full,
        task_id=ppr["id"],
    )
    assert event["notes"] == f"{full}\nTarget as entered: {TELUGU_PPR}"
    listed = await client.get("/api/health/events", headers=owner)
    assert listed.status_code == 200, listed.text
    assert [row["notes"] for row in listed.json()["events"] if row["type"] != "DEWORMING"] == [
        event["notes"]
    ]


def test_the_combined_refusal_is_mapped_by_the_health_form_byte_for_byte() -> None:
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    assert f'"{COMBINED_TARGET_UNREADABLE_DETAIL}"' in SERVER_ERROR_PHRASES_TS.read_text()
    assert COMBINED_TARGET_UNREADABLE == COMBINED_TARGET_UNREADABLE_DETAIL


# ---------------------------------------------------------------------------
# Round 2 (tester): the round-1 repair says, duty by duty, what a combined
# dose counts for and what follows when only one of its vaccines was given.
# These run each claim end to end through what a manager actually uses (the
# health form's payloads, its ET-repeat pre-check, the template list it
# shows, the cadence sweep that issues the monthly booster rounds), and pin
# the seams the earlier rounds left open.
# ---------------------------------------------------------------------------
REPO = Path(__file__).resolve().parents[2]
FIELD_GUIDE = REPO / "docs" / "field-workflows.md"
CLINICAL_SIGNOFF = REPO / "docs" / "clinical-signoff.md"
EN_TS = REPO / "frontend" / "src" / "lib" / "i18n" / "en.ts"
TE_TS = REPO / "frontend" / "src" / "lib" / "i18n" / "te.ts"
TELUGU_TT = "ధనుర్వాతం"
QUARANTINE_NOT_SKIPPABLE = (
    "Quarantine protocol duties cannot be skipped; complete the required workflow"
)


def _catalog_value(path: Path, key: str) -> str:
    """One message of frontend/src/lib/i18n/{en,te}.ts (a value may start on
    the line after its key)."""
    source = path.read_text(encoding="utf-8")
    match = re.search(rf'^\s*"{re.escape(key)}":\s*"((?:[^"\\]|\\.)*)",', source, re.M)
    assert match is not None, (path.name, key)
    return match.group(1)


def _guide_bullet(opening: str) -> str:
    """The one top-level field-guide bullet that opens with ``opening``,
    whitespace squashed (the guide wraps at about 90 columns)."""
    source = FIELD_GUIDE.read_text(encoding="utf-8")
    bullets = [" ".join(part.split()) for part in re.split(r"(?m)^(?=- )", source)]
    found = [bullet for bullet in bullets if bullet.startswith(opening)]
    assert len(found) == 1, (opening, len(found))
    return found[0]


async def _pregnant_doe_with_both_duties(
    client: httpx.AsyncClient, headers: Headers, tag: str, *, served: date
) -> tuple[int, int, int]:
    """A doe served on ``served`` and confirmed pregnant: (doe id, her first
    pre-kidding ET + TT duty id, her booster duty id), both generated by the
    pregnancy itself."""
    born = date(2023, 6, 1)
    doe = await make_animal(
        client,
        headers,
        tag=tag,
        date_of_birth=iso(born),
        weight_kg=26.0,
        weight_date=iso(born + timedelta(days=200)),
        current_bucket="BREEDING",
    )
    buck = await make_animal(
        client,
        headers,
        tag=f"{tag}-BUCK",
        sex="M",
        date_of_birth=iso(born),
        weight_kg=30.0,
        weight_date=iso(born + timedelta(days=200)),
        current_bucket="BREEDING",
    )
    created = await client.post(
        "/api/breeding",
        json={"doe_id": doe["id"], "buck_id": buck["id"], "breeding_date": iso(served)},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    confirmed = await client.post(
        f"/api/breeding/{created.json()['id']}/ultrasound",
        json={"pregnant": True, "kid_count": 1, "date": created.json()["ultrasound_date"]},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    async with get_sessionmaker()() as db:
        duties = {
            str(task.title): int(task.id)
            for task in (
                await db.execute(
                    select(Task).where(
                        Task.animal_id == json_int(doe["id"]), Task.category == "VACCINE"
                    )
                )
            ).scalars()
        }
    return (
        json_int(doe["id"]),
        duties[f"Pre-kidding ET+TT vaccine: {tag}"],
        duties[f"Pre-kidding ET+TT vaccine booster: {tag}"],
    )


# What the health form (and an older cached bundle, without the ticks) sends
# on a pre-kidding duty: (disease target, both ticks sent).
PRE_KIDDING_FORM_PAYLOADS = [
    pytest.param("", True, id="empty-ticked"),
    pytest.param("", False, id="empty-old-bundle"),
    pytest.param(TELUGU_ET_TT, True, id="telugu-ticked"),
    pytest.param("ET + TT pre-kidding", True, id="prefill-ticked"),
    pytest.param("ET + TT pre-kidding", False, id="prefill-old-bundle"),
]


@pytest.mark.parametrize("which", ["first", "booster"])
@pytest.mark.parametrize(("target", "ticked"), PRE_KIDDING_FORM_PAYLOADS)
async def test_r2_every_way_a_pre_kidding_dose_is_recorded_leaves_her_schedule_as_it_was(
    client: httpx.AsyncClient, which: str, target: str, ticked: bool
) -> None:
    """Round-1 blocking issue, behaviour first: whatever the form sends on her
    first pre-kidding duty or its booster (target left empty, typed in
    Telugu, the form's prefill; with the ticks, or from an older bundle
    without them), the dose closes the duty, is in her animal page's health
    list and in the health log, and shows on her ET and Tetanus rows,
    changing no other row of her schedule (hfu-08 re-baseline, register Q4:
    the pre-kidding dose counts as ET and TT everywhere; before, it counted
    for her pre-kidding course only and changed no row). The field guide
    says exactly that, for the first dose and the booster."""
    owner = await owner_with_farm(client)
    # Served 125 days ago: kidding is due in 25 days, so her first dose
    # (kidding - 40) is 15 days overdue and her booster (kidding - 25) is due today.
    doe, first, booster = await _pregnant_doe_with_both_duties(
        client, owner, "PK-R2", served=today() - timedelta(days=125)
    )
    duty = first if which == "first" else booster
    before = await get_schedule(client, owner, doe)
    fields: dict[str, object] = {"schedule_components": [ET, TT]} if ticked else {}
    (dose,) = await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=target or None,
        task_id=duty,
        **fields,
    )
    assert dose["schedule_template_name"] == PRE_KIDDING
    unreadable = target_is_blank(target)
    assert dose["disease_target"] == (ET_TT_TARGET if unreadable else target)
    assert dose["notes"] == (f"Target as entered: {target}" if unreadable and target else None)
    assert (await _task(duty)).status == "DONE"
    after = await get_schedule(client, owner, doe)
    rows_before = {row["template_name"]: row for row in before["rows"]}
    rows_after = {row["template_name"]: row for row in after["rows"]}
    assert set(rows_after) == set(rows_before)
    for name, row in rows_after.items():
        if name in (ET, TT):
            assert row["last_done"] == dose["date"], name
        else:
            assert row == rows_before[name], name
    assert PRE_KIDDING not in rows_after
    profile = await client.get(f"/api/animals/{doe}", headers=owner)
    assert profile.status_code == 200, profile.text
    assert dose["id"] in {event["id"] for event in profile.json()["health_events"]}
    log = await client.get("/api/health/events", headers=owner)
    assert log.status_code == 200, log.text
    assert dose["id"] in {event["id"] for event in log.json()["events"]}

    combined = _guide_bullet(
        "- **The quarantine ET + TT steps and the pre-kidding ET + TT duties are one dose of both"
    )
    assert "A pre-kidding dose (the first dose or the booster) closes its duty" in combined
    assert "is in the doe's health list and the health log" in combined
    assert "her schedule shows it as ET and Tetanus given" in combined
    assert "her schedule does not show it" not in combined


@pytest.mark.parametrize("days_before", [ET_REPEAT_WINDOW_DAYS, ET_REPEAT_WINDOW_DAYS + 1])
async def test_r2_the_vets_combined_dose_after_a_split_day_20_dose_is_asked_about_within_two_weeks(
    client: httpx.AsyncClient, days_before: int
) -> None:
    """The one-vaccine bullet: after an ET-only day-20 dose recorded as the
    guide says (unlinked, the batch, ET chosen), the day-20 duty closes only
    with a combined dose recorded through it; 'within two weeks of the first
    ET dose, tick "The vet ordered another ET dose"', and 'after two weeks
    the app saves it without asking'. Day 14 is still asked about; day 15
    is saved without a question."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    batch_id = detail["batch"]["id"]
    day_20 = _duty(detail, "ET + TT dose 1")
    et_day = today() - timedelta(days=days_before)
    et_only = await _record_each_goat(
        client,
        owner,
        batch_id,
        type="VACCINE",
        date=iso(et_day),
        disease_target=TELUGU_ET,
        schedule_template_name=ET,
    )
    assert len(et_only) == 2
    assert (await _task(json_int(day_20["id"]))).status == "PENDING"
    # The duty's review (where the form shows the vet's tick) lists the
    # goats given ET within the two weeks, and only then.
    reviewed = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": day_20["id"]},
        headers=owner,
    )
    assert reviewed.status_code == 200, reviewed.text
    listed = {
        (json_int(dose["animal_id"]), dose["date"])
        for dose in json_objects(reviewed.json()["recent_et_doses"])
    }
    if days_before <= ET_REPEAT_WINDOW_DAYS:
        assert listed == {(json_int(e["animal_id"]), iso(et_day)) for e in et_only}
    else:
        assert listed == set()
    close: dict[str, object] = {
        "scope": "batch",
        "purchase_batch_id": batch_id,
        "type": "VACCINE",
        "disease_target": TELUGU_ET_TT,
        "schedule_components": [ET, TT],
        "task_id": day_20["id"],
    }
    response = await post_event(client, owner, **close)
    if days_before <= ET_REPEAT_WINDOW_DAYS:
        assert response.status_code == 409, response.text
        assert response.json()["reason"] == "ET_REPEAT"
        assert (await _task(json_int(day_20["id"]))).status == "PENDING"
        response = await post_event(client, owner, **close, et_repeat_acknowledged=True)
    assert response.status_code == 201, response.text
    assert (await _task(json_int(day_20["id"]))).status == "DONE"
    for event in json_objects(response.json()):
        schedule = await get_schedule(client, owner, json_int(event["animal_id"]))
        assert row_by_name(schedule, ET)["last_done"] == iso(today())
        assert row_by_name(schedule, TT)["last_done"] == iso(today())

    one = _guide_bullet("- **Only one of the two vaccines was given**")
    assert "within two weeks of the first ET dose, tick" in one
    assert "after two weeks the app saves it without asking" in one
    assert ET_REPEAT_WINDOW_DAYS == 14


async def test_r2_only_tetanus_on_day_20_then_the_vets_combined_dose_closes_the_duty(
    client: httpx.AsyncClient,
) -> None:
    """The guide's other one-vaccine case: only tetanus at hand on day 20,
    recorded as it says (unlinked, the batch, Tetanus (TT) chosen, target
    left empty). Each goat's Tetanus row shows it and its ET row does not;
    the duty's review does not count it as the duty's dose; the duty cannot
    be skipped; and the combined dose the vet orders closes it without an
    ET question (no ET was given before) and shows on both rows."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    batch_id = detail["batch"]["id"]
    day_20 = _duty(detail, "ET + TT dose 1")
    tt_day = today() - timedelta(days=3)
    tetanus = await _record_each_goat(
        client,
        owner,
        batch_id,
        type="VACCINE",
        date=iso(tt_day),
        schedule_template_name=TT,
    )
    assert {(e["schedule_template_name"], e["disease_target"]) for e in tetanus} == {(TT, None)}
    for event in tetanus:
        schedule = await get_schedule(client, owner, json_int(event["animal_id"]))
        assert row_by_name(schedule, TT)["last_done"] == iso(tt_day)
        assert row_by_name(schedule, ET)["last_done"] is None
    assert (await _task(json_int(day_20["id"]))).status == "PENDING"
    reviewed = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": day_20["id"]},
        headers=owner,
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["already_dosed"] == []
    assert len(reviewed.json()["target_animal_ids"]) == 2
    skipped = await client.post(
        f"/api/tasks/{day_20['id']}/skip", json={"reason": "Only tetanus was given"}, headers=owner
    )
    assert skipped.status_code == 409, skipped.text
    assert skipped.json()["detail"] == QUARANTINE_NOT_SKIPPABLE
    closed = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=batch_id,
        type="VACCINE",
        disease_target=TELUGU_ET_TT,
        schedule_components=[ET, TT],
        task_id=day_20["id"],
    )
    assert {(e["schedule_template_name"], e["disease_target"]) for e in closed} == {
        (ET, ET_TT_TARGET)
    }
    assert (await _task(json_int(day_20["id"]))).status == "DONE"
    for event in closed:
        schedule = await get_schedule(client, owner, json_int(event["animal_id"]))
        assert row_by_name(schedule, ET)["last_done"] == iso(today())
        assert row_by_name(schedule, TT)["last_done"] == iso(today())

    one = _guide_bullet("- **Only one of the two vaccines was given**")
    assert "(only an ET vial, or only tetanus, at hand)" in one
    # quarantine-v2 re-baseline (H06-PARTIAL): a quarantine ET + TT step takes
    # the vaccine given alone and lists a follow-up for the other.
    assert "On a quarantine ET + TT step, untick the vaccine that was not given and save" in one


async def test_r2_the_monthly_et_booster_round_lists_a_doe_whose_lone_et_dose_stood_in(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Q4 paragraph and the one-vaccine bullet, through the real cadence
    sweep: a pregnant doe's ET-only dose given in place of her pre-kidding
    ET + TT, recorded as the guide says (unlinked, Enterotoxaemia (ET)
    chosen, target typed in Telugu), puts a booster on her ET row 28 days
    later (health-07), before kidding, and a young-stock ET booster round whose
    window holds that date lists her, while her pre-kidding duty stays on
    the board until she kids. Dates are fixed in the past (served 1 April
    2026, kidding due 29 August 2026).

    hfu-08 re-baseline (register Q4: no vaccine from EKD-14 to kidding +
    14): she kids on 29 August, so September's round, three days later,
    leaves her out (in_vaccine_quiet_period) and October's lists her.
    Before, September's round listed her (she had not kidded in this
    test).

    herd-round-deferrals-and-spacing re-baseline (R13, S-BOOSTER-QUIET):
    September's round lists her and the one deferral rule writes her
    QUIET_PERIOD row (owed from kidding + 14, 12 September). On 15 September
    her own 'ET + TT after kidding' duty asks her ET, so no owed-dose round
    lists it (one ask per dose; the owed round of that day lists the PPR
    August's round left her out of, late in pregnancy); October's booster
    round lists her, as before.

    herd-vaccines-01-cadence re-baseline: no anniversary PPR round. This
    farm has had no 15 December round yet, so its first PPR and Goat Pox
    rounds come at the first session that may carry them (1 September:
    August is a worm month, whose 1st carries none). She kidded three days
    before, so the one deferral rule leaves her out of both for her quiet
    period, and the owed-dose round of 15 September lists her PPR and her
    Goat Pox (before, only the PPR an August anniversary round left her out
    of)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    doe, first, booster = await _pregnant_doe_with_both_duties(
        client, owner, "PK-RND", served=date(2026, 4, 1)
    )
    kidding = date(2026, 8, 29)
    dose_day = kidding - timedelta(days=40)
    assert (await _task(first)).due_date == dose_day
    (dose,) = await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        date=iso(dose_day),
        disease_target=TELUGU_ET,
        schedule_template_name=ET,
    )
    assert dose["schedule_template_name"] == ET
    booster_day = dose_day + timedelta(days=28)
    assert booster_day == date(2026, 8, 17)
    assert kidding - timedelta(days=40) <= booster_day < kidding
    schedule = await get_schedule(client, owner, doe)
    assert row_by_name(schedule, ET)["booster_due"] == iso(booster_day)
    assert row_by_name(schedule, TT)["last_done"] is None

    async def et_booster_rounds_listing_her() -> list[int]:
        return [
            round_.id
            for round_ in await young_stock_rounds(farm_id, BOOSTER)
            if components_of(round_) == [ET] and doe in await round_target_ids(round_.id)
        ]

    # August's round takes boosters due by 8 August: not hers yet.
    freeze_business_date(monkeypatch, date(2026, 8, 1))
    await run_ensure(farm_id)
    assert await et_booster_rounds_listing_her() == []
    for duty in (first, booster):
        assert (await _task(duty)).status == "PENDING"
    async with get_sessionmaker()() as db:
        breeding_id = (
            await db.execute(select(BreedingRecord.id).where(BreedingRecord.doe_id == doe))
        ).scalar_one()
    kidded = await post_kidding(client, owner, breeding_id, iso(kidding))
    assert kidded.status_code == 201, kidded.text
    # September's round (window to 8 September, 240 days back) holds her
    # booster date and lists her, but she kidded three days before it: the
    # one deferral rule leaves her out for her quiet period (a QUIET_PERIOD
    # row, owed from kidding + 14).
    freeze_business_date(monkeypatch, date(2026, 9, 1))
    await run_ensure(farm_id)
    (september,) = await et_booster_rounds_listing_her()
    row = (await deferral_rows(september))[(doe, ET)]
    assert (row.reason, row.give_from) == ("QUIET_PERIOD", kidding + timedelta(days=14))
    # The farm's first PPR and Goat Pox rounds, the same day, leave her out
    # for the same quiet period.
    async with get_sessionmaker()() as db:
        first_rounds = {
            str(task.title_key): int(task.id)
            for task in (
                await db.execute(
                    select(Task).where(
                        Task.farm_id == farm_id,
                        Task.animal_id.is_(None),
                        Task.title_key.in_(("ppr_first_round", "goat_pox_first_round")),
                    )
                )
            ).scalars()
        }
    assert set(first_rounds) == {"ppr_first_round", "goat_pox_first_round"}
    for key, programme in (("ppr_first_round", "PPR"), ("goat_pox_first_round", "Goat Pox")):
        row = (await deferral_rows(first_rounds[key]))[(doe, programme)]
        assert (row.reason, row.give_from) == ("QUIET_PERIOD", kidding + timedelta(days=14))
    # 15 September: her own 'ET + TT after kidding' duty, due that day, asks
    # her ET, so the owed-dose round lists only the PPR and the Goat Pox the
    # first rounds left her out of. (Her kidding skipped the pre-kidding
    # duties she never closed.)
    freeze_business_date(monkeypatch, date(2026, 9, 15))
    await run_ensure(farm_id)
    owed = owed_listing(await owed_rounds(farm_id), date(2026, 9, 15))
    assert owed == {("Goat Pox",): [doe], ("PPR",): [doe]}
    for duty in (first, booster):
        assert (await _task(duty)).status == "SKIPPED"
    # October's round, 33 days after kidding, lists her too.
    freeze_business_date(monkeypatch, date(2026, 10, 1))
    await run_ensure(farm_id)
    listing = await et_booster_rounds_listing_her()
    assert len(listing) == 2 and listing[0] == september

    one = _guide_bullet("- **Only one of the two vaccines was given**")
    assert "that row then asks for an ET booster 28 days later, close to kidding" in one
    # hfu-08 re-baseline (register Q4): "can list her for it" became "lists
    # her for it once her quiet period (14 days either side of kidding) has
    # passed".
    # herd-round-deferrals-and-spacing re-baseline (R13): the round lists her,
    # the one deferral rule leaves her out for her quiet period, and her dose
    # is owed at the next session after it unless her own duty asks it.
    assert (
        "the monthly ET booster round lists her for it; inside her quiet period (14 days "
        "either side of kidding) the app leaves her out and her dose is owed: the next 1st or "
        "15th after it lists her on an owed-dose round, unless one of her own duties asks for it"
    ) in one
    q4 = " ".join(CLINICAL_SIGNOFF.read_text(encoding="utf-8").split())
    assert "her ET row asks for a booster 28 days later, close to kidding" in q4


async def test_r2_the_form_message_quotes_the_two_names_the_template_list_offers(
    client: httpx.AsyncClient,
) -> None:
    """The message shown while one tick is off (en and te) sends the crew to
    'Schedule/template name' and names 'Enterotoxaemia (ET)' or 'Tetanus
    (TT)'. Those are exactly the names the form's template list (GET
    /api/health/schedule-templates, rendered by name in both languages)
    offers for a vaccination; the list also offers the course 'ET + TT
    pre-kidding', which the message and the guide never name as a choice."""
    owner = await owner_with_farm(client)
    listed = await client.get("/api/health/schedule-templates", headers=owner)
    assert listed.status_code == 200, listed.text
    vaccine_names = {
        str(item["name"])
        for item in json_objects(listed.json()["templates"])
        if item["event_type"] == "VACCINE"
    }
    assert {ET, TT, PRE_KIDDING} <= vaccine_names
    for catalog in (EN_TS, TE_TS):
        message = _catalog_value(catalog, "health.validation.componentsBoth")
        assert f"‘{ET}’" in message and f"‘{TT}’" in message, catalog.name
        assert PRE_KIDDING not in message, catalog.name
        assert f"‘{_catalog_value(catalog, 'health.form.templateLabel')}’" in message, catalog.name
    one = _guide_bullet("- **Only one of the two vaccines was given**")
    assert f'"{ET}" or "{TT}", never "{PRE_KIDDING}"' in one


async def test_r2_the_forms_et_precheck_reads_each_one_vaccine_record_as_the_guide_says(
    client: httpx.AsyncClient,
) -> None:
    """The form asks GET /api/health/events/et-repeat-check before a
    one-animal vaccine record is saved (the tick shows before the dose is
    given). For the guide's one-vaccine records on a doe given ET 5 days
    earlier: ET chosen is an ET dose and the earlier one is listed; the
    course chosen for a tetanus-only dose reads as ET too ('counts as an ET
    dose for the two-week check'); Tetanus (TT) chosen is no ET dose; and a
    Telugu or empty target with no template is invisible to the check ('the
    two-week check cannot see it')."""
    owner = await owner_with_farm(client)
    doe = await adult(client, owner, "PRECHECK-1")
    earlier = ago(5)
    await record_event(
        client,
        owner,
        animal_id=doe,
        type="VACCINE",
        disease_target="ET",
        schedule_template_name=ET,
        date=earlier.isoformat(),
    )

    async def check(**query: str) -> JsonObject:
        response = await client.get(
            "/api/health/events/et-repeat-check",
            params={"animal_id": str(doe), **query},
            headers=owner,
        )
        assert response.status_code == 200, response.text
        return json_object(response.json())

    chosen = await check(schedule_template_name=ET, disease_target=TELUGU_ET)
    assert chosen["gives_et"] is True
    assert [(d["animal_id"], d["date"]) for d in chosen["recent_et_doses"]] == [
        (doe, earlier.isoformat())
    ]
    course = await check(schedule_template_name=PRE_KIDDING, disease_target=TELUGU_TT)
    assert course["gives_et"] is True
    assert len(course["recent_et_doses"]) == 1
    tetanus = await check(schedule_template_name=TT, disease_target=TELUGU_TT)
    assert tetanus["gives_et"] is False
    for blind in ({"disease_target": TELUGU_ET}, {}):
        assert (await check(**blind))["gives_et"] is False, blind

    one = _guide_bullet("- **Only one of the two vaccines was given**")
    assert "counts as an ET dose for the two-week check" in one
    assert "the two-week check cannot see it" in one


@pytest.mark.parametrize(
    "blank",
    [
        pytest.param("   ", id="spaces"),
        pytest.param("　", id="ideographic-space"),
        pytest.param(" \t", id="no-break-space-and-tab"),
    ],
)
async def test_r2_a_suspicion_with_no_words_is_refused_before_a_linked_duty_fills_its_target(
    client: httpx.AsyncClient, blank: str
) -> None:
    """health-06 gives a suspicion's movement restriction the target as
    entered (restriction_target), while a linked record stores its duty's
    canonical target. A suspicion typed with no words at all (spaces, an
    ideographic or no-break space) must never reach the write with an empty
    suspicion: HealthEventIn strips it and refuses it (422), nothing is
    written and no animal is restricted, on a linked duty as on any record
    (never an opaque 500 from record_health_event's own check)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    ppr = _duty(detail, "PPR")
    response = await post_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=detail["batch"]["id"],
        type="VACCINE",
        disease_target=blank,
        suspected_scheduled_disease=True,
        task_id=ppr["id"],
    )
    assert response.status_code == 422, response.text
    assert "A suspected scheduled disease requires a disease target" in response.text
    assert await _farm_event_ids(farm_id) == []
    assert (await _task(json_int(ppr["id"]))).status == "PENDING"
    async with get_sessionmaker()() as db:
        restricted = (
            await db.execute(
                select(Animal.id).where(
                    Animal.farm_id == farm_id, Animal.movement_restricted.is_(True)
                )
            )
        ).all()
    assert restricted == []
