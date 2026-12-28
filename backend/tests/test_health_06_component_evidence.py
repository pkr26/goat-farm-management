"""health-06: vaccine evidence per component, and one definition of a blank
(unrecognised) disease target.

Findings be-animals-G1, be-health-cadence-4 and be-health-cadence-2.

* The day-20 "ET + Tetanus" quarantine dose is linked to ET. Its tetanus is
  read from its target by the one evidence rule (record_programme_names,
  hfu-09), so a bought goat's Tetanus (TT) row shows the dose, linked or not.
  An API ET + HS round record naming both leaves the HS row DONE the same
  way. Both are pinned here.
* A disease target with no recognised token (a dash, or the name written in
  Telugu) is blank everywhere (services/health.target_is_blank). It never
  covers a round component by its text; a combined ET + TT duty refuses it
  unless schedule_components confirms both vaccines; a multi-vaccine round
  refuses it unless the record names its vaccine. A linked record stores the
  duty's canonical target and keeps the entered text in its notes.
* HealthEventIn.schedule_components confirms, in any language, which of a
  linked duty's vaccines the record gives.
"""

from __future__ import annotations

import re
from datetime import timedelta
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
    KiddingRecord,
    MovementRestrictionAction,
    Task,
)
from app.seed import VACCINE_TEMPLATES
from app.services.health import (
    SEEDED_PROGRAMMES,
    _booster_interval,
    combined_product_components,
    dose_gives_et,
    is_schedule_programme,
    programmes_given_by_task,
    target_is_blank,
    target_matches_programme,
    target_matches_task,
    target_matches_template,
)
from app.services.health_rounds import recorded_components
from app.services.young_stock import (
    COHORT_LEAD_DAYS,
    POSTPARTUM_VACCINE_DELAY_DAYS,
    _booster_due,
    load_course,
    month_anchor,
    with_early_courses,
)
from app.utils import add_months, today

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_clinical_signoff_doc import decision_fields
from .test_health_event_void import adult, ago, catch_up_sets, record_pen, voided_ok
from .test_health_extended import (
    _backdated_batch_with_tasks,
    get_schedule,
    iso,
    list_events,
    make_animal,
    post_event,
    record_event,
    row_by_name,
)
from .test_health_safety import _seed_herd_round_task, preview
from .test_hfu_16_dose_entry_guards import REPO_ROOT, _english, _section
from .type_helpers import Headers, json_int, json_object

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
HS = "Haemorrhagic Septicaemia (HS)"
PRE_KIDDING = "ET + TT pre-kidding"
ET_TT_TARGET = "Enterotoxaemia (ET) + Tetanus (TT)"
ET_HS_ROUND = "ET + HS pre-monsoon round (2026) — all animals"
# The names a Telangana worker may type: HS ("throat swelling"), ET, PPR.
TELUGU_HS = "గొంతువాపు"
TELUGU_ET = "ఎంటెరోటాక్సిమియా"
TELUGU_PPR = "పీపీఆర్"

COMBINED_TARGET_UNREADABLE = (
    "This duty's vaccine gives ET and Tetanus (TT) in one dose, and the disease target names "
    "neither: write both (for example 'ET + TT'), leave it blank, or confirm both in "
    "schedule_components"
)
ROUND_TARGET_UNREADABLE = (
    "The disease target names none of this round's vaccines: say which vaccine this record "
    "gives (schedule_template_name or schedule_components)"
)
COMPONENTS_NEED_DUTY = (
    "schedule_components applies only to a vaccine or deworming record linked to a duty"
)
COMPONENTS_UNKNOWN = "schedule_components may name only the vaccines this duty asks for"
COMPONENTS_COMBINED = (
    "This duty's vaccine gives ET and Tetanus (TT) in one dose: schedule_components must list both"
)
COMPONENTS_ONE_VACCINE = (
    "Record each vaccine of this round on its own: only a combined ET + Tetanus vial covers "
    "two of its vaccines in one record"
)
COMPONENTS_TARGET = "The disease target names other vaccines than schedule_components"
COMPONENTS_TEMPLATE = (
    "The schedule template must be the vaccine schedule_components names (Enterotoxaemia (ET) "
    "for a combined ET + Tetanus vial)"
)
COMPONENTS_TWICE = "schedule_components names a vaccine twice"


def validation_messages(resp: httpx.Response) -> list[str]:
    detail = resp.json()["detail"]
    assert isinstance(detail, list), detail
    return [str(json_object(item)["msg"]) for item in detail]


async def _task_status(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def _coverage(task_id: int) -> set[tuple[int, str]]:
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(HealthRoundCoverage.animal_id, HealthRoundCoverage.component).where(
                HealthRoundCoverage.task_id == task_id
            )
        )
        return {(int(animal_id), str(component)) for animal_id, component in rows.all()}


async def _event_count(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        return len(
            list(
                (
                    await db.execute(select(HealthEvent.id).where(HealthEvent.farm_id == farm_id))
                ).scalars()
            )
        )


async def _batch_duty(detail: dict[str, Any], phrase: str) -> dict[str, Any]:
    return json_object(next(t for t in detail["tasks"] if phrase in t["title"]))


async def _pre_kidding_duty(client: httpx.AsyncClient, owner: Headers, tag: str) -> tuple[int, int]:
    """A doe confirmed pregnant 120 days after service: (doe id, pre-kidding duty id)."""
    doe = await make_animal(
        client,
        owner,
        tag=tag,
        date_of_birth=iso(today() - timedelta(days=800)),
        weight_kg=26.0,
        weight_date=iso(today() - timedelta(days=800)),
        current_bucket="BREEDING",
    )
    buck = await make_animal(
        client,
        owner,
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
        headers=owner,
    )
    assert created.status_code == 201, created.text
    confirmed = await client.post(
        f"/api/breeding/{created.json()['id']}/ultrasound",
        json={"pregnant": True, "kid_count": 1, "date": created.json()["ultrasound_date"]},
        headers=owner,
    )
    assert confirmed.status_code == 200, confirmed.text
    tabs = (await client.get("/api/tasks", headers=owner)).json()
    duties = tabs["today"] + tabs["overdue"] + tabs["upcoming"]
    duty = next(t for t in duties if t["title"] == f"Pre-kidding ET+TT vaccine: {tag}")
    return int(doe["id"]), int(duty["id"])


async def _round_record(
    client: httpx.AsyncClient, owner: Headers, task_id: int, **fields: object
) -> httpx.Response:
    reviewed = await preview(client, owner, scope="bucket", bucket="FOUNDATION")
    assert reviewed.status_code == 200, reviewed.text
    return await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": reviewed.json()["target_animal_ids"],
            "type": "VACCINE",
            "task_id": task_id,
        }
        | fields,
        headers=owner,
    )


