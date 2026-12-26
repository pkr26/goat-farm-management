"""herd-round-deferrals-and-spacing: 'Not fit today', its void and the vet's
review, the exclusion kinds and the new routes' tenancy.

* S-FITNESS-ROUTE: POST /api/health/fitness-marks stores the crew's mark;
  FEVER needs 40.0 °C or more and 40.0 °C needs FEVER (422, byte-pinned);
  a killed vaccine waits only for a fever or illness; a replay writes
  nothing more; a goat the round does not list is stale (409); a worm
  check takes no mark (422); a task-less mark is stored with the goat; a
  FEEDER may not mark (403).
* S-FITNESS-VOID: the recorder voids on the mark's day, the owner any day;
  a second void is 409; another farm's mark answers like an unknown one.
* S-VET-REVIEW: a second failure since her last dose gives the vet one
  vaccine_fitness_vet_review duty for her, whose treatment link opens a
  deworming record for an eyelid, bottle-jaw or thin mark.
* X-EXCLUSION-KINDS: a round's exclusion stores its kind (OTHER by
  default); 'No dose owed' is the owner's; a worm check, an addition and a
  client's LEFT_THE_HERD take no kind; a replay with another kind is stale.
* X-TENANCY: another farm's duty, goat or mark answers byte-equal to an
  unknown id, and the deferral check says it does not apply.

These run on the farm's real business date (the routes record nothing in the
future), the herd rounds declared that day.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import httpx

from app.db import get_sessionmaker
from app.models import Farm, Task, VaccineFitnessMark
from app.schemas.health import (
    EXCLUSION_KIND_ADDITION_DETAIL,
    EXCLUSION_KIND_VACCINE_ONLY_DETAIL,
    EXCLUSION_NO_DOSE_OWED_OWNER_DETAIL,
    FITNESS_FEVER_TEMPERATURE_DETAIL,
    FITNESS_MARK_ALREADY_VOIDED_DETAIL,
    FITNESS_TEMPERATURE_IS_FEVER_DETAIL,
)
from app.services.health import VACCINE_FITNESS_VET_REVIEW_KEY
from app.services.health_rounds import ensure_round_snapshot
from app.utils import today

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import animal, deferral_rows, exclusion_of, farm, marks_of
from .test_cadence import age_farm_creation
from .test_feeding_extended import worker_headers
from .test_hfu_02_release_rounds import herd_round
from .test_rbac import role_id
from .type_helpers import Headers, json_int

MARKS = "/api/health/fitness-marks"
CHECK = "/api/health/events/vaccine-deferral-check"
FMD_TITLE = "FMD vaccination round (test) — listed animals only"
PPR_TITLE = "PPR annual vaccination round (test) — listed animals only"
WORM_TITLE = "Deworming round (test) — worm check"


def farm_today() -> date:
    return today("Asia/Kolkata")


async def herd(
    client: httpx.AsyncClient, count: int = 2, *, other: bool = False
) -> tuple[Headers, int, list[int]]:
    if other:
        headers = await owner_with_farm(client, email="other-owner@farm.in", farm_name="Other farm")
        farm_id = int(headers["X-Farm-Id"])
        await age_farm_creation(farm_id, date(2024, 1, 1))
    else:
        headers, farm_id = await farm(client)
    prefix = "OTH" if other else "FIT"
    goats = [await animal(client, headers, f"{prefix}-{index}") for index in range(count)]
    return headers, farm_id, goats


async def worm_check(farm_id: int) -> int:
    """A PENDING worm check (a DEWORMING herd round) declared today."""
    day = farm_today()
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=WORM_TITLE,
            title_key="deworming_round",
            title_args={"year": day.year, "month": "January", "due_date": str(day)},
            due_date=day,
            category="DEWORMING",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=day)
        await db.commit()
        return task.id


async def assign(task_id: int, assigned_role_id: int) -> None:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        task.assigned_role_id = assigned_role_id
        await db.commit()


async def mark(
    client: httpx.AsyncClient, headers: Headers, key: str | None = None, **body: Any
) -> httpx.Response:
    extra = {"Idempotency-Key": key} if key is not None else {}
    return await client.post(MARKS, json=body, headers=headers | extra)


async def void(
    client: httpx.AsyncClient, headers: Headers, mark_id: int, reason: str = "Wrong goat"
) -> httpx.Response:
    return await client.post(
        f"{MARKS}/{mark_id}/void",
        json={"reason": reason},
        headers=headers | {"Idempotency-Key": f"void-{uuid4()}"},
    )


async def exclude(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_ids: list[int], **extra: Any
) -> httpx.Response:
    return await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={"animal_ids": animal_ids, "reason": "Vet: wait", **extra},
        headers=headers,
    )


# ---------------------------------------------------------------------------
# S-FITNESS-ROUTE
# ---------------------------------------------------------------------------
async def test_a_fever_needs_its_temperature_and_a_high_temperature_is_a_fever(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-FITNESS-ROUTE
    """
    headers, farm_id, goats = await herd(client)
    fmd = await herd_round(
        farm_id, title_key="fmd_vaccination_round", title=FMD_TITLE, snapshot_day=farm_today()
    )
    low = await mark(
        client, headers, task_id=fmd, animal_ids=goats[:1], signs=["FEVER"], temperature_c=39.5
    )
    assert low.status_code == 422, low.text
    assert FITNESS_FEVER_TEMPERATURE_DETAIL in low.text
    unticked = await mark(
        client, headers, task_id=fmd, animal_ids=goats[:1], signs=["ILL"], temperature_c=40.2
    )
    assert unticked.status_code == 422, unticked.text
    assert FITNESS_TEMPERATURE_IS_FEVER_DETAIL in unticked.text
    assert await marks_of(goats[0]) == []


