"""animals-fu-01: the day-45 release duty names where each animal really goes.

breeding-01 made the release place a doe bought in kid by her gestation day
(PREGNANCY_EARLY, PREGNANCY_LATE, DELIVERY from day 135) and a dam that
kidded in quarantine, with her kids, in RECOVERY. The duty's text still
named the pens by sex alone ("release to FOUNDATION"), so the crew penned a
doe due in days among the 6-7-month doelings while her records (and her
feed line) went to DELIVERY, and nothing sent her to the kidding pen.

Now the release and every read of its duty share one plan
(services.tasks.plan_quarantine_release over release_breeding_facts):

* ``title_args.destinations`` are the pens the text names (FOUNDATION and/or
  MALE_KIDS by sex; for a batch nobody leaves by sex, the pen most of it
  goes to);
* ``title_args.exceptions`` name every other animal by ear tag with its pen
  (all of them: the tablet and the batch page render from these), and the
  English title appends "; except: <tag> -> <PEN>, ...", counting the ones
  its 200-character column has no room for ("+2 more");
* the completed duty keeps what it did;
* riders: a legacy supplier prefix that would push the rewritten title past
  the column gives way to "[Batch #<id>] "; the SMS digest names the pens.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
from sqlalchemy import select, text, update

from app.db import get_sessionmaker
from app.models import (
    MAX_TASK_TITLE_LENGTH,
    Animal,
    Farm,
    NotificationRecipient,
    PurchaseBatch,
    QuarantineReleaseException,
    Task,
    quarantine_release_display,
    quarantine_release_title,
)
from app.services.notifications.service import _digest_text_for_recipient
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_extended import post_kidding
from .test_breeding_unrecorded_service import buy_batch, recorded, release, work_protocol
from .test_health_extended import worker_with_role
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

STEP = "Day 45: 10% zinc sulfate footbath → "
FOUNDATION_PHRASE = f"{STEP}release to FOUNDATION"
MIXED_PHRASE = f"{STEP}females to FOUNDATION, males to MALE_KIDS"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def tags_of(animal_ids: list[int]) -> dict[int, str]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(select(Animal.id, Animal.tag_number).where(Animal.id.in_(animal_ids)))
        ).all()
    return {row.id: row.tag_number for row in rows}


async def bucket_of(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal.current_bucket


async def release_row(batch_id: int) -> Task:
    async with get_sessionmaker()() as db:
        (task,) = (
            await db.execute(
                select(Task).where(
                    Task.purchase_batch_id == batch_id, Task.category == "BUCKET_MOVE"
                )
            )
        ).scalars()
        return task


async def finish_prerequisites(batch_id: int) -> int:
    """Every protocol duty but the release is DONE; returns the release id."""
    release_id = (await release_row(batch_id)).id
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.purchase_batch_id == batch_id, Task.id != release_id)
            .values(status="DONE", completed_at=text("timezone('UTC', now())"))
        )
        await db.commit()
    return release_id


def board_rows(payload: object) -> list[JsonObject]:
    tabs = json_object(payload)
    return json_objects(
        tabs["today"] + tabs["overdue"] + tabs["upcoming"] + tabs["awaiting"] + tabs["completed"]
    )


async def board_release(client: httpx.AsyncClient, headers: Headers, batch_id: int) -> JsonObject:
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    (row,) = [
        row
        for row in board_rows(resp.json())
        if row["purchase_batch_id"] == batch_id and row["category"] == "BUCKET_MOVE"
    ]
    return row


async def detail_release(client: httpx.AsyncClient, headers: Headers, batch_id: int) -> JsonObject:
    resp = await client.get(f"/api/purchases/{batch_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    (row,) = [
        row
        for row in json_objects(json_object(resp.json())["tasks"])
        if row["category"] == "BUCKET_MOVE"
    ]
    return row


async def every_read(
    client: httpx.AsyncClient, owner: Headers, vet: Headers, batch_id: int
) -> dict[str, JsonObject]:
    """The board, the single-duty read, the dashboard, and the batch detail
    for the owner and for the Vet (schedule-only rows)."""
    release_id = (await release_row(batch_id)).id
    rows: dict[str, JsonObject] = {
        "board": await board_release(client, owner, batch_id),
        "detail": await detail_release(client, owner, batch_id),
        "vet detail": await detail_release(client, vet, batch_id),
    }
    single = await client.get(f"/api/tasks/{release_id}", headers=owner)
    assert single.status_code == 200, single.text
    rows["single"] = json_object(single.json())
    dashboard = json_object((await client.get("/api/dashboard", headers=owner)).json())
    (rows["dashboard"],) = [
        row
        for row in json_objects(dashboard["todays_tasks"] + dashboard["overdue_tasks"])
        if row["id"] == release_id
    ]
    return rows


# ---------------------------------------------------------------------------
# The P1 scenario: a doe at gestation day 138 on the release date
# ---------------------------------------------------------------------------
async def test_a_doe_due_to_kid_is_named_for_delivery_on_every_read(
    client: httpx.AsyncClient,
) -> None:
    """A female batch of four, one recorded pregnant (breeding-01) and at
    gestation day 138 on the release date: every read of the duty says
    'release to FOUNDATION; except: <her tag> -> DELIVERY'."""
    owner = await owner_with_farm(client)
    vet = await worker_with_role(client, owner, "VET", "vet@afu01.in")
    bought = today() - timedelta(days=44)  # the release is due today
    batch_id, does = await buy_batch(client, owner, bought, count=4)
    due = does[1]
    await recorded(client, owner, due, today() - timedelta(days=138), bought)
    tag = (await tags_of([due]))[due]

    for where, row in (await every_read(client, owner, vet, batch_id)).items():
        assert row["title_key"] == "quarantine_release", where
        assert row["title_args"]["destinations"] == ["FOUNDATION"], where
        assert row["title_args"]["exceptions"] == [{"tag": tag, "bucket": "DELIVERY"}], where
        assert "exceptions_more" not in row["title_args"], where
        assert row["title"] == (
            f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: {tag} -> DELIVERY"
        ), where


async def test_the_done_release_keeps_the_exception_it_used(client: httpx.AsyncClient) -> None:
    """The release puts her in DELIVERY and the others in FOUNDATION, and the
    DONE duty keeps naming her, once nobody is left in quarantine."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, does = await buy_batch(client, owner, bought, count=3)
    due = does[0]
    await recorded(client, owner, due, today() - timedelta(days=138), bought)
    tag = (await tags_of([due]))[due]
    pending_title = (await board_release(client, owner, batch_id))["title"]

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text
    assert await bucket_of(due) == "DELIVERY"
    assert {await bucket_of(doe) for doe in does[1:]} == {"FOUNDATION"}

    expected_args = {
        "destinations": ["FOUNDATION"],
        "exceptions": [{"tag": tag, "bucket": "DELIVERY"}],
    }
    shown = json_object(done.json())
    assert shown["status"] == "DONE"
    assert shown["title"] == pending_title
    stored = await release_row(batch_id)
    assert stored.title == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: {tag} -> DELIVERY"
    assert {k: stored.title_args[k] for k in expected_args} == expected_args
    listed = await board_release(client, owner, batch_id)
    assert listed["status"] == "DONE"
    assert listed["title"] == stored.title
    assert listed["title_args"]["exceptions"] == expected_args["exceptions"]


