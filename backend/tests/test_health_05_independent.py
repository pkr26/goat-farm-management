"""health-05 independent verification: herd-round pens above 250 in sets.

be-health-cadence-7 / x-performance-1: a herd round's bucket preview refused
any pen with more than MAX_BULK_BUCKET_TARGETS (250) animals still needing the
round's dose, so FMD, PPR, ET + HS or deworming rounds on a commercial pen
(300 does in FOUNDATION, 400 male kids) could never be completed. An opt-in
``allow_partial`` herd-round preview now returns the pen's next set (first
250 in animal-id order), ``has_more`` and a bounded ``matching_count``.

These cases aim at what the implementer's tests do not pin: the boundaries
(exactly 250, 251), neighbouring pens of the same round, exclusions, culled
animals and late arrivals inside the pen, combined (ET + HS) and deworming
rounds, a farm-born kids' young-stock round (health-03), a set reviewed twice
by two operators, tenancy and permissions, and the unchanged ad-hoc cap.
"""

from datetime import date

import httpx
import pytest
from sqlalchemy import func, select, update

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, HealthRoundCoverage, Task, VaccineTemplate
from app.utils import today

from .conftest import owner_with_farm
from .test_cadence import age_farm_creation, freeze_business_date, herd_rounds, run_ensure
from .test_health_extended import get_batch, make_batch
from .test_rbac import role_id, worker_headers

ET_NAME = "Enterotoxaemia (ET)"

PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"


async def _seed(
    farm_id: int,
    count: int,
    *,
    prefix: str,
    bucket: str = "FOUNDATION",
    sex: str = "F",
    source: str = "PURCHASED",
    born: date | None = None,
) -> list[int]:
    async with get_sessionmaker()() as db:
        animals = [
            Animal(
                farm_id=farm_id,
                tag_number=f"{prefix}-{number:03d}",
                breed="Osmanabadi",
                sex=sex,
                source=source,
                date_of_birth=born,
                current_bucket=bucket,
                status="ACTIVE",
            )
            for number in range(count)
        ]
        db.add_all(animals)
        await db.commit()
        return [animal.id for animal in animals]


async def _round(
    farm_id: int, title: str, *, category: str = "VACCINE", initialize: bool = True
) -> int:
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=today(),
            status="PENDING",
            category=category,
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        if initialize:
            from app.services.health_rounds import ensure_round_snapshot

            await ensure_round_snapshot(db, task)
        await db.commit()
        return task.id


def _target(
    task_id: int, component: str, *, bucket: str = "FOUNDATION", partial: bool = True
) -> dict[str, object]:
    body: dict[str, object] = {
        "scope": "bucket",
        "bucket": bucket,
        "task_id": task_id,
        "round_component": component,
    }
    if partial:
        body["allow_partial"] = True
    return body


def _record(
    task_id: int,
    ids: list[int],
    component: str,
    *,
    bucket: str = "FOUNDATION",
    kind: str = "VACCINE",
    on: date | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "scope": "bucket",
        "bucket": bucket,
        "task_id": task_id,
        "expected_animal_ids": ids,
        "type": kind,
        "disease_target": component,
        "schedule_template_name": component,
    }
    if on is not None:
        body["date"] = on.isoformat()
    return body


async def _status(task_id: int) -> str:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task.status


async def _counts(task_id: int) -> tuple[int, int]:
    """(the round's coverage rows, health events on the round's farm)."""
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        coverage = (
            await db.execute(
                select(func.count())
                .select_from(HealthRoundCoverage)
                .where(HealthRoundCoverage.task_id == task_id)
            )
        ).scalar_one()
        events = (
            await db.execute(
                select(func.count())
                .select_from(HealthEvent)
                .where(HealthEvent.farm_id == task.farm_id)
            )
        ).scalar_one()
        return int(coverage), int(events)