# ---------------------------------------------------------------------------
# Regression pins: the evidence rule already reads a combined dose per component
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("target", ["ET + Tetanus", ""], ids=["ui-prefill", "blank"])
async def test_quarantine_et_tetanus_duty_leaves_et_and_tt_done_like_the_unlinked_dose(
    client: httpx.AsyncClient, target: str
) -> None:
    """be-animals-G1 / plan test 1: the day-20 duty recorded for the batch
    leaves every goat's ET and TT rows DONE (hfu-09's evidence rule already
    did; pinned), and the same dose recorded without the duty gives the same
    rows."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    duty = await _batch_duty(detail, "ET + TT dose 1")
    events = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=detail["batch"]["id"],
        type="VACCINE",
        product_name="Combined ET-TT toxoid",
        task_id=duty["id"],
        **({"disease_target": target} if target else {}),
    )
    assert len(events) == 2
    assert {event["schedule_template_name"] for event in events} == {ET}
    if not target:
        assert {event["disease_target"] for event in events} == {ET_TT_TARGET}
    assert await _task_status(int(duty["id"])) == "DONE"
    linked_rows: list[tuple[object, ...]] = []
    for event in events:
        schedule = await get_schedule(client, owner, int(event["animal_id"]))
        for name in (ET, TT):
            row = row_by_name(schedule, name)
            assert row["last_done"] == iso(today()), (name, row)
            assert row["status"] == "DONE", (name, row)
            linked_rows.append((name, row["last_done"], row["next_due"], row["booster_due"]))
    # The same dose, recorded for one goat with no duty and no template.
    loose = await make_animal(client, owner, tag="LOOSE-ET-TT")
    unlinked = await record_event(
        client,
        owner,
        animal_id=loose["id"],
        type="VACCINE",
        product_name="Combined ET-TT toxoid",
        disease_target=target or ET_TT_TARGET,
    )
    assert unlinked[0]["schedule_template_name"] is None
    schedule = await get_schedule(client, owner, int(loose["id"]))
    unlinked_rows = [
        (
            name,
            row_by_name(schedule, name)["last_done"],
            row_by_name(schedule, name)["next_due"],
            row_by_name(schedule, name)["booster_due"],
        )
        for name in (ET, TT)
    ]
    assert unlinked_rows == linked_rows[:2]


async def test_api_et_hs_round_record_naming_both_leaves_the_hs_row_done(
    client: httpx.AsyncClient,
) -> None:
    """be-animals-G1 (ET + HS part): an API record of the ET + HS round with
    the target 'ET + HS' covers both components and both schedule rows
    (pinned: the record is linked to ET and its target names HS)."""
    owner = await owner_with_farm(client)
    goat = await make_animal(client, owner, tag="ETHS-BOTH")
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    recorded = await _round_record(client, owner, task_id, disease_target="ET + HS")
    assert recorded.status_code == 201, recorded.text
    assert recorded.json()[0]["schedule_template_name"] == ET
    assert await _coverage(task_id) == {(goat["id"], ET), (goat["id"], HS)}
    assert await _task_status(task_id) == "DONE"
    schedule = await get_schedule(client, owner, goat["id"])
    for name in (ET, HS):
        assert row_by_name(schedule, name)["status"] == "DONE", name
        assert row_by_name(schedule, name)["last_done"] == iso(today()), name


# ---------------------------------------------------------------------------
# One blank rule (be-health-cadence-2)
# ---------------------------------------------------------------------------
def test_a_target_with_no_recognised_token_is_blank_everywhere() -> None:
    for blank in ("", "   ", "-", "—", "...", TELUGU_HS, TELUGU_ET):
        assert target_is_blank(blank), blank
    for named in ("ET", "HS vaccine", "ET టీకా", "Raksha 1"):
        assert not target_is_blank(named), named
    # A blank target names no programme: it matches any (the duty decides)...
    assert target_matches_template("-", HS)
    assert target_matches_template(TELUGU_HS, ET)
    # ...but a combined ET + TT duty cannot be read from it: an empty target
    # is the whole duty (canonicalised), unreadable text fails closed.
    quarantine = "[Batch #4] Day 20: vaccinate ET + Tetanus (toxoid, SC)"
    pre_kidding = "Pre-kidding ET+TT vaccine: OSM-9"
    for title in (quarantine, pre_kidding):
        assert combined_product_components(title, "VACCINE") == (ET, TT)
        assert target_matches_task("", title, "VACCINE")
        for unreadable in ("-", TELUGU_ET):
            assert not target_matches_task(unreadable, title, "VACCINE"), (title, unreadable)
        assert not target_matches_task("ET", title, "VACCINE")
        assert target_matches_task("ET + TT", title, "VACCINE")
    # Single-vaccine duties and the ET + HS round still read it as blank.
    assert combined_product_components("Day 10: vaccinate PPR (live viral, SC)", "VACCINE") == ()
    assert combined_product_components(ET_HS_ROUND, "VACCINE") == ()
    assert target_matches_task(TELUGU_PPR, "Day 10: vaccinate PPR (live viral, SC)", "VACCINE")
    assert target_matches_task(TELUGU_HS, ET_HS_ROUND, "VACCINE")
    duty = Task(farm_id=1, title=pre_kidding, category="VACCINE", animal_id=7)
    assert not target_matches_programme(TELUGU_ET, duty)
    assert target_matches_programme("", duty)


@pytest.mark.parametrize("target", ["-", TELUGU_HS, "  ", ""])
async def test_round_components_never_come_from_an_unreadable_target(
    client: httpx.AsyncClient, target: str
) -> None:
    """recorded_components reads the same blank rule: an unreadable target
    covers only the chosen component, never every component of the round."""
    owner = await owner_with_farm(client)
    await make_animal(client, owner, tag="RC-1")
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        assert recorded_components(round_, target, HS) == [HS]
        with pytest.raises(ValueError, match="required round component"):
            recorded_components(round_, target, None)
        assert recorded_components(round_, "ET + HS", None) == [ET, HS]


@pytest.mark.parametrize("target", ["-", TELUGU_HS])
async def test_unreadable_target_on_the_et_hs_round_covers_only_the_chosen_component(
    client: httpx.AsyncClient, target: str
) -> None:
    """be-health-cadence-2 (b): an HS record whose target is a dash or HS in
    Telugu covered ET too and closed the round. Now it covers HS only, the
    round stays open for ET, and the record carries HS's own name with the
    entered text kept in its notes."""
    owner = await owner_with_farm(client)
    goat = await make_animal(client, owner, tag="ETHS-HS")
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    recorded = await _round_record(
        client,
        owner,
        task_id,
        disease_target=target,
        schedule_template_name=HS,
        notes="Given by the mandal vet",
    )
    assert recorded.status_code == 201, recorded.text
    assert await _coverage(task_id) == {(goat["id"], HS)}
    assert await _task_status(task_id) == "PENDING"
    event = recorded.json()[0]
    assert event["schedule_template_name"] == HS
    assert event["disease_target"] == HS
    assert event["notes"] == f"Given by the mandal vet\nTarget as entered: {target}"
    schedule = await get_schedule(client, owner, goat["id"])
    assert row_by_name(schedule, HS)["last_done"] == iso(today())
    assert row_by_name(schedule, ET)["last_done"] is None


async def test_unreadable_target_naming_no_vaccine_of_a_multi_vaccine_round_is_refused(
    client: httpx.AsyncClient,
) -> None:
    """With no template and no schedule_components, a Telugu or dash target
    on the ET + HS round would have been filed as ET (the round's first
    vaccine) whatever was given: it is refused, and nothing is written. A
    blank target keeps its pinned meaning (the primary component)."""
    owner = await owner_with_farm(client)
    await make_animal(client, owner, tag="ETHS-NONE")
    farm_id = int(owner["X-Farm-Id"])
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    for target in ("-", TELUGU_HS):
        refused = await _round_record(client, owner, task_id, disease_target=target)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == ROUND_TARGET_UNREADABLE
    assert await _event_count(farm_id) == 0
    assert await _coverage(task_id) == set()
    assert await _task_status(task_id) == "PENDING"


async def test_unreadable_target_on_a_single_vaccine_round_records_its_vaccine(
    client: httpx.AsyncClient,
) -> None:
    """A one-vaccine round has nothing to guess: the record is the round's
    vaccine, stored under its name, with the Telugu text in the notes."""
    owner = await owner_with_farm(client)
    goat = await make_animal(client, owner, tag="CCPP-TE")
    task_id = await _seed_herd_round_task(owner, "CCPP round (2027)")
    recorded = await _round_record(client, owner, task_id, disease_target="సీసీపీపీ")
    assert recorded.status_code == 201, recorded.text
    event = recorded.json()[0]
    assert (event["schedule_template_name"], event["disease_target"]) == ("CCPP", "CCPP")
    assert event["notes"] == "Target as entered: సీసీపీపీ"
    assert await _coverage(task_id) == {(goat["id"], "CCPP")}
    assert await _task_status(task_id) == "DONE"


@pytest.mark.parametrize("target", [TELUGU_ET, "-"])
async def test_unreadable_target_on_a_pre_kidding_et_tt_duty_fails_closed(
    client: httpx.AsyncClient, target: str
) -> None:
    """be-health-cadence-2 (a): an ET-only target in Telugu closed the
    pre-kidding ET + TT duty, so nothing asked for the tetanus before
    kidding. It is refused; a blank target still records the whole
    combined dose and closes the duty."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe, duty = await _pre_kidding_duty(client, owner, "PK-TE")
    refused = await post_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=target,
        task_id=duty,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == COMBINED_TARGET_UNREADABLE
    assert await _task_status(duty) == "PENDING"
    assert await _event_count(farm_id) == 0

    blank = await record_event(
        client, owner, scope="animal", animal_id=doe, type="VACCINE", task_id=duty
    )
    assert blank[0]["schedule_template_name"] == PRE_KIDDING
    assert blank[0]["disease_target"] == ET_TT_TARGET
    assert await _task_status(duty) == "DONE"
    # hfu-08 (register Q4): the pre-kidding dose is her yearly ET and TT dose.
    schedule = await get_schedule(client, owner, doe)
    assert row_by_name(schedule, ET)["last_done"] == iso(today())
    assert row_by_name(schedule, TT)["last_done"] == iso(today())