async def test_a_plain_female_batch_reads_as_before(client: httpx.AsyncClient) -> None:
    """No pregnancy, no kidding: destinations alone, and the title unchanged,
    pending and done."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, _does = await buy_batch(client, owner, today() - timedelta(days=44), count=2)
    row = await board_release(client, owner, batch_id)
    assert row["title_args"]["destinations"] == ["FOUNDATION"]
    assert "exceptions" not in row["title_args"]
    assert "exceptions_more" not in row["title_args"]
    assert row["title"] == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}"

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    assert (await release(client, owner, release_id)).status_code == 200
    stored = await release_row(batch_id)
    assert stored.title == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}"
    assert "exceptions" not in stored.title_args
    assert stored.title_args["destinations"] == ["FOUNDATION"]


async def test_a_dam_that_kidded_in_quarantine_is_named_for_recovery_with_her_kids(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidding = await post_kidding(
        client,
        owner,
        br["id"],
        date=(bought + timedelta(days=20)).isoformat(),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidding.status_code == 201, kidding.text
    async with get_sessionmaker()() as db:
        kid_ids = list((await db.execute(select(Animal.id).where(Animal.dam_id == dam))).scalars())
    tags = await tags_of([dam, *kid_ids])
    expected = sorted(
        ({"tag": tags[animal], "bucket": "RECOVERY"} for animal in (dam, *kid_ids)),
        key=lambda item: item["tag"],
    )

    row = await board_release(client, owner, batch_id)
    assert row["title_args"]["destinations"] == ["FOUNDATION"]
    assert row["title_args"]["exceptions"] == expected
    listed = ", ".join(f"{item['tag']} -> RECOVERY" for item in expected)
    assert row["title"] == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: {listed}"

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    assert (await release(client, owner, release_id)).status_code == 200
    assert {await bucket_of(animal) for animal in (dam, *kid_ids)} == {"RECOVERY"}
    assert await bucket_of(other) == "FOUNDATION"
    stored = await release_row(batch_id)
    assert stored.title_args["exceptions"] == expected
    assert stored.title == row["title"]


async def test_a_batch_of_one_doe_in_kid_names_her_pen_as_the_destination(
    client: httpx.AsyncClient,
) -> None:
    """Nobody leaves by sex: the text names the pen she goes to, with no
    'except' clause (a one-head 'New purchase' of a pregnant doe)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (doe,) = await buy_batch(client, owner, bought, count=1)
    await recorded(client, owner, doe, today() - timedelta(days=110), bought)

    row = await board_release(client, owner, batch_id)
    assert row["title_args"]["destinations"] == ["PREGNANCY_LATE"]
    assert "exceptions" not in row["title_args"]
    assert row["title"] == f"[Batch #{batch_id}] {STEP}release to PREGNANCY_LATE"

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    assert (await release(client, owner, release_id)).status_code == 200
    assert await bucket_of(doe) == "PREGNANCY_LATE"
    assert (await release_row(batch_id)).title == row["title"]