async def _chunk(
    client: httpx.AsyncClient, headers: dict[str, str], body: dict[str, object]
) -> dict[str, object]:
    response = await client.post(PREVIEW, headers=headers, json=body)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


def _ids(chunk: dict[str, object]) -> list[int]:
    ids = chunk["target_animal_ids"]
    assert isinstance(ids, list)
    return [int(item) for item in ids]


async def test_a_round_over_two_pens_closes_only_after_every_set_of_both(
    client: httpx.AsyncClient,
) -> None:
    """The failure scenario end to end, plus a neighbouring pen of the same
    round: the big pen's count never includes the other pen's animals, and
    neither pen's last set closes the round while the other still needs it."""
    owner = await owner_with_farm(client, email="h05-two-pens@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    does = await _seed(farm_id, 300, prefix="DOE")
    bucks = await _seed(farm_id, 30, prefix="BUCK", bucket="MALE_KIDS", sex="M")
    task_id = await _round(farm_id, "PPR round")

    # The exact finding: the whole-pen review still refuses 300 does.
    refused = await client.post(PREVIEW, headers=owner, json=_target(task_id, "PPR", partial=False))
    assert refused.status_code == 409, refused.text

    first = await _chunk(client, owner, _target(task_id, "PPR"))
    assert _ids(first) == does[:250]
    assert first["has_more"] is True
    assert first["matching_count"] == 300  # not 330: MALE_KIDS is another pen
    assert first["target_count"] == 250
    assert first["bucket"] == "FOUNDATION" and first["round_component"] == "PPR"
    recorded = await client.post(EVENTS, headers=owner, json=_record(task_id, _ids(first), "PPR"))
    assert recorded.status_code == 201, recorded.text
    assert len(recorded.json()) == 250

    # The small pen of the same round: one set, flagged as the last.
    small = await _chunk(client, owner, _target(task_id, "PPR", bucket="MALE_KIDS"))
    assert _ids(small) == bucks
    assert small["has_more"] is False and small["matching_count"] == 30
    small_rec = await client.post(
        EVENTS, headers=owner, json=_record(task_id, bucks, "PPR", bucket="MALE_KIDS")
    )
    assert small_rec.status_code == 201, small_rec.text
    # The small pen's last set does not close a round the big pen still owes.
    assert await _status(task_id) == "PENDING"
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=owner)
    assert progress.status_code == 200, progress.text
    assert progress.json()["covered_targets"] == 280
    assert progress.json()["remaining_units"] == 50

    rest = await _chunk(client, owner, _target(task_id, "PPR"))
    assert _ids(rest) == does[250:]
    assert rest["has_more"] is False and rest["matching_count"] == 50
    done = await client.post(EVENTS, headers=owner, json=_record(task_id, _ids(rest), "PPR"))
    assert done.status_code == 201, done.text
    assert await _status(task_id) == "DONE"
    # Exactly one dose per animal: no set was recorded twice.
    assert await _counts(task_id) == (330, 330)

    # The finished round's review is refused, not offered as a fresh set.
    after = await client.post(PREVIEW, headers=owner, json=_target(task_id, "PPR"))
    assert after.status_code == 409, after.text


