"""breeding-fu-02: the breeding-01 quarantine refusals, the profile's
pregnancy link and the gestation calibration.

* A dam that kidded in her purchase quarantine waits for her batch's release:
  her weaning duty cannot be completed or skipped before it, and a new
  pregnancy cannot be recorded for her. Each refusal now names that cause
  with the reason AWAITS_QUARANTINE_RELEASE, so the worker reads a localized
  sentence ("complete the release first") instead of the lifecycle family's
  "refresh and try again"; the weaning refusal is reworded to say so.
* The animal profile says whether a doe in the quarantine pen is waiting for
  her batch's pending release (awaits_batch_release): only then can a
  pregnancy be recorded for her there, so only then does the page link to it.
* The simulation calibration re-estimates gestation only from at least five
  observed herd services: one observed service among four estimated ones is
  no herd gestation length.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal, BreedingRecord, Farm, KiddingRecord, KidEntry, Task
from app.simulation.defaults import get_preset
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .test_breeding_extended import make_doe, post_kidding
from .test_breeding_unrecorded_service import (
    batch_tasks,
    breeding_tasks,
    buy_batch,
    by_key,
    iso,
    pin_tasks_today,
    record_pregnancy,
    recorded,
)
from .type_helpers import json_int, json_object

AWAITS = "AWAITS_QUARANTINE_RELEASE"
LIFECYCLE = "LIFECYCLE_CONFLICT"
WEANING_DETAIL = "The dam is waiting for her batch's quarantine release; complete the release first"
SKIP_DETAIL = (
    "This duty moves the dam and her kids on after their quarantine release; "
    "complete it once they are released"
)
SERVER_ERROR_PHRASES_TS = (
    Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "server-error-phrases.ts"
)


async def _dam_kidded_in_quarantine(
    client: httpx.AsyncClient, owner: dict[str, str]
) -> tuple[int, int, int]:
    """A doe bought in kid twelve days ago who kidded in quarantine: returns
    (farm id, dam id, breeding record id)."""
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=12)
    _batch_id, (dam,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, br["id"], date=iso(bought + timedelta(days=2)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    return farm_id, dam, json_int(br["id"])


async def test_the_weaning_of_a_dam_awaiting_her_release_names_the_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = await owner_with_farm(client)
    farm_id, _dam, br_id = await _dam_kidded_in_quarantine(client, owner)
    (weaning,) = by_key(await breeding_tasks(farm_id, br_id), "wean_kids")
    pin_tasks_today(monkeypatch, weaning.due_date)

    done = await client.post(f"/api/tasks/{weaning.id}/complete", headers=owner)
    assert done.status_code == 409, done.text
    assert done.json() == {"detail": WEANING_DETAIL, "code": LIFECYCLE, "reason": AWAITS}

    skipped = await client.post(
        f"/api/tasks/{weaning.id}/skip", json={"reason": "not now"}, headers=owner
    )
    assert skipped.status_code == 409, skipped.text
    assert skipped.json() == {"detail": SKIP_DETAIL, "code": LIFECYCLE, "reason": AWAITS}


async def test_a_new_pregnancy_for_a_dam_awaiting_her_release_names_the_release(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _farm_id, dam, _br_id = await _dam_kidded_in_quarantine(client, owner)
    again = await record_pregnancy(client, owner, dam, today() - timedelta(days=40), today())
    assert again.status_code == 409, again.text
    body = again.json()
    assert body["reason"] == AWAITS
    assert body["code"] == LIFECYCLE
    assert "record a new pregnancy after her batch's quarantine release" in body["detail"]


async def test_a_quarantined_doe_with_no_release_pending_gets_no_release_reason(
    client: httpx.AsyncClient,
) -> None:
    """The 'move her out first' refusal is no wait for a release: it keeps
    its detail (the client maps its shape) and carries no reason."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=20)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    async with get_sessionmaker()() as db:
        (release_row,) = [
            task for task in await batch_tasks(farm_id, batch_id) if task.category == "BUCKET_MOVE"
        ]
        stored = await db.get(Task, release_row.id)
        assert stored is not None
        stored.status = "SKIPPED"
        stored.skipped_at = utcnow()
        stored.skip_reason = "Test fixture: a legacy batch with no pending release"
        await db.commit()
    refused = await record_pregnancy(client, owner, dam, bought - timedelta(days=60), bought)
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert "reason" not in body
    assert body["detail"].endswith(
        "is in quarantine with no purchase-batch release pending — move her out of "
        "quarantine first, then record the pregnancy"
    )


