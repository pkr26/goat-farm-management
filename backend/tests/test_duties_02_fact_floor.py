"""duties-02 round-1 repair: a tablet-dated release or weaning is never dated
before a record it depends on.

A Done saved on the worker tablet is dated by the farm day of the tap
(services/tasks.py resolve_work_time). The day-45 quarantine release and a
weaning decide what they do from the records as they stand when the saved
action reaches the server: which animals move, each one's pen and reason,
whether the dam rests. Round 1 raised the date only to the locked animals' own
latest move and to a hold cleared after the tap. A kidding, a pregnancy
confirmation or loss, the death or override of an animal the completion never
locked, or a record entered for the whole batch could therefore be recorded
after the tap and still sit after the move that rests on it: a dam recorded
in RECOVERY for 'kidded in quarantine' two days before she kidded.

The rule these cases pin (complete_task with _release_fact_floor,
_dependants_left_after and raise_work_day): the moves of a tablet-dated
release or weaning, and the dam's re-breed prompt, are dated no earlier than
the latest such record dated after the tap's farm day, and never later than
the day the action reaches the server. completed_at keeps the tap, one
completion keeps one date, and a release is planned once, on that day (a
pregnant doe's pen follows her gestation day on it). A record dated on or
before the tap's day, a weight, one animal's treatment, and another batch's or
another farm's records never move the date; a completion with no device time,
or one dated today, never runs the extra reads.

The movement fixtures build their animals on the real calendar, so the cases
compute their dates from the farm's real today and tap at 18:00, always in the
past.
"""

from __future__ import annotations

import dataclasses
import inspect
from datetime import UTC, date, datetime, timedelta
from typing import cast
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.sql.elements import ColumnElement

import app.services.kidding as kidding_service
import app.services.tasks as task_service
from app.db import get_sessionmaker
from app.models import (
    HISTORY_OVERRIDE_REASON_PREFIX,
    Animal,
    BreedingRecord,
    BucketMove,
    Task,
    TaskStatus,
)
from app.models.species import GOAT_PROFILE
from app.services._common import REBREED_AFTER_RESTING_DAYS
from app.services.breeding import DELIVERY_MOVE_GESTATION_DAY
from app.utils import today, utcnow

from .conftest import owner_with_farm, register
from .test_breeding_extended import (
    backdate_latest_bucket_move,
    kid_on_ekd,
    make_animal,
    move_to,
    post_kidding,
    pregnant_doe,
)
from .test_breeding_unrecorded_service import buy_batch, kids_of
from .test_breeding_unrecorded_service import recorded as bought_pregnant
from .test_breeding_unrecorded_service import work_protocol as work_batch_protocol
from .test_duties_02_independent import (
    IST_NAME,
    PHOENIX_NAME,
    last_move,
    local,
    naive_utc,
    pending_duty,
    set_created_at,
    task_row,
    wire,
)
from .test_feeding_weaning_overdue import _litter_kidded_days_ago
from .test_mutation38_livestock_weaning_dependency_contracts import _old_and_current_litters
from .test_tasks_extended import make_pregnancy, worker_headers
from .type_helpers import JsonObject, json_int, json_object, json_objects

IST = ZoneInfo(IST_NAME)
PHOENIX = ZoneInfo(PHOENIX_NAME)
GESTATION = GOAT_PROFILE.gestation_days
WEANING = GOAT_PROFILE.weaning_days
LATE_DAY = GOAT_PROFILE.pregnancy_late_day


# ---------------------------------------------------------------------------
# Helpers: every record goes through the API unless a case says otherwise.
# ---------------------------------------------------------------------------


async def _set_status(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, status: str, on: date
) -> None:
    """The animal leaves the herd (DEAD, CULLED) on ``on``, recorded on the web."""
    body: dict[str, object] = {"new_status": status, "date": on.isoformat()}
    if status == "DEAD":
        body["mortality_cause"] = "Pneumonia"
    resp = await client.post(f"/api/animals/{animal_id}/status", json=body, headers=headers)
    assert resp.status_code == 200, resp.text


async def _batch_record(
    client: httpx.AsyncClient, headers: dict[str, str], batch_id: int, on: date
) -> int:
    """An unlinked treatment entered for the whole batch, dated ``on``; the id
    of its first record."""
    preview = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id},
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    given = await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": preview.json()["target_animal_ids"],
            "type": "TREATMENT",
            "product_name": "Oxytetracycline LA",
            "disease_target": "Pinkeye",
            "date": on.isoformat(),
            # medicine-fu-01 (pa-22): an antibiotic needs the vet's prescription.
            "vet_name": "Dr Rao",
            "prescription_ref": "Rx 1",
        },
        headers=headers,
    )
    assert given.status_code == 201, given.text
    return json_int(json_objects(given.json())[0]["id"])


async def _stillborn(
    client: httpx.AsyncClient, headers: dict[str, str], pregnancy: JsonObject, on: date
) -> None:
    """A kidding on ``on`` whose only kid was stillborn: in quarantine it
    writes no move at all."""
    kidding = await post_kidding(
        client,
        headers,
        json_int(pregnancy["id"]),
        date=on.isoformat(),
        kids=[{"sex": "M", "status": "STILLBORN"}],
    )
    assert kidding.status_code == 201, kidding.text


async def _lose_pregnancy(
    client: httpx.AsyncClient, headers: dict[str, str], pregnancy: JsonObject, on: date
) -> None:
    lost = await client.post(
        f"/api/breeding/{json_int(pregnancy['id'])}/abort",
        json={"loss_date": on.isoformat(), "cause": "UNKNOWN"},
        headers=headers,
    )
    assert lost.status_code == 200, lost.text


async def _protocol_done(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    farm_id: int,
    batch_id: int,
    bought: date,
    zone: ZoneInfo = IST,
) -> int:
    """Every protocol duty but the release done; the release duty's id. It
    exists from the purchase day (fixtures create duties now, after the tap)."""
    release_id = await work_batch_protocol(client, headers, farm_id, batch_id)
    await set_created_at(release_id, naive_utc(local(bought, 9, zone=zone)))
    return release_id


async def _complete_tapped(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    task_id: int,
    tap_day: date,
    zone: ZoneInfo = IST,
) -> datetime:
    """The tablet's Done, tapped at 18:00 on ``tap_day`` (farm clock) and sent
    now: accepted, and its completion time is the tap."""
    tapped = local(tap_day, 18, zone=zone)
    done = await client.post(
        f"/api/tasks/{task_id}/complete", json={"performed_at": wire(tapped)}, headers=headers
    )
    assert done.status_code == 200, done.text
    assert (await task_row(task_id)).completed_at == naive_utc(tapped)
    return tapped


async def _assert_left(animal_id: int, from_bucket: str, to_bucket: str, on: date) -> BucketMove:
    """The animal's last recorded move is ``from_bucket`` -> ``to_bucket`` on ``on``."""
    moved = await last_move(animal_id)
    assert (moved.from_bucket, moved.to_bucket, moved.effective_date) == (
        from_bucket,
        to_bucket,
        on,
    ), (animal_id, moved.reason)
    return moved


async def _override(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, bucket: str, on: date
) -> None:
    """The owner's history override puts the animal in ``bucket``, dated ``on``."""
    await move_to(client, headers, animal_id, bucket, history_override=True)
    await backdate_latest_bucket_move(animal_id, on)