async def test_bottle_jaw_on_an_fmd_round_is_stored_and_fmd_is_still_asked(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-FITNESS-MARK-STORED
    """
    headers, farm_id, goats = await herd(client)
    fmd = await herd_round(
        farm_id, title_key="fmd_vaccination_round", title=FMD_TITLE, snapshot_day=farm_today()
    )
    key = f"mark-{uuid4()}"
    first = await mark(
        client, headers, key, task_id=fmd, animal_ids=goats[:1], signs=["BOTTLE_JAW"]
    )
    assert first.status_code == 200, first.text
    body = first.json()
    # FMD is a killed vaccine: only a fever or illness keeps her off it.
    assert body["killed_vaccines_wait"] is False
    assert body["deferred"] == []
    assert await deferral_rows(fmd) == {}
    (stored,) = await marks_of(goats[0])
    assert (stored.task_id, stored.signs, stored.marked_on) == (fmd, ["BOTTLE_JAW"], farm_today())
    replay = await mark(
        client, headers, key, task_id=fmd, animal_ids=goats[:1], signs=["BOTTLE_JAW"]
    )
    assert replay.status_code == 200, replay.text
    assert len(await marks_of(goats[0])) == 1


async def test_a_fever_on_an_fmd_round_leaves_her_out_with_a_fitness_row(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-FITNESS-ROUTE
    """
    headers, farm_id, goats = await herd(client)
    fmd = await herd_round(
        farm_id, title_key="fmd_vaccination_round", title=FMD_TITLE, snapshot_day=farm_today()
    )
    marked = await mark(
        client, headers, task_id=fmd, animal_ids=goats[:1], signs=["FEVER"], temperature_c=40.3
    )
    assert marked.status_code == 200, marked.text
    assert marked.json()["killed_vaccines_wait"] is True
    rows = await deferral_rows(fmd)
    assert {key: row.reason for key, row in rows.items()} == {(goats[0], "FMD"): "FITNESS"}
    assert rows[(goats[0], "FMD")].give_from is not None
    # The round still asks the other goat, so it stays open.
    async with get_sessionmaker()() as db:
        task = await db.get(Task, fmd)
        assert task is not None and task.status == "PENDING"


async def test_a_goat_off_the_list_a_worm_check_and_a_feeder_are_refused(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-FITNESS-ROUTE
    """
    headers, farm_id, goats = await herd(client, count=3)
    fmd = await herd_round(
        farm_id, title_key="fmd_vaccination_round", title=FMD_TITLE, snapshot_day=farm_today()
    )
    excluded = await exclude(client, headers, fmd, goats[1:2])
    assert excluded.status_code == 200, excluded.text
    outsider = await animal(client, headers, "FIT-LATE")
    for animal_ids in (goats[1:2], [outsider]):
        stale = await mark(client, headers, task_id=fmd, animal_ids=animal_ids, signs=["ILL"])
        assert stale.status_code == 409, stale.text
    worm = await worm_check(farm_id)
    drench = await mark(client, headers, task_id=worm, animal_ids=goats[:1], signs=["ILL"])
    assert drench.status_code == 422, drench.text
    feeder = await worker_headers(client, headers, "FEEDER", f"feeder-{uuid4().hex[:8]}@farm.in")
    refused = await mark(client, feeder, animal_ids=goats[:1], signs=["ILL"])
    assert refused.status_code == 403, refused.text
    # A task-less mark from the one-animal form is stored with the goat.
    lone = await mark(client, headers, animal_ids=goats[2:], signs=["ILL"])
    assert lone.status_code == 200, lone.text
    (stored,) = await marks_of(goats[2])
    assert stored.task_id is None


# ---------------------------------------------------------------------------
# S-FITNESS-VOID
# ---------------------------------------------------------------------------
async def test_a_wrong_mark_is_voided_once_and_another_farms_mark_is_unknown(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-FITNESS-VOID
    """
    headers, _farm_id, goats = await herd(client)
    marked = await mark(client, headers, animal_ids=goats[:1], signs=["ILL"])
    assert marked.status_code == 200, marked.text
    mark_id = json_int(marked.json()["marks"][0]["id"])
    voided = await void(client, headers, mark_id)
    assert voided.status_code == 200, voided.text
    (stored,) = await marks_of(goats[0])
    assert stored.voided_at is not None and stored.void_reason == "Wrong goat"
    again = await void(client, headers, mark_id)
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == FITNESS_MARK_ALREADY_VOIDED_DETAIL
    other_headers, _other_farm, other_goats = await herd(client, other=True)
    other = await mark(client, other_headers, animal_ids=other_goats[:1], signs=["ILL"])
    other_id = json_int(other.json()["marks"][0]["id"])
    foreign = await void(client, headers, other_id)
    unknown = await void(client, headers, 2_000_000_000)
    assert foreign.status_code == unknown.status_code == 404
    assert foreign.json() == unknown.json()


# ---------------------------------------------------------------------------
# S-VET-REVIEW
# ---------------------------------------------------------------------------
async def test_a_second_failure_asks_the_vet_once_with_a_deworming_link(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-VET-REVIEW
    """
    headers, farm_id, goats = await herd(client)
    async with get_sessionmaker()() as db:
        owner_id = (await db.get(Farm, farm_id)).owner_id  # type: ignore[union-attr]
        db.add(
            VaccineFitnessMark(
                farm_id=farm_id,
                animal_id=goats[0],
                task_id=None,
                marked_on=farm_today() - timedelta(days=14),
                signs=["FAMACHA_4_5"],
                recorded_by_id=owner_id,
            )
        )
        await db.commit()
    ppr = await herd_round(
        farm_id, title_key="ppr_vaccination_round", title=PPR_TITLE, snapshot_day=farm_today()
    )
    second = await mark(client, headers, task_id=ppr, animal_ids=goats[:1], signs=["FAMACHA_4_5"])
    assert second.status_code == 200, second.text
    (review_id,) = second.json()["vet_review_task_ids"]
    async with get_sessionmaker()() as db:
        review = await db.get(Task, review_id)
        assert review is not None
        assert (review.title_key, review.category, review.animal_id) == (
            VACCINE_FITNESS_VET_REVIEW_KEY,
            "HEALTH_CHECK",
            goats[0],
        )
        assert review.purchase_batch_id is None
    tasks = await client.get("/api/tasks", headers=headers)
    assert tasks.status_code == 200, tasks.text
    listed = [
        task
        for bucket in ("today", "overdue", "upcoming")
        for task in tasks.json()[bucket]
        if task["id"] == review_id
    ]
    (card,) = listed
    assert "type=DEWORMING" in (card["treatment_record_url"] or "")
    assert f"animal_id={goats[0]}" in (card["treatment_record_url"] or "")
    # The same day again: no second review.
    third = await mark(client, headers, task_id=ppr, animal_ids=goats[:1], signs=["FAMACHA_4_5"])
    assert third.status_code == 200, third.text
    assert third.json()["vet_review_task_ids"] == []


# ---------------------------------------------------------------------------
# X-EXCLUSION-KINDS
# ---------------------------------------------------------------------------
async def test_a_rounds_exclusion_stores_its_kind_and_no_dose_owed_is_the_owners(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-X-EXCLUSION-KINDS
    """
    headers, farm_id, goats = await herd(client, count=4)
    fmd = await herd_round(
        farm_id, title_key="fmd_vaccination_round", title=FMD_TITLE, snapshot_day=farm_today()
    )
    plain = await exclude(client, headers, fmd, goats[:1])
    assert plain.status_code == 200, plain.text
    stored = await exclusion_of(fmd, goats[0])
    assert stored is not None and stored.exclusion_kind == "OTHER"
    # The vet (the round assigned to the vet's role) leaves one out as not
    # eligible, but may not say that no dose is owed: that is the owner's word.
    await assign(fmd, await role_id(client, headers, "VET"))
    manager = await worker_headers(client, headers, "VET", f"vet-{uuid4().hex[:8]}@farm.in")
    eligible = await exclude(client, manager, fmd, goats[1:2], exclusion_kind="NOT_ELIGIBLE")
    assert eligible.status_code == 200, eligible.text
    stored = await exclusion_of(fmd, goats[1])
    assert stored is not None and stored.exclusion_kind == "NOT_ELIGIBLE"
    refused = await exclude(client, manager, fmd, goats[2:3], exclusion_kind="NO_DOSE_OWED")
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == EXCLUSION_NO_DOSE_OWED_OWNER_DETAIL
    assert await exclusion_of(fmd, goats[2]) is None
    owner = await exclude(client, headers, fmd, goats[2:3], exclusion_kind="NO_DOSE_OWED")
    assert owner.status_code == 200, owner.text
    stored = await exclusion_of(fmd, goats[2])
    assert stored is not None and stored.exclusion_kind == "NO_DOSE_OWED"
    # A replay with another kind is stale; a client's LEFT_THE_HERD is refused.
    replay = await exclude(client, headers, fmd, goats[:1], exclusion_kind="NOT_ELIGIBLE")
    assert replay.status_code == 409, replay.text
    departed = await exclude(client, headers, fmd, goats[3:], exclusion_kind="LEFT_THE_HERD")
    assert departed.status_code == 422, departed.text
    # An addition takes no kind; a worm check takes only OTHER.
    late = await animal(client, headers, "FIT-ADDED")
    added = await client.post(
        f"/api/health/rounds/{fmd}/targets",
        json={"animal_ids": [late], "reason": "Bought", "exclusion_kind": "NOT_ELIGIBLE"},
        headers=headers,
    )
    assert added.status_code == 422, added.text
    assert EXCLUSION_KIND_ADDITION_DETAIL in added.text
    worm = await worm_check(farm_id)
    worm_kind = await exclude(client, headers, worm, goats[3:], exclusion_kind="NO_DOSE_OWED")
    assert worm_kind.status_code == 422, worm_kind.text
    assert worm_kind.json()["detail"] == EXCLUSION_KIND_VACCINE_ONLY_DETAIL
    progress = await client.get(f"/api/health/rounds/{fmd}", headers=headers)
    kinds = {
        target["animal_id"]: target.get("exclusion_kind") for target in progress.json()["targets"]
    }
    assert (kinds[goats[0]], kinds[goats[1]], kinds[goats[2]]) == (
        "OTHER",
        "NOT_ELIGIBLE",
        "NO_DOSE_OWED",
    )


# ---------------------------------------------------------------------------
# X-TENANCY
# ---------------------------------------------------------------------------
async def test_another_farms_duty_goat_and_mark_answer_like_unknown_ones(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-X-TENANCY
    """
    headers, _farm_id, goats = await herd(client)
    other_headers, other_farm, other_goats = await herd(client, other=True)
    other_round = await herd_round(
        other_farm, title_key="fmd_vaccination_round", title=FMD_TITLE, snapshot_day=farm_today()
    )
    foreign_task = await mark(
        client, headers, task_id=other_round, animal_ids=goats[:1], signs=["ILL"]
    )
    unknown_task = await mark(
        client, headers, task_id=2_000_000_000, animal_ids=goats[:1], signs=["ILL"]
    )
    assert foreign_task.status_code == unknown_task.status_code == 404
    assert foreign_task.json() == unknown_task.json()
    foreign_goat = await mark(client, headers, animal_ids=other_goats[:1], signs=["ILL"])
    unknown_goat = await mark(client, headers, animal_ids=[2_000_000_000], signs=["ILL"])
    assert foreign_goat.status_code == unknown_goat.status_code == 404
    assert foreign_goat.json() == unknown_goat.json()
    assert await marks_of(other_goats[0]) == []
    check = await client.post(
        CHECK,
        json={"animal_id": other_goats[0], "type": "VACCINE", "schedule_template_name": "FMD"},
        headers=headers,
    )
    assert check.status_code == 200, check.text
    assert check.json()["applies"] is False
    assert check.json()["deferrals"] == []
    own = await client.post(
        CHECK,
        json={"animal_id": other_goats[0], "type": "VACCINE", "schedule_template_name": "FMD"},
        headers=other_headers,
    )
    assert own.status_code == 200 and own.json()["applies"] is True
