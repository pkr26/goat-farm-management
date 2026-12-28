"""hfu-17: a quarantine animal added to a herd round on the vet's order is
not dosed twice, or falsely recorded, by its batch protocol duty.

hfu-04 lets a purchase-batch animal still in quarantine join a herd round
only with the vet's order ticked (quarantine_acknowledged), and marks an
animal two open herd rounds ask for one vaccine. It never marked the
animal's own batch protocol duty, and that duty could be recorded only for
the batch's exact ACTIVE QUARANTINE set. So, with B9-0001 added to an open
Goat Pox round during a village outbreak and dosed through it:

* the round's row named no other duty, and
* batch 9's day-30 Goat Pox duty then listed all of batch 9 with no marker
  and could be recorded only for every animal: B9-0001 got a second live
  Goat Pox dose, or was recorded as dosed when it was not.

Now the round's row (GET /rounds/{id}) and its pen review (POST
/events/preview) name the batch duty (``also_asked_by`` with kind
``batch``), and the batch duty's review leaves out an animal already dosed
with its vaccine since arrival (``already_dosed``, ``left_out`` true), which
the writer accepts as the reviewed set. The day-20 ET + Tetanus duty is the
exception: the herd's ET dose gives no tetanus, so the review keeps the
animal and marks it (``left_out`` false; ask the vet) and the writer keeps
the exact-set rule.

When the batch duty records first, credit_open_rounds already covers the
herd round, so only the round-first order needed this.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import event as sa_event
from sqlalchemy import func, select

from app.api.health import NOTHING_LEFT_TO_RECORD_DETAIL
from app.db import get_engine, get_sessionmaker
from app.models import Animal, HealthEvent, Task, VaccineTemplate
from app.utils import today

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import farm_tasks, purchase_batch
from .test_health_extended import make_animal as make_herd_animal
from .test_health_safety import _seed_herd_round_task
from .test_young_stock_course import record_round_component
from .type_helpers import Headers, json_int

ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
PREVIEW = "/api/health/events/preview"
# The batch arrived 35 days ago: its day-4 ET + TT dose 1 fell due 32 days
# ago and its day-11 Goat Pox duty 25 days ago (day N is due on arrival + N -
# 1), so both can be recorded today; the day-39 FMD booster is ahead
# (quarantine-v2 round A, repair 1: S1). The day-4 drench is recorded first
# (S2, S3: no herd-round addition nor PPR, Goat Pox or FMD while it is owed).
ARRIVED_DAYS_AGO = 35


class Scenario:
    def __init__(
        self,
        headers: Headers,
        farm_id: int,
        round_id: int,
        batch_id: int,
        arrived: date,
        animals: list[int],
        tags: dict[int, str],
        duties: dict[str, Task],
    ) -> None:
        self.headers = headers
        self.farm_id = farm_id
        self.round_id = round_id
        self.batch_id = batch_id
        self.arrived = arrived
        self.animals = animals
        self.tags = tags
        self.duties = duties


async def batch_animals(batch_id: int) -> tuple[list[int], dict[int, str]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Animal.id, Animal.tag_number)
                .where(Animal.purchase_batch_id == batch_id)
                .order_by(Animal.id)
            )
        ).all()
    return [row[0] for row in rows], {row[0]: row[1] for row in rows}


async def scenario(
    client: httpx.AsyncClient, round_title: str, *, count: int = 3, add: int = 1
) -> Scenario:
    """A herd round open today, batch 9 in quarantine for 35 days, and its
    first ``add`` animals added to the round with the vet's order."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_herd_animal(client, headers, tag="HERD-1")
    round_id = await _seed_herd_round_task(headers, round_title)
    arrived = today() - timedelta(days=ARRIVED_DAYS_AGO)
    # herd-round-deferrals-and-spacing re-baseline: bought males, whom no
    # pregnancy rule leaves off the batch's or the round's vaccine (a bought
    # doe may be in kid: no goat pox, register CAL-GOAT-POX).
    batch_id = await purchase_batch(client, headers, arrived, count=count, sex="M")
    await seed_quarantine_drench(batch_id)
    animals, tags = await batch_animals(batch_id)
    duties = {
        task.title_key: task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key is not None
    }
    if add:
        added = await client.post(
            f"/api/health/rounds/{round_id}/targets",
            json={
                "animal_ids": animals[:add],
                "reason": "Vet ordered it now: outbreak in the village",
                "quarantine_acknowledged": True,
            },
            headers=headers,
        )
        assert added.status_code == 200, added.text
    return Scenario(headers, farm_id, round_id, batch_id, arrived, animals, tags, duties)