async def _kid_pen(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return "MALE_KIDS" if animal.sex == "M" else "FEMALE_KIDS"


async def _override_round_trip(
    client: httpx.AsyncClient, headers: dict[str, str], kid_id: int, farm_today: date
) -> None:
    """Long before the tap the owner moved the kid out of RECOVERY and back by
    history overrides (corrections, never proof of weaning)."""
    pen = await _kid_pen(kid_id)
    await _override(client, headers, kid_id, pen, farm_today - timedelta(days=20))
    await _override(client, headers, kid_id, "RECOVERY", farm_today - timedelta(days=19))


async def _twins_awaiting_weaning(
    client: httpx.AsyncClient, headers: dict[str, str], farm_id: int
) -> tuple[int, int, int, Task]:
    """A doe that kidded a buck and a doe kid 66 days ago, and their weaning
    duty, due six days ago and existing well before: (doe, buck kid, doe kid,
    the duty)."""
    doe, _buck, breeding = await pregnant_doe(
        client, headers, gestation_days=GESTATION + WEANING + 6
    )
    await kid_on_ekd(client, headers, breeding, kids=[{"sex": "M"}, {"sex": "F"}])
    doe_id = json_int(doe["id"])
    by_sex = {kid.sex: kid.id for kid in await kids_of(doe_id)}
    weaning = await pending_duty(farm_id, "WEANING", animal_id=doe_id)
    await set_created_at(weaning.id, naive_utc(local(weaning.due_date, 6)) - timedelta(days=60))
    return doe_id, by_sex["M"], by_sex["F"], weaning


async def _older_litter_weaning(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> tuple[int, int, int, list[int]]:
    """A dam in RECOVERY with two suckling kids born 26 days ago, and her older
    litter's retained weaning duty, existing from its due day: (dam, duty, the
    older litter's buck kid, the newer kids)."""
    doe_id, duty_id, older_id, newer_ids = await _old_and_current_litters(client, headers)
    duty = await task_row(duty_id)
    await set_created_at(duty_id, naive_utc(local(duty.due_date, 6)))
    return doe_id, duty_id, older_id, newer_ids


async def _pending_moves(*filters: ColumnElement[bool]) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(
                        Task.category == "BUCKET_MOVE",
                        Task.status == TaskStatus.PENDING.value,
                        *filters,
                    )
                )
            ).scalars()
        )


async def _moves_out_of(animal_id: int, bucket: str) -> list[BucketMove]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(BucketMove).where(
                        BucketMove.animal_id == animal_id, BucketMove.from_bucket == bucket
                    )
                )
            ).scalars()
        )


async def _rebreed_duties(animal_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(Task.animal_id == animal_id, Task.category == "REBREED")
                )
            ).scalars()
        )


async def _refuse_fact_floor(*_args: object, **_kwargs: object) -> date | None:
    raise AssertionError("a fact floor ran for a completion with no earlier work day")


# ---------------------------------------------------------------------------
# The day-45 release: the records its placement reads.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kid_fate", ["died-at-birth", "born-alive-then-died"])
async def test_r1_a_release_waits_for_a_kidding_whose_only_kid_is_gone(
    client: httpx.AsyncClient, kid_fate: str
) -> None:
    """R1. A doe bought pregnant kids in quarantine three days ago, after a
    release tapped five days ago; her only kid died at birth (no live animal),
    or was born alive and recorded DEAD two days ago. The release puts her in
    RECOVERY for 'kidded in quarantine': dated the kidding day, or the kid's
    death day once it left the herd there, and the batch-mate with her."""
    owner = await owner_with_farm(client, email=f"d02ff-r1-{kid_fate}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=3)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    kid: dict[str, object] = {"sex": "M"}
    if kid_fate == "died-at-birth":
        kid |= {"status": "DIED", "mortality_reported_at": kidded_on.isoformat()}
    kidding = await post_kidding(
        client, owner, json_int(pregnancy["id"]), date=kidded_on.isoformat(), kids=[kid]
    )
    assert kidding.status_code == 201, kidding.text
    moved_on = kidded_on
    if kid_fate == "born-alive-then-died":
        (kid_id,) = [row.id for row in await kids_of(dam)]
        moved_on = farm_today - timedelta(days=2)
        await _set_status(client, owner, kid_id, "DEAD", moved_on)

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=5))

    entered = await _assert_left(dam, "QUARANTINE", "RECOVERY", moved_on)
    assert entered.reason is not None and entered.reason.endswith("kidded in quarantine")
    await _assert_left(other, "QUARANTINE", "FOUNDATION", moved_on)


async def test_r2_a_release_waits_for_a_pregnancy_loss_recorded_meanwhile(
    client: httpx.AsyncClient,
) -> None:
    """R2. A doe bought pregnant loses the pregnancy two days ago, after a
    release tapped four days ago. With no open pregnancy the release puts her
    in FOUNDATION, so it is dated the loss day, the whole batch with her."""
    owner = await owner_with_farm(client, email="d02ff-r2@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (doe, other) = await buy_batch(client, owner, bought, count=2)
    pregnancy = await bought_pregnant(client, owner, doe, bought - timedelta(days=40), bought)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    lost_on = farm_today - timedelta(days=2)
    await _lose_pregnancy(client, owner, pregnancy, lost_on)

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=4))

    for animal_id in (doe, other):
        await _assert_left(animal_id, "QUARANTINE", "FOUNDATION", lost_on)


@pytest.mark.parametrize(
    ("gestation_day", "bucket"),
    [(96, "PREGNANCY_EARLY"), (LATE_DAY + 1, "PREGNANCY_LATE")],
    ids=["early", "late-by-the-confirmation-day"],
)
async def test_r3_a_release_waits_for_a_pregnancy_confirmed_meanwhile(
    client: httpx.AsyncClient, gestation_day: int, bucket: str
) -> None:
    """R3. A quarantined doe is recorded pregnant from an estimated service
    (POST /api/breeding/unrecorded-service) with confirmed_on two days ago,
    after a release tapped four days ago. The release places her by that
    pregnancy, so it is dated the confirmation day, and her pen and reason
    follow her gestation day on it: 96 (PREGNANCY_EARLY), or 101 (LATE; she
    was at day 99 at the tap)."""
    owner = await owner_with_farm(client, email=f"d02ff-r3-{gestation_day}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (doe, other) = await buy_batch(client, owner, bought, count=2)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    confirmed_on = farm_today - timedelta(days=2)
    await bought_pregnant(
        client, owner, doe, confirmed_on - timedelta(days=gestation_day), confirmed_on
    )

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=4))

    placed = await _assert_left(doe, "QUARANTINE", bucket, confirmed_on)
    assert placed.reason is not None
    assert placed.reason.endswith(f"gestation day {gestation_day}"), placed.reason
    await _assert_left(other, "QUARANTINE", "FOUNDATION", confirmed_on)


async def test_r4_a_raised_release_puts_a_pregnant_doe_in_the_pen_of_the_raised_day(
    client: httpx.AsyncClient,
) -> None:
    """R4. Doe A, bought pregnant, has a stillborn kidding two days ago, after
    a release tapped four days ago; doe B was at gestation day 98 at the tap
    and is at day 100 on the kidding day. The whole batch moves on the kidding
    day, so B goes to PREGNANCY_LATE ('gestation day 100'), and no day-100
    step-up is left pending for a doe already past it."""
    owner = await owner_with_farm(client, email="d02ff-r4@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (doe_a, doe_b) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=2)
    pregnancy_a = await bought_pregnant(
        client, owner, doe_a, kidded_on - timedelta(days=GESTATION), bought
    )
    await bought_pregnant(client, owner, doe_b, kidded_on - timedelta(days=LATE_DAY), bought)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _stillborn(client, owner, pregnancy_a, kidded_on)

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=4))

    await _assert_left(doe_a, "QUARANTINE", "RECOVERY", kidded_on)
    placed = await _assert_left(doe_b, "QUARANTINE", "PREGNANCY_LATE", kidded_on)
    assert placed.reason is not None
    assert placed.reason.endswith(f"gestation day {LATE_DAY}"), placed.reason
    step_up = await _pending_moves(
        Task.animal_id == doe_b, Task.title_key == "move_to_pregnancy_late"
    )
    assert step_up == []