async def test_unreadable_target_on_the_quarantine_et_tetanus_duty_fails_closed(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    duty = await _batch_duty(detail, "ET + TT dose 1")
    for target in ("-", TELUGU_ET):
        refused = await post_event(
            client,
            owner,
            scope="batch",
            purchase_batch_id=detail["batch"]["id"],
            type="VACCINE",
            disease_target=target,
            task_id=duty["id"],
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == COMBINED_TARGET_UNREADABLE
    assert await _task_status(int(duty["id"])) == "PENDING"
    assert await _event_count(farm_id) == 0


# ---------------------------------------------------------------------------
# schedule_components: a language-independent confirmation
# ---------------------------------------------------------------------------
async def test_confirmed_components_record_a_telugu_et_tt_dose_for_both_vaccines(
    client: httpx.AsyncClient,
) -> None:
    """The health form ticks both vaccines of the day-20 duty: a Telugu
    target is then recorded as the whole combined dose (stored under the
    duty's canonical target, the entered text in the notes), the duty closes
    and each bought goat's ET and TT rows show it. A pre-kidding dose counts
    for its own course only (Q4):
    test_confirmed_components_on_a_pre_kidding_duty_keep_its_own_course."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    duty = await _batch_duty(detail, "ET + TT dose 1")
    events = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=detail["batch"]["id"],
        type="VACCINE",
        disease_target=f"{TELUGU_ET} + ధనుర్వాతం",
        schedule_components=[TT, ET],
        task_id=duty["id"],
    )
    assert len(events) == 2
    for event in events:
        assert event["schedule_template_name"] == ET
        assert event["disease_target"] == ET_TT_TARGET
        assert event["notes"] == f"Target as entered: {TELUGU_ET} + ధనుర్వాతం"
    assert await _task_status(int(duty["id"])) == "DONE"
    for event in events:
        schedule = await get_schedule(client, owner, int(event["animal_id"]))
        for name in (ET, TT):
            assert row_by_name(schedule, name)["last_done"] == iso(today()), name


async def test_confirmed_components_on_a_pre_kidding_duty_keep_its_own_course(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    doe, duty = await _pre_kidding_duty(client, owner, "PK-OK")
    events = await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target="ET + TT pre-kidding",
        schedule_components=[ET, TT],
        task_id=duty,
    )
    assert events[0]["schedule_template_name"] == PRE_KIDDING
    assert events[0]["disease_target"] == "ET + TT pre-kidding"
    assert events[0]["notes"] is None
    assert await _task_status(duty) == "DONE"
    # hfu-08 (register Q4): the pre-kidding dose counts as ET and TT.
    schedule = await get_schedule(client, owner, doe)
    for name in (ET, TT):
        assert row_by_name(schedule, name)["last_done"] == iso(today()), name


async def test_confirmed_component_names_the_round_vaccine_in_any_language(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    goat = await make_animal(client, owner, tag="ETHS-CONF")
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    recorded = await _round_record(
        client, owner, task_id, disease_target=TELUGU_HS, schedule_components=[HS]
    )
    assert recorded.status_code == 201, recorded.text
    event = recorded.json()[0]
    assert (event["schedule_template_name"], event["disease_target"]) == (HS, HS)
    assert await _coverage(task_id) == {(goat["id"], HS)}
    assert await _task_status(task_id) == "PENDING"
    # The other vaccine, named in English and confirmed, finishes the round.
    finished = await _round_record(
        client, owner, task_id, disease_target="ET", schedule_components=[ET]
    )
    assert finished.status_code == 201, finished.text
    assert finished.json()[0]["schedule_template_name"] == ET
    assert await _coverage(task_id) == {(goat["id"], HS), (goat["id"], ET)}
    assert await _task_status(task_id) == "DONE"


async def test_schedule_components_need_a_linked_duty(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    goat = await make_animal(client, owner, tag="NO-DUTY")
    for event_type in ("VACCINE", "TREATMENT"):
        refused = await post_event(
            client,
            owner,
            animal_id=goat["id"],
            type=event_type,
            disease_target="ET",
            schedule_components=[ET],
        )
        assert refused.status_code == 422, refused.text
        assert any(COMPONENTS_NEED_DUTY in message for message in validation_messages(refused))
    assert await list_events(client, owner) == []


async def test_schedule_components_are_validated_against_the_duty(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    batch_id = detail["batch"]["id"]
    # quarantine-v2 re-baseline: the PPR comes after the day-4 drench (R11).
    await seed_quarantine_drench(batch_id)
    seeded = await _event_count(farm_id)
    combined = await _batch_duty(detail, "ET + TT dose 1")
    ppr = await _batch_duty(detail, "PPR")

    async def refused(duty: dict[str, Any], components: list[str], **fields: object) -> str:
        response = await post_event(
            client,
            owner,
            scope="batch",
            purchase_batch_id=batch_id,
            type="VACCINE",
            schedule_components=components,
            task_id=duty["id"],
            **fields,
        )
        assert response.status_code == 422, response.text
        detail_text = response.json()["detail"]
        return (
            detail_text
            if isinstance(detail_text, str)
            else " | ".join(validation_messages(response))
        )

    # Not this duty's vaccine.
    assert await refused(combined, ["PPR"]) == COMPONENTS_UNKNOWN
    assert await refused(ppr, [ET]) == COMPONENTS_UNKNOWN
    assert await refused(combined, ["Not a vaccine"]) == COMPONENTS_UNKNOWN
    # A combined product duty needs both of its vaccines: quarantine-v2
    # re-baseline (H06-PARTIAL, R24): a pre-kidding duty; a quarantine ET + TT
    # step takes either alone (test_quarantine_v2_lists covers it).
    doe, pre_kidding_duty = await _pre_kidding_duty(client, owner, "PK-ONE")
    for components, fields in (([ET], {}), ([TT], {"disease_target": TELUGU_ET})):
        one = await post_event(
            client,
            owner,
            scope="animal",
            animal_id=doe,
            type="VACCINE",
            schedule_components=components,
            task_id=pre_kidding_duty,
            **fields,
        )
        assert one.status_code == 422, one.text
        assert one.json()["detail"] == COMPONENTS_COMBINED
    # The text, when it names vaccines, must agree.
    assert await refused(combined, [ET, TT], disease_target="ET") == (
        "Disease target does not match the linked task"
    )
    # Listed twice, or more than a record can hold: refused by the schema.
    assert COMPONENTS_TWICE in await refused(combined, [ET, ET])
    response = await post_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=batch_id,
        type="VACCINE",
        schedule_components=[ET, TT, HS, "PPR", "FMD"],
        task_id=combined["id"],
    )
    assert response.status_code == 422, response.text
    assert await _event_count(farm_id) == seeded  # only the seeded day-4 drench
    for duty in (combined, ppr):
        assert await _task_status(int(duty["id"])) == "PENDING"
    # The single-vaccine duty takes its own vaccine, in any language.
    recorded = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=batch_id,
        type="VACCINE",
        disease_target=TELUGU_PPR,
        schedule_components=["PPR"],
        task_id=ppr["id"],
    )
    assert (recorded[0]["schedule_template_name"], recorded[0]["disease_target"]) == ("PPR", "PPR")
    assert recorded[0]["notes"] == f"Target as entered: {TELUGU_PPR}"


async def test_schedule_components_on_a_round_name_one_vaccine_or_a_combined_vial(
    client: httpx.AsyncClient,
) -> None:
    """ET and HS are two vaccines (hfu-09: recorded one at a time), so one
    record confirms one of them; the text and the template must agree with
    what it confirms."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await make_animal(client, owner, tag="ETHS-VAL")
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    cases: list[tuple[dict[str, object], str]] = [
        ({"schedule_components": [ET, HS]}, COMPONENTS_ONE_VACCINE),
        ({"schedule_components": [TT]}, COMPONENTS_UNKNOWN),
        ({"schedule_components": [HS], "disease_target": "ET"}, COMPONENTS_TARGET),
        ({"schedule_components": [HS], "disease_target": "ET + HS"}, COMPONENTS_TARGET),
        ({"schedule_components": [HS], "schedule_template_name": ET}, COMPONENTS_TEMPLATE),
    ]
    for fields, expected in cases:
        response = await _round_record(client, owner, task_id, **fields)
        assert response.status_code == 422, (fields, response.text)
        assert response.json()["detail"] == expected, fields
    assert await _event_count(farm_id) == 0
    assert await _coverage(task_id) == set()
    assert await _task_status(task_id) == "PENDING"


async def test_an_et_tt_records_void_asks_et_alone_since_tetanus_is_triggered(
    client: httpx.AsyncClient,
) -> None:
    """Before health-07 a void of an 'ET + TT' record asked both ET and TT,
    and its round took one combined vial confirmed as both. Since health-07
    tetanus is TRIGGERED (register H07-TIERS: after a wound, surgery or a
    hard kidding): the catch-up asks ET alone, schedule_components naming TT
    is refused as a vaccine the duty does not ask, and the record confirmed
    as ET is the round's ET dose. Her tetanus reads "not needed"."""
    owner = await owner_with_farm(client)
    goat = await adult(client, owner, "ETTT-ROUND")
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
    assert catch_up_sets(body) == [([ET], [], [goat])]
    task_id = json_int(body["catch_up_task_id"])
    refused = await _round_record(
        client, owner, task_id, disease_target="-", schedule_components=[TT, ET]
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == COMPONENTS_UNKNOWN
    recorded = await _round_record(
        client, owner, task_id, disease_target="-", schedule_components=[ET]
    )
    assert recorded.status_code == 201, recorded.text
    event = recorded.json()[0]
    assert (event["schedule_template_name"], event["disease_target"]) == (ET, ET)
    assert await _coverage(task_id) == {(goat, ET)}
    assert await _task_status(task_id) == "DONE"
    schedule = await get_schedule(client, owner, goat)
    assert row_by_name(schedule, ET)["last_done"] == iso(today())
    assert row_by_name(schedule, TT)["status"] == "NOT_APPLICABLE"


async def test_a_suspicion_keeps_the_entered_text_on_the_restriction(
    client: httpx.AsyncClient,
) -> None:
    """The record carries the duty's canonical target, but a movement
    restriction placed with it names the suspicion in the words entered."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=1)
    await seed_quarantine_drench(detail["batch"]["id"])  # quarantine-v2 (R11)
    ppr = await _batch_duty(detail, "PPR")
    events = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=detail["batch"]["id"],
        type="VACCINE",
        disease_target=TELUGU_PPR,
        suspected_scheduled_disease=True,
        task_id=ppr["id"],
    )
    assert events[0]["disease_target"] == "PPR"
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, int(events[0]["animal_id"]))
        assert animal is not None and animal.suspected_disease == TELUGU_PPR
        placed = (
            await db.execute(
                select(MovementRestrictionAction.disease_target).where(
                    MovementRestrictionAction.animal_id == animal.id
                )
            )
        ).scalar_one()
        assert placed == TELUGU_PPR


# ---------------------------------------------------------------------------
# Round-1 repair: the docs say, duty by duty, what a combined duty's record
# counts for and what follows when only one of its vaccines was given.
# Two rules judge a combined ET + Tetanus duty. combined_product_components
# is what its dose must name or confirm to close it: ET and TT, for the
# day-20 and the pre-kidding duties alike. record_programme_names
# (programmes_given_by_task) is what the record counts for: ET and TT for the
# day-20 dose, the pre-kidding course only for a pre-kidding dose (vet
# sign-off Q4), while the two-week ET check (dose_gives_et) reads both as an
# ET dose. docs/field-workflows.md, docs/domain.md and Q4 of
# docs/clinical-signoff.md state them per duty. Each test runs the behaviour
# a doc sentence describes, then reads that sentence, so the docs and the
# code change together: the vet's answer to Q4 (hfu-08) fails here until the
# docs say it.
# ---------------------------------------------------------------------------
TELUGU_ET_TT = "చిటుకు రోగం + ధనుర్వాతం"
TELUGU_TT = "ధనుర్వాతం"
TARGET_NOT_THE_TASK = "Disease target does not match the linked task"
NOT_SKIPPABLE = "Quarantine protocol duties cannot be skipped; complete the required workflow"
RELEASE_WAITS = "All recorded quarantine prerequisite tasks must be completed first"
# quarantine-v2 re-baseline: the day-20 ET + Tetanus duty became the day-4
# ET + TT dose 1 (and the day-25 booster).
DAY_20_TITLE = (
    "[Batch #4] Day 4: ET + TT dose 1, 2 ml under the skin of the neck, in the same handling "
    "as the drench"
)
PRE_KIDDING_TITLES = (
    "Pre-kidding ET+TT vaccine: OSM-9",
    "Pre-kidding ET+TT vaccine booster: OSM-9",
)
VACCINE_SECTION = "## Kids' vaccinations and parasite checks"
PREGNANT_DOE_SECTION = "## A pregnant doe in quarantine"
FIELD_GUIDE_ITEM = (
    "- **The quarantine ET + TT steps and the pre-kidding ET + TT duties are one dose of both "
    "vaccines.**"
)
ONE_VACCINE_ITEM = "- **Only one of the two vaccines was given**"
PREGNANT_DOE_ITEM = "- **Recording her batch ET + TT or pre-kidding dose**"
TWO_WEEK_CHECK_ITEM = "- **A second ET dose within two weeks is not saved**"
DOMAIN_ITEM = "- **Combined vaccines and disease targets the app cannot read** (health-06)."


def _doc_item(page: str, heading: str, opening: str) -> str:
    """The one top-level list item of ``heading`` in docs/``page`` that starts
    with ``opening``, whitespace squashed (the docs wrap at about 90 columns)."""
    section = _section(REPO_ROOT / "docs" / page, heading)
    items = [" ".join(part.split()) for part in re.split(r"(?m)^(?=- )", section)]
    found = [item for item in items if item.startswith(opening)]
    assert len(found) == 1, (page, opening, len(found))
    return found[0]


def _field_guide_item() -> str:
    return _doc_item("field-workflows.md", VACCINE_SECTION, FIELD_GUIDE_ITEM)


def _one_vaccine_item() -> str:
    return _doc_item("field-workflows.md", VACCINE_SECTION, ONE_VACCINE_ITEM)


def _domain_item() -> str:
    return _doc_item("domain.md", "## Duties & verification", DOMAIN_ITEM)


def _sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?])\s+(?=[A-Z\"(])", text)


def _event_type_label(code: str) -> str:
    """The health form's English name of an event type (the first, English,
    ``eventType`` map of frontend/src/lib/enum-labels.ts)."""
    source = (REPO_ROOT / "frontend" / "src" / "lib" / "enum-labels.ts").read_text(encoding="utf-8")
    block = re.search(r"\beventType: \{(.*?)\}", source, re.S)
    assert block is not None
    label = re.search(rf"\b{code}: \"([^\"]+)\"", block.group(1))
    assert label is not None, code
    return label.group(1)


def _et_booster_days() -> int:
    """Days from a lone ET dose to its booster: the seeded ET template's
    booster interval, as the schedule and the booster rounds count it."""
    weeks = {name: weeks for name, _age, weeks, _repeat, _note in VACCINE_TEMPLATES}[ET]
    assert weeks is not None
    return _booster_interval(float(weeks)).days


async def test_the_field_guide_says_where_each_combined_dose_shows(
    client: httpx.AsyncClient,
) -> None:
    """health-06 round 1 (tester): the field guide said that with both ticks
    'the goat's schedule shows both ET and Tetanus given' after the day-20
    AND the pre-kidding dose. Before hfu-08 only the day-20 dose did: a
    pre-kidding dose counted for her pre-kidding course only. hfu-08
    (register Q4: the pre-kidding dose counts as ET and TT everywhere) makes
    both true, so the schedule shows ET and Tetanus given after either
    dose, and the two-week ET check reads it as an ET dose. Both are
    recorded as the health form sends them: both ticked, the target typed in
    Telugu."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    day_20 = await _batch_duty(detail, "ET + TT dose 1")
    events = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=detail["batch"]["id"],
        type="VACCINE",
        disease_target=TELUGU_ET_TT,
        schedule_components=[ET, TT],
        task_id=day_20["id"],
    )
    assert await _task_status(int(day_20["id"])) == "DONE"
    for event in events:
        schedule = await get_schedule(client, owner, int(event["animal_id"]))
        for name in (ET, TT):
            assert row_by_name(schedule, name)["last_done"] == iso(today()), name
    doe, duty = await _pre_kidding_duty(client, owner, "PK-DOC")
    before = await get_schedule(client, owner, doe)
    (dose,) = await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=TELUGU_ET_TT,
        schedule_components=[ET, TT],
        task_id=duty,
    )
    assert dose["schedule_template_name"] == PRE_KIDDING
    assert await _task_status(duty) == "DONE"
    after = await get_schedule(client, owner, doe)
    for name in (ET, TT):
        assert row_by_name(before, name)["last_done"] is None, name
        # hfu-08: her yearly ET and Tetanus rows show the pre-kidding dose.
        assert row_by_name(after, name)["last_done"] == iso(today()), name
    # The course itself still has no row of its own.
    assert PRE_KIDDING not in {row["template_name"] for row in after["rows"]}
    profile = await client.get(f"/api/animals/{doe}", headers=owner)
    assert profile.status_code == 200, profile.text
    assert dose["id"] in {event["id"] for event in profile.json()["health_events"]}
    # Recording it again without the duty is held by the two-week ET check.
    again = await post_event(
        client, owner, scope="animal", animal_id=doe, type="VACCINE", disease_target="ET + TT"
    )
    assert again.status_code == 409, again.text
    assert again.json()["reason"] == "ET_REPEAT"

    item = _field_guide_item()
    for phrase in (
        "After a quarantine ET + TT dose the goat's schedule shows both ET and Tetanus given.",
        "A pre-kidding dose (the first dose or the booster) closes its duty",
        "and her schedule shows it as ET and Tetanus given: it is her yearly ET and Tetanus "
        "dose ([Clinical sign-off](clinical-signoff.md) Q4)",
        "It is an ET dose for the two-week check too",
        '("A second ET dose within two weeks is not saved", under [A pregnant doe in '
        "quarantine](#a-pregnant-doe-in-quarantine)).",
    ):
        assert phrase in item, phrase
    # hfu-08: the old wording (the course only, her rows unchanged) is gone.
    assert "it counts only for her pre-kidding course" not in item
    assert "her yearly ET and Tetanus rows do not change" not in item
    # The point the guide quotes is real, and the pregnant doe's section
    # points back here (both duties are for adults, in the vaccine section).
    assert _doc_item("field-workflows.md", PREGNANT_DOE_SECTION, TWO_WEEK_CHECK_ITEM)
    cross = _doc_item("field-workflows.md", PREGNANT_DOE_SECTION, PREGNANT_DOE_ITEM)
    for phrase in (
        '"The quarantine ET + TT steps and the pre-kidding ET + TT duties are one dose of both '
        'vaccines"',
        '"Only one of the two vaccines was given"',
        "[Kids' vaccinations and parasite checks](#kids-vaccinations-and-parasite-checks)",
    ):
        assert phrase in cross, phrase