async def test_exactly_250_is_one_last_set_and_251_is_two(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="h05-boundary@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    at_cap = await _seed(farm_id, 250, prefix="CAP")
    cap_round = await _round(farm_id, "PPR round")

    whole = await _chunk(client, owner, _target(cap_round, "PPR", partial=False))
    assert _ids(whole) == at_cap
    assert whole["has_more"] is False and whole["matching_count"] is None
    partial = await _chunk(client, owner, _target(cap_round, "PPR"))
    assert _ids(partial) == at_cap
    assert partial["has_more"] is False
    assert partial["matching_count"] == 250
    assert partial["target_count"] == partial["max_targets"] == 250

    owner_b = await owner_with_farm(client, email="h05-boundary-b@farm.in", farm_name="B")
    farm_b = int(owner_b["X-Farm-Id"])
    over = await _seed(farm_b, 251, prefix="OVER")
    over_round = await _round(farm_b, "PPR round")
    refused = await client.post(
        PREVIEW, headers=owner_b, json=_target(over_round, "PPR", partial=False)
    )
    assert refused.status_code == 409, refused.text
    first = await _chunk(client, owner_b, _target(over_round, "PPR"))
    assert _ids(first) == over[:250]
    assert first["has_more"] is True and first["matching_count"] == 251
    first_rec = await client.post(
        EVENTS, headers=owner_b, json=_record(over_round, _ids(first), "PPR")
    )
    assert first_rec.status_code == 201, first_rec.text
    assert await _status(over_round) == "PENDING"
    last = await _chunk(client, owner_b, _target(over_round, "PPR"))
    assert _ids(last) == [over[250]]
    assert last["has_more"] is False and last["matching_count"] == 1
    # Once the pen fits one set, the plain whole-pen review works again too.
    plain = await _chunk(client, owner_b, _target(over_round, "PPR", partial=False))
    assert _ids(plain) == [over[250]]
    last_rec = await client.post(
        EVENTS, headers=owner_b, json=_record(over_round, [over[250]], "PPR")
    )
    assert last_rec.status_code == 201, last_rec.text
    assert await _status(over_round) == "DONE"


async def test_sets_skip_excluded_culled_and_post_snapshot_animals(
    client: httpx.AsyncClient,
) -> None:
    """Only the round's own listed, non-excluded, ACTIVE, uncovered animals are
    offered and counted; a doe that arrived after the snapshot is not slipped
    into a set, and the round still closes when the listed ones are done."""
    owner = await owner_with_farm(client, email="h05-mixed@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 260, prefix="MIX")
    task_id = await _round(farm_id, "PPR round")
    late = await _seed(farm_id, 5, prefix="LATE")

    excluded = pen[10:13]
    exclusion = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        headers=owner,
        json={"animal_ids": excluded, "reason": "Vet: too weak to vaccinate this week"},
    )
    assert exclusion.status_code == 200, exclusion.text
    culled = pen[20:22]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id.in_(culled)).values(status="CULLED", status_date=today())
        )
        await db.commit()

    eligible = [animal for animal in pen if animal not in excluded and animal not in culled]
    assert len(eligible) == 255
    first = await _chunk(client, owner, _target(task_id, "PPR"))
    assert _ids(first) == eligible[:250]
    assert first["has_more"] is True and first["matching_count"] == 255
    assert not set(_ids(first)) & set(excluded + culled + late)
    first_rec = await client.post(EVENTS, headers=owner, json=_record(task_id, _ids(first), "PPR"))
    assert first_rec.status_code == 201, first_rec.text

    rest = await _chunk(client, owner, _target(task_id, "PPR"))
    assert _ids(rest) == eligible[250:]
    assert rest["has_more"] is False and rest["matching_count"] == 5
    rest_rec = await client.post(EVENTS, headers=owner, json=_record(task_id, _ids(rest), "PPR"))
    assert rest_rec.status_code == 201, rest_rec.text
    # A culled round target still needs an attributed exclusion (the round's
    # existing completion rule); the pen's sets are all recorded.
    assert await _status(task_id) == "PENDING"
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=owner)
    assert progress.json()["remaining_units"] == 2
    leftover = await client.post(PREVIEW, headers=owner, json=_target(task_id, "PPR"))
    assert leftover.status_code == 400, leftover.text
    departed = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        headers=owner,
        json={"animal_ids": culled, "reason": "Culled before vaccination"},
    )
    assert departed.status_code == 200, departed.text
    assert await _status(task_id) == "DONE"