async def test_every_doe_is_named_in_title_args_and_the_title_counts_what_it_cannot_fit(
    client: httpx.AsyncClient,
) -> None:
    """Twelve does in kid and one open doe: title_args name all twelve with
    their pen on every read and on the done row (the tablet and the batch
    page render from them, so no doe is left to the main text); only the
    English title lists what fits its column and counts the rest, never
    cutting a tag."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, does = await buy_batch(client, owner, bought, count=13)
    for offset, doe in enumerate(does[:12]):
        await recorded(client, owner, doe, today() - timedelta(days=80 + offset), bought)
    tags = await tags_of(does[:12])
    every = sorted(tags.values())

    row = await board_release(client, owner, batch_id)
    args = row["title_args"]
    assert args["destinations"] == ["FOUNDATION"]
    assert args["exceptions"] == [{"tag": tag, "bucket": "PREGNANCY_EARLY"} for tag in every]
    assert "exceptions_more" not in args
    title = str(row["title"])
    assert len(title) <= MAX_TASK_TITLE_LENGTH
    shown = [tag for tag in every if f"{tag} -> PREGNANCY_EARLY" in title]
    assert shown == every[: len(shown)] and shown
    assert len(shown) < 12
    assert title.endswith(f", +{12 - len(shown)} more")
    detail = await client.get(f"/api/purchases/{batch_id}", headers=owner)
    assert detail.status_code == 200, detail.text
    (on_page,) = [
        task
        for task in json_objects(json_object(detail.json())["tasks"])
        if task["category"] == "BUCKET_MOVE"
    ]
    assert json_object(on_page["title_args"])["exceptions"] == args["exceptions"]

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    assert (await release(client, owner, release_id)).status_code == 200
    stored = await release_row(batch_id)
    assert stored.title == title
    assert stored.title_args["exceptions"] == args["exceptions"]
    assert "exceptions_more" not in stored.title_args
    for doe in does[:12]:
        assert await bucket_of(doe) == "PREGNANCY_EARLY"
    assert await bucket_of(does[12]) == "FOUNDATION"


# ---------------------------------------------------------------------------
# Riders
# ---------------------------------------------------------------------------
async def legacy_mixed_batch(client: httpx.AsyncClient, owner: Headers) -> tuple[int, list[int]]:
    """A NULL-sex batch (before batches had a sex) holding one female and one
    male in quarantine; its release is due today."""
    batch_id, (doe, buck) = await buy_batch(client, owner, today() - timedelta(days=44), count=2)
    async with get_sessionmaker()() as db:
        await db.execute(update(PurchaseBatch).where(PurchaseBatch.id == batch_id).values(sex=None))
        await db.execute(update(Animal).where(Animal.id == buck).values(sex="M"))
        await db.commit()
    return batch_id, [doe, buck]


async def test_a_long_legacy_supplier_prefix_gives_way_so_the_mixed_release_completes(
    client: httpx.AsyncClient,
) -> None:
    """A '[<120-character supplier> #id] ' prefix (August-September 2026
    titles) plus the mixed text would pass the 200-character column: the
    release completes, and the title takes the '[Batch #id] ' prefix."""
    owner = await owner_with_farm(client)
    batch_id, (doe, buck) = await legacy_mixed_batch(client, owner)
    release_id = await finish_prerequisites(batch_id)
    legacy = f"[{'S' * 120} #{batch_id}] {FOUNDATION_PHRASE}"
    async with get_sessionmaker()() as db:
        await db.execute(update(Task).where(Task.id == release_id).values(title=legacy))
        await db.commit()

    pending = await board_release(client, owner, batch_id)
    assert pending["title"] == f"[Batch #{batch_id}] {MIXED_PHRASE}"

    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    stored = await release_row(batch_id)
    assert len(stored.title) <= MAX_TASK_TITLE_LENGTH
    assert stored.title == f"[Batch #{batch_id}] {MIXED_PHRASE}"
    assert stored.title_args["destinations"] == ["FOUNDATION", "MALE_KIDS"]
    assert await bucket_of(doe) == "FOUNDATION"
    assert await bucket_of(buck) == "MALE_KIDS"


async def test_the_sms_digest_names_the_pens_of_a_legacy_mixed_batch(
    client: httpx.AsyncClient,
) -> None:
    """The Animal Mover's morning SMS reads the release as the board does:
    'females to FOUNDATION, males to MALE_KIDS', not the stored 'release to
    FOUNDATION', and that line is not cut inside the pens."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    team = json_object((await client.get("/api/team", headers=owner)).json())
    mover_role = next(
        json_int(role["id"]) for role in json_objects(team["roles"]) if role["code"] == "MOVER"
    )
    worker = await client.post(
        "/api/team/workers",
        json={
            "name": "Mover",
            "email": "mover-sms@afu01.in",
            "password": "worker-pass-123",
            "role_id": mover_role,
        },
        headers=owner,
    )
    assert worker.status_code == 201, worker.text
    membership_id = json_int(json_object(worker.json())["id"])
    batch_id, _animals = await legacy_mixed_batch(client, owner)
    assert (await release_row(batch_id)).title == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}"

    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        recipient = NotificationRecipient(
            farm_id=farm_id,
            membership_id=membership_id,
            phone="+919999900101",
            daily_digest=True,
            screening_flags=True,
            kidding_watch=True,
            overdue_critical=True,
            feed_reorder=True,
        )
        db.add(recipient)
        await db.commit()
        body = await _digest_text_for_recipient(db, farm, recipient, today(farm.timezone))
    assert body is not None
    assert f"- [Batch #{batch_id}] {MIXED_PHRASE}" in body.splitlines()