async def test_the_field_guide_says_which_typed_targets_the_ticks_take(
    client: httpx.AsyncClient,
) -> None:
    """With both ticks, a target with no English letter or 0-9 digit is left
    to the duty; one with any is read as written and must name both vaccines
    (target_is_blank is a token rule, not a language rule)."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    day_20 = await _batch_duty(detail, "ET + TT dose 1")
    batch: dict[str, object] = {
        "scope": "batch",
        "purchase_batch_id": detail["batch"]["id"],
        "type": "VACCINE",
        "schedule_components": [ET, TT],
        "task_id": day_20["id"],
    }
    for mixed in ("చిటుకు రోగం 2 ml", "చిటుకు రోగం (ET)"):
        refused = await post_event(client, owner, **batch, disease_target=mixed)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == TARGET_NOT_THE_TASK
    assert await _task_status(int(day_20["id"])) == "PENDING"
    readable = await record_event(client, owner, **batch, disease_target="ET + TT 1 ml")
    assert {event["disease_target"] for event in readable} == {"ET + TT 1 ml"}
    doe, duty = await _pre_kidding_duty(client, owner, "PK-TYPED")
    (dose,) = await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=TELUGU_ET_TT,
        schedule_components=[ET, TT],
        task_id=duty,
    )
    assert dose["disease_target"] == ET_TT_TARGET
    assert dose["notes"] == f"Target as entered: {TELUGU_ET_TT}"

    item = _field_guide_item()
    assert "may be left empty or written in Telugu letters only" in item
    assert (
        "A disease target with an English letter or a 0-9 digit in it is read as written: it "
        "must name both ET and TT (for example ET + TT), or the app refuses the record."
    ) in item
    assert "may be typed in Telugu or left empty" not in item


@pytest.mark.parametrize("target", ["చిటుకు రోగం (ET)", "చిటుకు రోగం 2 ml", "ET + ధనుర్వాతం"])
async def test_a_readable_target_on_a_pre_kidding_duty_must_name_both_even_with_its_ticks(
    client: httpx.AsyncClient, target: str
) -> None:
    """The field guide's 'an English letter or a 0-9 digit ... must name both'
    on the pre-kidding duty (the day-20 duty:
    test_a_partly_readable_target_never_closes_a_combined_duty): a target the
    server can read is read as written even with both ticks."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    doe, duty = await _pre_kidding_duty(client, owner, "PK-MIX")
    refused = await post_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=target,
        schedule_components=[ET, TT],
        task_id=duty,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == TARGET_NOT_THE_TASK
    assert await _task_status(duty) == "PENDING"
    assert await _event_count(farm_id) == 0