async def round_rows(client: httpx.AsyncClient, s: Scenario) -> dict[int, dict[str, Any]]:
    read = await client.get(f"/api/health/rounds/{s.round_id}", headers=s.headers)
    assert read.status_code == 200, read.text
    return {row["animal_id"]: row for row in read.json()["targets"]}


async def batch_review(client: httpx.AsyncClient, s: Scenario, duty: Task) -> httpx.Response:
    return await client.post(
        PREVIEW,
        json={"scope": "batch", "purchase_batch_id": s.batch_id, "task_id": duty.id},
        headers=s.headers,
    )


async def record_batch_duty(
    client: httpx.AsyncClient,
    s: Scenario,
    duty: Task,
    expected: list[int],
    **extra: object,
) -> httpx.Response:
    return await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": s.batch_id,
            "expected_animal_ids": expected,
            "type": duty.category,
            "product_name": "Protocol dose",
            "task_id": duty.id,
            "date": today().isoformat(),
            **extra,
        },
        headers=s.headers,
    )


async def doses_of(animal_id: int, template: str) -> int:
    async with get_sessionmaker()() as db:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(HealthEvent)
                    .join(VaccineTemplate, VaccineTemplate.id == HealthEvent.schedule_template_id)
                    .where(HealthEvent.animal_id == animal_id, VaccineTemplate.name == template)
                )
            ).scalar_one()
        )


async def task_status(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def test_the_round_row_and_its_pen_review_name_the_batch_duty(
    client: httpx.AsyncClient,
) -> None:
    """Test 1: B9-0001 on the open Goat Pox round, batch 9's day-30 Goat Pox
    duty PENDING: the row names that duty once, as a batch duty."""
    s = await scenario(client, "Goat Pox round (2025)")
    first = s.animals[0]
    duty = s.duties["quarantine_goat_pox_vaccine"]
    assert duty.status == "PENDING"

    rows = await round_rows(client, s)
    assert rows[first]["also_asked_by"] == [
        {
            "task_id": duty.id,
            "title_key": "quarantine_goat_pox_vaccine",
            "title_args": duty.title_args,
            "title": duty.title,
            "component": "Goat Pox",
            "kind": "batch",
            "due_date": duty.due_date.isoformat(),
            "combined": False,
        }
    ]
    # The herd animal has no batch: nothing to say on its row.
    herd = [row for animal_id, row in rows.items() if animal_id not in s.animals]
    assert [row["also_asked_by"] for row in herd] == [[]]

    review = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "task_id": s.round_id,
            "round_component": "Goat Pox",
            "allow_partial": True,
        },
        headers=s.headers,
    )
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [first]
    assert [
        [(item["kind"], item["task_id"], item["component"]) for item in row]
        for row in body["target_animal_also_asked_by"]
    ] == [[("batch", duty.id, "Goat Pox")]]


