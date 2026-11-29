"""Exact public preview snapshots for capacity, saved cohorts and linked duties."""

from datetime import timedelta

import httpx
import pytest
from sqlalchemy import text

from app.db import get_sessionmaker
from app.models import Animal, Task
from app.utils import today

from .conftest import owner_with_farm
from .test_health_extended import get_batch, make_animal, make_batch
from .test_health_safety import _seed_herd_round_task


async def test_bucket_preview_accepts_exact_capacity_and_rejects_an_extra_animal(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="bulk-capacity@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        animals = [
            Animal(
                farm_id=farm_id,
                tag_number=f"PREVIEW-{number:03d}",
                name=f"Member {number}",
                breed="Osmanabadi",
                sex="F",
                source="PURCHASED",
                current_bucket="FOUNDATION",
                status="ACTIVE",
            )
            for number in range(250)
        ]
        db.add_all(animals)
        await db.commit()
        expected_ids = [animal.id for animal in animals]
    payload = {"scope": "bucket", "bucket": "FOUNDATION"}
    admitted = await client.post("/api/health/events/preview", headers=owner, json=payload)
    assert admitted.status_code == 200, admitted.text
    snapshot = admitted.json()
    assert snapshot["target_animal_ids"] == expected_ids
    assert snapshot["target_count"] == snapshot["max_targets"] == 250
    assert snapshot["target_animal_ages_months"] == [None] * 250
    assert snapshot["target_animals"] == [
        {"id": animal_id, "tag_number": f"PREVIEW-{number:03d}", "name": f"Member {number}"}
        for number, animal_id in enumerate(expected_ids)
    ]
    await make_animal(client, owner, tag="PREVIEW-OVER-CAPACITY")
    over_capacity = await client.post("/api/health/events/preview", headers=owner, json=payload)
    assert over_capacity.status_code == 409, over_capacity.text
    assert "exceeds 250 animals" in over_capacity.json()["detail"]
    assert snapshot["already_recorded_count"] == 0


async def test_batch_preview_admits_the_largest_persistable_batch_key(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="bulk-batch-key@farm.in")
    async with get_sessionmaker()() as db:
        await db.execute(
            text("SELECT setval(pg_get_serial_sequence('purchase_batches', 'id'), :id, false)"),
            {"id": 2_147_483_647},
        )
        await db.commit()
    batch = await make_batch(client, owner, count=2)
    assert batch["id"] == 2_147_483_647
    detail = await get_batch(client, owner, batch["id"])
    response = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={"scope": "batch", "purchase_batch_id": batch["id"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["target_animal_ids"] == sorted(
        animal["id"] for animal in detail["animals"]
    )
    assert response.json()["purchase_batch_id"] == 2_147_483_647
    assert response.json()["target_count"] == 2 and response.json()["max_targets"] == 1000


async def test_linked_preview_admits_a_constraint_valid_restored_maximum_task_key(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="bulk-task-key@farm.in")
    batch = await make_batch(client, owner, count=2)
    detail = await get_batch(client, owner, batch["id"])
    source_id = next(task["id"] for task in detail["tasks"] if task["category"] == "VACCINE")
    async with get_sessionmaker()() as db:
        source = await db.get(Task, source_id)
        assert source is not None and source.status == "PENDING"
        # Restored pending programme provenance, not a fabricated completion.
        # No constraints are disabled and the actual generated donor survives.
        db.add(
            Task(
                id=2_147_483_647,
                farm_id=source.farm_id,
                title=source.title,
                title_key=source.title_key,
                title_args=source.title_args.copy(),
                due_date=source.due_date,
                status="PENDING",
                category=source.category,
                purchase_batch_id=source.purchase_batch_id,
                auto_generated=source.auto_generated,
                assigned_role_id=source.assigned_role_id,
            )
        )
        await db.commit()
    response = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={"scope": "batch", "purchase_batch_id": batch["id"], "task_id": 2_147_483_647},
    )
    assert response.status_code == 200, response.text
    assert response.json()["task_id"] == 2_147_483_647
    assert response.json()["target_animal_ids"] == sorted(
        animal["id"] for animal in detail["animals"]
    )


async def test_round_preview_preserves_declared_members_exclusions_and_component_evidence(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="bulk-round-cohort@farm.in")
    members = [
        await make_animal(
            client,
            owner,
            tag=f"ROUND-MEMBER-{number}",
            date_of_birth=(today() - timedelta(days=400)).isoformat(),
        )
        for number in range(3)
    ]
    covered_id, excluded_id, untreated_id = [member["id"] for member in members]
    task_id = await _seed_herd_round_task(
        owner, "ET + HS pre-monsoon round (2026) — all animals", initialize=False
    )
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=owner)
    assert started.status_code == 200 and started.json()["total_targets"] == 3, started.text
    await make_animal(client, owner, tag="ROUND-AFTER-SNAPSHOT")
    exclusion = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        headers=owner,
        json={"animal_ids": [excluded_id], "reason": "Vet deferred treatment for this member"},
    )
    assert exclusion.status_code == 200, exclusion.text
    recorded = await client.post(
        "/api/health/events",
        headers=owner,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "expected_animal_ids": [covered_id],
            "type": "VACCINE",
            "disease_target": "ET",
        },
    )
    assert recorded.status_code == 201, recorded.text
    preview = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": "Enterotoxaemia (ET)",
        },
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["target_animal_ids"] == [untreated_id]
    assert preview.json()["target_count"] == 1
    assert preview.json()["round_component"] == "Enterotoxaemia (ET)"


