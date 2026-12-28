"""Observable health lookup, retained-cohort and progress-read contracts."""

from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.health import _round_out
from app.db import get_sessionmaker
from app.models import Animal, Farm, HealthRound, Task
from app.schemas.health import HealthRoundOut
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_health_extended import make_animal, make_batch
from .test_health_safety import _seed_herd_round_task


async def _retained_progress(db: AsyncSession, task: Task) -> HealthRoundOut:
    try:
        return await _round_out(db, task)
    except AttributeError as exc:
        if exc.obj is not None or exc.name not in {"required_components", "snapshot_at"}:
            raise
        pytest.fail("A retained uninitialized herd duty has a valid empty progress response")


@pytest.mark.parametrize("endpoint", ["animals", "purchase-batches"])
async def test_health_lookup_reports_fifty_by_default_and_accepts_exactly_one_hundred(
    client: httpx.AsyncClient, endpoint: str
) -> None:
    headers = await owner_with_farm(client)
    animal = await make_animal(client, headers, tag="LOOKUP-REGISTERED")
    batch = await make_batch(client, headers, count=1, create_animals=True)
    read = await client.get(f"/api/health/{endpoint}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["limit"] == 50
    assert read.json()["offset"] == 0
    if endpoint == "animals":
        assert read.json()["total"] == 2
        assert animal["id"] in {row["id"] for row in read.json()["animals"]}
    else:
        assert read.json()["batches"] == [{"id": batch["id"], "active_quarantine_animal_count": 1}]
    ceiling = await client.get(f"/api/health/{endpoint}?limit=100", headers=headers)
    assert ceiling.status_code == 200, ceiling.text
    assert ceiling.json()["limit"] == 100
    excessive = await client.get(f"/api/health/{endpoint}?limit=101", headers=headers)
    assert excessive.status_code == 422, excessive.text
    assert any(error["loc"] == ["query", "limit"] for error in excessive.json()["detail"])


async def test_retained_completed_round_has_no_invented_snapshot_or_counts(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, tag="LEGACY-AVAILABLE")
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=int(headers["X-Farm-Id"]),
            title="ET + HS pre-monsoon round (2025) — all animals",
            due_date=today(),
            category="VACCINE",
            status="DONE",
            auto_generated=True,
            completed_at=utcnow(),
        )
        db.add(task)
        await db.commit()
        task_id = task.id
        native = await _retained_progress(db, task)
        assert native.limit == 100 and native.offset == 0
        assert native.initialized is False and native.snapshot_at is None
        assert (native.total_targets, native.excluded_targets, native.covered_targets) == (0, 0, 0)
        assert native.remaining_units == 0 and native.available_additions == 1
        assert native.targets == []
        assert native.required_components == [
            "Enterotoxaemia (ET)",
            "Haemorrhagic Septicaemia (HS)",
        ]
    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["limit"] == 100 and read.json()["offset"] == 0
    assert read.json()["task_status"] == "DONE"
    assert read.json()["snapshot_at"] is None
    assert read.json()["remaining_units"] == 0