async def test_a_dose_given_through_the_round_leaves_the_animal_out_of_its_batch_duty(
    client: httpx.AsyncClient,
) -> None:
    """Test 2 and test 4: Goat Pox recorded for B9-0001 through the round.
    The batch duty's review leaves it out and says why, the duty records for
    the rest and completes, and B9-0001 has one Goat Pox dose. Any other set
    (the whole batch again, or B9-0002 omitted without a dose) stays stale."""
    s = await scenario(client, "Goat Pox round (2025)")
    first, second, third = s.animals
    duty = s.duties["quarantine_goat_pox_vaccine"]

    recorded = await record_round_component(
        client, s.headers, s.round_id, bucket="QUARANTINE", component="Goat Pox", on=today()
    )
    assert recorded.status_code == 201, recorded.text
    assert [json_int(row["animal_id"]) for row in recorded.json()] == [first]
    # The round covers it now: the row names no duty any more.
    assert (await round_rows(client, s))[first]["also_asked_by"] == []

    review = await batch_review(client, s, duty)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [second, third]
    assert body["target_count"] == 2
    assert body["already_dosed"] == [
        {
            "animal_id": first,
            "animal_tag": s.tags[first],
            "component": "Goat Pox",
            "date": today().isoformat(),
            "left_out": True,
            # quarantine-v2 (round A): a drench mark's product; none here.
            "product_name": None,
        }
    ]

    # Test 4: every other difference from the reviewed set is stale.
    for wrong in ([first, second, third], [third], [first, third]):
        refused = await record_batch_duty(client, s, duty, wrong)
        assert refused.status_code == 409, (wrong, refused.text)
        assert refused.json()["code"] == "STALE_STATE_CONFLICT", wrong
    assert await task_status(duty.id) == "PENDING"

    written = await record_batch_duty(client, s, duty, [second, third])
    assert written.status_code == 201, written.text
    assert sorted(json_int(row["animal_id"]) for row in written.json()) == [second, third]
    assert await task_status(duty.id) == "DONE"
    assert [await doses_of(animal_id, "Goat Pox") for animal_id in s.animals] == [1, 1, 1]


async def test_the_et_tetanus_duty_keeps_the_animal_and_marks_it(
    client: httpx.AsyncClient,
) -> None:
    """Test 3: B9-0001 added to the ET + HS round with the vet's order for
    HS and given ET + HS there. The day-20 ET + Tetanus duty still gives the
    tetanus it needs: its review keeps B9-0001 and marks it, and a write
    without it is stale. The marker on the round says the batch duty gives
    ET together with tetanus."""
    s = await scenario(client, "ET + HS pre-monsoon round (2025)")
    first, second, third = s.animals
    duty = s.duties["quarantine_et_dose1"]

    (row,) = [row for animal_id, row in (await round_rows(client, s)).items() if animal_id == first]
    assert [
        (item["kind"], item["task_id"], item["component"], item["combined"])
        for item in row["also_asked_by"]
    ] == [("batch", duty.id, ET, True)]

    for component in (ET, HS):
        recorded = await record_round_component(
            client, s.headers, s.round_id, bucket="QUARANTINE", component=component, on=today()
        )
        assert recorded.status_code == 201, recorded.text

    review = await batch_review(client, s, duty)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [first, second, third]
    assert body["already_dosed"] == [
        {
            "animal_id": first,
            "animal_tag": s.tags[first],
            "component": ET,
            "date": today().isoformat(),
            "left_out": False,
            "product_name": None,
        }
    ]
    without = await record_batch_duty(client, s, duty, [second, third])
    assert without.status_code == 409, without.text
    assert without.json()["code"] == "STALE_STATE_CONFLICT"
    assert await task_status(duty.id) == "PENDING"
    # health-fu-03: B9-0001 had ET through the round today, so the batch's
    # ET + Tetanus is a second ET dose within 14 days: recorded only on the
    # vet's word (the review's mark already said to ask the vet).
    repeat = await record_batch_duty(client, s, duty, [first, second, third])
    assert repeat.status_code == 409, repeat.text
    assert repeat.json()["reason"] == "ET_REPEAT"
    assert repeat.json()["params"]["tags"] == [s.tags[first]]
    assert await task_status(duty.id) == "PENDING"
    exact = await record_batch_duty(
        client, s, duty, [first, second, third], et_repeat_acknowledged=True
    )
    assert exact.status_code == 201, exact.text
    assert await task_status(duty.id) == "DONE"