async def test_combined_round_sets_each_component_on_its_own(
    client: httpx.AsyncClient,
) -> None:
    """ET + HS: recording the pen's ET sets leaves the HS sets untouched, and
    the round closes only when both components are recorded for every doe."""
    owner = await owner_with_farm(client, email="h05-et-hs@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 260, prefix="ETHS")
    task_id = await _round(farm_id, "ET + HS pre-monsoon round (2026) — all animals")

    et_first = await _chunk(client, owner, _target(task_id, ET))
    assert _ids(et_first) == pen[:250] and et_first["matching_count"] == 260
    et_rec = await client.post(EVENTS, headers=owner, json=_record(task_id, _ids(et_first), ET))
    assert et_rec.status_code == 201, et_rec.text

    hs_first = await _chunk(client, owner, _target(task_id, HS))
    assert _ids(hs_first) == pen[:250]
    assert hs_first["has_more"] is True and hs_first["matching_count"] == 260
    et_rest = await _chunk(client, owner, _target(task_id, ET))
    assert _ids(et_rest) == pen[250:] and et_rest["has_more"] is False

    et_done = await client.post(EVENTS, headers=owner, json=_record(task_id, pen[250:], ET))
    assert et_done.status_code == 201, et_done.text
    # Every doe has ET now, but none has HS: the round must stay open.
    assert await _status(task_id) == "PENDING"
    hs_rec = await client.post(EVENTS, headers=owner, json=_record(task_id, _ids(hs_first), HS))
    assert hs_rec.status_code == 201, hs_rec.text
    assert await _status(task_id) == "PENDING"
    hs_rest = await _chunk(client, owner, _target(task_id, HS))
    assert _ids(hs_rest) == pen[250:]
    hs_done = await client.post(EVENTS, headers=owner, json=_record(task_id, pen[250:], HS))
    assert hs_done.status_code == 201, hs_done.text
    assert await _status(task_id) == "DONE"
    assert await _counts(task_id) == (520, 520)


async def test_deworming_round_is_recorded_in_sets(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client, email="h05-deworm@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    kids = await _seed(farm_id, 400, prefix="MK", bucket="MALE_KIDS", sex="M")
    task_id = await _round(
        farm_id,
        "Deworming round (June 2026) — adults; kids 1–6 months every 3 months",
        category="DEWORMING",
    )
    seen: list[int] = []
    for expected_more, expected_count in ((True, 400), (False, 150)):
        chunk = await _chunk(client, owner, _target(task_id, "Deworming", bucket="MALE_KIDS"))
        assert chunk["has_more"] is expected_more
        assert chunk["matching_count"] == expected_count
        recorded = await client.post(
            EVENTS,
            headers=owner,
            json=_record(task_id, _ids(chunk), "Deworming", bucket="MALE_KIDS", kind="DEWORMING"),
        )
        assert recorded.status_code == 201, recorded.text
        seen.extend(_ids(chunk))
    assert seen == kids
    assert await _status(task_id) == "DONE"


async def test_young_stock_round_for_a_large_kid_crop_is_recorded_in_sets(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """health-03's farm-born kids' first-dose round is a herd round too: a
    260-kid crop must be completable, one set of one component at a time."""
    owner = await owner_with_farm(client, email="h05-kids@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    kids = await _seed(
        farm_id,
        260,
        prefix="KID",
        bucket="MALE_KIDS",
        sex="M",
        source="BORN",
        born=date(2025, 7, 26),
    )
    # herd-round-deferrals-and-spacing re-baseline: the crop's ET course is on
    # record, so no kids' ET round asks their ET while the 4-month round asks
    # their FMD (the one deferral rule holds FMD 7 days after an ET ask).
    async with get_sessionmaker()() as db:
        et = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == ET_NAME))
        ).scalar_one()
        db.add_all(
            HealthEvent(
                farm_id=farm_id,
                animal_id=kid,
                date=on,
                type="VACCINE",
                disease_target=ET_NAME,
                schedule_template_name=et.name,
                schedule_template_id=et.id,
            )
            for kid in kids
            for on in (date(2025, 9, 24), date(2025, 10, 22))
        )
        await db.commit()
    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    # health-07: the 4-month round.
    (first_dose,) = [
        task
        for task in await herd_rounds(farm_id, "young_stock_first_dose_round")
        if task.title_args["components"] == ["FMD", "PPR", "Goat Pox"]
    ]
    components = list(first_dose.title_args["components"])
    assert components == ["FMD", "PPR", "Goat Pox"]

    for component in components:
        chunk = await _chunk(client, owner, _target(first_dose.id, component, bucket="MALE_KIDS"))
        assert _ids(chunk) == kids[:250]
        assert chunk["has_more"] is True and chunk["matching_count"] == 260
        recorded = await client.post(
            EVENTS,
            headers=owner,
            json=_record(
                first_dose.id, _ids(chunk), component, bucket="MALE_KIDS", on=date(2025, 12, 2)
            ),
        )
        assert recorded.status_code == 201, (component, recorded.text)
        assert await _status(first_dose.id) == "PENDING"
    for component in components:
        rest = await _chunk(client, owner, _target(first_dose.id, component, bucket="MALE_KIDS"))
        assert _ids(rest) == kids[250:]
        assert rest["has_more"] is False and rest["matching_count"] == 10
        recorded = await client.post(
            EVENTS,
            headers=owner,
            json=_record(
                first_dose.id, kids[250:], component, bucket="MALE_KIDS", on=date(2025, 12, 2)
            ),
        )
        assert recorded.status_code == 201, (component, recorded.text)
    assert await _status(first_dose.id) == "DONE"