async def test_the_field_guide_says_how_to_record_one_vaccine_of_a_combined_duty(
    client: httpx.AsyncClient,
) -> None:
    """Only one vaccine of a combined duty given: the guide and the form's
    message say to ask the vet, then record it without the duty with that
    vaccine chosen as its schedule template. Without the template a record
    typed in Telugu, or left empty (unlinking empties the duty's prefill),
    counts for no programme (record_programme_names) and the two-week ET
    check cannot see it; with it, the ET row shows the dose and a second ET
    dose is held (health-fu-03). A target naming both counts for both."""
    owner = await owner_with_farm(client)
    born = iso(today() - timedelta(days=800))
    goats = {
        tag: int(
            (
                await make_animal(
                    client, owner, tag=tag, date_of_birth=born, weight_kg=26.0, weight_date=born
                )
            )["id"]
        )
        for tag in ("ONE-TYPED", "ONE-EMPTY", "ONE-CHOSEN", "ONE-BOTH")
    }
    await record_event(
        client, owner, animal_id=goats["ONE-TYPED"], type="VACCINE", disease_target=TELUGU_ET
    )
    await record_event(client, owner, animal_id=goats["ONE-EMPTY"], type="VACCINE")
    await record_event(
        client,
        owner,
        animal_id=goats["ONE-CHOSEN"],
        type="VACCINE",
        disease_target=TELUGU_ET,
        schedule_template_name=ET,
    )
    await record_event(
        client,
        owner,
        animal_id=goats["ONE-BOTH"],
        type="VACCINE",
        disease_target="ET + TT",
        schedule_template_name=ET,
    )
    typed = await get_schedule(client, owner, goats["ONE-TYPED"])
    assert row_by_name(typed, ET)["last_done"] is None
    empty = await get_schedule(client, owner, goats["ONE-EMPTY"])
    for name in (ET, TT):
        assert row_by_name(empty, name)["last_done"] is None, name
    # The two-week check cannot see the empty record either.
    unseen = await post_event(
        client, owner, animal_id=goats["ONE-EMPTY"], type="VACCINE", disease_target="ET"
    )
    assert unseen.status_code == 201, unseen.text
    chosen = await get_schedule(client, owner, goats["ONE-CHOSEN"])
    assert row_by_name(chosen, ET)["last_done"] == iso(today())
    held = await post_event(
        client, owner, animal_id=goats["ONE-CHOSEN"], type="VACCINE", disease_target="ET"
    )
    assert held.status_code == 409, held.text
    assert held.json()["reason"] == "ET_REPEAT"
    both = await get_schedule(client, owner, goats["ONE-BOTH"])
    for name in (ET, TT):
        assert row_by_name(both, name)["last_done"] == iso(today()), name

    item = _one_vaccine_item()
    for phrase in (
        "A pre-kidding duty cannot record one vaccine: ask the vet first.",
        f'Then unlink the duty (choose "{_english("common.none")}" in '
        f'"{_english("health.form.linkedDutyLabel")}") and record the vaccine given on its own.',
        "Unlinking empties the type and the disease target the duty filled in: choose the type "
        f'"{_event_type_label("VACCINE")}" again.',
        f'Under "{_english("health.form.advancedTitle")}", choose that vaccine in '
        f'"{_english("health.form.templateLabel")}": "{ET}" or "{TT}", never "{PRE_KIDDING}".',
        "Leave the disease target empty or write only that vaccine: a target naming both "
        "counts for both.",
        "Without the template, a record whose disease target is empty or typed in Telugu may "
        "count for no vaccine on the goat's schedule, and the two-week check cannot see it.",
    ):
        assert phrase in item, phrase
    combined = _field_guide_item()
    for phrase in (
        f'"{_english("health.form.componentsLabel")}"',
        '("' + _english("health.log.targetAsEntered").replace("{text}", "…") + '")',
    ):
        assert phrase in combined, phrase