async def test_preview_rejects_nonrequired_round_components_and_mismatched_batch_duties(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="bulk-preview-admission@farm.in")
    await make_animal(client, owner, tag="PREVIEW-FOUNDATION")
    round_id = await _seed_herd_round_task(owner, "ET + HS pre-monsoon round (2026) — all animals")
    wrong_component = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": round_id,
            "round_component": "Peste des Petits Ruminants (PPR)",
        },
    )
    assert wrong_component.status_code == 422, wrong_component.text
    assert wrong_component.json()["detail"] == "Select a required round component"
    batch = await make_batch(client, owner, count=1)
    detail = await get_batch(client, owner, batch["id"])
    task_id = next(task["id"] for task in detail["tasks"] if task["category"] == "VACCINE")
    wrong_scope = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={"scope": "bucket", "bucket": "FOUNDATION", "task_id": task_id},
    )
    assert wrong_scope.status_code == 422, wrong_scope.text
    assert wrong_scope.json()["detail"] == "Health preview scope must match the linked batch"
    other_batch = await make_batch(client, owner, count=1)
    wrong_batch = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={
            "scope": "batch",
            "purchase_batch_id": other_batch["id"],
            "task_id": task_id,
        },
    )
    assert wrong_batch.status_code == 422, wrong_batch.text
    assert wrong_batch.json()["detail"] == "Health preview scope must match the linked batch"
    nonherd_component = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={
            "scope": "batch",
            "purchase_batch_id": batch["id"],
            "task_id": task_id,
            "round_component": "Enterotoxaemia (ET)",
        },
    )
    assert nonherd_component.status_code == 422, nonherd_component.text
    assert nonherd_component.json()["detail"] == "Round component requires a herd duty"


# health-05 (be-health-cadence-7, x-performance-1): a herd round's pen may hold
# more uncovered animals than one reviewed set carries (MAX_BULK_BUCKET_TARGETS).
# The whole-pen preview refused it with a 409 that told the operator to split the
# pen, with no way to split it, so the round could never be completed.


async def _seed_pen(farm_id: int, count: int, *, prefix: str) -> list[int]:
    async with get_sessionmaker()() as db:
        animals = [
            Animal(
                farm_id=farm_id,
                tag_number=f"{prefix}-{number:03d}",
                breed="Osmanabadi",
                sex="F",
                source="PURCHASED",
                current_bucket="FOUNDATION",
                status="ACTIVE",
            )
            for number in range(count)
        ]
        db.add_all(animals)
        await db.commit()
        return [animal.id for animal in animals]


def _round_preview(task_id: int, **extra: object) -> dict[str, object]:
    return {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "task_id": task_id,
        "round_component": "PPR",
        **extra,
    }


def _round_record(task_id: int, animal_ids: list[int]) -> dict[str, object]:
    return {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "task_id": task_id,
        "expected_animal_ids": animal_ids,
        "type": "VACCINE",
        "disease_target": "PPR",
    }


async def test_herd_round_partial_preview_completes_a_pen_above_the_cap_in_chunks(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="bulk-round-chunks@farm.in")
    pen = await _seed_pen(int(owner["X-Farm-Id"]), 260, prefix="CHUNK")
    task_id = await _seed_herd_round_task(owner, "PPR round")

    # Without the opt-in the whole-pen review keeps its cap.
    whole = await client.post(
        "/api/health/events/preview", headers=owner, json=_round_preview(task_id)
    )
    assert whole.status_code == 409, whole.text
    assert "exceeds 250 animals" in whole.json()["detail"]

    first = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json=_round_preview(task_id, allow_partial=True),
    )
    assert first.status_code == 200, first.text
    chunk = first.json()
    assert chunk["target_animal_ids"] == pen[:250]
    assert chunk["target_count"] == chunk["max_targets"] == 250
    assert chunk["has_more"] is True
    assert chunk["matching_count"] == 260
    assert [animal["id"] for animal in chunk["target_animals"]] == pen[:250]
    assert len(chunk["target_animal_ages_months"]) == 250
    recorded = await client.post(
        "/api/health/events", headers=owner, json=_round_record(task_id, chunk["target_animal_ids"])
    )
    assert recorded.status_code == 201, recorded.text
    assert len(recorded.json()) == 250
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None and task.status == "PENDING"

    # Coverage is cumulative: the next review is the rest of the pen.
    second = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json=_round_preview(task_id, allow_partial=True),
    )
    assert second.status_code == 200, second.text
    rest = second.json()
    assert rest["target_animal_ids"] == pen[250:]
    assert rest["target_count"] == 10
    assert rest["has_more"] is False
    assert rest["matching_count"] == 10
    finished = await client.post(
        "/api/health/events", headers=owner, json=_round_record(task_id, rest["target_animal_ids"])
    )
    assert finished.status_code == 201, finished.text
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None and task.status == "DONE"
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=owner)
    assert progress.status_code == 200, progress.text
    assert progress.json()["covered_targets"] == 260
    assert progress.json()["remaining_units"] == 0