async def test_when_every_animal_had_it_the_empty_review_closes_the_duty(
    client: httpx.AsyncClient,
) -> None:
    """The vet ordered the whole batch into the Goat Pox round. Its day-30
    duty then lists nobody; the release needs it DONE and it cannot be
    skipped, so an empty reviewed set closes it with no new record. A cost
    cannot be booked against nothing, and an empty set is refused while an
    animal still needs the dose."""
    s = await scenario(client, "Goat Pox round (2025)", count=2, add=2)
    first, second = s.animals
    duty = s.duties["quarantine_goat_pox_vaccine"]

    # Nobody is dosed yet: an empty set is refused, as before.
    early_empty = await record_batch_duty(client, s, duty, [])
    assert early_empty.status_code == 409, early_empty.text
    assert early_empty.json()["code"] == "LIFECYCLE_CONFLICT"

    recorded = await record_round_component(
        client, s.headers, s.round_id, bucket="QUARANTINE", component="Goat Pox", on=today()
    )
    assert recorded.status_code == 201, recorded.text

    review = await batch_review(client, s, duty)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == []
    assert body["target_count"] == 0
    assert [(item["animal_id"], item["left_out"]) for item in body["already_dosed"]] == [
        (first, True),
        (second, True),
    ]

    costed = await record_batch_duty(client, s, duty, [], cost=450)
    assert costed.status_code == 422, costed.text
    assert costed.json()["detail"] == NOTHING_LEFT_TO_RECORD_DETAIL
    # No event, so no animal to restrict (and no alert to cite one).
    suspected = await record_batch_duty(
        client, s, duty, [], suspected_scheduled_disease=True, disease_target="Goat Pox"
    )
    assert suspected.status_code == 422, suspected.text
    assert suspected.json()["detail"] == NOTHING_LEFT_TO_RECORD_DETAIL
    assert await task_status(duty.id) == "PENDING"
    stale = await record_batch_duty(client, s, duty, [first])
    assert stale.status_code == 409, stale.text

    closed = await record_batch_duty(client, s, duty, [])
    assert closed.status_code == 201, closed.text
    assert closed.json() == []
    assert await task_status(duty.id) == "DONE"
    assert [await doses_of(animal_id, "Goat Pox") for animal_id in s.animals] == [1, 1]


async def test_only_a_dose_since_arrival_of_the_duty_vaccine_leaves_an_animal_out(
    client: httpx.AsyncClient,
) -> None:
    """A dose recorded per animal since arrival counts like a round dose; a
    dose of another vaccine does not, and neither does the seller's dose
    dated before the purchase (the protocol gives its own)."""
    s = await scenario(client, "Goat Pox round (2025)", add=0)
    first, second, third = s.animals
    duty = s.duties["quarantine_goat_pox_vaccine"]

    def single(animal_id: int, on: date, template: str, **extra: object) -> dict[str, Any]:
        return {
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "product_name": "Camp dose",
            "schedule_template_name": template,
            "date": on.isoformat(),
            **extra,
        }

    camp = await client.post(
        "/api/health/events",
        json=single(first, today() - timedelta(days=3), "Goat Pox"),
        headers=s.headers,
    )
    assert camp.status_code == 201, camp.text
    other = await client.post(
        "/api/health/events",
        json=single(second, today() - timedelta(days=3), "PPR"),
        headers=s.headers,
    )
    assert other.status_code == 201, other.text
    seller = await client.post(
        "/api/health/events",
        json=single(
            third,
            s.arrived - timedelta(days=20),
            "Goat Pox",
            given_before_purchase=True,
            notes="seller's card",
        ),
        headers=s.headers,
    )
    assert seller.status_code == 201, seller.text

    review = await batch_review(client, s, duty)
    assert review.status_code == 200, review.text
    body = review.json()
    assert body["target_animal_ids"] == [second, third]
    assert [(item["animal_id"], item["date"]) for item in body["already_dosed"]] == [
        (first, (today() - timedelta(days=3)).isoformat())
    ]
    # Another duty's vaccine is not this duty's: the PPR duty lists everyone
    # but the animal dosed with PPR.
    ppr = await batch_review(client, s, s.duties["quarantine_ppr_vaccine"])
    assert ppr.status_code == 200, ppr.text
    assert ppr.json()["target_animal_ids"] == [first, third]