async def test_a_tetanus_dose_recorded_as_the_pre_kidding_course_reads_as_et(
    client: httpx.AsyncClient,
) -> None:
    """Critique (must-fix 3): the template list offers 'ET + TT pre-kidding'
    beside ET and TT. A tetanus-only dose recorded under the course's name
    counts as an ET dose too (since hfu-08 the course is an ET and a TT dose
    everywhere, register Q4): her ET row shows an ET dose she never had, and
    the two-week check then holds a real ET dose as a second one; recorded as
    Tetanus (TT) it counts for Tetanus only. So the guide names the two
    choices and never the course."""
    owner = await owner_with_farm(client)
    doe, duty = await _pre_kidding_duty(client, owner, "PK-TTC")
    (course,) = await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=TELUGU_TT,
        schedule_template_name=PRE_KIDDING,
    )
    assert course["schedule_template_name"] == PRE_KIDDING
    assert dose_gives_et(
        template_name=PRE_KIDDING,
        schedule_template_name=PRE_KIDDING,
        product_name=None,
        disease_target=TELUGU_TT,
    )
    schedule = await get_schedule(client, owner, doe)
    for name in (ET, TT):
        assert row_by_name(schedule, name)["last_done"] == iso(today()), name
    real_et = await post_event(
        client, owner, scope="animal", animal_id=doe, type="VACCINE", disease_target="ET"
    )
    assert real_et.status_code == 409, real_et.text
    assert real_et.json()["reason"] == "ET_REPEAT"
    await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=TELUGU_TT,
        schedule_template_name=TT,
    )
    schedule = await get_schedule(client, owner, doe)
    assert row_by_name(schedule, TT)["last_done"] == iso(today())
    assert await _task_status(duty) == "PENDING"

    item = _one_vaccine_item()
    assert (
        "That name records both vaccines: a tetanus dose recorded under it counts as an ET dose "
        "for the two-week check and on her ET row, though she had no ET."
    ) in item