# ---------------------------------------------------------------------------
# The title rules, directly
# ---------------------------------------------------------------------------
def test_the_display_names_by_sex_pens_and_lists_the_rest_in_tag_order() -> None:
    display = quarantine_release_display(
        [
            ("B7-03", "FOUNDATION"),
            ("B7-02", "DELIVERY"),
            ("B7-01", "MALE_KIDS"),
            ("K-9", "FEMALE_KIDS"),
            ("B7-04", "RECOVERY"),
        ]
    )
    assert display == {
        "destinations": ["FOUNDATION", "MALE_KIDS"],
        "exceptions": [
            {"tag": "B7-02", "bucket": "DELIVERY"},
            {"tag": "B7-04", "bucket": "RECOVERY"},
            {"tag": "K-9", "bucket": "FEMALE_KIDS"},
        ],
    }
    assert quarantine_release_display([]) is None
    # Nobody by sex: the pen most of them go to, the rest as exceptions.
    assert quarantine_release_display(
        [("D-1", "RECOVERY"), ("K-1", "RECOVERY"), ("D-2", "DELIVERY")]
    ) == {
        "destinations": ["RECOVERY"],
        "exceptions": [{"tag": "D-2", "bucket": "DELIVERY"}],
    }
    # Every one, however many: nothing is left to a count.
    many = quarantine_release_display(
        [(f"B7-{n:03d}", "PREGNANCY_LATE") for n in range(40)] + [("B7-999", "FOUNDATION")]
    )
    assert many is not None
    assert [item["tag"] for item in many["exceptions"]] == [f"B7-{n:03d}" for n in range(40)]