async def test_round_progress_keeps_exclusions_with_their_exact_cohort_and_member(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    first = await make_animal(client, headers, tag="COHORT-A")
    second = await make_animal(client, headers, tag="COHORT-B")
    round_a = await _seed_herd_round_task(headers, "ET + HS pre-monsoon round (2026) — all animals")
    entrant = await make_animal(client, headers, tag="COHORT-LATE")
    round_b = await _seed_herd_round_task(headers, "PPR vaccination round — all animals")
    for task_id, animal_id, reason in (
        (round_a, first["id"], "Vet deferred the first member of the ET/HS cohort"),
        (round_b, second["id"], "Vet separately deferred the second member of the PPR cohort"),
    ):
        response = await client.post(
            f"/api/health/rounds/{task_id}/exclusions",
            headers=headers,
            json={"animal_ids": [animal_id], "reason": reason},
        )
        assert response.status_code == 200, response.text
    read = await client.get(f"/api/health/rounds/{round_a}", headers=headers)
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["initialized"] is True and body["snapshot_at"] is not None
    assert isinstance(datetime.fromisoformat(body["snapshot_at"]), datetime)
    assert body["total_targets"] == 2 and body["excluded_targets"] == 1
    assert body["covered_targets"] == 0 and body["remaining_units"] == 2
    assert body["available_additions"] == 1
    assert [row["animal_id"] for row in body["targets"]] == [first["id"], second["id"]]
    assert entrant["id"] not in {row["animal_id"] for row in body["targets"]}
    excluded, included = body["targets"]
    assert excluded["exclusion_reason"] == "Vet deferred the first member of the ET/HS cohort"
    assert excluded["excluded_by_id"] is not None and excluded["excluded_at"] is not None
    assert included["exclusion_reason"] is None
    assert included["excluded_by_id"] is None and included["excluded_at"] is None
    assert excluded["covered_components"] == [] and included["covered_components"] == []
    page = await client.get(f"/api/health/rounds/{round_a}?limit=1&offset=1", headers=headers)
    assert page.status_code == 200, page.text
    assert page.json()["limit"] == 1 and page.json()["offset"] == 1
    assert [row["animal_id"] for row in page.json()["targets"]] == [second["id"]]
    assert page.json()["targets"][0]["exclusion_reason"] is None


@pytest.mark.parametrize("task_id", [0, 2_147_483_647], ids=["retained-zero", "int4-ceiling"])
async def test_round_lookup_obeys_positive_int4_boundary_for_real_retained_rows(
    client: httpx.AsyncClient, task_id: int
) -> None:
    headers = await owner_with_farm(client)
    async with get_sessionmaker()() as db:
        farm = (
            await db.execute(select(Farm).where(Farm.id == int(headers["X-Farm-Id"])))
        ).scalar_one()
        task = Task(
            id=task_id,
            farm_id=farm.id,
            title="PPR vaccination round — all animals",
            due_date=today(),
            category="VACCINE",
            status="DONE",
            auto_generated=True,
            completed_at=utcnow(),
        )
        db.add(task)
        await db.commit()
    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == (404 if task_id == 0 else 200), read.text
    if task_id != 0:
        assert read.json()["task_id"] == 2_147_483_647
        assert read.json()["initialized"] is False


async def _batch_animal_ids(batch_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )


async def test_round_progress_counts_batch_quarantine_apart_from_available_additions(
    client: httpx.AsyncClient,
) -> None:
    """health-02: available additions use the snapshot's own eligibility rule.

    Purchase-batch animals in quarantine follow their batch protocol and are
    reported separately; an animal imported straight into QUARANTINE (no
    batch, no protocol) is still an ordinary eligible addition."""
    headers = await owner_with_farm(client)
    member = await make_animal(client, headers, tag="ELIGIBLE-MEMBER")
    legacy = await _seed_herd_round_task(
        headers, "PPR vaccination round — all animals", initialize=False
    )
    task_id = await _seed_herd_round_task(headers, "PPR vaccination round — all animals")
    entrant = await make_animal(client, headers, tag="ELIGIBLE-ENTRANT")
    orphan = await make_animal(client, headers, tag="MIDQ-IMPORT", bucket="QUARANTINE")
    # quarantine-v2 round A, repair 1 re-baseline (S3): bought 11 days ago with
    # its day-4 drench a week old, so the vet's addition below is not refused
    # as near her drench.
    batch = await make_batch(
        client,
        headers,
        count=2,
        create_animals=True,
        date=(today() - timedelta(days=11)).isoformat(),
    )
    await seed_quarantine_drench(batch["id"])
    batch_ids = await _batch_animal_ids(batch["id"])
    assert len(batch_ids) == 2

    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == 200, read.text
    body = read.json()
    assert [row["animal_id"] for row in body["targets"]] == [member["id"]]
    assert body["available_additions"] == 2
    assert body["quarantine_animals"] == 2

    # An uninitialized legacy duty reports what a start would declare.
    pending = await client.get(f"/api/health/rounds/{legacy}", headers=headers)
    assert pending.status_code == 200, pending.text
    assert pending.json()["available_additions"] == 3
    assert pending.json()["quarantine_animals"] == 2

    # An operator can still add one quarantine animal explicitly, with a reason.
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        # hfu-04: a batch animal still in quarantine needs the vet's order.
        json={
            "animal_ids": [batch_ids[0]],
            "reason": "Vet asked to include this arrival",
            "quarantine_acknowledged": True,
        },
    )
    assert added.status_code == 200, added.text
    assert added.json()["quarantine_animals"] == 1
    assert added.json()["available_additions"] == 2
    added_row = next(row for row in added.json()["targets"] if row["animal_id"] == batch_ids[0])
    assert added_row["current_bucket"] == "QUARANTINE"
    assert entrant["id"] != orphan["id"]


async def test_round_start_refuses_a_cohort_made_only_of_batch_quarantine(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await make_batch(client, headers, count=3, create_animals=True)
    task_id = await _seed_herd_round_task(
        headers, "PPR vaccination round — all animals", initialize=False
    )
    before = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert before.status_code == 200, before.text
    assert before.json()["available_additions"] == 0
    assert before.json()["quarantine_animals"] == 3
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 422, started.text
    assert "outside batch quarantine" in started.json()["detail"]
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, task_id) is None
        task = await db.get(Task, task_id)
        assert task is not None and task.status == "PENDING"
