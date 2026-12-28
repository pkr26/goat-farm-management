"""hfu-04 independent verification: the round panel and the pen review warn before a second dose.

These cases aim at what the implementer's tests do not pin:

- an oracle check over a real two-month cadence run (August left open, then
  September): for every open round, every target row and every pen-review
  row, ``also_asked_by`` names exactly the other open rounds still asking the
  animal for a component this round still asks, in the documented order, and
  again after a dose is recorded (the "left open past its month" case and the
  two-kids'-rounds-of-one-step case, not only the 3-month/herd overlap);
- coverage held by only one of the two rounds, a DONE other round, a later
  page of the panel, another farm's rounds (tenancy);
- the pen review in sets (health-05): every set's markers stay index-aligned
  with its animals, including a set where only some animals overlap;
- the quarantine-safe add control's neighbours: a released batch animal, an
  inactive batch animal, a deworming round, the replay without the flag, the
  exclusion route ignoring the flag;
- the start route's due-date fence at its boundary and in the farm's
  timezone;
- the ET + HS gap: its count really is "kids under 4 months" (a 5-month kid
  is on the list), and the Goat Pox round carries no gap (since health-07 the
  deworming round is gated at 2 months and names deworming as its gap).

Business dates are frozen in 2025 where doses are recorded through the API.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update

from app.api.health import QUARANTINE_ROUND_ADDITION_DETAIL
from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    PurchaseBatch,
    Task,
)
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import farm_tasks, freeze_business_date, make_animal, run_ensure
from .test_health_03_independent import new_farm, rounds_asking
from .test_health_03_round_overlaps import kid_with_open_april_et_booster
from .test_health_03_withdrawn_course_asks import course_round, herd_round
from .test_health_05_independent import _record, _round, _seed, _target
from .test_health_extended import make_animal as make_herd_animal
from .test_health_extended import make_batch
from .test_health_safety import _seed_herd_round_task
from .test_hfu_02_independent import declare_round
from .test_hfu_04_round_double_dose import (
    DECEMBER_15,
    asked,
    december_overlap,
    pen_review,
    round_rows,
)
from .test_young_stock_course import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    make_kid,
    record_round_component,
    seed_dose,
)
from .type_helpers import Headers, json_int

PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"
HS = "Haemorrhagic Septicaemia (HS)"
AUGUST_1 = date(2025, 8, 1)
SEPTEMBER_1 = date(2025, 9, 1)


def freeze_all(monkeypatch: pytest.MonkeyPatch, frozen: date) -> None:
    """The cadence, the panel, the pen review and the writers read one date."""
    freeze_business_date(monkeypatch, frozen)
    monkeypatch.setattr("app.api.health.today", lambda _timezone=None: frozen)


async def panel(
    client: httpx.AsyncClient, headers: Headers, task_id: int, **params: int
) -> dict[str, Any]:
    query = "&".join(f"{key}={value}" for key, value in params.items())
    read = await client.get(
        f"/api/health/rounds/{task_id}" + (f"?{query}" if query else ""), headers=headers
    )
    assert read.status_code == 200, read.text
    body: dict[str, Any] = read.json()
    return body


def asks_of(items: list[dict[str, Any]]) -> list[tuple[int, str]]:
    """The API's marker list, in the API's own order."""
    return [(int(item["task_id"]), str(item["component"])) for item in items]


async def oracle(
    farm_id: int, task_id: int, animal_id: int, components: list[str]
) -> list[tuple[int, str]]:
    """What the marker must say, computed independently from the rows.

    Empty when this round is closed or has excluded the animal; otherwise,
    for each component in the round's order that this round has not yet
    covered for the animal, every OTHER pending snapshotted round that lists
    it as a live target (not excluded, not covered), by due date then id.
    """
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        if task.status != "PENDING":
            return []
        if await db.get(HealthRoundExclusion, (task_id, animal_id)) is not None:
            return []
        covered = set(
            (
                await db.execute(
                    select(HealthRoundCoverage.component).where(
                        HealthRoundCoverage.task_id == task_id,
                        HealthRoundCoverage.animal_id == animal_id,
                    )
                )
            ).scalars()
        )
    expected: list[tuple[int, str]] = []
    for component in components:
        if component in covered:
            continue
        others = [
            other
            for other in await rounds_asking(farm_id, animal_id, component, pending_only=True)
            if other.id != task_id
        ]
        others.sort(key=lambda other: (other.due_date, other.id))
        expected.extend((other.id, component) for other in others)
    return expected


async def open_snapshotted_rounds(farm_id: int) -> list[tuple[Task, list[str]]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task, HealthRound)
                .join(HealthRound, HealthRound.task_id == Task.id)
                .where(Task.farm_id == farm_id, Task.status == "PENDING")
                .order_by(Task.id)
            )
        ).all()
    return [(task, list(round_.required_components)) for task, round_ in rows]


async def assert_markers_match_the_oracle(
    client: httpx.AsyncClient, headers: Headers, farm_id: int
) -> int:
    """Every open round's panel rows and pen-review rows against the oracle.

    Returns how many (row, other round) markers were seen, so a caller can
    check the scenario really overlaps.
    """
    seen = 0
    for task, components in await open_snapshotted_rounds(farm_id):
        body = await panel(client, headers, task.id, limit=200)
        for row in body["targets"]:
            expected = await oracle(farm_id, task.id, int(row["animal_id"]), components)
            assert asks_of(row["also_asked_by"]) == expected, (task.title, row["animal_tag"])
            seen += len(expected)
            for item in row["also_asked_by"]:
                other = next(t for t in await farm_tasks(farm_id) if t.id == item["task_id"])
                assert item["title_key"] == other.title_key
                assert item["title_args"] == other.title_args
                assert item["title"] == other.title
        for component in components:
            for bucket in ("FOUNDATION", "MALE_KIDS", "FEMALE_KIDS"):
                review = await client.post(
                    PREVIEW, json=_target(task.id, component, bucket=bucket), headers=headers
                )
                if review.status_code == 400:  # nobody of this pen still needs it
                    continue
                assert review.status_code == 200, review.text
                reviewed = review.json()
                ids = [int(item) for item in reviewed["target_animal_ids"]]
                markers = reviewed["target_animal_also_asked_by"]
                assert len(markers) == len(ids)
                for animal_id, marker in zip(ids, markers, strict=True):
                    expected = await oracle(farm_id, task.id, animal_id, [component])
                    assert asks_of(marker) == expected, (task.title, component, animal_id)
    return seen


async def two_month_farm(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> tuple[Headers, int, dict[str, int]]:
    """A farm worked through 1 Aug and 1 Sep 2025 with August's rounds left open.

    KID-MAY (4 months on 15 Jan) is in the last month of its catch-up on
    1 Sep; KID-AUG (4 months on 20 Aug) is new to the September kids' round;
    KID-APR (4 months on 10 Dec 2024, PPR from a camp) is in August's round
    only; KID-JAN (doeling, its 4-month course done) owes only ET (2 months
    on 20 Jan, in the last month of its catch-up on 1 Sep). health-07 ages.

    hfu-08 re-baseline (register Q2: the 240-day catch-up): the tags keep
    the months of the 120-day dates; KID-MAY, KID-APR and KID-JAN are born
    15 Sep 2024, 10 Aug 2024 and 20 Nov 2024 (15 Jan 2025, 10 Dec 2024 and
    20 Mar 2025 before), and KID-APR's camp dose is of 20 Dec 2024.

    dated-repeats-and-young-stock-guards re-baseline (H08-GAP): August is a
    worm-check month, so its kids' round of FMD, PPR and Goat Pox is given
    from the 10th; the farm is also swept on 10 August.
    """
    headers, farm_id = await new_farm(client)
    ids = {
        "ADULT": json_int((await make_animal(client, headers, "ADULT"))["id"]),
        "KID-MAY": json_int(
            (await make_kid(client, headers, "KID-MAY", sex="M", born=date(2024, 9, 15)))["id"]
        ),
        "KID-AUG": json_int(
            (await make_kid(client, headers, "KID-AUG", sex="M", born=date(2025, 4, 20)))["id"]
        ),
        "KID-APR": json_int(
            (await make_kid(client, headers, "KID-APR", sex="M", born=date(2024, 8, 10)))["id"]
        ),
        "KID-JAN": json_int(
            (await make_kid(client, headers, "KID-JAN", sex="F", born=date(2024, 11, 20)))["id"]
        ),
    }
    await seed_dose(farm_id, ids["KID-APR"], "PPR", date(2024, 12, 20))
    for name in ("FMD", "PPR", "Goat Pox"):
        await seed_dose(farm_id, ids["KID-JAN"], name, date(2025, 7, 15))
    await seed_dose(farm_id, ids["KID-JAN"], "FMD", date(2025, 7, 30))
    freeze_all(monkeypatch, AUGUST_1)
    await run_ensure(farm_id)
    freeze_all(monkeypatch, AUGUST_1 + timedelta(days=9))
    await run_ensure(farm_id)
    freeze_all(monkeypatch, SEPTEMBER_1)
    await run_ensure(farm_id)
    return headers, farm_id, ids


async def test_every_open_round_and_pen_review_names_exactly_the_other_rounds_still_asking(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id, ids = await two_month_farm(client, monkeypatch)

    # The scenario really overlaps in the three documented ways.
    august_kids = await course_round(farm_id, FIRST_DOSE, ["FMD", "PPR", "Goat Pox"], "August")
    september_fmd = await herd_round(farm_id, "fmd_vaccination_round", "September")
    august_et = await course_round(farm_id, FIRST_DOSE, [ET], "August")
    september_et = await course_round(farm_id, FIRST_DOSE, [ET], "September")
    # A round left open past its month: August's kids' round and September's
    # FMD herd round both ask KID-APR for FMD, and each names the other.
    fmd_rows = {
        row["animal_id"]: row for row in (await panel(client, headers, september_fmd.id))["targets"]
    }
    assert (august_kids.id, "FMD") in asks_of(fmd_rows[ids["KID-APR"]]["also_asked_by"])
    kids_rows = {
        row["animal_id"]: row for row in (await panel(client, headers, august_kids.id))["targets"]
    }
    assert (september_fmd.id, "FMD") in asks_of(kids_rows[ids["KID-APR"]]["also_asked_by"])
    # Its camp PPR dose was pre-credited: nobody asks it for PPR, nothing says so.
    assert all(
        component != "PPR" for _, component in asks_of(kids_rows[ids["KID-APR"]]["also_asked_by"])
    )
    # Two kids' rounds of one step: August's and September's ET rounds.
    et_rows = {
        row["animal_id"]: row for row in (await panel(client, headers, september_et.id))["targets"]
    }
    assert asks_of(et_rows[ids["KID-JAN"]]["also_asked_by"]) == [(august_et.id, ET)]

    seen = await assert_markers_match_the_oracle(client, headers, farm_id)
    assert seen >= 4

    # The ET dose recorded in September's round settles August's ask too.
    recorded = await record_round_component(
        client, headers, september_et.id, bucket="FEMALE_KIDS", component=ET, on=SEPTEMBER_1
    )
    assert recorded.status_code == 201, recorded.text
    # FMD given from the September herd round's list settles August's
    # kids' round ask; every remaining marker still matches the rows.
    recorded_fmd = await record_round_component(
        client, headers, september_fmd.id, bucket="MALE_KIDS", component="FMD", on=SEPTEMBER_1
    )
    assert recorded_fmd.status_code == 201, recorded_fmd.text
    await assert_markers_match_the_oracle(client, headers, farm_id)
    kids_rows = {
        row["animal_id"]: row for row in (await panel(client, headers, august_kids.id))["targets"]
    }
    assert all(
        component != "FMD"
        for row in kids_rows.values()
        for _, component in asks_of(row["also_asked_by"])
    )


async def two_rounds_on(
    headers: Headers, tags: list[str], client: httpx.AsyncClient, title: str
) -> tuple[list[int], int, int]:
    animals = [json_int((await make_herd_animal(client, headers, tag=tag))["id"]) for tag in tags]
    first = await _seed_herd_round_task(headers, title)
    second = await _seed_herd_round_task(headers, title)
    return animals, first, second


async def test_coverage_in_one_round_settles_both_markers_and_a_closed_round_names_nobody(
    client: httpx.AsyncClient,
) -> None:
    """A dose credited to only one round (the rounds credit by their own
    rules) means that round no longer asks, so neither row names the other;
    the animal the dose did not reach is still marked both ways. A DONE
    other round is never named."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    (dosed, undosed, third), first, second = await two_rounds_on(
        headers, ["DOE-1", "DOE-2", "DOE-3"], client, "PPR vaccination round — all animals"
    )
    event_id = await seed_dose(farm_id, dosed, "PPR", today())
    async with get_sessionmaker()() as db:
        db.add(
            HealthRoundCoverage(
                farm_id=farm_id,
                task_id=first,
                animal_id=dosed,
                component="PPR",
                health_event_id=event_id,
            )
        )
        await db.commit()

    first_rows = {row["animal_id"]: row for row in (await panel(client, headers, first))["targets"]}
    second_rows = {
        row["animal_id"]: row for row in (await panel(client, headers, second))["targets"]
    }
    assert first_rows[dosed]["also_asked_by"] == []
    assert second_rows[dosed]["also_asked_by"] == []
    assert asks_of(first_rows[undosed]["also_asked_by"]) == [(second, "PPR")]
    assert asks_of(second_rows[undosed]["also_asked_by"]) == [(first, "PPR")]

    # The second round's pen review agrees row by row.
    review = await client.post(PREVIEW, json=_target(second, "PPR"), headers=headers)
    assert review.status_code == 200, review.text
    by_animal = dict(
        zip(
            review.json()["target_animal_ids"],
            review.json()["target_animal_also_asked_by"],
            strict=True,
        )
    )
    assert by_animal[dosed] == []
    assert asks_of(by_animal[undosed]) == [(first, "PPR")]
    assert asks_of(by_animal[third]) == [(first, "PPR")]

    # A later page carries its own markers.
    page = await panel(client, headers, second, limit=1, offset=2)
    assert [row["animal_id"] for row in page["targets"]] == [third]
    assert asks_of(page["targets"][0]["also_asked_by"]) == [(first, "PPR")]

    # The first round closes (DONE): nobody is told it still asks.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task).where(Task.id == first).values(status="DONE", completed_at=utcnow())
        )
        await db.commit()
    second_rows = {
        row["animal_id"]: row for row in (await panel(client, headers, second))["targets"]
    }
    assert all(row["also_asked_by"] == [] for row in second_rows.values())
    assert all(
        row["also_asked_by"] == [] for row in (await panel(client, headers, first))["targets"]
    )