async def count_statements(client: httpx.AsyncClient, url: str, headers: Headers) -> int:
    statements: list[str] = []

    def capture(*args: object) -> None:
        statements.append(str(args[2]))

    engine = get_engine().sync_engine
    sa_event.listen(engine, "before_cursor_execute", capture)
    try:
        response = await client.get(url, headers=headers)
    finally:
        sa_event.remove(engine, "before_cursor_execute", capture)
    assert response.status_code == 200, response.text
    return len(statements)


async def test_the_batch_markers_cost_one_statement_for_the_whole_page(
    client: httpx.AsyncClient,
) -> None:
    one = await scenario(client, "Goat Pox round (2025)", count=1, add=1)
    one_read = await count_statements(client, f"/api/health/rounds/{one.round_id}", one.headers)
    headers = await owner_with_farm(client, email="second@farm.in", farm_name="Beta Farm")
    await make_herd_animal(client, headers, tag="HERD-1")
    round_id = await _seed_herd_round_task(headers, "Goat Pox round (2025)")
    batch_id = await purchase_batch(
        client, headers, today() - timedelta(days=ARRIVED_DAYS_AGO), count=6, sex="M"
    )
    await seed_quarantine_drench(batch_id)
    animals, _tags = await batch_animals(batch_id)
    added = await client.post(
        f"/api/health/rounds/{round_id}/targets",
        json={"animal_ids": animals, "reason": "Vet ordered", "quarantine_acknowledged": True},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    rows = {
        row["animal_id"]: row
        for row in (await client.get(f"/api/health/rounds/{round_id}", headers=headers)).json()[
            "targets"
        ]
    }
    assert all(len(rows[animal_id]["also_asked_by"]) == 1 for animal_id in animals)
    many_read = await count_statements(client, f"/api/health/rounds/{round_id}", headers)
    assert many_read == one_read


def test_the_et_tetanus_duty_is_the_only_protocol_duty_that_also_gives_tetanus() -> None:
    """Re-baselined by quarantine-v2 round A, repair 1 (S1): the protocol's
    combined ET + TT steps are dose 1 on day 4 and the booster on day 25."""
    from app.models import QUARANTINE_STEP_BY_KEY
    from app.models.helpers import QUARANTINE_PROTOCOL
    from app.services.health import title_gives_tetanus

    combined = [
        title for _day, _category, title in QUARANTINE_PROTOCOL if title_gives_tetanus(title)
    ]
    assert combined == [
        QUARANTINE_STEP_BY_KEY["quarantine_et_dose1"].title,
        QUARANTINE_STEP_BY_KEY["quarantine_et_booster"].title,
    ]
    assert title_gives_tetanus(f"[Batch #9] {QUARANTINE_STEP_BY_KEY['quarantine_et_dose1'].title}")
    # A supplier named after tetanus decides nothing.
    assert not title_gives_tetanus(
        "[Tetanus Traders #9] Day 30: vaccinate Goat Pox (live viral, SC)"
    )


SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parent.parent.parent
    / "frontend"
    / "src"
    / "lib"
    / "server-error-phrases.ts"
)


def test_the_empty_records_refusal_is_pinned_byte_exact_for_the_telugu_crew() -> None:
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    assert json.dumps(NOTHING_LEFT_TO_RECORD_DETAIL) in SERVER_ERROR_PHRASES_TS.read_text("utf-8")
