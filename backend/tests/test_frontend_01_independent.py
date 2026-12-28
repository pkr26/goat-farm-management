"""frontend-01 independent verification (round 1): the duty payloads the Telugu
titles render from.

frontend-01 is a frontend-only cluster: duty titles render from ``title_key``
and ``title_args`` in the worker's language, so existing duties pick up the
corrected Telugu without a migration. Two cross-layer assumptions back that:

* the kidding duties a CLEANER's Telugu-first tablet shows (kidding watch,
  stall clean-out) reach that worker with their title key, and
* the five duties whose title names a destination pen carry no ``bucket``
  title arg, so the frontend renders its fixed default for the key
  (lib/task-title.ts DESTINATION_BUCKETS). That default must be the pen the
  backend's own title names, the pen the duty really moves the animal to.
"""

from datetime import timedelta

import httpx

from app.models.enums import Bucket
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_extended import all_tasks, make_kidding, pregnant_doe, worker_headers
from .type_helpers import JsonObject, json_objects

# Mirrors frontend/src/lib/task-title.ts DESTINATION_BUCKETS.
FRONTEND_DESTINATION_BUCKETS = {
    "move_to_delivery": Bucket.DELIVERY.value,
    "move_to_pregnancy_late": Bucket.PREGNANCY_LATE.value,
    "move_to_resting": Bucket.RESTING.value,
    "wean_kids": Bucket.RESTING.value,
    "quarantine_release": Bucket.FOUNDATION.value,
    # animals-01: a male batch's release duty.
    "quarantine_release_males": Bucket.MALE_KIDS.value,
}


def assert_destination_contract(task: JsonObject) -> None:
    key = task["title_key"]
    assert key in FRONTEND_DESTINATION_BUCKETS, key
    # No payload pen: the frontend's per-key default is what renders.
    assert "bucket" not in (task["title_args"] or {}), task
    # The legacy English title names the same pen the frontend renders.
    assert FRONTEND_DESTINATION_BUCKETS[key] in task["title"], task
    other_pens = {bucket.value for bucket in Bucket} - {FRONTEND_DESTINATION_BUCKETS[key]}
    assert not any(pen in task["title"].split() for pen in other_pens), task


async def test_pregnancy_and_postpartum_move_duties_name_the_frontend_default_pen(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    _, _, pregnancy = await pregnant_doe(client, owner, tag="F01-PREG", gestation_days=60)
    _, _, live = await pregnant_doe(client, owner, tag="F01-LIVE", gestation_days=160)
    _, _, stillborn = await pregnant_doe(client, owner, tag="F01-STILL", gestation_days=160)
    delivery_date = (today() - timedelta(days=10)).isoformat()
    await make_kidding(
        client, owner, int(live["id"]), date=delivery_date, kids=[{"sex": "M"}, {"sex": "F"}]
    )
    await make_kidding(
        client,
        owner,
        int(stillborn["id"]),
        date=delivery_date,
        kids=[{"sex": "F", "status": "STILLBORN"}],
    )

    tasks = await all_tasks(client, owner)
    by_record: dict[int, list[JsonObject]] = {}
    for task in tasks:
        if task["status"] == "PENDING" and task["breeding_record_id"] is not None:
            by_record.setdefault(int(task["breeding_record_id"]), []).append(task)

    expected = {
        int(pregnancy["id"]): {"move_to_delivery", "move_to_pregnancy_late"},
        int(live["id"]): {"wean_kids"},
        int(stillborn["id"]): {"move_to_resting"},
    }
    for record_id, keys in expected.items():
        destination_duties = [
            task
            for task in by_record[record_id]
            if task["title_key"] in FRONTEND_DESTINATION_BUCKETS
        ]
        assert {task["title_key"] for task in destination_duties} == keys, record_id
        for task in destination_duties:
            assert_destination_contract(task)


async def test_quarantine_release_names_foundation_and_carries_no_pen_arg(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    created = await client.post(
        "/api/purchases/new",
        headers=owner,
        json={
            "date": (today() - timedelta(days=3)).isoformat(),
            "supplier": "frontend-01 supplier",
            "count": 2,
            "create_animals": True,
        },
    )
    assert created.status_code == 201, created.text
    detail = await client.get(f"/api/purchases/{created.json()['id']}", headers=owner)
    assert detail.status_code == 200, detail.text
    tasks = json_objects(detail.json()["tasks"])
    releases = [task for task in tasks if task["title_key"] == "quarantine_release"]
    assert len(releases) == 1
    assert_destination_contract(releases[0])
    # The keys whose Telugu frontend-01 rewrote all keep a title key, so the
    # schedule renders the corrected text instead of the English title.
    keys = {task["title_key"] for task in tasks}
    # quarantine-v2 re-baseline: the protocol v2's steps whose Telugu was
    # rewritten keep their title keys (the fecal exam and the day-20 ET +
    # Tetanus duty are gone; ET + TT dose 1 and the dung counts replace them).
    assert {
        "quarantine_arrival_inspection",
        "quarantine_rest",
        "quarantine_deworm",
        "quarantine_ppr_vaccine",
        "quarantine_dung_counts",
        "quarantine_et_dose1",
        "quarantine_goat_pox_vaccine",
        "quarantine_fmd_vaccine",
    } <= keys


async def test_cleaner_tablet_gets_keyed_kidding_watch_and_stall_cleanout_duties(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    cleaner = await worker_headers(client, owner, "CLEANER", "f01-cleaner@farm.in")
    _, _, watched = await pregnant_doe(client, owner, tag="F01-WATCH", gestation_days=147)
    _, _, kidded = await pregnant_doe(client, owner, tag="F01-KIDDED", gestation_days=160)
    await make_kidding(
        client,
        owner,
        int(kidded["id"]),
        date=(today() - timedelta(days=1)).isoformat(),
        kids=[{"sex": "F"}],
    )

    board = await all_tasks(client, cleaner)
    watches = [
        task
        for task in board
        if task["title_key"] == "kidding_watch" and task["breeding_record_id"] == watched["id"]
    ]
    assert watches, board
    for watch in watches:
        assert watch["category"] == "KIDDING_WATCH"
        # The frontend picks the labour-watch variant from days_before and
        # localizes the ISO kidding date; the udder/tail-head checks are in
        # the key's text, not in the args.
        assert set(watch["title_args"]) == {"tag", "kidding_date", "days_before", "due_date"}
        assert watch["title_args"]["tag"] == "F01-WATCH"
        if watch["title_args"]["days_before"] == 0:
            assert "labor watch" in watch["title"]
        else:
            assert "udder" in watch["title"]
    # The pre-kidding watches (udder fill, tail-head) reach the cleaner too,
    # not only the due-day labour watch.
    assert any(watch["title_args"]["days_before"] > 0 for watch in watches), watches

    cleanouts = [
        task
        for task in board
        if task["title_key"] == "kidding_stall_cleanout"
        and task["breeding_record_id"] == kidded["id"]
    ]
    assert len(cleanouts) == 1, board
    assert cleanouts[0]["category"] == "CLEANING"
    assert cleanouts[0]["title_args"]["tag"] == "F01-KIDDED"
    assert "bedding" in cleanouts[0]["title"]