async def test_markers_never_name_another_farms_rounds(client: httpx.AsyncClient) -> None:
    owner_a = await owner_with_farm(client, email="a@farm.in", farm_name="Farm A")
    owner_b = await owner_with_farm(client, email="b@farm.in", farm_name="Farm B")
    _, a_first, a_second = await two_rounds_on(
        owner_a, ["A-1", "A-2"], client, "PPR vaccination round — all animals"
    )
    _, b_first, b_second = await two_rounds_on(
        owner_b, ["B-1", "B-2"], client, "PPR vaccination round — all animals"
    )
    for headers, mine, theirs in (
        (owner_a, (a_first, a_second), {b_first, b_second}),
        (owner_b, (b_first, b_second), {a_first, a_second}),
    ):
        for task_id in mine:
            other = mine[1] if task_id == mine[0] else mine[0]
            for row in (await panel(client, headers, task_id))["targets"]:
                assert asks_of(row["also_asked_by"]) == [(other, "PPR")]
                assert not {item["task_id"] for item in row["also_asked_by"]} & theirs
    # The other farm's round is not even readable.
    foreign = await client.get(f"/api/health/rounds/{b_first}", headers=owner_a)
    assert foreign.status_code == 404, foreign.text


async def test_every_reviewed_set_of_a_large_pen_keeps_its_markers_aligned(
    client: httpx.AsyncClient,
) -> None:
    """health-05 sets: 260 does on two open PPR rounds; the second excluded
    every third doe of the first set. Each set's markers sit on exactly the
    animals the other round still asks, and a recorded set clears them."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    does = await _seed(farm_id, 260, prefix="DOE")
    first = await _round(farm_id, "PPR vaccination round — all animals")
    second = await _round(farm_id, "PPR vaccination round — all animals")
    excluded = does[:250:3]
    out = await client.post(
        f"/api/health/rounds/{second}/exclusions",
        json={"animal_ids": excluded, "reason": "Vet: dose these in the first round only"},
        headers=headers,
    )
    assert out.status_code == 200, out.text

    review = await client.post(PREVIEW, json=_target(first, "PPR"), headers=headers)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == does[:250]
    assert body["has_more"] is True
    for animal_id, marker in zip(
        body["target_animal_ids"], body["target_animal_also_asked_by"], strict=True
    ):
        assert asks_of(marker) == ([] if animal_id in excluded else [(second, "PPR")]), animal_id

    recorded = await client.post(EVENTS, json=_record(first, does[:250], "PPR"), headers=headers)
    assert recorded.status_code == 201, recorded.text

    rest = await client.post(PREVIEW, json=_target(first, "PPR"), headers=headers)
    assert rest.status_code == 200, rest.text
    assert rest.json()["target_animal_ids"] == does[250:]
    assert [asks_of(marker) for marker in rest.json()["target_animal_also_asked_by"]] == [
        [(second, "PPR")]
    ] * 10

    # The second round's review now holds only the last ten, each naming the first.
    other = await client.post(PREVIEW, json=_target(second, "PPR"), headers=headers)
    assert other.status_code == 200, other.text
    assert other.json()["target_animal_ids"] == does[250:]
    assert [asks_of(marker) for marker in other.json()["target_animal_also_asked_by"]] == [
        [(first, "PPR")]
    ] * 10


async def batch_arrivals(
    client: httpx.AsyncClient, headers: Headers, count: int, *, drenched_days_ago: int = 0
) -> list[int]:
    """A batch's arrivals. ``drenched_days_ago``: bought that many days ago
    plus 3, its day-4 drench in the log (quarantine-v2 round A, repair 1
    re-baseline, S3: a herd-round addition of a quarantine goat comes a week
    or more after her recorded drench)."""
    if drenched_days_ago:
        bought = today() - timedelta(days=drenched_days_ago + 3)
        batch = await make_batch(
            client, headers, count=count, create_animals=True, date=bought.isoformat()
        )
        await seed_quarantine_drench(batch["id"])
    else:
        batch = await make_batch(client, headers, count=count, create_animals=True)
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch["id"])
                    .order_by(Animal.id)
                )
            ).scalars()
        )


async def targets_of(task_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id)
                    .where(HealthRoundTarget.task_id == task_id)
                    .order_by(HealthRoundTarget.animal_id)
                )
            ).scalars()
        )


async def test_the_quarantine_fence_covers_exactly_batch_animals_still_in_quarantine(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await make_herd_animal(client, headers, tag="HERD-1")
    vaccine = await _seed_herd_round_task(headers, "Goat Pox round (2025)")
    deworming_id = await _round(
        int(headers["X-Farm-Id"]),
        "Deworming round (June 2025) — adults; kids 1–6 months every 3 months",
        category="DEWORMING",
    )
    held, released, culled = await batch_arrivals(client, headers, 3, drenched_days_ago=8)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == released).values(current_bucket="FOUNDATION")
        )
        await db.execute(
            update(Animal).where(Animal.id == culled).values(status="CULLED", status_date=today())
        )
        await db.commit()

    # The deworming round is fenced too: the batch protocol deworms on day 4.
    refused = await client.post(
        f"/api/health/rounds/{deworming_id}/targets",
        json={"animal_ids": [held], "reason": "Day-2 arrival"},
        headers=headers,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == QUARANTINE_ROUND_ADDITION_DETAIL
    assert held not in await targets_of(deworming_id)

    # A batch animal moved out of quarantine is an ordinary herd animal.
    moved = await client.post(
        f"/api/health/rounds/{vaccine}/targets",
        json={"animal_ids": [released], "reason": "Moved to the herd pen early"},
        headers=headers,
    )
    assert moved.status_code == 200, moved.text
    assert released in await targets_of(vaccine)

    # An inactive batch animal gets the inactive refusal, never an override box.
    gone = await client.post(
        f"/api/health/rounds/{vaccine}/targets",
        json={"animal_ids": [culled], "reason": "Culled at arrival"},
        headers=headers,
    )
    assert gone.status_code == 409, gone.text
    assert gone.json()["detail"] == "Only an active animal can join a round"
    gone_acknowledged = await client.post(
        f"/api/health/rounds/{vaccine}/targets",
        json={
            "animal_ids": [culled],
            "reason": "Culled at arrival",
            "quarantine_acknowledged": True,
        },
        headers=headers,
    )
    assert gone_acknowledged.status_code == 409, gone_acknowledged.text
    assert culled not in await targets_of(vaccine)

    # The acknowledged addition, then its replay without the flag, is a replay.
    reason = "Vet ordered Goat Pox now: outbreak in the village"
    added = await client.post(
        f"/api/health/rounds/{vaccine}/targets",
        json={"animal_ids": [held], "reason": reason, "quarantine_acknowledged": True},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    replay = await client.post(
        f"/api/health/rounds/{vaccine}/targets",
        json={"animal_ids": [held], "reason": reason},
        headers=headers,
    )
    assert replay.status_code == 200, replay.text
    assert (await targets_of(vaccine)).count(held) == 1

    # The exclusion route ignores the flag and adds nobody.
    excluded = await client.post(
        f"/api/health/rounds/{vaccine}/exclusions",
        json={
            "animal_ids": [held],
            "reason": "Vet changed his mind",
            "quarantine_acknowledged": True,
        },
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    rows = {row["animal_id"]: row for row in excluded.json()["targets"]}
    assert rows[held]["exclusion_reason"] == "Vet changed his mind"
    assert culled not in rows


async def future_round(farm_id: int, due: date) -> int:
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="PPR vaccination round — all animals",
            due_date=due,
            status="PENDING",
            category="VACCINE",
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        return task.id


async def test_start_is_fenced_by_the_farms_business_date_and_not_one_day_early(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_herd_animal(client, headers, tag="HERD-1")
    business_day = today("Asia/Kolkata")
    zones: list[str | None] = []

    def frozen(timezone_name: str | None = None) -> date:
        zones.append(timezone_name)
        return business_day

    monkeypatch.setattr("app.api.health.today", frozen)
    tomorrow = await future_round(farm_id, business_day + timedelta(days=1))
    due_today = await future_round(farm_id, business_day)
    overdue = await future_round(farm_id, business_day - timedelta(days=5))

    early = await client.post(f"/api/health/rounds/{tomorrow}/start", headers=headers)
    assert early.status_code == 409, early.text
    assert early.json()["detail"] == "This linked health duty is not due yet"
    assert "Asia/Kolkata" in zones
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, tomorrow) is None
        assert (
            await db.execute(
                select(func.count())
                .select_from(HealthRoundTarget)
                .where(HealthRoundTarget.task_id == tomorrow)
            )
        ).scalar_one() == 0
        # The refused start leaves the duty pending and unchanged.
        task = await db.get(Task, tomorrow)
        assert task is not None and task.status == "PENDING"

    for task_id in (due_today, overdue):
        started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
        assert started.status_code == 200, started.text
        assert started.json()["initialized"] is True
        assert started.json()["total_targets"] == 1
        # Start twice: the second is the same declaration, not a refusal.
        again = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
        assert again.status_code == 200, again.text
        assert again.json()["total_targets"] == 1


async def test_the_et_hs_gap_counts_only_kids_below_the_rounds_gate_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 1 May the ET + HS round (gated at HS's 4 months since health-07)
    lists a 4.7-month kid (it gets ET and HS here) and leaves out the
    1.7-month kid: the note's "{count} kids under {age} months" is exact.
    The rounds whose every programme is in the kids' course carry no gap;
    the deworming round, gated at deworming's 2 months since health-07,
    names deworming (no kids' round gives it).

    herd-vaccines-01-cadence re-baseline: the cadence's 1 May round asks ET
    only (no gap; both kids, with no ET dose, are left to the kids' 2-month
    round), so the ET + HS round is one the farm declares on 1 May; and the
    Goat Pox round is the 15 December one."""
    headers, farm_id = await new_farm(client)
    adult = json_int((await make_animal(client, headers, "ADULT"))["id"])
    young = json_int(
        (await make_kid(client, headers, "KID-MAR", sex="F", born=date(2025, 3, 10)))["id"]
    )
    older = json_int(
        (await make_kid(client, headers, "KID-DEC", sex="F", born=date(2024, 12, 10)))["id"]
    )
    freeze_all(monkeypatch, date(2025, 5, 1))
    await run_ensure(farm_id)
    may = await herd_round(farm_id, "et_hs_premonsoon_round")
    may_body = await panel(client, headers, may.id)
    assert {row["animal_id"] for row in may_body["targets"]} == {adult}
    assert may_body["young_stock_gap_components"] == []
    assert may_body["young_stock_min_age_months"] == 2
    et_hs_id = await declare_round(
        farm_id,
        title_key=None,
        title="ET + HS pre-monsoon round ({year})",
        snapshot_day=date(2025, 5, 1),
    )
    body = await panel(client, headers, et_hs_id)
    listed = {row["animal_id"] for row in body["targets"]}
    assert adult in listed and older in listed and young not in listed
    assert body["young_stock_animals"] == 1
    assert body["young_stock_gap_components"] == [HS]
    assert body["young_stock_min_age_months"] == 4
    assert HS in body["required_components"] and ET in body["required_components"]
    # The gap is a component of the round that the kids' course does not give.
    assert set(body["young_stock_gap_components"]) < set(body["required_components"])
    await assert_markers_match_the_oracle(client, headers, farm_id)

    deworming = await _round(
        farm_id,
        "Deworming round (June 2025) — adults; kids 1–6 months every 3 months",
        category="DEWORMING",
    )
    deworming_body = await panel(client, headers, deworming)
    assert deworming_body["young_stock_gap_components"] == ["Deworming"]
    assert deworming_body["young_stock_min_age_months"] == 2

    freeze_all(monkeypatch, date(2025, 12, 15))
    await run_ensure(farm_id)
    goat_pox = await herd_round(farm_id, "goat_pox_round")
    goat_pox_body = await panel(client, headers, goat_pox.id)
    assert goat_pox_body["young_stock_gap_components"] == []
    assert goat_pox_body["young_stock_min_age_months"] is not None