@pytest.mark.parametrize("exit_status", ["DEAD", "CULLED"])
async def test_r5_a_release_waits_for_a_batch_mate_that_left_the_herd_in_quarantine(
    client: httpx.AsyncClient, exit_status: str
) -> None:
    """R5. A batch-mate dies (or is culled) in quarantine two days ago, after a
    release tapped four days ago. The release never shows the batch leaving
    quarantine while one of it was still there: the survivor moves that day."""
    owner = await owner_with_farm(client, email=f"d02ff-r5-{exit_status}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (gone, stays) = await buy_batch(client, owner, bought, count=2)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    left_on = farm_today - timedelta(days=2)
    await _set_status(client, owner, gone, exit_status, left_on)

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=4))

    await _assert_left(stays, "QUARANTINE", "FOUNDATION", left_on)


async def test_r6_a_release_early_weans_a_kid_no_earlier_than_its_dam_was_culled(
    client: httpx.AsyncClient,
) -> None:
    """R6. A doe kid born in quarantine 20 days ago; its dam is culled
    yesterday, after a release tapped four days ago. The release sends the kid
    to its kid pen ('dam no longer with it, early wean') on the cull day, the
    batch-mate with it."""
    owner = await owner_with_farm(client, email="d02ff-r6@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=20)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    kidding = await post_kidding(
        client, owner, json_int(pregnancy["id"]), date=kidded_on.isoformat(), kids=[{"sex": "F"}]
    )
    assert kidding.status_code == 201, kidding.text
    (kid,) = [row.id for row in await kids_of(dam)]
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    culled_on = farm_today - timedelta(days=1)
    await _set_status(client, owner, dam, "CULLED", culled_on)

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=4))

    weaned = await _assert_left(kid, "QUARANTINE", "FEMALE_KIDS", culled_on)
    assert weaned.reason is not None
    assert weaned.reason.endswith("dam no longer with it, early wean"), weaned.reason
    await _assert_left(other, "QUARANTINE", "FOUNDATION", culled_on)


@pytest.mark.parametrize("voided", [False, True], ids=["live", "voided"])
async def test_r7_a_release_waits_for_a_record_entered_for_the_whole_batch(
    client: httpx.AsyncClient, voided: bool
) -> None:
    """R7. A treatment entered for the whole batch two days ago (batch scope:
    the batch's animals in quarantine), after a release tapped four days ago,
    holds the release back to its date. A voided record counts for nothing:
    the release keeps the tap day."""
    owner = await owner_with_farm(client, email=f"d02ff-r7-{voided}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, animals = await buy_batch(client, owner, bought, count=2)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    recorded_on = farm_today - timedelta(days=2)
    event_id = await _batch_record(client, owner, batch_id, recorded_on)
    if voided:
        void = await client.post(
            f"/api/health/events/{event_id}/void",
            # medicine-register (CAL-BAKRID): oxytetracycline holds 28 days, so
            # the void confirms lifting the hold.
            json={
                "reason": "Entered against the wrong batch",
                "scope": "entry",
                "lift_withdrawal_acknowledged": True,
            },
            headers=owner,
        )
        assert void.status_code == 200, void.text
    tap_day = farm_today - timedelta(days=4)

    await _complete_tapped(client, owner, release_id, tap_day)

    for animal_id in animals:
        await _assert_left(
            animal_id, "QUARANTINE", "FOUNDATION", tap_day if voided else recorded_on
        )


async def test_r8_a_release_waits_for_the_latest_of_several_records(
    client: httpx.AsyncClient,
) -> None:
    """R8. Tapped on D, four days ago: a stillborn kidding on D+1, a batch
    record on D+2 and a batch-mate's death on D+3. Every move is dated D+3,
    the last of them; completed_at keeps the tap."""
    owner = await owner_with_farm(client, email="d02ff-r8@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    tap_day = farm_today - timedelta(days=4)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, gone, stays) = await buy_batch(client, owner, bought, count=3)
    kidded_on = tap_day + timedelta(days=1)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _stillborn(client, owner, pregnancy, kidded_on)
    await _batch_record(client, owner, batch_id, tap_day + timedelta(days=2))
    died_on = tap_day + timedelta(days=3)
    await _set_status(client, owner, gone, "DEAD", died_on)

    await _complete_tapped(client, owner, release_id, tap_day)

    await _assert_left(dam, "QUARANTINE", "RECOVERY", died_on)
    await _assert_left(stays, "QUARANTINE", "FOUNDATION", died_on)


async def test_r9_the_movers_release_waits_for_a_kidding_recorded_meanwhile(
    client: httpx.AsyncClient,
) -> None:
    """R9. The Animal Mover's tablet sends a release tapped three days ago; a
    stillborn kidding was recorded for yesterday meanwhile. The Mover is
    credited at the tap, and every move is dated the kidding day."""
    owner = await owner_with_farm(client, email="d02ff-r9@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    mover, mover_id = await worker_headers(client, owner, "MOVER", "d02ff-r9-mover@farm.in")
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=1)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _stillborn(client, owner, pregnancy, kidded_on)

    await _complete_tapped(client, mover, release_id, farm_today - timedelta(days=3))

    assert (await task_row(release_id)).completed_by_id == mover_id
    await _assert_left(dam, "QUARANTINE", "RECOVERY", kidded_on)
    await _assert_left(other, "QUARANTINE", "FOUNDATION", kidded_on)


async def test_r10_a_record_dated_today_dates_the_release_today_and_no_later(
    client: httpx.AsyncClient,
) -> None:
    """R10. A pregnancy loss dated today, after a release tapped three days
    ago: every move is dated today, the day the release reached the server."""
    owner = await owner_with_farm(client, email="d02ff-r10@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (doe, other) = await buy_batch(client, owner, bought, count=2)
    pregnancy = await bought_pregnant(client, owner, doe, bought - timedelta(days=40), bought)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _lose_pregnancy(client, owner, pregnancy, farm_today)

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=3))

    for animal_id in (doe, other):
        await _assert_left(animal_id, "QUARANTINE", "FOUNDATION", farm_today)


async def test_r11_a_farm_west_of_utc_dates_the_raised_release_on_its_own_calendar(
    client: httpx.AsyncClient,
) -> None:
    """R11. A farm on Arizona time (UTC-7). The release is tapped at 18:00 on
    its today-4, already the next day in UTC; a stillborn kidding is dated its
    today-3. Every move is dated today-3 on the farm's calendar, and
    completed_at keeps the tap."""
    owner = await register(client, "d02ff-r11@farm.in")
    farm = await client.post(
        "/api/auth/farms", json={"name": "Arizona Farm", "timezone": PHOENIX_NAME}, headers=owner
    )
    assert farm.status_code == 201, farm.text
    farm_id = json_int(json_object(farm.json())["id"])
    headers = owner | {"X-Farm-Id": str(farm_id)}
    farm_today = today(PHOENIX_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, headers, bought, count=2)
    kidded_on = farm_today - timedelta(days=3)
    pregnancy = await bought_pregnant(
        client, headers, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    release_id = await _protocol_done(client, headers, farm_id, batch_id, bought, PHOENIX)
    await _stillborn(client, headers, pregnancy, kidded_on)
    tap_day = farm_today - timedelta(days=4)
    assert local(tap_day, 18, zone=PHOENIX).astimezone(UTC).date() == tap_day + timedelta(days=1)

    await _complete_tapped(client, headers, release_id, tap_day, PHOENIX)

    await _assert_left(dam, "QUARANTINE", "RECOVERY", kidded_on)
    await _assert_left(other, "QUARANTINE", "FOUNDATION", kidded_on)


async def test_r12_a_male_only_batch_is_released_on_the_tap_day(
    client: httpx.AsyncClient,
) -> None:
    """R12. A batch of bucks (no doe, no kid) with nothing recorded meanwhile:
    every buck goes to MALE_KIDS on the tap day."""
    owner = await owner_with_farm(client, email="d02ff-r12@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, bucks = await buy_batch(client, owner, bought, count=2, sex="M")
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    tap_day = farm_today - timedelta(days=4)

    await _complete_tapped(client, owner, release_id, tap_day)

    for animal_id in bucks:
        await _assert_left(animal_id, "QUARANTINE", "MALE_KIDS", tap_day)


@pytest.mark.parametrize("then_died", [False, True], ids=["overridden-out", "out-then-died"])
async def test_r13_a_release_waits_for_a_quarantine_born_kid_the_owner_moved_out(
    client: httpx.AsyncClient, then_died: bool
) -> None:
    """R13. A buck kid born in quarantine 20 days ago is moved out by the
    owner's history override two days ago (or three days ago, and recorded
    DEAD yesterday), after a release tapped four days ago. It left quarantine
    only then, so the release (its dam to RECOVERY, the batch-mate out) is
    dated the override day; a death outside quarantine is not the release's."""
    owner = await owner_with_farm(client, email=f"d02ff-r13-{then_died}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=20)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    kidding = await post_kidding(
        client, owner, json_int(pregnancy["id"]), date=kidded_on.isoformat(), kids=[{"sex": "M"}]
    )
    assert kidding.status_code == 201, kidding.text
    (kid,) = [row.id for row in await kids_of(dam)]
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    left_on = farm_today - timedelta(days=3 if then_died else 2)
    await _override(client, owner, kid, "MALE_KIDS", left_on)
    if then_died:
        await _set_status(client, owner, kid, "DEAD", farm_today - timedelta(days=1))

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=4))

    entered = await _assert_left(dam, "QUARANTINE", "RECOVERY", left_on)
    assert entered.reason is not None and entered.reason.endswith("kidded in quarantine")
    await _assert_left(other, "QUARANTINE", "FOUNDATION", left_on)


@pytest.mark.parametrize("then_died", [False, True], ids=["still-in-the-herd", "then-died"])
async def test_r14_a_release_waits_for_a_batch_animal_the_owner_moved_out(
    client: httpx.AsyncClient, then_died: bool
) -> None:
    """R14. While the protocol is untouched, the owner moves a batch doe out
    of quarantine by a history override dated three days ago (and, in the
    second case, she is recorded DEAD two days ago). The protocol is then
    recorded, each dose on its own due day, and a release tapped four days
    ago arrives. The batch-mate leaves quarantine no earlier than she did."""
    owner = await owner_with_farm(client, email=f"d02ff-r14-{then_died}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (gone, stays) = await buy_batch(client, owner, bought, count=2)
    left_on = farm_today - timedelta(days=3)
    # move_bucket's pristine-protocol fence: only an untouched protocol lets
    # the owner take a batch animal out of quarantine by override.
    await _override(client, owner, gone, "FOUNDATION", left_on)
    if then_died:
        await _set_status(client, owner, gone, "DEAD", farm_today - timedelta(days=2))
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=4))

    await _assert_left(stays, "QUARANTINE", "FOUNDATION", left_on)