def test_the_title_keeps_its_prefix_while_it_fits_and_never_cuts_a_tag() -> None:
    title = f"[Batch #7] {FOUNDATION_PHRASE}"
    assert (
        quarantine_release_title(
            title,
            ["FOUNDATION"],
            batch_id=7,
            exceptions=[{"tag": "G-1", "bucket": "DELIVERY"}, {"tag": "G-2", "bucket": "RECOVERY"}],
        )
        == f"[Batch #7] {FOUNDATION_PHRASE}; except: G-1 -> DELIVERY, G-2 -> RECOVERY"
    )
    # A title this code never wrote is left alone.
    assert quarantine_release_title("Move the bucks", ["MALE_KIDS"], batch_id=7) == "Move the bucks"
    # A short legacy prefix that fits is kept.
    legacy = f"[Armoor #7] {FOUNDATION_PHRASE}"
    assert quarantine_release_title(legacy, ["FOUNDATION", "MALE_KIDS"], batch_id=7) == (
        f"[Armoor #7] {MIXED_PHRASE}"
    )
    # Long tags: as many as fit, the rest counted, within the column.
    long_tags: list[QuarantineReleaseException] = [
        {"tag": f"{'T' * 45}-{n:02d}", "bucket": "PREGNANCY_EARLY"} for n in range(10)
    ]
    rewritten = quarantine_release_title(
        f"[{'S' * 120} #7] {FOUNDATION_PHRASE}",
        ["FOUNDATION"],
        batch_id=7,
        exceptions=long_tags,
    )
    assert len(rewritten) <= MAX_TASK_TITLE_LENGTH
    assert rewritten.startswith(f"[Batch #7] {FOUNDATION_PHRASE}; except: ")
    shown = sum(1 for item in long_tags if f"{item['tag']} -> PREGNANCY_EARLY" in rewritten)
    assert shown >= 1
    assert rewritten.endswith(f", +{10 - shown} more")
    # The most that fit: one more named goat would pass the column.
    with_one_more = rewritten.replace(
        f", +{10 - shown} more",
        f", {long_tags[shown]['tag']} -> PREGNANCY_EARLY"
        + (f", +{10 - shown - 1} more" if 10 - shown - 1 else ""),
    )
    assert len(with_one_more) > MAX_TASK_TITLE_LENGTH
    # Hundreds of exceptions: the column still holds, every shown tag is whole.
    hundreds: list[QuarantineReleaseException] = [
        {"tag": f"B7-{n:03d}", "bucket": "PREGNANCY_LATE"} for n in range(600)
    ]
    crowded = quarantine_release_title(title, ["FOUNDATION"], batch_id=7, exceptions=hundreds)
    assert len(crowded) <= MAX_TASK_TITLE_LENGTH
    named = crowded.split("; except: ", 1)[1].split(", ")
    assert named[-1] == f"+{600 - (len(named) - 1)} more"
    assert named[:-1] == [f"B7-{n:03d} -> PREGNANCY_LATE" for n in range(len(named) - 1)]
