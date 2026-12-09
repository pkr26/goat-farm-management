"""breeding-fu-02, independent checks (tester round 1).

Aimed at what the implementer's own tests leave out:

* the quarantine refusals reach every role and duty they were made for (the
  Animal Mover's weaning on the tablet; the postpartum duty of a stillborn
  litter; the Farm Manager recording a pregnancy for a doe bought in kid);
* the two "no release pending" refusals keep the exact shape the client's
  pinned pattern (frontend/src/lib/server-error-phrases.ts) reads, with a
  purchase batch's own B<batch>-NN tag, and carry no reason;
* the profile's awaits_batch_release follows the batch release for the dam,
  her quarantine-born kid, and the batch mate, and never leaks across farms;
* the gestation calibration's five-interval gate at its boundary (five
  observed intervals calibrate; four observed plus an implausible one, or
  plus estimated ones, do not).
"""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from app.db import get_sessionmaker
from app.models import Animal, BreedingRecord, Farm, KiddingRecord, KidEntry, Task
from app.services.simulation_calibration import calibrate_farm_assumptions
from app.simulation.defaults import get_preset
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .test_breeding_extended import make_doe, post_kidding, worker_headers
from .test_breeding_unrecorded_service import (
    animal_row,
    batch_tasks,
    breeding_tasks,
    buy_batch,
    by_key,
    iso,
    kids_of,
    pending,
    pin_tasks_today,
    record_pregnancy,
    recorded,
    release,
    work_protocol,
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


def _client_quarantine_no_release_pattern() -> re.Pattern[str]:
    """The client's pinned QUARANTINE_NO_RELEASE_PATTERN, read from its source
    (a JavaScript regex literal whose syntax Python's re accepts here)."""
    if not SERVER_ERROR_PHRASES_TS.exists():  # backend-only checkout
        pytest.skip("frontend/src/lib/server-error-phrases.ts not present")
    source = SERVER_ERROR_PHRASES_TS.read_text(encoding="utf-8")
    found = re.search(
        r"export const QUARANTINE_NO_RELEASE_PATTERN =\s*/(.+)/;\s*$", source, re.MULTILINE
    )
    assert found is not None, "QUARANTINE_NO_RELEASE_PATTERN is no longer a plain literal"
    return re.compile(found.group(1))


async def _close_release_by_hand(farm_id: int, batch_id: int) -> None:
    """A legacy batch whose release row was closed by hand: no release is
    pending for its animals any more."""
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


async def _profile_flag(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int
) -> object:
    resp = await client.get(f"/api/animals/{animal_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())["awaits_batch_release"]


# ---------------------------------------------------------------------------
# Item 9: the refusals reach every role and duty they were made for
# ---------------------------------------------------------------------------
async def test_the_mover_on_the_tablet_gets_the_release_reason_for_the_weaning(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The weaning duty routes to the Animal Mover, whose Telugu tablet used
    to read 'Not saved — tell the manager' for this refusal."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    mover = await worker_headers(client, owner, "MOVER", "mover-bfu02@farm.in")
    bought = today() - timedelta(days=12)
    _batch_id, (dam,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, br["id"], date=iso(bought + timedelta(days=2)), kids=[{"sex": "M"}]
    )
    assert kidded.status_code == 201, kidded.text
    (weaning,) = by_key(await breeding_tasks(farm_id, json_int(br["id"])), "wean_kids")
    pin_tasks_today(monkeypatch, weaning.due_date)

    done = await client.post(f"/api/tasks/{weaning.id}/complete", headers=mover)
    assert done.status_code == 409, done.text
    assert done.json() == {"detail": WEANING_DETAIL, "code": LIFECYCLE, "reason": AWAITS}
    # Nothing moved and the duty is still waiting for the release.
    async with get_sessionmaker()() as db:
        stored = await db.get(Task, weaning.id)
        assert stored is not None
        assert stored.status == "PENDING"
    assert (await animal_row(dam)).current_bucket == "QUARANTINE"
    assert {kid.current_bucket for kid in await kids_of(dam)} == {"QUARANTINE"}

    skipped = await client.post(
        f"/api/tasks/{weaning.id}/skip", json={"reason": "not now"}, headers=mover
    )
    assert skipped.status_code == 409, skipped.text
    assert skipped.json() == {"detail": SKIP_DETAIL, "code": LIFECYCLE, "reason": AWAITS}

    # A second try is refused the same way (no state moved by the first).
    again = await client.post(f"/api/tasks/{weaning.id}/complete", headers=mover)
    assert again.status_code == 409, again.text
    assert again.json()["reason"] == AWAITS


async def test_a_stillborn_litters_postpartum_skip_names_the_release(
    client: httpx.AsyncClient,
) -> None:
    """The skip guard covers the postpartum (BUCKET_MOVE) duty of a dam whose
    litter was stillborn in quarantine, not only her weaning."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    _batch_id, (dam,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client,
        owner,
        br["id"],
        date=iso(bought + timedelta(days=10)),
        kids=[{"sex": "M", "status": "STILLBORN"}],
    )
    assert kidded.status_code == 201, kidded.text
    (rest,) = pending(by_key(await breeding_tasks(farm_id, json_int(br["id"])), "move_to_resting"))
    skipped = await client.post(
        f"/api/tasks/{rest.id}/skip", json={"reason": "not now"}, headers=owner
    )
    assert skipped.status_code == 409, skipped.text
    assert skipped.json() == {"detail": SKIP_DETAIL, "code": LIFECYCLE, "reason": AWAITS}


async def test_the_weaning_after_the_release_is_not_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new error class must not leak past the release: once the batch is
    released, the same weaning duty completes and moves dam and kid."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, br["id"], date=iso(bought + timedelta(days=20)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    (weaning,) = by_key(await breeding_tasks(farm_id, json_int(br["id"])), "wean_kids")
    assert await _profile_flag(client, owner, dam) is True

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text
    assert await _profile_flag(client, owner, dam) is False

    pin_tasks_today(monkeypatch, weaning.due_date)
    weaned = await client.post(f"/api/tasks/{weaning.id}/complete", headers=owner)
    assert weaned.status_code == 200, weaned.text
    assert (await animal_row(dam)).current_bucket == "RESTING"
    assert [kid.current_bucket for kid in await kids_of(dam)] == ["FEMALE_KIDS"]


async def test_the_manager_recording_a_new_pregnancy_for_a_kidded_dam_gets_the_reason(
    client: httpx.AsyncClient,
) -> None:
    """A doe bought in kid is the Farm Manager's to record (an estimate before
    her purchase); for a dam that already kidded in her quarantine the
    refusal names the release for him too, and nothing is written."""
    owner = await owner_with_farm(client)
    manager = await worker_headers(client, owner, "MANAGER", "manager-bfu02@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=12)
    _batch_id, (dam,) = await buy_batch(client, owner, bought)
    first = await recorded(client, manager, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, first["id"], date=iso(bought + timedelta(days=2)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text

    async with get_sessionmaker()() as db:
        from sqlalchemy import func, select

        before = (
            await db.execute(
                select(func.count())
                .select_from(BreedingRecord)
                .where(BreedingRecord.farm_id == farm_id)
            )
        ).scalar_one()
    again = await record_pregnancy(
        client, manager, dam, bought - timedelta(days=5), today() - timedelta(days=1)
    )
    assert again.status_code == 409, again.text
    body = again.json()
    assert body["code"] == LIFECYCLE
    assert body["reason"] == AWAITS
    async with get_sessionmaker()() as db:
        from sqlalchemy import func, select

        after = (
            await db.execute(
                select(func.count())
                .select_from(BreedingRecord)
                .where(BreedingRecord.farm_id == farm_id)
            )
        ).scalar_one()
    assert after == before


async def test_the_no_release_refusals_keep_the_clients_pinned_shape(
    client: httpx.AsyncClient,
) -> None:
    """A doe in the quarantine pen with no release pending: the pregnancy and
    the kidding refusals must match the client's pattern exactly (so the
    worker reads 'move her out of quarantine first' in Telugu with her own
    batch tag), and carry no reason (no release is coming)."""
    pattern = _client_quarantine_no_release_pattern()
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=20)
    batch_id, (pregnant, open_doe) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, pregnant, bought - timedelta(days=130), bought)
    await _close_release_by_hand(farm_id, batch_id)
    pregnant_tag = (await animal_row(pregnant)).tag_number
    open_tag = (await animal_row(open_doe)).tag_number
    # The batch's own B<batch>-NN tag, with its hyphen, is what the
    # pattern must capture.
    assert re.fullmatch(r"B\d+-\d+", open_tag), open_tag

    kidding = await post_kidding(client, owner, br["id"], date=iso(today()))
    assert kidding.status_code == 409, kidding.text
    kidding_body = kidding.json()
    assert "reason" not in kidding_body
    assert kidding_body["code"] == LIFECYCLE
    kidding_match = pattern.fullmatch(kidding_body["detail"])
    assert kidding_match is not None, kidding_body["detail"]
    assert kidding_match.group(1) == pregnant_tag

    pregnancy = await record_pregnancy(client, owner, open_doe, bought - timedelta(days=60), bought)
    assert pregnancy.status_code == 409, pregnancy.text
    pregnancy_body = pregnancy.json()
    assert "reason" not in pregnancy_body
    pregnancy_match = pattern.fullmatch(pregnancy_body["detail"])
    assert pregnancy_match is not None, pregnancy_body["detail"]
    assert pregnancy_match.group(1) == open_tag
    # Their profiles agree: no pregnancy link for either.
    assert await _profile_flag(client, owner, open_doe) is False
    assert await _profile_flag(client, owner, pregnant) is False


# ---------------------------------------------------------------------------
# Item 10: the profile flag
# ---------------------------------------------------------------------------
async def test_the_profile_flag_for_a_dam_her_quarantine_kid_and_her_batch_mate(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=20)
    _batch_id, (dam, mate) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client, owner, br["id"], date=iso(bought + timedelta(days=5)), kids=[{"sex": "F"}]
    )
    assert kidded.status_code == 201, kidded.text
    (kid,) = await kids_of(dam)
    assert kid.current_bucket == "QUARANTINE"

    assert await _profile_flag(client, owner, dam) is True
    assert await _profile_flag(client, owner, mate) is True
    # The kid is no batch animal: she leaves with her dam's batch, but the
    # flag is about a pregnancy recorded for the animal itself.
    assert await _profile_flag(client, owner, kid.id) is False


async def test_the_profile_flag_is_farm_scoped(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    other = await owner_with_farm(client, email="other-bfu02@farm.in")
    bought = today() - timedelta(days=10)
    _batch_id, (arrival,) = await buy_batch(client, owner, bought)
    assert await _profile_flag(client, owner, arrival) is True
    leaked = await client.get(f"/api/animals/{arrival}", headers=other)
    assert leaked.status_code == 404, leaked.text


async def test_the_profile_flag_is_false_once_the_batch_is_released(
    client: httpx.AsyncClient,
) -> None:
    """A bought doe released into the herd has no release coming: the flag
    drops with her quarantine (the owner cannot put her back there by
    override once her batch protocol has run)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (doe,) = await buy_batch(client, owner, bought)
    assert await _profile_flag(client, owner, doe) is True
    release_id = await work_protocol(client, owner, farm_id, batch_id)
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text
    assert (await animal_row(doe)).current_bucket == "FOUNDATION"
    assert await _profile_flag(client, owner, doe) is False


# ---------------------------------------------------------------------------
# Item 11: the gestation calibration's own five
# ---------------------------------------------------------------------------
async def _seed_kiddings(farm_id: int, gestations: list[tuple[int, bool]], *, prefix: str) -> None:
    """One doe, service and single-kid kidding per (gestation days,
    observed): an observed herd service, or an estimated one recorded from a
    confirmation (service_origin EXTERNAL, no herd buck)."""
    birth = today() - timedelta(days=60)
    async with get_sessionmaker()() as db:
        buck = Animal(
            farm_id=farm_id,
            tag_number=f"{prefix}-SIRE",
            sex="M",
            source="BORN",
            current_bucket="BREEDING",
            date_of_birth=today() - timedelta(days=1200),
            status="ACTIVE",
        )
        db.add(buck)
        await db.flush()
        for index, (days, observed) in enumerate(gestations):
            doe = Animal(
                farm_id=farm_id,
                tag_number=f"{prefix}-DAM-{index}",
                sex="F",
                source="BORN",
                current_bucket="FOUNDATION",
                date_of_birth=today() - timedelta(days=1200),
                status="ACTIVE",
            )
            db.add(doe)
            await db.flush()
            bred_on = birth - timedelta(days=days)
            confirmed = bred_on + timedelta(days=40)
            breeding = BreedingRecord(
                farm_id=farm_id,
                doe_id=doe.id,
                buck_id=buck.id if observed else None,
                breeding_date=bred_on,
                ultrasound_date=confirmed,
                ultrasound_result_date=confirmed,
                ultrasound_done=True,
                pregnant=True,
                outcome="CONFIRMED_PREGNANT",
                expected_kidding_date=bred_on + timedelta(days=150),
                **(
                    {}
                    if observed
                    else {
                        "service_origin": "EXTERNAL",
                        "service_date_estimated": True,
                        "method": "NATURAL",
                    }
                ),
            )
            db.add(breeding)
            await db.flush()
            kidding = KiddingRecord(
                farm_id=farm_id, doe_id=doe.id, date=birth, breeding_record_id=breeding.id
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


async def _calibrate(farm_id: int) -> tuple[dict[str, int], int]:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        result = await calibrate_farm_assumptions(
            db, farm, breed="Osmanabadi", system="semi_intensive", lookback_months=12
        )
    return (
        {item.path: item.sample_size for item in result.evidence},
        result.assumptions.reproduction.gestation_months,
    )


PRESET_GESTATION = get_preset("Osmanabadi", "semi_intensive").reproduction.gestation_months


async def test_five_observed_gestations_still_calibrate(client: httpx.AsyncClient) -> None:
    """The gate is five, not more: five observed 120-day intervals move the
    model to 4-month gestations (round(120 / 30.44))."""
    assert PRESET_GESTATION != 4
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _seed_kiddings(farm_id, [(120, True)] * 5, prefix="OBS5")
    evidence, gestation_months = await _calibrate(farm_id)
    assert evidence.get("reproduction.gestation_months") == 5
    assert gestation_months == 4


async def test_four_observed_plus_one_implausible_do_not_calibrate(
    client: httpx.AsyncClient,
) -> None:
    """Five observed services, but one interval (250 days) is outside the
    plausibility band: four valid ones are not enough."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _seed_kiddings(farm_id, [(120, True)] * 4 + [(250, True)], prefix="OBS4")
    evidence, gestation_months = await _calibrate(farm_id)
    assert "reproduction.litter_size" in evidence
    assert "reproduction.gestation_months" not in evidence
    assert gestation_months == PRESET_GESTATION


async def test_estimated_kiddings_never_make_up_the_five(client: httpx.AsyncClient) -> None:
    """Four observed 120-day intervals and six estimated ones: still four
    observed, so no calibration, however many estimated litters there are."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await _seed_kiddings(farm_id, [(120, True)] * 4 + [(120, False)] * 6, prefix="MIX")
    evidence, gestation_months = await _calibrate(farm_id)
    assert evidence.get("reproduction.litter_size") == 10
    assert "reproduction.gestation_months" not in evidence
    assert gestation_months == PRESET_GESTATION


async def test_a_doe_awaiting_her_release_still_gets_a_pregnancy_recorded(
    client: httpx.AsyncClient,
) -> None:
    """The happy path the profile link leads to is untouched: a bought doe
    awaiting her batch's release (flag True) is recorded pregnant."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=10)
    _batch_id, (doe,) = await buy_batch(client, owner, bought)
    assert await _profile_flag(client, owner, doe) is True
    resp = await record_pregnancy(client, owner, doe, bought - timedelta(days=60), bought)
    assert resp.status_code == 201, resp.text


async def test_a_home_bred_doe_isolated_in_quarantine_has_no_flag_and_is_refused(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    home = await make_doe(client, owner, tag="HOME-BFU02")
    isolated = await client.post(
        f"/api/animals/{home['id']}/move",
        json={"to_bucket": "QUARANTINE", "history_override": True, "reason": "Isolation"},
        headers=owner,
    )
    assert isolated.status_code == 200, isolated.text
    assert await _profile_flag(client, owner, json_int(home["id"])) is False
    refused = await record_pregnancy(
        client,
        owner,
        json_int(home["id"]),
        today() - timedelta(days=60),
        today() - timedelta(days=10),
    )
    assert refused.status_code == 409, refused.text
    pattern = _client_quarantine_no_release_pattern()
    match = pattern.fullmatch(refused.json()["detail"])
    assert match is not None, refused.json()["detail"]
    assert match.group(1) == "HOME-BFU02"