async def test_the_field_guide_says_a_one_vaccine_quarantine_dose_closes_the_step(
    client: httpx.AsyncClient,
) -> None:
    """quarantine-v2 re-baseline (H06-PARTIAL, R24): only ET was given on the
    batch's day-4 ET + TT step. Recorded through the step with ET alone
    ticked, the record is linked to ET, the step closes, and the goats are
    listed the next day on a tetanus follow-up; the guide says so. A
    pre-kidding duty still has no partial close."""
    owner = await owner_with_farm(client)
    detail = await _backdated_batch_with_tasks(client, owner, days=50, count=2)
    batch_id = detail["batch"]["id"]
    dose_1 = await _batch_duty(detail, "ET + TT dose 1")
    events = await record_event(
        client,
        owner,
        scope="batch",
        purchase_batch_id=batch_id,
        type="VACCINE",
        disease_target=TELUGU_ET,
        schedule_components=[ET],
        task_id=dose_1["id"],
    )
    assert {event["schedule_template_name"] for event in events} == {ET}
    assert await _task_status(int(dose_1["id"])) == "DONE"
    for event in events:
        schedule = await get_schedule(client, owner, int(event["animal_id"]))
        assert row_by_name(schedule, ET)["last_done"] == iso(today())
        assert row_by_name(schedule, TT)["last_done"] is None
    async with get_sessionmaker()() as db:
        follow_ups = list(
            (
                await db.execute(
                    select(Task).where(
                        Task.purchase_batch_id == batch_id,
                        Task.title_key == "quarantine_tt_follow_up",
                        Task.status == "PENDING",
                    )
                )
            ).scalars()
        )
    assert len(follow_ups) == 1
    assert sorted(follow_ups[0].title_args["animal_ids"]) == sorted(
        int(event["animal_id"]) for event in events
    )

    item = _one_vaccine_item()
    for phrase in (
        "On a quarantine ET + TT step, untick the vaccine that was not given and save: the step "
        "closes for the vaccine given, and the next day the board lists the same goats on a "
        'follow-up for the other ("Tetanus (TT) follow-up in quarantine" or "ET follow-up in '
        'quarantine").',
        "A tetanus follow-up still open at the release is closed by it: her next ET dose is "
        "given as ET + TT.",
        "What follows on the pre-kidding duty: it stays open, and closes only with a dose of "
        "both vaccines recorded through it, if the vet orders one (within two weeks of the "
        f'first ET dose, tick "{_english("health.form.etRepeatAck")}").',
        "Never close a duty by ticking both vaccines for a dose that gave only one: the record "
        "would say both were given that day, and each goat's schedule would show a vaccine "
        "that was not (after two weeks the app saves it without asking).",
    ):
        assert phrase in item, phrase
    domain = _domain_item()
    assert (
        "A pre-kidding duty has no partial close: a dose of one vaccine is recorded without the "
        "duty, with that vaccine as its schedule template, and the duty stays open."
    ) in domain
    assert "A quarantine ET + TT step takes a record of one of its two vaccines" in domain


async def test_the_field_guide_says_what_a_single_et_dose_does_on_a_pre_kidding_duty(
    client: httpx.AsyncClient,
) -> None:
    """Critique (must-fix 2): only ET was given for her pre-kidding duty and
    recorded as the guide says (ET chosen). It counts for her yearly ET row,
    not her course: as her only recorded ET dose it asks for a booster 28
    days later, before kidding, and her duty stays on the board. Q4 of the
    sign-off sheet says so for the vet.

    hfu-08 re-baseline (register Q4: no vaccine from EKD-14 to kidding +
    14): the monthly ET booster round's rule (young_stock._booster_due)
    leaves her out while she is in her vaccine quiet period, so the round of
    her booster's month does not list her; before, it took her. The first
    round from 14 days after her kidding whose window holds her booster
    date (still inside its catch-up window) lists her.

    herd-round-deferrals-and-spacing re-baseline (R13): the booster rule no
    longer reads her quiet period (in_vaccine_quiet_period is gone): the
    round of her booster's month lists her, and the one deferral rule writes
    her QUIET_PERIOD row there, owed at the first session after kidding + 14.
    The round from 14 days after her kidding lists her as before."""
    owner = await owner_with_farm(client)
    doe, duty = await _pre_kidding_duty(client, owner, "PK-ONE")
    (dose,) = await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=TELUGU_ET,
        schedule_template_name=ET,
    )
    assert dose["schedule_template_name"] == ET
    days = _et_booster_days()
    booster = today() + timedelta(days=days)
    schedule = await get_schedule(client, owner, doe)
    et_row = row_by_name(schedule, ET)
    assert (et_row["last_done"], et_row["booster_due"], et_row["next_due"]) == (
        iso(today()),
        iso(booster),
        iso(booster),
    )
    assert et_row["status"] == "DONE"
    assert row_by_name(schedule, TT)["last_done"] is None
    anchor = month_anchor(booster - timedelta(days=COHORT_LEAD_DAYS))
    if anchor + timedelta(days=COHORT_LEAD_DAYS) < booster:
        anchor = add_months(anchor, 1)
    async with get_sessionmaker()() as db:
        kidding = (
            await db.execute(
                select(BreedingRecord.expected_kidding_date).where(BreedingRecord.doe_id == doe)
            )
        ).scalar_one()
        course = await with_early_courses(db, int(owner["X-Farm-Id"]), await load_course(db))
        programme = next(item for item in course if item.name == ET)
        listed = (
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.id == doe, _booster_due(programme, anchor, anchor)
                    )
                )
            )
            .scalars()
            .all()
        )
    assert kidding is not None
    assert kidding - timedelta(days=40) <= booster < kidding
    assert listed == [doe]
    # Kidded on her expected date (rolled back below): the first booster
    # round from the 14th day after it whose window holds her booster date
    # lists her (the round of that day's month, or the next month's when her
    # booster date is past this month's 1st plus the lead; hfu-08
    # verification round 1: derived from the booster date, so the test holds
    # on any business day).
    after = kidding + timedelta(days=POSTPARTUM_VACCINE_DELAY_DAYS)
    after_anchor = month_anchor(after)
    if after_anchor + timedelta(days=COHORT_LEAD_DAYS) < booster:
        after_anchor = add_months(after_anchor, 1)
    async with get_sessionmaker()() as db:
        record = (
            await db.execute(select(BreedingRecord).where(BreedingRecord.doe_id == doe))
        ).scalar_one()
        db.add(
            KiddingRecord(
                farm_id=record.farm_id, doe_id=doe, date=kidding, breeding_record_id=record.id
            )
        )
        await db.flush()
        listed_after = (
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.id == doe,
                        _booster_due(programme, after_anchor, max(after_anchor, after)),
                    )
                )
            )
            .scalars()
            .all()
        )
        await db.rollback()
    assert listed_after == [doe]
    assert await _task_status(duty) == "PENDING"
    second = await post_event(
        client, owner, scope="animal", animal_id=doe, type="VACCINE", disease_target="ET"
    )
    assert second.status_code == 409, second.text
    assert second.json()["reason"] == "ET_REPEAT"
    # A tetanus dose recorded the same way (Tetanus (TT) chosen) shows on its row.
    await record_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target=TELUGU_TT,
        schedule_template_name=TT,
    )
    schedule = await get_schedule(client, owner, doe)
    assert row_by_name(schedule, TT)["last_done"] == iso(today())
    assert row_by_name(schedule, ET)["booster_due"] == iso(booster)
    assert await _task_status(duty) == "PENDING"
    skipped = await client.post(
        f"/api/tasks/{duty}/skip",
        json={"reason": "Only ET was given; the vet said so"},
        headers=owner,
    )
    assert skipped.status_code == 200, skipped.text

    item = _one_vaccine_item()
    for phrase in (
        "On a pre-kidding duty, an ET dose recorded this way counts for the doe's yearly ET "
        "row, not for her pre-kidding course:",
        # herd-round-deferrals-and-spacing re-baseline (R13): the round lists
        # her, and the deferral rule leaves her out for her quiet period.
        f"if it is her only recorded ET dose, that row then asks for an ET booster {days} days "
        "later, close to kidding, and the monthly ET booster round lists her for it; inside "
        "her quiet period (14 days either side of kidding) the app leaves her out and her dose "
        "is owed: the next 1st or 15th after it lists her on an owed-dose round, unless one of "
        "her own duties asks for it ([Clinical sign-off](clinical-signoff.md) Q4).",
        "The two-week check still holds a second ET dose.",
        "A tetanus dose counts for her yearly Tetanus row.",
        "Her pre-kidding duty stays on the board, as it too closes only with both vaccines: "
        "skip it with the vet's reason when the vet says so.",
    ):
        assert phrase in item, phrase
    q4 = decision_fields("Q4")["Current behaviour"]
    for phrase in (
        "An ET-only dose given in place of her pre-kidding ET + TT cannot be recorded through "
        "her pre-kidding duty, which closes only with both vaccines (health-06).",
        f"if it is her only recorded ET dose, her ET row asks for a booster {days} days later, "
        "close to kidding, and the monthly ET booster round lists her for it; inside her quiet "
        "period the one deferral rule leaves her out and her booster is owed at the first 1st "
        "or 15th from 14 days after kidding (unless one of her own duties asks for it), while "
        "her pre-kidding duty stays on the board.",
    ):
        assert phrase in q4, phrase