async def test_the_profile_says_whether_a_quarantined_doe_awaits_her_release(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=10)
    batch_id, (arrival,) = await buy_batch(client, owner, bought)
    home = await make_doe(client, owner, tag="HOME-1")

    async def awaits(animal_id: int) -> object:
        resp = await client.get(f"/api/animals/{animal_id}", headers=owner)
        assert resp.status_code == 200, resp.text
        return json_object(resp.json())["awaits_batch_release"]

    assert await awaits(arrival) is True
    assert await awaits(home["id"]) is False

    # A home-bred doe the owner isolated in the quarantine pen: no release
    # will ever come for her.
    isolated = await client.post(
        f"/api/animals/{home['id']}/move",
        json={"to_bucket": "QUARANTINE", "history_override": True, "reason": "Isolation"},
        headers=owner,
    )
    assert isolated.status_code == 200, isolated.text
    assert await awaits(home["id"]) is False

    # The bought doe whose release is no longer pending.
    async with get_sessionmaker()() as db:
        (release_row,) = [
            task for task in await batch_tasks(farm_id, batch_id) if task.category == "BUCKET_MOVE"
        ]
        stored = await db.get(Task, release_row.id)
        assert stored is not None
        stored.status = "SKIPPED"
        stored.skipped_at = utcnow()
        stored.skip_reason = "Test fixture: a legacy batch with no pending release"
        await db.commit()
    assert await awaits(arrival) is False


async def test_one_observed_gestation_among_estimated_ones_does_not_calibrate(
    client: httpx.AsyncClient,
) -> None:
    """Five kiddings calibrate the litter size, but only one comes from an
    observed herd service: a 105-day interval would have moved the model to
    3-month gestations."""
    from app.services.simulation_calibration import calibrate_farm_assumptions

    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    for index in range(4):
        doe = await make_doe(client, owner, tag=f"EST-{index}")
        ext = await recorded(
            client,
            owner,
            doe["id"],
            today() - timedelta(days=160),
            today() - timedelta(days=120),
        )
        kidded = await post_kidding(
            client, owner, ext["id"], date=iso(today() - timedelta(days=60))
        )
        assert kidded.status_code == 201, kidded.text
    birth = today() - timedelta(days=60)
    bred_on = birth - timedelta(days=105)
    async with get_sessionmaker()() as db:
        buck = Animal(
            farm_id=farm_id,
            tag_number="OBS-SIRE",
            sex="M",
            source="BORN",
            current_bucket="BREEDING",
            date_of_birth=today() - timedelta(days=1000),
            status="ACTIVE",
        )
        doe_row = Animal(
            farm_id=farm_id,
            tag_number="OBS-DAM",
            sex="F",
            source="BORN",
            current_bucket="FOUNDATION",
            date_of_birth=today() - timedelta(days=1000),
            status="ACTIVE",
        )
        db.add_all([buck, doe_row])
        await db.flush()
        breeding = BreedingRecord(
            farm_id=farm_id,
            doe_id=doe_row.id,
            buck_id=buck.id,
            breeding_date=bred_on,
            ultrasound_date=bred_on + timedelta(days=32),
            ultrasound_result_date=bred_on + timedelta(days=32),
            ultrasound_done=True,
            pregnant=True,
            outcome="CONFIRMED_PREGNANT",
            expected_kidding_date=bred_on + timedelta(days=150),
        )
        db.add(breeding)
        await db.flush()
        kidding = KiddingRecord(
            farm_id=farm_id, doe_id=doe_row.id, date=birth, breeding_record_id=breeding.id
        )
        db.add(kidding)
        await db.flush()
        db.add(
            KidEntry(
                farm_id=farm_id,
                kidding_record_id=kidding.id,
                sex="F",
                status="ALIVE",
                birth_weight=3.0,
            )
        )
        await db.commit()
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        result = await calibrate_farm_assumptions(
            db, farm, breed="Osmanabadi", system="semi_intensive", lookback_months=12
        )
    paths = {item.path for item in result.evidence}
    assert "reproduction.litter_size" in paths, "the five litters still calibrate"
    assert "reproduction.gestation_months" not in paths
    preset = get_preset("Osmanabadi", "semi_intensive")
    assert preset.reproduction.gestation_months != 3
    assert result.assumptions.reproduction.gestation_months == (
        preset.reproduction.gestation_months
    )


def test_the_client_maps_the_release_refusals() -> None:
    """The web board and the tablet read these refusals in the worker's
    language: the reason first, and the weaning and skip details byte-exact
    for a path that drops the reason."""
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text(encoding="utf-8")
    assert f'case "{AWAITS}"' in source
    assert f'"{WEANING_DETAIL}"' in source
    assert f'"{SKIP_DETAIL}"' in source