async def test_a_set_reviewed_by_two_operators_is_recorded_once(
    client: httpx.AsyncClient,
) -> None:
    """Two workers review the same first set; the second save must not book a
    second dose for the 250 does the first save already covered."""
    owner = await owner_with_farm(client, email="h05-twice@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    pen = await _seed(farm_id, 270, prefix="TWICE")
    task_id = await _round(farm_id, "PPR round")
    vet, _vet_id = await worker_headers(client, owner, "VET", "h05-vet-twice@farm.in")
    # The vet may record only a duty assigned to the vet's role.
    vet_role = await role_id(client, owner, "VET")
    async with get_sessionmaker()() as db:
        await db.execute(update(Task).where(Task.id == task_id).values(assigned_role_id=vet_role))
        await db.commit()

    mine = await _chunk(client, owner, _target(task_id, "PPR"))
    theirs = await _chunk(client, vet, _target(task_id, "PPR"))
    # A review writes nothing, so it is the same set for both.
    assert _ids(mine) == _ids(theirs) == pen[:250]
    assert await _counts(task_id) == (0, 0)

    first = await client.post(EVENTS, headers=owner, json=_record(task_id, _ids(mine), "PPR"))
    assert first.status_code == 201, first.text
    second = await client.post(EVENTS, headers=vet, json=_record(task_id, _ids(theirs), "PPR"))
    assert second.status_code == 409, second.text
    assert await _counts(task_id) == (250, 250)
    # The vet's fresh review is the rest of the pen.
    fresh = await _chunk(client, vet, _target(task_id, "PPR"))
    assert _ids(fresh) == pen[250:]
    assert fresh["has_more"] is False and fresh["matching_count"] == 20


async def test_partial_review_honours_tenancy_and_permissions(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="h05-tenant-a@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _seed(farm_id, 260, prefix="TEN")
    task_id = await _round(farm_id, "PPR round")

    # Another farm cannot page through this farm's round.
    other = await owner_with_farm(client, email="h05-tenant-b@farm.in", farm_name="Other")
    await _seed(int(other["X-Farm-Id"]), 3, prefix="OTH")
    foreign = await client.post(PREVIEW, headers=other, json=_target(task_id, "PPR"))
    assert foreign.status_code == 409, foreign.text
    assert foreign.json()["detail"] == "Linked health task is not pending or compatible"
    assert "matching_count" not in foreign.json()

    # health.view without health.manage (the procurement officer) cannot review.
    buyer, _buyer_id = await worker_headers(client, owner, "BUYER", "h05-buyer@farm.in")
    forbidden = await client.post(PREVIEW, headers=buyer, json=_target(task_id, "PPR"))
    assert forbidden.status_code == 403, forbidden.text

    # The vet (health.manage) gets the same set the owner does.
    vet, _vet_id = await worker_headers(client, owner, "VET", "h05-vet@farm.in")
    vet_chunk = await _chunk(client, vet, _target(task_id, "PPR"))
    owner_chunk = await _chunk(client, owner, _target(task_id, "PPR"))
    assert vet_chunk == owner_chunk
    assert vet_chunk["has_more"] is True and vet_chunk["matching_count"] == 260


async def test_ad_hoc_and_non_round_reviews_keep_the_exact_whole_scope_snapshot(
    client: httpx.AsyncClient,
) -> None:
    """The cap for unlinked pen treatments is unchanged, and allow_partial
    never turns a non-round duty or a batch's quarantine set into sets."""
    owner = await owner_with_farm(client, email="h05-adhoc@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _seed(farm_id, 260, prefix="ADHOC")

    for body in (
        {"scope": "bucket", "bucket": "FOUNDATION"},
        {"scope": "bucket", "bucket": "FOUNDATION", "allow_partial": False},
    ):
        capped = await client.post(PREVIEW, headers=owner, json=body)
        assert capped.status_code == 409, capped.text
        assert "exceeds 250 animals" in capped.json()["detail"]
    unlinked = await client.post(
        PREVIEW,
        headers=owner,
        json={"scope": "bucket", "bucket": "FOUNDATION", "allow_partial": True},
    )
    assert unlinked.status_code == 422, unlinked.text
    # A JSON null is not a bool: the strict flag refuses it too.
    nulled = await client.post(
        PREVIEW,
        headers=owner,
        json={**_target(1, "PPR", partial=False), "allow_partial": None},
    )
    assert nulled.status_code == 422, nulled.text

    # A batch protocol duty linked to a pen review keeps its own 422.
    batch = await make_batch(client, owner, count=2)
    detail = await get_batch(client, owner, batch["id"])
    protocol_id = next(task["id"] for task in detail["tasks"] if task["category"] == "VACCINE")
    pen_on_protocol = await client.post(
        PREVIEW,
        headers=owner,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": protocol_id,
            "allow_partial": True,
        },
    )
    assert pen_on_protocol.status_code == 422, pen_on_protocol.text
    # The batch preview itself, unflagged, is unchanged.
    batch_review = await _chunk(
        client,
        owner,
        {"scope": "batch", "purchase_batch_id": batch["id"], "task_id": protocol_id},
    )
    assert batch_review["has_more"] is False and batch_review["matching_count"] is None
    assert batch_review["target_count"] == 2


async def test_repeated_partial_reviews_are_stable_and_write_nothing(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="h05-stable@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    await _seed(farm_id, 255, prefix="STABLE")
    task_id = await _round(farm_id, "PPR round")
    first = await _chunk(client, owner, _target(task_id, "PPR"))
    again = await _chunk(client, owner, _target(task_id, "PPR"))
    assert first == again
    assert await _counts(task_id) == (0, 0)
    assert await _status(task_id) == "PENDING"
    # A set not taken from the head of the pen is still a valid subset: the
    # writer accepts any listed, uncovered animals, and the next review is
    # whatever is left, in id order.
    tail = _ids(first)[200:]
    recorded = await client.post(EVENTS, headers=owner, json=_record(task_id, tail, "PPR"))
    assert recorded.status_code == 201, recorded.text
    after = await _chunk(client, owner, _target(task_id, "PPR"))
    assert after["has_more"] is False and after["matching_count"] == 205
    assert set(_ids(after)).isdisjoint(tail)