# --- Verification round 2 -------------------------------------------------
#
# The marker's promise is "give it once, record it in either round". The
# implementer's tests and round 1 pin the herd round -> kids' round
# direction; these pin the other direction (a dose given from the kids'
# round's list settles both herd rounds), a booster round left open past its
# month against the ET + HS round (ET only, never HS), and the add fence on a
# young-stock round, whose panel says a later round takes the batch.


async def test_doses_given_from_the_kids_rounds_list_settle_both_herd_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KID-MAY is asked PPR by the herd PPR round and FMD by the herd FMD
    round while the 4-month kids' round asks it all three. PPR and FMD given
    from the kids' round's pen review are the herd rounds' doses too: their
    rows stop naming the kids' round, their pen reviews no longer list the
    kid, and the kids' round names nobody for the vaccines already given.
    (herd-vaccines-01-cadence re-baseline: the 15 December overlap, with the
    Goat Pox herd round in the FMD one's place: KID-APR.)"""
    headers, adult, older, younger, kids, ppr, pox = await december_overlap(client, monkeypatch)
    assert asked((await round_rows(client, headers, ppr.id))[older]) == [(kids.id, "PPR")]
    assert asked((await round_rows(client, headers, pox.id))[older]) == [(kids.id, "Goat Pox")]

    for component in ("PPR", "Goat Pox"):
        recorded = await record_round_component(
            client, headers, kids.id, bucket="MALE_KIDS", component=component, on=DECEMBER_15
        )
        assert recorded.status_code == 201, recorded.text

    for task, component in ((ppr, "PPR"), (pox, "Goat Pox")):
        rows = await round_rows(client, headers, task.id)
        assert component in rows[older]["covered_components"], (task.title, rows[older])
        assert rows[older]["also_asked_by"] == []
        # The adult is still asked, by this round only.
        assert component not in rows[adult]["covered_components"]
        assert rows[adult]["also_asked_by"] == []
        # Nobody in the kids' pen is left for the herd round's pen review.
        review = await pen_review(client, headers, task.id, component, "MALE_KIDS")
        assert review.status_code == 400, review.text
        foundation = await pen_review(client, headers, task.id, component, "FOUNDATION")
        assert foundation.status_code == 200, foundation.text
        assert foundation.json()["target_animal_ids"] == [adult]
        assert foundation.json()["target_animal_also_asked_by"] == [[]]

    kids_rows = await round_rows(client, headers, kids.id)
    assert kids_rows[older]["also_asked_by"] == []
    assert kids_rows[younger]["also_asked_by"] == []


async def test_the_et_hs_round_and_an_open_et_booster_round_name_each_other_for_et_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """April's ET booster round, left open, still asks the 8-month kid for ET
    when the May ET + HS round lists it for ET and HS. Each round names the
    other for ET; HS, which only the ET + HS round gives, is never marked. The
    booster given from the April list settles ET in May and leaves HS.
    (herd-vaccines-01-cadence re-baseline: the ET + HS round is the farm's
    own, declared on 1 May beside the cadence's ET-only round, which lists
    the adult and leaves the kid to the April round; the two rounds name
    each other for the adult's ET.)"""
    headers, farm_id, adult, kid, april, et_hs = await kid_with_open_april_et_booster(
        client, monkeypatch
    )
    kid_id = json_int(kid["id"])
    adult_id = json_int(adult["id"])
    assert april.title_key == BOOSTER
    may = await herd_round(farm_id, "et_hs_premonsoon_round")

    et_hs_rows = await round_rows(client, headers, et_hs.id)
    assert asked(et_hs_rows[kid_id]) == [(april.id, ET)]
    marker = et_hs_rows[kid_id]["also_asked_by"][0]
    assert marker["title_key"] == BOOSTER
    assert marker["title_args"] == april.title_args
    assert marker["title"] == april.title
    assert asked(et_hs_rows[adult_id]) == [(may.id, ET)]
    april_rows = await round_rows(client, headers, april.id)
    assert asked(april_rows[kid_id]) == [(et_hs.id, ET)]

    et_review = await pen_review(client, headers, et_hs.id, ET, "MALE_KIDS")
    assert et_review.status_code == 200, et_review.text
    assert et_review.json()["target_animal_ids"] == [kid_id]
    assert [
        [(item["task_id"], item["component"]) for item in row]
        for row in et_review.json()["target_animal_also_asked_by"]
    ] == [[(april.id, ET)]]
    hs_review = await pen_review(client, headers, et_hs.id, HS, "MALE_KIDS")
    assert hs_review.status_code == 200, hs_review.text
    assert hs_review.json()["target_animal_ids"] == [kid_id]
    assert hs_review.json()["target_animal_also_asked_by"] == [[]]

    recorded = await record_round_component(
        client, headers, april.id, bucket="MALE_KIDS", component=ET, on=date(2026, 5, 3)
    )
    assert recorded.status_code == 201, recorded.text
    et_hs_rows = await round_rows(client, headers, et_hs.id)
    assert ET in et_hs_rows[kid_id]["covered_components"]
    assert et_hs_rows[kid_id]["also_asked_by"] == []
    assert (await pen_review(client, headers, et_hs.id, ET, "MALE_KIDS")).status_code == 400
    hs_again = await pen_review(client, headers, et_hs.id, HS, "MALE_KIDS")
    assert hs_again.status_code == 200, hs_again.text
    assert hs_again.json()["target_animal_ids"] == [kid_id]
    assert hs_again.json()["target_animal_also_asked_by"] == [[]]


async def quarantined_batch_kid(farm_id: int, arrived: date) -> int:
    """A purchased buckling two days into its batch's quarantine."""
    async with get_sessionmaker()() as db:
        batch = PurchaseBatch(
            farm_id=farm_id,
            date=arrived,
            supplier="Bodhan shandy",
            count=1,
            sex="M",
        )
        db.add(batch)
        await db.flush()
        animal = Animal(
            farm_id=farm_id,
            tag_number="B9-0001",
            breed="Osmanabadi",
            sex="M",
            source="PURCHASED",
            date_of_birth=date(2025, 4, 1),
            current_bucket="QUARANTINE",
            status="ACTIVE",
            purchase_batch_id=batch.id,
        )
        db.add(animal)
        await db.commit()
        return animal.id


async def test_the_kids_round_fences_a_batch_kid_and_its_markers_follow_the_addition(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The add fence holds on a young-stock round too, whose read says the
    release does not join it (the panel's 'a later round lists it' warning),
    while a whole-herd round's read says the release does. A batch kid the
    vet ordered into both rounds is then asked PPR twice, and each row says
    so."""
    headers, _adult, _older, _younger, kids, ppr, _pox = await december_overlap(client, monkeypatch)
    farm_id = int(headers["X-Farm-Id"])
    arrival = await quarantined_batch_kid(farm_id, DECEMBER_15 - timedelta(days=2))

    kids_body = await panel(client, headers, kids.id)
    assert kids_body["quarantine_joins_on_release"] is False
    assert kids_body["quarantine_animals"] == 1
    ppr_body = await panel(client, headers, ppr.id)
    assert ppr_body["quarantine_joins_on_release"] is True

    options = await client.get("/api/health/animals", params={"q": "B9"}, headers=headers)
    assert options.status_code == 200, options.text
    (option,) = options.json()["animals"]
    assert option["id"] == arrival and option["in_batch_quarantine"] is True

    reason = "Vet ordered PPR now: outbreak at the Bodhan shandy"
    for task_id in (kids.id, ppr.id):
        refused = await client.post(
            f"/api/health/rounds/{task_id}/targets",
            json={"animal_ids": [arrival], "reason": reason},
            headers=headers,
        )
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == QUARANTINE_ROUND_ADDITION_DETAIL
        assert arrival not in await targets_of(task_id)
    for task_id in (kids.id, ppr.id):
        added = await client.post(
            f"/api/health/rounds/{task_id}/targets",
            json={"animal_ids": [arrival], "reason": reason, "quarantine_acknowledged": True},
            headers=headers,
        )
        assert added.status_code == 200, added.text

    kids_rows = await round_rows(client, headers, kids.id)
    assert asked(kids_rows[arrival]) == [(ppr.id, "PPR")]
    ppr_rows = await round_rows(client, headers, ppr.id)
    assert asked(ppr_rows[arrival]) == [(kids.id, "PPR")]
    review = await pen_review(client, headers, ppr.id, "PPR", "QUARANTINE")
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [arrival]
    assert [
        [(item["task_id"], item["component"]) for item in row]
        for row in review.json()["target_animal_also_asked_by"]
    ] == [[(kids.id, "PPR")]]


async def test_markers_follow_this_rounds_component_order_then_the_other_rounds_due_date(
    client: httpx.AsyncClient,
) -> None:
    """The documented order: by this round's components (ET before HS in the
    ET + HS round), then the other round's due date, then its id, even when
    a later-created round is the older duty (a round left open past its
    month, entered late)."""
    headers = await owner_with_farm(client)
    adult = json_int((await make_herd_animal(client, headers, tag="DOE-1"))["id"])
    et_hs = await _seed_herd_round_task(headers, "ET + HS pre-monsoon round (2025)")
    hs_only = await _seed_herd_round_task(headers, "HS vaccination round (2025)")
    et_only = await _seed_herd_round_task(headers, "Enterotoxaemia and tetanus round")
    old_et_hs = await _seed_herd_round_task(headers, "ET + HS pre-monsoon round (2024)")
    business_day = today()
    async with get_sessionmaker()() as db:
        for task_id, due in (
            (hs_only, business_day - timedelta(days=3)),
            (old_et_hs, business_day - timedelta(days=10)),
        ):
            await db.execute(update(Task).where(Task.id == task_id).values(due_date=due))
        await db.commit()

    body = await panel(client, headers, et_hs)
    assert body["required_components"] == [ET, HS]
    (row,) = [row for row in body["targets"] if row["animal_id"] == adult]
    assert asks_of(row["also_asked_by"]) == [
        (old_et_hs, ET),
        (et_only, ET),
        (old_et_hs, HS),
        (hs_only, HS),
    ]
    # The pen review for one component names only that component's rounds,
    # in the same order.
    for component, expected in (
        (ET, [(old_et_hs, ET), (et_only, ET)]),
        (HS, [(old_et_hs, HS), (hs_only, HS)]),
    ):
        review = await client.post(PREVIEW, json=_target(et_hs, component), headers=headers)
        assert review.status_code == 200, review.text
        assert review.json()["target_animal_ids"] == [adult]
        (marker,) = review.json()["target_animal_also_asked_by"]
        assert asks_of(marker) == expected, component