async def test_r15_a_kid_that_left_quarantine_before_the_tap_never_moves_the_release(
    client: httpx.AsyncClient,
) -> None:
    """R15. A kid born in quarantine was moved out by override six days ago,
    before a release tapped four days ago, and is recorded DEAD yesterday. It
    was outside the release's scope at the tap: the release keeps the tap day."""
    owner = await owner_with_farm(client, email="d02ff-r15@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=20)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    kidding = await post_kidding(
        client, owner, json_int(pregnancy["id"]), date=kidded_on.isoformat(), kids=[{"sex": "M"}]
    )
    assert kidding.status_code == 201, kidding.text
    (kid,) = [row.id for row in await kids_of(dam)]
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _override(client, owner, kid, "MALE_KIDS", farm_today - timedelta(days=6))
    await _set_status(client, owner, kid, "DEAD", farm_today - timedelta(days=1))
    tap_day = farm_today - timedelta(days=4)

    await _complete_tapped(client, owner, release_id, tap_day)

    await _assert_left(dam, "QUARANTINE", "RECOVERY", tap_day)
    await _assert_left(other, "QUARANTINE", "FOUNDATION", tap_day)


async def test_r15_a_batch_animal_that_left_quarantine_before_the_tap_never_moves_it(
    client: httpx.AsyncClient,
) -> None:
    """R15, a batch animal: the owner moved a batch doe out of quarantine by
    override dated six days ago (the protocol still untouched), before a
    release tapped four days ago, and she is recorded DEAD yesterday, outside
    quarantine. She was outside the release's scope at the tap: the batch-mate
    keeps the tap day."""
    owner = await owner_with_farm(client, email="d02ff-r15-batch@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (gone, stays) = await buy_batch(client, owner, bought, count=2)
    await _override(client, owner, gone, "FOUNDATION", farm_today - timedelta(days=6))
    await _set_status(client, owner, gone, "DEAD", farm_today - timedelta(days=1))
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    tap_day = farm_today - timedelta(days=4)

    await _complete_tapped(client, owner, release_id, tap_day)

    await _assert_left(stays, "QUARANTINE", "FOUNDATION", tap_day)


async def test_r16_a_raised_release_puts_a_doe_due_soon_in_the_kidding_pen(
    client: httpx.AsyncClient,
) -> None:
    """R16. As R4, with doe B two days short of the kidding-pen day at the tap:
    on the raised day (doe A's stillborn kidding) she is at gestation day 135,
    so the release puts her in DELIVERY and leaves no pen move pending for her
    pregnancy."""
    owner = await owner_with_farm(client, email="d02ff-r16@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (doe_a, doe_b) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=2)
    pregnancy_a = await bought_pregnant(
        client, owner, doe_a, kidded_on - timedelta(days=GESTATION), bought
    )
    pregnancy_b = await bought_pregnant(
        client, owner, doe_b, kidded_on - timedelta(days=DELIVERY_MOVE_GESTATION_DAY), bought
    )
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _stillborn(client, owner, pregnancy_a, kidded_on)

    await _complete_tapped(client, owner, release_id, farm_today - timedelta(days=4))

    placed = await _assert_left(doe_b, "QUARANTINE", "DELIVERY", kidded_on)
    assert placed.reason is not None
    assert placed.reason.endswith(f"gestation day {DELIVERY_MOVE_GESTATION_DAY}"), placed.reason
    assert await _pending_moves(Task.breeding_record_id == json_int(pregnancy_b["id"])) == []


# ---------------------------------------------------------------------------
# The weaning: its litter, and the dam's other kids when she rests.
# ---------------------------------------------------------------------------


async def test_w1_a_weaning_that_rests_the_dam_waits_for_her_other_suckling_kids(
    client: httpx.AsyncClient,
) -> None:
    """W1. The older litter's weaning is tapped two days ago; both newer kids,
    still suckling then, die yesterday. Only their deaths let the dam rest, so
    the weaning (the older kid out, the dam to RESTING) is dated yesterday and
    her re-breed prompt follows that day."""
    owner = await owner_with_farm(client, email="d02ff-w1@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    doe_id, duty_id, older_id, newer_ids = await _older_litter_weaning(client, owner)
    died_on = farm_today - timedelta(days=1)
    for kid_id in newer_ids:
        await _set_status(client, owner, kid_id, "DEAD", died_on)

    await _complete_tapped(client, owner, duty_id, farm_today - timedelta(days=2))

    await _assert_left(doe_id, "RECOVERY", "RESTING", died_on)
    await _assert_left(older_id, "RECOVERY", "MALE_KIDS", died_on)
    rebreed = await pending_duty(farm_id, "REBREED", animal_id=doe_id)
    assert rebreed.due_date == died_on + timedelta(days=REBREED_AFTER_RESTING_DAYS)


@pytest.mark.parametrize("by_mover", [False, True], ids=["owner", "mover"])
async def test_w2_a_weaning_waits_for_a_litter_kid_that_died_meanwhile(
    client: httpx.AsyncClient, by_mover: bool
) -> None:
    """W2. Twins; the weaning is tapped four days ago (by the owner, or on the
    Animal Mover's tablet) and the buck twin dies two days ago. The weaning
    never shows the litter leaving its dam before the twin left it: the doe
    kid and the dam move on the death day, the re-breed prompt follows it, and
    completed_at keeps the tap."""
    owner = await owner_with_farm(client, email=f"d02ff-w2-{by_mover}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    headers: dict[str, str] = owner
    mover_id: int | None = None
    if by_mover:
        headers, mover_id = await worker_headers(client, owner, "MOVER", "d02ff-w2-m@farm.in")
    doe_id, buck_kid, doe_kid, weaning = await _twins_awaiting_weaning(client, owner, farm_id)
    died_on = farm_today - timedelta(days=2)
    await _set_status(client, owner, buck_kid, "DEAD", died_on)

    await _complete_tapped(client, headers, weaning.id, farm_today - timedelta(days=4))

    await _assert_left(doe_kid, "RECOVERY", "FEMALE_KIDS", died_on)
    await _assert_left(doe_id, "RECOVERY", "RESTING", died_on)
    rebreed = await pending_duty(farm_id, "REBREED", animal_id=doe_id)
    assert rebreed.due_date == died_on + timedelta(days=REBREED_AFTER_RESTING_DAYS)
    if mover_id is not None:
        assert (await task_row(weaning.id)).completed_by_id == mover_id


async def test_w3_a_weaning_waits_for_a_litter_kid_the_owner_moved_out(
    client: httpx.AsyncClient,
) -> None:
    """W3. As W2, but the buck twin is moved to MALE_KIDS by the owner's
    history override two days ago. The doe kid and the dam move that day."""
    owner = await owner_with_farm(client, email="d02ff-w3@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    doe_id, buck_kid, doe_kid, weaning = await _twins_awaiting_weaning(client, owner, farm_id)
    moved_on = farm_today - timedelta(days=2)
    await _override(client, owner, buck_kid, "MALE_KIDS", moved_on)

    await _complete_tapped(client, owner, weaning.id, farm_today - timedelta(days=4))

    await _assert_left(doe_kid, "RECOVERY", "FEMALE_KIDS", moved_on)
    await _assert_left(doe_id, "RECOVERY", "RESTING", moved_on)


async def test_w4_an_old_override_round_trip_never_hides_a_later_death_from_the_dams_rest(
    client: httpx.AsyncClient,
) -> None:
    """W4. As W1, but both newer kids were once moved out of RECOVERY and back
    by history overrides (20 and 19 days ago) before dying yesterday. An
    override is no weaning: by the weaning's own rule they still depended on
    the dam at the tap, so her rest and the older kid's move are dated
    yesterday."""
    owner = await owner_with_farm(client, email="d02ff-w4@farm.in")
    farm_today = today(IST_NAME)
    doe_id, duty_id, older_id, newer_ids = await _older_litter_weaning(client, owner)
    for kid_id in newer_ids:
        await _override_round_trip(client, owner, kid_id, farm_today)
    died_on = farm_today - timedelta(days=1)
    for kid_id in newer_ids:
        await _set_status(client, owner, kid_id, "DEAD", died_on)

    await _complete_tapped(client, owner, duty_id, farm_today - timedelta(days=2))

    await _assert_left(doe_id, "RECOVERY", "RESTING", died_on)
    await _assert_left(older_id, "RECOVERY", "MALE_KIDS", died_on)


async def test_w5_an_old_override_round_trip_never_hides_a_litter_kids_later_death(
    client: httpx.AsyncClient,
) -> None:
    """W5. As W2, but the buck twin had an override round trip 20 and 19 days
    ago before dying two days ago. The doe kid and the dam move that day."""
    owner = await owner_with_farm(client, email="d02ff-w5@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    doe_id, buck_kid, doe_kid, weaning = await _twins_awaiting_weaning(client, owner, farm_id)
    await _override_round_trip(client, owner, buck_kid, farm_today)
    died_on = farm_today - timedelta(days=2)
    await _set_status(client, owner, buck_kid, "DEAD", died_on)

    await _complete_tapped(client, owner, weaning.id, farm_today - timedelta(days=4))

    await _assert_left(doe_kid, "RECOVERY", "FEMALE_KIDS", died_on)
    await _assert_left(doe_id, "RECOVERY", "RESTING", died_on)


async def test_w6_a_weaning_that_leaves_the_dam_in_recovery_reads_only_its_litter(
    client: httpx.AsyncClient,
) -> None:
    """W6. The older litter's weaning is tapped two days ago; one newer kid
    dies yesterday and the other still suckles, so the dam stays in RECOVERY.
    Nothing the weaning reads changed after the tap: the older kid moves on
    the tap day and the dam does not rest."""
    owner = await owner_with_farm(client, email="d02ff-w6@farm.in")
    farm_today = today(IST_NAME)
    doe_id, duty_id, older_id, newer_ids = await _older_litter_weaning(client, owner)
    await _set_status(client, owner, newer_ids[0], "DEAD", farm_today - timedelta(days=1))
    tap_day = farm_today - timedelta(days=2)

    await _complete_tapped(client, owner, duty_id, tap_day)

    await _assert_left(older_id, "RECOVERY", "MALE_KIDS", tap_day)
    assert (await last_move(doe_id)).to_bucket == "RECOVERY"


async def test_s1_the_weaning_floor_ignores_an_adult_daughters_own_recovery_exit(
    client: httpx.AsyncClient,
) -> None:
    """S1 (service). A dam with a litter still in RECOVERY, an adult daughter
    weaned 300 days ago who left RECOVERY again yesterday after her own
    kidding, and another offspring that died in RECOVERY two days ago. When
    the dam rests, her other kids still suckling on the work day count (the
    death); the daughter, weaned long before, never does. When she does not
    rest, only the litter counts."""
    owner = await owner_with_farm(client, email="d02ff-s1@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    doe_id, kid_ids = await _litter_kidded_days_ago(client, owner, WEANING + 5)
    daughter = json_int((await make_animal(client, owner, "S1-DAUGHTER", bucket="RESTING"))["id"])
    other = json_int((await make_animal(client, owner, "S1-OTHER-KID"))["id"])
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id.in_([daughter, other])).values(dam_id=doe_id)
        )
        await db.execute(
            insert(BucketMove),
            [
                {
                    "farm_id": farm_id,
                    "animal_id": daughter,
                    "from_bucket": "RECOVERY",
                    "to_bucket": "FEMALE_KIDS",
                    "reason": f"Weaned (day {WEANING})",
                    "effective_date": farm_today - timedelta(days=300),
                },
                {
                    "farm_id": farm_id,
                    "animal_id": daughter,
                    "from_bucket": "RECOVERY",
                    "to_bucket": "RESTING",
                    "reason": "Kids weaned",
                    "effective_date": farm_today - timedelta(days=1),
                },
            ],
        )
        await db.execute(
            update(Animal)
            .where(Animal.id == other)
            .values(
                status="DEAD", status_date=farm_today - timedelta(days=2), current_bucket="RECOVERY"
            )
        )
        await db.commit()
    after = farm_today - timedelta(days=4)

    async with get_sessionmaker()() as db:
        resting = await task_service._dependants_left_after(
            db, farm_id, doe_id, after, litter=set(kid_ids), dam_rests=True
        )
        staying = await task_service._dependants_left_after(
            db, farm_id, doe_id, after, litter=set(kid_ids), dam_rests=False
        )

    assert resting == farm_today - timedelta(days=2)
    assert staying is None


async def test_s2_an_offspring_isolated_in_quarantine_never_dates_the_weaning(
    client: httpx.AsyncClient,
) -> None:
    """S2 (service). Two of the dam's other offspring sit in QUARANTINE (an
    owner's isolation): one dies there two days ago, the other leaves it by
    override two days ago. The weaning neither moves nor counts an animal in
    QUARANTINE, so neither re-dates it, whether or not the dam rests."""
    owner = await owner_with_farm(client, email="d02ff-s2@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    doe_id, kid_ids = await _litter_kidded_days_ago(client, owner, WEANING + 5)
    died = json_int((await make_animal(client, owner, "S2-ISOLATED-DEAD"))["id"])
    moved = json_int((await make_animal(client, owner, "S2-ISOLATED-MOVED"))["id"])
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id.in_([died, moved])).values(dam_id=doe_id))
        await db.execute(
            update(Animal)
            .where(Animal.id == died)
            .values(
                status="DEAD",
                status_date=farm_today - timedelta(days=2),
                current_bucket="QUARANTINE",
            )
        )
        await db.execute(
            insert(BucketMove),
            [
                {
                    "farm_id": farm_id,
                    "animal_id": moved,
                    "from_bucket": "QUARANTINE",
                    "to_bucket": "FEMALE_KIDS",
                    "reason": f"{HISTORY_OVERRIDE_REASON_PREFIX}isolation over",
                    "effective_date": farm_today - timedelta(days=2),
                }
            ],
        )
        await db.commit()
    after = farm_today - timedelta(days=4)

    async with get_sessionmaker()() as db:
        for dam_rests in (True, False):
            assert (
                await task_service._dependants_left_after(
                    db, farm_id, doe_id, after, litter=set(kid_ids), dam_rests=dam_rests
                )
                is None
            ), dam_rests


# ---------------------------------------------------------------------------
# The one dating rule, and the tripwires that keep the floors whole.
# ---------------------------------------------------------------------------


def test_u1_a_floor_only_raises_the_work_day_and_never_past_the_arrival_day() -> None:
    """U1. raise_work_day: the day, raised to a later basis, capped at the
    arrival day; never lowered."""
    day = date(2026, 12, 10)
    cap = date(2026, 12, 14)
    raise_work_day = task_service.raise_work_day
    assert raise_work_day(day, None, cap) == day
    assert raise_work_day(day, day - timedelta(days=1), cap) == day
    assert raise_work_day(day, day, cap) == day
    assert raise_work_day(day, day + timedelta(days=2), cap) == day + timedelta(days=2)
    assert raise_work_day(day, cap, cap) == cap
    assert raise_work_day(day, cap + timedelta(days=3), cap) == cap
    assert raise_work_day(day, day + timedelta(days=5), day - timedelta(days=1)) == day


class _ReadRecorder:
    """Stands in for a BreedingRecord and records every attribute the release
    plan reads from it."""

    def __init__(self, **values: object) -> None:
        self._values = values
        self.read: set[str] = set()

    def __getattr__(self, name: str) -> object:
        self.read.add(name)
        assert name in self._values, (
            f"plan_quarantine_release now reads BreedingRecord.{name}: date the record it "
            "comes from in _release_fact_floor (or show it never changes after the tap) "
            "before updating this pin"
        )
        return self._values[name]


def test_u2_every_input_the_release_plans_from_is_dated_by_its_floor() -> None:
    """U2 (tripwire). The day-45 release plans each animal's pen from these
    inputs only. _release_fact_floor dates every record behind them; a new
    field, parameter or pregnancy attribute must be dated there too, or shown
    never to change after the tap, before its pin here is updated."""
    advice = "date the new input in services/tasks.py _release_fact_floor first"
    assert [field.name for field in dataclasses.fields(task_service.ReleaseBreedingFacts)] == [
        "open_pregnancy",
        "kidded_since_purchase",
    ], advice
    assert [field.name for field in dataclasses.fields(task_service.ReleaseAnimalRow)] == [
        "id",
        "tag_number",
        "sex",
        "purchase_batch_id",
        "dam_id",
        "status",
        "current_bucket",
    ], advice
    assert list(inspect.signature(task_service.plan_quarantine_release).parameters) == [
        "batch_id",
        "releasing",
        "herd",
        "facts",
        "on_date",
    ], advice
    row = task_service.ReleaseAnimalRow
    pregnant = row(1, "B7-01", "F", 7, None, "ACTIVE", "QUARANTINE")
    kidded = row(2, "B7-02", "F", 7, None, "ACTIVE", "QUARANTINE")
    with_dam = row(3, "B7-02-K1", "M", None, 2, "ACTIVE", "QUARANTINE")
    orphan = row(4, "B7-09-K1", "F", None, 9, "ACTIVE", "QUARANTINE")
    buck = row(5, "B7-03", "M", 7, None, "ACTIVE", "QUARANTINE")
    releasing = [pregnant, kidded, with_dam, orphan, buck]
    pregnancy = _ReadRecorder(breeding_date=date(2026, 8, 1))

    planned = task_service.plan_quarantine_release(
        7,
        releasing,
        releasing,
        task_service.ReleaseBreedingFacts({1: cast(BreedingRecord, pregnancy)}, frozenset({2})),
        date(2026, 12, 1),
    )

    assert [(placed.animal.id, placed.bucket) for placed in planned] == [
        (1, "PREGNANCY_LATE"),
        (2, "RECOVERY"),
        (3, "RECOVERY"),
        (4, "FEMALE_KIDS"),
        (5, "MALE_KIDS"),
    ]
    assert pregnancy.read == {"breeding_date"}, advice


async def test_u3_the_weanings_rest_decision_and_its_date_share_one_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """U3 (white box). The weaning asks one rule, kidding's
    weaned_from_recovery_clause, whether the dam's other kids still depend on
    her: (a) at arrival, to decide whether she rests (no date), when a newer
    kid still suckles; (b) as of the tap's day, to date her rest, when both
    newer kids died after it. A side that stops asking it fails here."""
    shared = kidding_service.weaned_from_recovery_clause
    # The completion calls kidding's clause through this module name, which
    # the recording wrapper below replaces.
    bound: object = vars(task_service)["weaned_from_recovery_clause"]
    assert bound is shared
    asked: list[date | None] = []

    def recording(
        animal: type[Animal] = Animal, *, on_or_before: date | None = None
    ) -> ColumnElement[bool]:
        asked.append(on_or_before)
        return shared(animal, on_or_before=on_or_before)

    monkeypatch.setattr(task_service, "weaned_from_recovery_clause", recording)
    farm_today = today(IST_NAME)
    tap_day = farm_today - timedelta(days=2)

    owner = await owner_with_farm(client, email="d02ff-u3-a@farm.in")
    _doe, duty_id, _older, newer_ids = await _older_litter_weaning(client, owner)
    await _set_status(client, owner, newer_ids[0], "DEAD", farm_today - timedelta(days=1))
    await _complete_tapped(client, owner, duty_id, tap_day)
    assert asked == [None]

    asked.clear()
    owner = await owner_with_farm(client, email="d02ff-u3-b@farm.in")
    _doe, duty_id, _older, newer_ids = await _older_litter_weaning(client, owner)
    for kid_id in newer_ids:
        await _set_status(client, owner, kid_id, "DEAD", farm_today - timedelta(days=1))
    await _complete_tapped(client, owner, duty_id, tap_day)
    assert asked == [tap_day]


# ---------------------------------------------------------------------------
# What never moves the date.
# ---------------------------------------------------------------------------


async def test_g2_a_loss_dated_before_the_tap_keeps_the_tap_day(
    client: httpx.AsyncClient,
) -> None:
    """G2. A pregnancy loss dated five days ago, before a release tapped four
    days ago, though recorded after it: the release keeps the tap day."""
    owner = await owner_with_farm(client, email="d02ff-g2@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (doe, other) = await buy_batch(client, owner, bought, count=2)
    pregnancy = await bought_pregnant(client, owner, doe, bought - timedelta(days=40), bought)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _lose_pregnancy(client, owner, pregnancy, farm_today - timedelta(days=5))
    tap_day = farm_today - timedelta(days=4)

    await _complete_tapped(client, owner, release_id, tap_day)

    for animal_id in (doe, other):
        await _assert_left(animal_id, "QUARANTINE", "FOUNDATION", tap_day)


@pytest.mark.parametrize("twin_died", [True, False], ids=["twin-died-before-the-tap", "no-death"])
async def test_g3_a_death_before_the_tap_keeps_the_weaning_on_the_tap_day(
    client: httpx.AsyncClient, twin_died: bool
) -> None:
    """G3. A weaning tapped four days ago; the buck twin died six days ago (or
    nobody died). Nothing after the tap: the weaning keeps the tap day."""
    owner = await owner_with_farm(client, email=f"d02ff-g3-{twin_died}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    doe_id, buck_kid, doe_kid, weaning = await _twins_awaiting_weaning(client, owner, farm_id)
    if twin_died:
        await _set_status(client, owner, buck_kid, "DEAD", farm_today - timedelta(days=6))
    tap_day = farm_today - timedelta(days=4)

    await _complete_tapped(client, owner, weaning.id, tap_day)

    await _assert_left(doe_kid, "RECOVERY", "FEMALE_KIDS", tap_day)
    await _assert_left(doe_id, "RECOVERY", "RESTING", tap_day)


async def test_g4_a_weight_or_one_animals_treatment_never_moves_a_weaning(
    client: httpx.AsyncClient,
) -> None:
    """G4. A weaning tapped at 18:00 yesterday. Every animal was weighed today
    and the dam treated for mastitis today (no hold): neither is a record the
    weaning rests on, so every move is dated yesterday."""
    owner = await owner_with_farm(client, email="d02ff-g4@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    yesterday = farm_today - timedelta(days=1)
    doe_id, kid_ids = await _litter_kidded_days_ago(client, owner, WEANING + 1)
    weaning = await pending_duty(farm_id, "WEANING", animal_id=doe_id)
    await set_created_at(weaning.id, naive_utc(local(yesterday, 6)) - timedelta(days=60))
    treated = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": doe_id,
            "type": "TREATMENT",
            "disease_target": "Mastitis",
        },
        headers=owner,
    )
    assert treated.status_code == 201, treated.text

    await _complete_tapped(client, owner, weaning.id, yesterday)

    for animal_id in (*kid_ids, doe_id):
        assert (await last_move(animal_id)).effective_date == yesterday, animal_id


@pytest.mark.parametrize("days_before_tap", [1, 0], ids=["day-before-the-tap", "the-tap-day"])
async def test_g5_a_kidding_dated_on_or_before_the_tap_day_keeps_the_tap_day(
    client: httpx.AsyncClient, days_before_tap: int
) -> None:
    """G5. A stillborn kidding dated the day before the tap, or on the tap's
    own day, recorded after it: only a record dated after the tap's day moves
    the release, so it keeps the tap day."""
    owner = await owner_with_farm(client, email=f"d02ff-g5-{days_before_tap}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    tap_day = farm_today - timedelta(days=4)
    kidded_on = tap_day - timedelta(days=days_before_tap)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _stillborn(client, owner, pregnancy, kidded_on)

    await _complete_tapped(client, owner, release_id, tap_day)

    await _assert_left(dam, "QUARANTINE", "RECOVERY", tap_day)
    await _assert_left(other, "QUARANTINE", "FOUNDATION", tap_day)


async def test_g6_a_kidding_closes_the_kidding_pen_move_before_a_late_done(
    client: httpx.AsyncClient,
) -> None:
    """G6. A doe's move to the kidding pen is tapped two days ago; she kids
    yesterday, recorded on the web, which skips the move. The late Done is
    refused (409, not pending) and her last move is the kidding's."""
    owner = await owner_with_farm(client, email="d02ff-g6@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    doe, _buck, breeding = await pregnant_doe(
        client, owner, gestation_days=DELIVERY_MOVE_GESTATION_DAY + 3
    )
    doe_id = json_int(doe["id"])
    delivery = await pending_duty(
        farm_id, "BUCKET_MOVE", animal_id=doe_id, title_key="move_to_delivery"
    )
    await set_created_at(delivery.id, naive_utc(local(delivery.due_date, 6)) - timedelta(days=90))
    kidded_on = farm_today - timedelta(days=1)
    kidding = await post_kidding(
        client, owner, json_int(breeding["id"]), date=kidded_on.isoformat(), kids=[{"sex": "M"}]
    )
    assert kidding.status_code == 201, kidding.text

    late = await client.post(
        f"/api/tasks/{delivery.id}/complete",
        json={"performed_at": wire(local(farm_today - timedelta(days=2), 18))},
        headers=owner,
    )

    assert late.status_code == 409, late.text
    assert "Task is not pending" in late.text
    assert (await task_row(delivery.id)).status == TaskStatus.SKIPPED.value
    moved = await last_move(doe_id)
    assert (moved.to_bucket, moved.effective_date) == ("RECOVERY", kidded_on)


@pytest.mark.parametrize("sent", ["no-body", "eight-days-old"])
async def test_g7_a_release_with_no_accepted_device_time_is_dated_on_arrival(
    client: httpx.AsyncClient, sent: str
) -> None:
    """G7. A stillborn kidding two days ago, and a release sent with no device
    time, or one eight days old (outside the week): dated on arrival, as
    before duties-02, with completed_at the arrival time."""
    owner = await owner_with_farm(client, email=f"d02ff-g7-{sent}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=2)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _stillborn(client, owner, pregnancy, kidded_on)
    body = (
        None if sent == "no-body" else {"performed_at": wire(datetime.now(UTC) - timedelta(days=8))}
    )

    before = utcnow()
    released = await client.post(f"/api/tasks/{release_id}/complete", json=body, headers=owner)
    after = utcnow()

    assert released.status_code == 200, released.text
    completed_at = (await task_row(release_id)).completed_at
    assert completed_at is not None and before <= completed_at <= after
    await _assert_left(dam, "QUARANTINE", "RECOVERY", farm_today)
    await _assert_left(other, "QUARANTINE", "FOUNDATION", farm_today)


async def test_g7_a_raised_release_replays_unchanged_under_its_key(
    client: httpx.AsyncClient,
) -> None:
    """G7 (c). A release tapped four days ago and raised to a stillborn
    kidding two days ago is retried under the same Idempotency-Key and body:
    the replay returns the first answer and moves nobody a second time."""
    owner = await owner_with_farm(client, email="d02ff-g7-replay@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    kidded_on = farm_today - timedelta(days=2)
    pregnancy = await bought_pregnant(
        client, owner, dam, kidded_on - timedelta(days=GESTATION), bought
    )
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    await _stillborn(client, owner, pregnancy, kidded_on)
    keyed = owner | {"Idempotency-Key": "d02ff-g7-release-1"}
    body = {"performed_at": wire(local(farm_today - timedelta(days=4), 18))}
    path = f"/api/tasks/{release_id}/complete"

    first = await client.post(path, json=body, headers=keyed)
    assert first.status_code == 200, first.text
    rebreeds = len(await _rebreed_duties(dam))
    replay = await client.post(path, json=body, headers=keyed)

    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotency-Replayed") == "true"
    assert replay.json() == first.json()
    for animal_id in (dam, other):
        (left,) = await _moves_out_of(animal_id, "QUARANTINE")
        assert left.effective_date == kidded_on
    assert len(await _rebreed_duties(dam)) == rebreeds


async def test_g9_a_completion_with_no_device_time_never_runs_the_fact_floors(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G9 (white box). A release and a weaning completed with no body are
    dated on arrival, exactly as before duties-02, with no extra read."""
    monkeypatch.setattr(task_service, "_release_fact_floor", _refuse_fact_floor)
    monkeypatch.setattr(task_service, "_dependants_left_after", _refuse_fact_floor)
    owner = await owner_with_farm(client, email="d02ff-g9@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, animals = await buy_batch(client, owner, bought, count=2)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    released = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert released.status_code == 200, released.text
    doe_id, _kids = await _litter_kidded_days_ago(client, owner, WEANING + 1)
    weaning = await pending_duty(farm_id, "WEANING", animal_id=doe_id)

    done = await client.post(f"/api/tasks/{weaning.id}/complete", headers=owner)

    assert done.status_code == 200, done.text
    for animal_id in animals:
        await _assert_left(animal_id, "QUARANTINE", "FOUNDATION", farm_today)
    await _assert_left(doe_id, "RECOVERY", "RESTING", farm_today)


@pytest.mark.parametrize("fact", ["kidding", "death", "batch-record"])
async def test_g13_another_batchs_records_never_move_this_release(
    client: httpx.AsyncClient, fact: str
) -> None:
    """G13. Two batches bought the same day. Batch B gets, two days ago, a
    stillborn kidding, a death or a batch record; batch A's release, tapped
    four days ago, keeps the tap day."""
    owner = await owner_with_farm(client, email=f"d02ff-g13-{fact}@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_a, animals_a = await buy_batch(client, owner, bought, count=2)
    batch_b, (doe_b, _other_b) = await buy_batch(client, owner, bought, count=2)
    fact_on = farm_today - timedelta(days=2)
    if fact == "kidding":
        pregnancy_b = await bought_pregnant(
            client, owner, doe_b, fact_on - timedelta(days=GESTATION), bought
        )
        await _stillborn(client, owner, pregnancy_b, fact_on)
    elif fact == "death":
        await _set_status(client, owner, doe_b, "DEAD", fact_on)
    else:
        await _batch_record(client, owner, batch_b, fact_on)
    release_a = await _protocol_done(client, owner, farm_id, batch_a, bought)
    tap_day = farm_today - timedelta(days=4)

    await _complete_tapped(client, owner, release_a, tap_day)

    for animal_id in animals_a:
        await _assert_left(animal_id, "QUARANTINE", "FOUNDATION", tap_day)


async def test_g14_another_farms_records_never_move_this_farms_release(
    client: httpx.AsyncClient,
) -> None:
    """G14. Farms A and B each have a release tapped four days ago. Farm B
    records, two days ago, a stillborn kidding, a death and a batch record:
    farm B's release moves that day, farm A's keeps the tap day."""
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    tap_day = farm_today - timedelta(days=4)
    fact_on = farm_today - timedelta(days=2)
    owner_a = await owner_with_farm(client, email="d02ff-g14-a@farm.in")
    owner_b = await owner_with_farm(client, email="d02ff-g14-b@farm.in")
    farm_a = int(owner_a["X-Farm-Id"])
    farm_b = int(owner_b["X-Farm-Id"])
    batch_a, animals_a = await buy_batch(client, owner_a, bought, count=2)
    batch_b, (dam_b, gone_b, stays_b) = await buy_batch(client, owner_b, bought, count=3)
    pregnancy_b = await bought_pregnant(
        client, owner_b, dam_b, fact_on - timedelta(days=GESTATION), bought
    )
    await _stillborn(client, owner_b, pregnancy_b, fact_on)
    await _set_status(client, owner_b, gone_b, "DEAD", fact_on)
    release_a = await _protocol_done(client, owner_a, farm_a, batch_a, bought)
    release_b = await _protocol_done(client, owner_b, farm_b, batch_b, bought)
    await _batch_record(client, owner_b, batch_b, fact_on)

    await _complete_tapped(client, owner_a, release_a, tap_day)
    await _complete_tapped(client, owner_b, release_b, tap_day)

    for animal_id in animals_a:
        await _assert_left(animal_id, "QUARANTINE", "FOUNDATION", tap_day)
    await _assert_left(dam_b, "QUARANTINE", "RECOVERY", fact_on)
    await _assert_left(stays_b, "QUARANTINE", "FOUNDATION", fact_on)


async def test_g15_a_device_time_from_earlier_today_never_runs_the_fact_floors(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G15 (white box). A release and a weaning sent with a device time from
    00:01 today, farm time: the work day is today already, so nothing can
    raise it and neither floor runs."""
    monkeypatch.setattr(task_service, "_release_fact_floor", _refuse_fact_floor)
    monkeypatch.setattr(task_service, "_dependants_left_after", _refuse_fact_floor)
    owner = await owner_with_farm(client, email="d02ff-g15@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    bought = farm_today - timedelta(days=50)
    batch_id, animals = await buy_batch(client, owner, bought, count=2)
    release_id = await _protocol_done(client, owner, farm_id, batch_id, bought)
    doe_id, _buck_kid, _doe_kid, weaning = await _twins_awaiting_weaning(client, owner, farm_id)
    early = {"performed_at": wire(local(farm_today, 0, 1))}

    released = await client.post(f"/api/tasks/{release_id}/complete", json=early, headers=owner)
    weaned = await client.post(f"/api/tasks/{weaning.id}/complete", json=early, headers=owner)

    assert released.status_code == 200, released.text
    assert weaned.status_code == 200, weaned.text
    for animal_id in animals:
        await _assert_left(animal_id, "QUARANTINE", "FOUNDATION", farm_today)
    await _assert_left(doe_id, "RECOVERY", "RESTING", farm_today)


async def test_g16_a_loss_closes_the_day_100_step_up_before_a_late_done(
    client: httpx.AsyncClient,
) -> None:
    """G16. The gestation-day-100 step-up, due and tapped two days ago; the
    pregnancy is lost yesterday, recorded on the web, which rests the doe and
    skips the step-up. The late Done is refused (409, not pending) and no
    PREGNANCY_LATE move is recorded."""
    owner = await owner_with_farm(client, email="d02ff-g16@farm.in")
    farm_id = int(owner["X-Farm-Id"])
    farm_today = today(IST_NAME)
    due = farm_today - timedelta(days=2)
    doe, breeding = await make_pregnancy(client, owner, due - timedelta(days=LATE_DAY))
    doe_id = json_int(doe["id"])
    step_up = await pending_duty(
        farm_id, "BUCKET_MOVE", animal_id=doe_id, title_key="move_to_pregnancy_late"
    )
    await set_created_at(step_up.id, naive_utc(local(due, 6)) - timedelta(days=60))
    lost_on = farm_today - timedelta(days=1)
    await _lose_pregnancy(client, owner, breeding, lost_on)

    late = await client.post(
        f"/api/tasks/{step_up.id}/complete",
        json={"performed_at": wire(local(due, 18))},
        headers=owner,
    )

    assert late.status_code == 409, late.text
    assert "Task is not pending" in late.text
    await _assert_left(doe_id, "PREGNANCY_EARLY", "RESTING", lost_on)
    async with get_sessionmaker()() as db:
        late_moves = (
            await db.execute(
                select(BucketMove.id).where(
                    BucketMove.animal_id == doe_id, BucketMove.to_bucket == "PREGNANCY_LATE"
                )
            )
        ).all()
    assert late_moves == []