async def test_partial_preview_count_is_bounded(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import health as health_api

    owner = await owner_with_farm(client, email="bulk-round-count-bound@farm.in")
    await _seed_pen(int(owner["X-Farm-Id"]), 260, prefix="BOUND")
    task_id = await _seed_herd_round_task(owner, "PPR round")
    payload = _round_preview(task_id, allow_partial=True)

    monkeypatch.setattr(health_api, "MAX_PARTIAL_PREVIEW_MATCH_COUNT", 260)
    exact = await client.post("/api/health/events/preview", headers=owner, json=payload)
    assert exact.status_code == 200, exact.text
    assert exact.json()["has_more"] is True and exact.json()["matching_count"] == 260

    # Past the bound the count is unknown, never a wrong figure.
    monkeypatch.setattr(health_api, "MAX_PARTIAL_PREVIEW_MATCH_COUNT", 259)
    beyond = await client.post("/api/health/events/preview", headers=owner, json=payload)
    assert beyond.status_code == 200, beyond.text
    assert beyond.json()["has_more"] is True
    assert beyond.json()["matching_count"] is None
    assert beyond.json()["target_count"] == 250


async def test_allow_partial_is_refused_outside_a_started_herd_round(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client, email="bulk-round-partial-scope@farm.in")
    await _seed_pen(int(owner["X-Farm-Id"]), 3, prefix="SCOPE")

    # An unlinked (ad-hoc) bucket review keeps its exact 250 snapshot unless
    # it names the event's type, date and product (hfu-10): those are how
    # its recorded sets drop out of the next review.
    unlinked = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={"scope": "bucket", "bucket": "FOUNDATION", "allow_partial": True},
    )
    assert unlinked.status_code == 422, unlinked.text
    repeat_check = {"type": "TREATMENT", "date": today().isoformat(), "product_name": "Ivermectin"}
    pen_sets = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "allow_partial": True,
            "repeat_check": repeat_check,
        },
    )
    assert pen_sets.status_code == 200, pen_sets.text
    assert pen_sets.json()["target_count"] == 3
    assert pen_sets.json()["has_more"] is False and pen_sets.json()["matching_count"] == 3

    batch = await make_batch(client, owner, count=2)
    # A batch keeps its whole quarantine set, linked or not, product or not.
    for unlinked_batch in (
        {"scope": "batch", "purchase_batch_id": batch["id"], "allow_partial": True},
        {
            "scope": "batch",
            "purchase_batch_id": batch["id"],
            "allow_partial": True,
            "repeat_check": repeat_check,
        },
    ):
        refused = await client.post(
            "/api/health/events/preview", headers=owner, json=unlinked_batch
        )
        assert refused.status_code == 422, refused.text
    detail = await get_batch(client, owner, batch["id"])
    protocol_id = next(task["id"] for task in detail["tasks"] if task["category"] == "VACCINE")
    protocol = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json={
            "scope": "batch",
            "purchase_batch_id": batch["id"],
            "task_id": protocol_id,
            "allow_partial": True,
        },
    )
    assert protocol.status_code == 422, protocol.text
    assert protocol.json()["detail"] == "Partial review applies only to a herd round"

    unstarted_id = await _seed_herd_round_task(owner, "PPR round", initialize=False)
    unstarted = await client.post(
        "/api/health/events/preview",
        headers=owner,
        json=_round_preview(unstarted_id, allow_partial=True),
    )
    assert unstarted.status_code == 409, unstarted.text
    assert unstarted.json()["detail"] == "Start the herd round before reviewing targets"

    # A plain preview reports no chunking.
    started_id = await _seed_herd_round_task(owner, "PPR round")
    plain = await client.post(
        "/api/health/events/preview", headers=owner, json=_round_preview(started_id)
    )
    assert plain.status_code == 200, plain.text
    assert plain.json()["has_more"] is False
    assert plain.json()["matching_count"] is None