async def test_domain_md_says_what_each_combined_duty_counts_for(
    client: httpx.AsyncClient,
) -> None:
    """docs/domain.md names the rules and states each as the code runs it:
    both combined duties ask for ET and TT; the day-20 dose counts for ET and
    TT, a pre-kidding dose (first or booster) for its course and, since
    hfu-08, for ET and TT too (Q4), and the two-week ET check reads it as ET; an
    empty target, not an unreadable one, keeps a round's first vaccine, and
    an unreadable one is stored as the vaccine chosen for it;
    schedule_components takes the two vaccines, never the course's name, and
    never ET and HS together."""
    for title in (DAY_20_TITLE, *PRE_KIDDING_TITLES):
        assert combined_product_components(title, "VACCINE") == (ET, TT), title
    assert set(programmes_given_by_task(DAY_20_TITLE, "VACCINE")) == {ET, TT}
    for title in PRE_KIDDING_TITLES:
        # hfu-08 (register Q4): the course, ET and TT.
        assert set(programmes_given_by_task(title, "VACCINE")) == {PRE_KIDDING, ET, TT}, title
    # The course the pre-kidding dose counts for has no row on the schedule.
    course_programme = next(item for item in SEEDED_PROGRAMMES if item.name == PRE_KIDDING)
    assert not is_schedule_programme(course_programme)
    assert dose_gives_et(
        template_name=PRE_KIDDING,
        schedule_template_name=PRE_KIDDING,
        product_name=None,
        disease_target=ET_TT_TARGET,
    )

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await make_animal(client, owner, tag="DOC-ETHS")
    task_id = await _seed_herd_round_task(owner, ET_HS_ROUND)
    both = await _round_record(client, owner, task_id, schedule_components=[ET, HS])
    assert both.status_code == 422, both.text
    assert both.json()["detail"] == COMPONENTS_ONE_VACCINE
    dash = await _round_record(client, owner, task_id, disease_target="-")
    assert dash.status_code == 422, dash.text
    assert dash.json()["detail"] == ROUND_TARGET_UNREADABLE
    empty = await _round_record(client, owner, task_id, disease_target="")
    assert empty.status_code == 201, empty.text
    assert empty.json()[0]["schedule_template_name"] == ET
    assert await _coverage(task_id) == {(goat["id"], ET)}
    chosen = await _round_record(
        client, owner, task_id, disease_target="-", schedule_template_name=HS
    )
    assert chosen.status_code == 201, chosen.text
    assert (chosen.json()[0]["disease_target"], chosen.json()[0]["notes"]) == (
        HS,
        "Target as entered: -",
    )
    doe, duty = await _pre_kidding_duty(client, owner, "PK-NAME")
    recorded = await _event_count(farm_id)
    course = await post_event(
        client,
        owner,
        scope="animal",
        animal_id=doe,
        type="VACCINE",
        disease_target="ET + TT pre-kidding",
        schedule_components=[PRE_KIDDING],
        task_id=duty,
    )
    assert course.status_code == 422, course.text
    assert course.json()["detail"] == COMPONENTS_UNKNOWN
    assert await _task_status(duty) == "PENDING"
    assert await _event_count(farm_id) == recorded

    item = _domain_item()
    for phrase in (
        "Which programmes that dose counts for is `record_programme_names` "
        "(`programmes_given_by_task`), not the vaccines the duty asks for "
        "(`combined_product_components`)",
        "a quarantine ET + TT dose, linked to ET, shows ET and Tetanus given on the goat's "
        "schedule; a "
        "pre-kidding dose, linked to the pre-kidding course, counts for that course and, "
        "since hfu-08, for ET and Tetanus too (Q4: one vial of both, and her yearly ET and "
        "Tetanus dose), so her ET and Tetanus rows show it given, and the ET repeat guard "
        "(`dose_gives_et`) reads it as an ET dose.",
        "a target the app can read must name both, confirmed or not.",
        "(an empty target keeps its old meaning there: the round's first vaccine)",
        "on a round, its one vaccine or the one confirmed or chosen for it, or both halves of "
        "a confirmed combined ET + Tetanus vial",
        "(on a pre-kidding duty too: Enterotoxaemia (ET) and Tetanus (TT), never the course "
        "name 'ET + TT pre-kidding')",
        "It never confirms ET and HS in one record",
        "An API record whose target text names both ('ET + HS') still covers both in the "
        "round and on the schedule, as before health-06",
    ):
        assert phrase in item, phrase
    for stale in (
        "so every reader counts it as given",
        "ET and HS stay two records",
        "a blank target keeps its old meaning",
        "the confirmed vaccine on a round)",
    ):
        assert stale not in item, stale
