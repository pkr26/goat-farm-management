"""animals-fu-01 independent verification (round 1): the day-45 release duty
names where each goat really goes.

The release places a doe bought in kid by her gestation day on the day it is
done (PREGNANCY_EARLY below day 100, PREGNANCY_LATE below day 135, DELIVERY
from day 135), a dam that kidded in quarantine and her kids in RECOVERY, and
a kid whose dam is gone in its kid pen; everyone else goes by sex. Every read
of the PENDING duty, the completed duty and the morning SMS must name the
same pens the release then uses, for every shape of batch, so the crew never
pens a goat where her records and her feed line are not.
"""

from __future__ import annotations

from datetime import timedelta

import httpx
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import (
    MAX_TASK_TITLE_LENGTH,
    Animal,
    Farm,
    NotificationRecipient,
    PurchaseBatch,
    Task,
)
from app.services.notifications.service import _digest_text_for_recipient
from app.services.tasks import pending_release_displays
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_extended import post_kidding, set_status
from .test_breeding_unrecorded_service import (
    buy_batch,
    iso,
    kids_of,
    recorded,
    release,
    work_protocol,
)
from .test_health_extended import worker_with_role
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

STEP = "Day 45: 10% zinc sulfate footbath → "
FOUNDATION_PHRASE = f"{STEP}release to FOUNDATION"
MALE_PHRASE = f"{STEP}release to MALE_KIDS"
MIXED_PHRASE = f"{STEP}females to FOUNDATION, males to MALE_KIDS"
DISPLAY_ARGS = ("destinations", "exceptions", "exceptions_more")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def tags_of(animal_ids: list[int]) -> dict[int, str]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(select(Animal.id, Animal.tag_number).where(Animal.id.in_(animal_ids)))
        ).all()
    return {row.id: row.tag_number for row in rows}


async def buckets_of(animal_ids: list[int]) -> dict[int, str]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Animal.id, Animal.current_bucket).where(Animal.id.in_(animal_ids))
            )
        ).all()
    return {row.id: row.current_bucket for row in rows}


async def release_task(batch_id: int) -> Task:
    async with get_sessionmaker()() as db:
        (task,) = (
            await db.execute(
                select(Task).where(
                    Task.purchase_batch_id == batch_id, Task.category == "BUCKET_MOVE"
                )
            )
        ).scalars()
        return task


async def board_release(
    client: httpx.AsyncClient, headers: Headers, batch_id: int, tab: str | None = None
) -> JsonObject:
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    tabs = json_object(resp.json())
    names = [tab] if tab else ["today", "overdue", "upcoming", "awaiting", "completed"]
    rows = [
        row
        for name in names
        for row in json_objects(tabs[name])
        if row["purchase_batch_id"] == batch_id and row["category"] == "BUCKET_MOVE"
    ]
    assert len(rows) == 1, rows
    return rows[0]


async def batch_detail_release(
    client: httpx.AsyncClient, headers: Headers, batch_id: int
) -> JsonObject:
    resp = await client.get(f"/api/purchases/{batch_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    (row,) = [
        row
        for row in json_objects(json_object(resp.json())["tasks"])
        if row["category"] == "BUCKET_MOVE"
    ]
    return row


def display_args(args: object) -> dict[str, object]:
    return {k: v for k, v in json_object(args).items() if k in DISPLAY_ARGS}


def except_clause(pairs: list[tuple[str, str]]) -> str:
    return "; except: " + ", ".join(f"{tag} -> {pen}" for tag, pen in sorted(pairs))


def exceptions_of(pairs: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"tag": tag, "bucket": pen} for tag, pen in sorted(pairs)]


async def legacy_sexless(batch_id: int, males: list[int]) -> None:
    """Make the batch a NULL-sex (pre-sex) batch whose ``males`` are bucks."""
    async with get_sessionmaker()() as db:
        await db.execute(update(PurchaseBatch).where(PurchaseBatch.id == batch_id).values(sex=None))
        if males:
            await db.execute(update(Animal).where(Animal.id.in_(males)).values(sex="M"))
        await db.commit()


async def complete_and_check(
    client: httpx.AsyncClient,
    owner: Headers,
    farm_id: int,
    batch_id: int,
    pending: JsonObject,
    placements: dict[int, str],
) -> Task:
    """Do the protocol, complete the release, and check that each animal is
    where the pending duty said and the stored duty keeps that text."""
    release_id = await work_protocol(client, owner, farm_id, batch_id)
    done = await release(client, owner, release_id)
    assert done.status_code == 200, done.text
    assert await buckets_of(list(placements)) == placements
    stored = await release_task(batch_id)
    assert stored.status == "DONE"
    assert stored.title == pending["title"]
    assert display_args(stored.title_args) == display_args(pending["title_args"])
    shown = json_object(done.json())
    assert shown["title"] == pending["title"]
    return stored


# ---------------------------------------------------------------------------
# Gestation-day boundaries on the release day
# ---------------------------------------------------------------------------
async def test_each_gestation_boundary_names_the_pen_the_release_then_uses(
    client: httpx.AsyncClient,
) -> None:
    """Does at gestation day 99, 100, 134 and 135 on the release day, and one
    open doe: PREGNANCY_EARLY, PREGNANCY_LATE, PREGNANCY_LATE, DELIVERY by
    tag, the open doe in FOUNDATION; the completed release puts each there."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)  # the release is due today
    batch_id, does = await buy_batch(client, owner, bought, count=5)
    gestation = {does[0]: 99, does[1]: 100, does[2]: 134, does[3]: 135}
    for doe, day in gestation.items():
        await recorded(client, owner, doe, today() - timedelta(days=day), bought)
    tags = await tags_of(does)
    pens = {
        does[0]: "PREGNANCY_EARLY",
        does[1]: "PREGNANCY_LATE",
        does[2]: "PREGNANCY_LATE",
        does[3]: "DELIVERY",
        does[4]: "FOUNDATION",
    }
    pairs = [(tags[doe], pens[doe]) for doe in does[:4]]

    row = await board_release(client, owner, batch_id, "today")
    assert row["title_args"]["destinations"] == ["FOUNDATION"]
    assert row["title_args"]["exceptions"] == exceptions_of(pairs)
    assert "exceptions_more" not in row["title_args"]
    assert row["title"] == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}{except_clause(pairs)}"

    await complete_and_check(client, owner, farm_id, batch_id, row, pens)


async def test_an_overdue_release_names_the_pens_of_today_not_of_its_due_date(
    client: httpx.AsyncClient,
) -> None:
    """Due three days ago: a doe at day 133 on the due date is at day 136
    today (DELIVERY), one at day 98 is at day 101 (PREGNANCY_LATE). The
    release done today places them so, and the duty must say so."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=47)
    batch_id, does = await buy_batch(client, owner, bought, count=3)
    await recorded(client, owner, does[0], today() - timedelta(days=136), bought)
    await recorded(client, owner, does[1], today() - timedelta(days=101), bought)
    tags = await tags_of(does)
    pens = {does[0]: "DELIVERY", does[1]: "PREGNANCY_LATE", does[2]: "FOUNDATION"}
    pairs = [(tags[does[0]], "DELIVERY"), (tags[does[1]], "PREGNANCY_LATE")]

    row = await board_release(client, owner, batch_id, "overdue")
    assert row["due_date"] == iso(today() - timedelta(days=3))
    assert row["title_args"]["exceptions"] == exceptions_of(pairs)
    assert row["title"] == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}{except_clause(pairs)}"

    await complete_and_check(client, owner, farm_id, batch_id, row, pens)


async def test_an_upcoming_release_is_planned_for_its_own_due_date(
    client: httpx.AsyncClient,
) -> None:
    """Due in four days: a doe at day 132 today is at day 136 when the duty
    can first be done, so the Upcoming row already names DELIVERY."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=40)
    batch_id, does = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, does[0], today() - timedelta(days=132), bought)
    tag = (await tags_of([does[0]]))[does[0]]

    row = await board_release(client, owner, batch_id, "upcoming")
    assert row["due_date"] == iso(today() + timedelta(days=4))
    assert row["title_args"]["exceptions"] == [{"tag": tag, "bucket": "DELIVERY"}]
    assert row["title"] == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: {tag} -> DELIVERY"
    # The duty cannot be done early, so it never disagrees with a release
    # done on another day than the one it names.
    early = await client.post(f"/api/tasks/{row['id']}/complete", headers=owner)
    assert early.status_code == 409, early.text


# ---------------------------------------------------------------------------
# Batch shapes
# ---------------------------------------------------------------------------
async def test_a_male_batch_reads_exactly_as_before(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, bucks = await buy_batch(
        client, owner, today() - timedelta(days=44), count=2, sex="M", avg_age_months=8
    )
    row = await board_release(client, owner, batch_id, "today")
    assert row["title_key"] == "quarantine_release_males"
    assert display_args(row["title_args"]) == {"destinations": ["MALE_KIDS"]}
    assert row["title"] == f"[Batch #{batch_id}] {MALE_PHRASE}"
    await complete_and_check(
        client, owner, farm_id, batch_id, row, dict.fromkeys(bucks, "MALE_KIDS")
    )


async def test_a_legacy_mixed_batch_names_both_pens_and_the_doe_in_kid(
    client: httpx.AsyncClient,
) -> None:
    """A NULL-sex batch of an open doe, a doe at day 138 and a buck."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (open_doe, due_doe, buck) = await buy_batch(client, owner, bought, count=3)
    await legacy_sexless(batch_id, [buck])
    await recorded(client, owner, due_doe, today() - timedelta(days=138), bought)
    tag = (await tags_of([due_doe]))[due_doe]

    row = await board_release(client, owner, batch_id, "today")
    assert row["title_args"]["destinations"] == ["FOUNDATION", "MALE_KIDS"]
    assert row["title_args"]["exceptions"] == [{"tag": tag, "bucket": "DELIVERY"}]
    assert row["title"] == f"[Batch #{batch_id}] {MIXED_PHRASE}; except: {tag} -> DELIVERY"
    await complete_and_check(
        client,
        owner,
        farm_id,
        batch_id,
        row,
        {open_doe: "FOUNDATION", due_doe: "DELIVERY", buck: "MALE_KIDS"},
    )


async def test_a_buck_and_a_doe_in_kid_name_male_kids_and_her_pen(
    client: httpx.AsyncClient,
) -> None:
    """No doe goes to FOUNDATION: the text names only MALE_KIDS (never 'release
    to FOUNDATION'), and she is the exception."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (doe, buck) = await buy_batch(client, owner, bought, count=2)
    await legacy_sexless(batch_id, [buck])
    await recorded(client, owner, doe, today() - timedelta(days=110), bought)
    tag = (await tags_of([doe]))[doe]

    row = await board_release(client, owner, batch_id, "today")
    assert row["title_args"]["destinations"] == ["MALE_KIDS"]
    assert row["title_args"]["exceptions"] == [{"tag": tag, "bucket": "PREGNANCY_LATE"}]
    assert row["title"] == f"[Batch #{batch_id}] {MALE_PHRASE}; except: {tag} -> PREGNANCY_LATE"
    await complete_and_check(
        client, owner, farm_id, batch_id, row, {doe: "PREGNANCY_LATE", buck: "MALE_KIDS"}
    )


async def test_two_does_in_kid_and_nobody_by_sex_name_one_pen_and_the_other_doe(
    client: httpx.AsyncClient,
) -> None:
    """Both does recorded pregnant, at different stages: the text names one
    of their pens and the other doe is the exception; nothing says FOUNDATION."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (late, due) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, late, today() - timedelta(days=110), bought)
    await recorded(client, owner, due, today() - timedelta(days=140), bought)
    tags = await tags_of([late, due])

    row = await board_release(client, owner, batch_id, "today")
    args = row["title_args"]
    (main,) = args["destinations"]
    assert main in ("PREGNANCY_LATE", "DELIVERY")
    other = due if main == "PREGNANCY_LATE" else late
    other_pen = "DELIVERY" if other == due else "PREGNANCY_LATE"
    assert args["exceptions"] == [{"tag": tags[other], "bucket": other_pen}]
    assert "FOUNDATION" not in str(row["title"])
    assert row["title"] == (
        f"[Batch #{batch_id}] {STEP}release to {main}; except: {tags[other]} -> {other_pen}"
    )
    await complete_and_check(
        client, owner, farm_id, batch_id, row, {late: "PREGNANCY_LATE", due: "DELIVERY"}
    )


async def test_a_doe_whose_pregnancy_was_lost_goes_with_the_batch(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (doe, other) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, doe, today() - timedelta(days=90), bought)
    assert "exceptions" in (await board_release(client, owner, batch_id))["title_args"]
    lost = await client.post(
        f"/api/breeding/{br['id']}/abort",
        json={"loss_date": iso(today()), "cause": "UNKNOWN"},
        headers=owner,
    )
    assert lost.status_code == 200, lost.text

    row = await board_release(client, owner, batch_id, "today")
    assert display_args(row["title_args"]) == {"destinations": ["FOUNDATION"]}
    assert row["title"] == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}"
    await complete_and_check(
        client, owner, farm_id, batch_id, row, {doe: "FOUNDATION", other: "FOUNDATION"}
    )


async def test_a_doe_in_kid_that_died_is_not_named(
    client: httpx.AsyncClient,
) -> None:
    """A doe in kid that died in quarantine is not named (the release moves
    only ACTIVE goats); the one still alive is."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (dead, kept, open_doe) = await buy_batch(client, owner, bought, count=3)
    for doe in (dead, kept):
        await recorded(client, owner, doe, today() - timedelta(days=138), bought)
    await set_status(client, owner, dead, "DEAD")
    tag = (await tags_of([kept]))[kept]

    row = await board_release(client, owner, batch_id, "today")
    assert row["title_args"]["exceptions"] == [{"tag": tag, "bucket": "DELIVERY"}]
    assert row["title"] == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: {tag} -> DELIVERY"
    await complete_and_check(
        client, owner, farm_id, batch_id, row, {kept: "DELIVERY", open_doe: "FOUNDATION"}
    )


async def test_kids_whose_dam_died_in_quarantine_are_named_by_their_kid_pen(
    client: httpx.AsyncClient,
) -> None:
    """The dam kidded a buckling and a doeling in quarantine and died. The
    buckling goes to MALE_KIDS (the text names it by sex), the doeling to
    FEMALE_KIDS, which the text must name on its own: not FOUNDATION."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam, other) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidding = await post_kidding(
        client,
        owner,
        br["id"],
        date=iso(bought + timedelta(days=20)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert kidding.status_code == 201, kidding.text
    await set_status(client, owner, dam, "DEAD")
    kids = {kid.sex: kid for kid in await kids_of(dam)}

    row = await board_release(client, owner, batch_id, "overdue")
    assert row["title_args"]["destinations"] == ["FOUNDATION", "MALE_KIDS"]
    assert row["title_args"]["exceptions"] == [
        {"tag": kids["F"].tag_number, "bucket": "FEMALE_KIDS"}
    ]
    assert row["title"] == (
        f"[Batch #{batch_id}] {MIXED_PHRASE}; except: {kids['F'].tag_number} -> FEMALE_KIDS"
    )
    await complete_and_check(
        client,
        owner,
        farm_id,
        batch_id,
        row,
        {other: "FOUNDATION", kids["M"].id: "MALE_KIDS", kids["F"].id: "FEMALE_KIDS"},
    )


async def test_a_batch_left_with_only_an_orphaned_doeling_names_female_kids(
    client: httpx.AsyncClient,
) -> None:
    """The batch's one doe kidded a doeling and died: the release moves only
    the doeling, to FEMALE_KIDS, and its text must say exactly that."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought, count=1)
    br = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidding = await post_kidding(
        client, owner, br["id"], date=iso(bought + timedelta(days=2)), kids=[{"sex": "F"}]
    )
    assert kidding.status_code == 201, kidding.text
    died = await client.post(
        f"/api/animals/{dam}/status",
        json={"new_status": "DEAD", "date": iso(bought + timedelta(days=3))},
        headers=owner,
    )
    assert died.status_code == 200, died.text
    (kid,) = await kids_of(dam)

    row = await board_release(client, owner, batch_id, "overdue")
    assert display_args(row["title_args"]) == {"destinations": ["FEMALE_KIDS"]}
    assert row["title"] == f"[Batch #{batch_id}] {STEP}release to FEMALE_KIDS"
    done = await release(client, owner, json_int(row["id"]))
    assert done.status_code == 200, done.text
    assert await buckets_of([kid.id]) == {kid.id: "FEMALE_KIDS"}
    stored = await release_task(batch_id)
    assert stored.title == row["title"]
    assert display_args(stored.title_args) == {"destinations": ["FEMALE_KIDS"]}
    assert farm_id > 0


async def test_a_keyless_release_from_before_title_keys_names_the_doe_too(
    client: httpx.AsyncClient,
) -> None:
    """A release generated before title keys (no key) is shown and stored with
    the exception in its English title, which the client shows as written."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (doe, other) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, doe, today() - timedelta(days=120), bought)
    tag = (await tags_of([doe]))[doe]
    release_id = (await release_task(batch_id)).id
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task).where(Task.id == release_id).values(title_key=None, title_args={})
        )
        await db.commit()

    row = await board_release(client, owner, batch_id, "today")
    assert row["title_key"] is None
    assert row["title"] == (
        f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: {tag} -> PREGNANCY_LATE"
    )
    assert row["title_args"]["exceptions"] == [{"tag": tag, "bucket": "PREGNANCY_LATE"}]
    await complete_and_check(
        client, owner, farm_id, batch_id, row, {doe: "PREGNANCY_LATE", other: "FOUNDATION"}
    )


# ---------------------------------------------------------------------------
# Title length
# ---------------------------------------------------------------------------
async def test_long_ear_tags_complete_and_the_title_fits_its_column(
    client: httpx.AsyncClient,
) -> None:
    """Three does in kid with 50-character ear tags: the English title names
    what fits and counts the rest, the release completes, and title_args
    still name all three for the tablet."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    long_tags = [f"{'L' * 47}-{n:02d}" for n in range(1, 5)]
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": iso(bought),
            "supplier": "Nizamabad weekly market",
            "count": 4,
            "sex": "F",
            "avg_age_months": 24,
            "create_animals": True,
            "ear_tags": long_tags,
        },
        headers=owner,
    )
    assert resp.status_code == 201, resp.text
    batch_id = json_int(json_object(resp.json())["id"])
    async with get_sessionmaker()() as db:
        by_tag = {
            row.tag_number: row.id
            for row in (
                await db.execute(
                    select(Animal.id, Animal.tag_number).where(Animal.purchase_batch_id == batch_id)
                )
            ).all()
        }
    assert sorted(by_tag) == long_tags
    for tag in long_tags[:3]:
        await recorded(client, owner, by_tag[tag], today() - timedelta(days=80), bought)

    row = await board_release(client, owner, batch_id, "today")
    title = str(row["title"])
    assert len(title) <= MAX_TASK_TITLE_LENGTH
    assert row["title_args"]["exceptions"] == [
        {"tag": tag, "bucket": "PREGNANCY_EARLY"} for tag in long_tags[:3]
    ]
    named = [tag for tag in long_tags[:3] if f"{tag} -> PREGNANCY_EARLY" in title]
    assert named and named == long_tags[: len(named)]
    assert title.endswith(f", +{3 - len(named)} more")
    await complete_and_check(
        client,
        owner,
        farm_id,
        batch_id,
        row,
        {
            **{by_tag[tag]: "PREGNANCY_EARLY" for tag in long_tags[:3]},
            by_tag[long_tags[3]]: "FOUNDATION",
        },
    )


async def test_a_legacy_prefix_that_fits_only_without_the_exception_gives_way(
    client: httpx.AsyncClient,
) -> None:
    """A 100-character legacy supplier prefix fits with the plain female text
    but not once the doe in kid is named: the release still completes (no
    500 at the 200-character column) and the title keeps the exception."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (doe, other) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, doe, today() - timedelta(days=138), bought)
    tag = (await tags_of([doe]))[doe]
    release_id = (await release_task(batch_id)).id
    legacy = f"[{'S' * 100} #{batch_id}] {FOUNDATION_PHRASE}"
    assert len(legacy) <= MAX_TASK_TITLE_LENGTH
    async with get_sessionmaker()() as db:
        await db.execute(update(Task).where(Task.id == release_id).values(title=legacy))
        await db.commit()

    row = await board_release(client, owner, batch_id, "today")
    assert len(str(row["title"])) <= MAX_TASK_TITLE_LENGTH
    assert str(row["title"]).endswith(f"{FOUNDATION_PHRASE}; except: {tag} -> DELIVERY")
    await complete_and_check(
        client, owner, farm_id, batch_id, row, {doe: "DELIVERY", other: "FOUNDATION"}
    )


# ---------------------------------------------------------------------------
# Replays, readers, tenancy
# ---------------------------------------------------------------------------
async def test_a_replayed_completion_keeps_one_except_clause(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=44)
    batch_id, (doe, _other) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, doe, today() - timedelta(days=138), bought)
    tag = (await tags_of([doe]))[doe]
    release_id = await work_protocol(client, owner, farm_id, batch_id)
    keyed = owner | {"Idempotency-Key": "afu01-release-replay-0001"}
    first = await client.post(f"/api/tasks/{release_id}/complete", headers=keyed)
    assert first.status_code == 200, first.text
    replay = await client.post(f"/api/tasks/{release_id}/complete", headers=keyed)
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    again = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert again.status_code == 409, again.text

    stored = await release_task(batch_id)
    assert stored.title.count("; except:") == 1
    assert stored.title == f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: {tag} -> DELIVERY"
    listed = await board_release(client, owner, batch_id, "completed")
    assert listed["title"] == stored.title
    assert listed["title_args"]["exceptions"] == [{"tag": tag, "bucket": "DELIVERY"}]


async def test_the_animal_mover_sees_the_doe_on_the_board_and_in_the_sms(
    client: httpx.AsyncClient,
) -> None:
    """The release is the Animal Mover's duty: their board and their morning
    SMS both name the doe due to kid and her pen."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    mover = await worker_with_role(client, owner, "MOVER", "mover@afu01-ind.in")
    bought = today() - timedelta(days=44)
    batch_id, (doe, _other) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, doe, today() - timedelta(days=138), bought)
    tag = (await tags_of([doe]))[doe]
    expected = f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: {tag} -> DELIVERY"

    row = await board_release(client, mover, batch_id, "today")
    assert row["title"] == expected
    assert row["title_args"]["exceptions"] == [{"tag": tag, "bucket": "DELIVERY"}]
    single = await client.get(f"/api/tasks/{row['id']}", headers=mover)
    assert single.status_code == 200, single.text
    assert json_object(single.json())["title"] == expected

    team = json_object((await client.get("/api/team", headers=owner)).json())
    (membership_id,) = [
        json_int(member["id"])
        for member in json_objects(team["memberships"])
        if member["email"] == "mover@afu01-ind.in"
    ]
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        recipient = NotificationRecipient(
            farm_id=farm_id,
            membership_id=membership_id,
            phone="+919999900202",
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
    assert f"- {expected}" in body.splitlines()


async def test_another_farm_cannot_read_this_batchs_pens(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    other = await owner_with_farm(client, "other@farm.in", "Beta Farm")
    bought = today() - timedelta(days=44)
    batch_id, (doe, _open) = await buy_batch(client, owner, bought, count=2)
    await recorded(client, owner, doe, today() - timedelta(days=138), bought)
    task = await release_task(batch_id)

    assert (await client.get(f"/api/tasks/{task.id}", headers=other)).status_code == 404
    assert (await client.get(f"/api/purchases/{batch_id}", headers=other)).status_code == 404
    async with get_sessionmaker()() as db:
        assert await pending_release_displays(db, int(other["X-Farm-Id"]), [task], today()) == {}
        mine = await pending_release_displays(db, int(owner["X-Farm-Id"]), [task], today())
    assert list(mine) == [task.id]


# ---------------------------------------------------------------------------
# A batch with more goats placed elsewhere than the duty's text can carry
# ---------------------------------------------------------------------------
async def test_the_batch_page_names_every_goat_the_release_places_elsewhere(
    client: httpx.AsyncClient,
) -> None:
    """Twelve does in kid and one open doe. The English title and the tablet
    may end "+N more", but docs/field-workflows.md tells the crew "the
    batch's page under Purchases lists them all": the batch detail must name
    every one of the twelve with her pen, or two does are penned in
    FOUNDATION while their records and feed lines go to PREGNANCY_EARLY."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=44)
    batch_id, does = await buy_batch(client, owner, bought, count=13)
    for offset, doe in enumerate(does[:12]):
        await recorded(client, owner, doe, today() - timedelta(days=80 + offset), bought)
    tags = await tags_of(does[:12])

    row = await batch_detail_release(client, owner, batch_id)
    named = {
        item["tag"]: item["bucket"] for item in json_objects(row["title_args"].get("exceptions"))
    }
    assert named == dict.fromkeys(tags.values(), "PREGNANCY_EARLY")


async def test_one_board_read_keeps_each_batchs_pens_apart(client: httpx.AsyncClient) -> None:
    """Three releases due on one board page, read in one batch: only the
    batch whose doe is in kid names her; the plain and male batches read as
    before, and a kidded dam of a third batch is named for RECOVERY there."""
    owner = await owner_with_farm(client)
    bought = today() - timedelta(days=44)
    in_kid, (due_doe, _open) = await buy_batch(client, owner, bought, count=2)
    plain, _does = await buy_batch(client, owner, bought, count=2)
    males, _bucks = await buy_batch(client, owner, bought, count=2, sex="M", avg_age_months=8)
    await recorded(client, owner, due_doe, today() - timedelta(days=137), bought)
    tag = (await tags_of([due_doe]))[due_doe]

    rows = {
        batch_id: await board_release(client, owner, batch_id, "today")
        for batch_id in (in_kid, plain, males)
    }
    assert rows[in_kid]["title"] == (
        f"[Batch #{in_kid}] {FOUNDATION_PHRASE}; except: {tag} -> DELIVERY"
    )
    assert rows[plain]["title"] == f"[Batch #{plain}] {FOUNDATION_PHRASE}"
    assert display_args(rows[plain]["title_args"]) == {"destinations": ["FOUNDATION"]}
    assert rows[males]["title"] == f"[Batch #{males}] {MALE_PHRASE}"
    assert display_args(rows[males]["title_args"]) == {"destinations": ["MALE_KIDS"]}
    dashboard = json_object((await client.get("/api/dashboard", headers=owner)).json())
    shown = {
        json_int(row["purchase_batch_id"]): row["title"]
        for row in json_objects(dashboard["todays_tasks"])
        if row["category"] == "BUCKET_MOVE"
    }
    assert shown == {batch_id: row["title"] for batch_id, row in rows.items()}


# ---------------------------------------------------------------------------
# Round 2: the duty follows the batch as it changes, on the tablet's own read
# and in the SMS, and reading it never writes it
# ---------------------------------------------------------------------------
async def mover_recipient(
    client: httpx.AsyncClient, owner: Headers, farm_id: int, email: str, phone: str
) -> NotificationRecipient:
    """A daily-digest recipient for the farm's worker ``email``."""
    team = json_object((await client.get("/api/team", headers=owner)).json())
    (membership_id,) = [
        json_int(member["id"])
        for member in json_objects(team["memberships"])
        if member["email"] == email
    ]
    async with get_sessionmaker()() as db:
        recipient = NotificationRecipient(
            farm_id=farm_id,
            membership_id=membership_id,
            phone=phone,
            daily_digest=True,
            screening_flags=True,
            kidding_watch=True,
            overdue_critical=True,
            feed_reorder=True,
        )
        db.add(recipient)
        await db.commit()
        await db.refresh(recipient)
        return recipient


async def digest_lines(farm_id: int, recipient: NotificationRecipient) -> list[str]:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        body = await _digest_text_for_recipient(db, farm, recipient, today(farm.timezone))
    assert body is not None
    return body.splitlines()


async def test_a_doe_that_kids_while_the_release_is_overdue_is_then_named_for_recovery(
    client: httpx.AsyncClient,
) -> None:
    """The overdue release names a doe at day 146 for DELIVERY. She kids in
    quarantine before anyone does it: every read must now name her and both
    kids for RECOVERY (she is no longer due to kid), the PENDING row itself is
    never rewritten by a read, and the release puts the three there."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=47)
    batch_id, (dam, open_doe) = await buy_batch(client, owner, bought, count=2)
    br = await recorded(client, owner, dam, today() - timedelta(days=146), bought)
    tag = (await tags_of([dam]))[dam]
    stored_before = await release_task(batch_id)

    due = await board_release(client, owner, batch_id, "overdue")
    assert due["title_args"]["exceptions"] == [{"tag": tag, "bucket": "DELIVERY"}]

    kidding = await post_kidding(
        client, owner, br["id"], date=iso(today()), kids=[{"sex": "M"}, {"sex": "F"}]
    )
    assert kidding.status_code == 201, kidding.text
    kids = await kids_of(dam)
    assert len(kids) == 2
    assert await buckets_of([dam, *(kid.id for kid in kids)]) == dict.fromkeys(
        [dam, *(kid.id for kid in kids)], "QUARANTINE"
    )
    pairs = [(tag, "RECOVERY"), *((kid.tag_number, "RECOVERY") for kid in kids)]
    expected = f"[Batch #{batch_id}] {FOUNDATION_PHRASE}{except_clause(pairs)}"

    row = await board_release(client, owner, batch_id, "overdue")
    assert row["title_args"]["destinations"] == ["FOUNDATION"]
    assert row["title_args"]["exceptions"] == exceptions_of(pairs)
    assert row["title"] == expected
    single = await client.get(f"/api/tasks/{row['id']}", headers=owner)
    assert single.status_code == 200, single.text
    assert json_object(single.json())["title"] == expected
    dashboard = json_object((await client.get("/api/dashboard", headers=owner)).json())
    (preview,) = [
        task
        for task in json_objects(dashboard["overdue_tasks"])
        if task["purchase_batch_id"] == batch_id and task["category"] == "BUCKET_MOVE"
    ]
    assert preview["title"] == expected
    assert preview["title_args"]["exceptions"] == exceptions_of(pairs)
    detail = await batch_detail_release(client, owner, batch_id)
    assert detail["title"] == expected

    # Reads plan the duty; they never write it.
    stored = await release_task(batch_id)
    assert stored.status == "PENDING"
    assert stored.title == stored_before.title
    assert stored.title_args == stored_before.title_args
    assert "exceptions" not in stored.title_args

    await complete_and_check(
        client,
        owner,
        farm_id,
        batch_id,
        row,
        {
            dam: "RECOVERY",
            open_doe: "FOUNDATION",
            **{kid.id: "RECOVERY" for kid in kids},
        },
    )


async def test_the_tablet_and_the_sms_carry_a_long_list_the_way_the_board_does(
    client: httpx.AsyncClient,
) -> None:
    """Thirteen does due to kid and one open doe, on the Animal Mover's own
    tablet read (view=worker): title_args name all thirteen for the tablet to
    render, the English title stays within its column, and the morning SMS
    sends that same bounded line whole, not cut at 60 characters inside the
    pens."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    mover = await worker_with_role(client, owner, "MOVER", "mover2@afu01-ind.in")
    bought = today() - timedelta(days=44)
    batch_id, does = await buy_batch(client, owner, bought, count=14)
    for offset, doe in enumerate(does[:13]):
        await recorded(client, owner, doe, today() - timedelta(days=136 + offset), bought)
    tags = await tags_of(does[:13])
    pairs = [(tags[doe], "DELIVERY") for doe in does[:13]]

    resp = await client.get("/api/tasks", params={"view": "worker"}, headers=mover)
    assert resp.status_code == 200, resp.text
    (row,) = [
        task
        for task in json_objects(json_object(resp.json())["today"])
        if task["purchase_batch_id"] == batch_id and task["category"] == "BUCKET_MOVE"
    ]
    assert row["title_args"]["destinations"] == ["FOUNDATION"]
    assert row["title_args"]["exceptions"] == exceptions_of(pairs)
    title = str(row["title"])
    assert len(title) <= MAX_TASK_TITLE_LENGTH
    assert title.startswith(f"[Batch #{batch_id}] {FOUNDATION_PHRASE}; except: ")
    named = [tag for tag, _pen in sorted(pairs) if f"{tag} -> DELIVERY" in title]
    assert 0 < len(named) < 13
    assert title.endswith(f", +{13 - len(named)} more")

    recipient = await mover_recipient(
        client, owner, farm_id, "mover2@afu01-ind.in", "+919999900303"
    )
    lines = await digest_lines(farm_id, recipient)
    assert f"- {title}" in lines

    release_id = await work_protocol(client, owner, farm_id, batch_id)
    assert release_id == row["id"]
    done = await release(client, mover, release_id)
    assert done.status_code == 200, done.text
    assert await buckets_of(does) == {
        **dict.fromkeys(does[:13], "DELIVERY"),
        does[13]: "FOUNDATION",
    }
    stored = await release_task(batch_id)
    assert stored.title == title
    assert stored.title_args["exceptions"] == exceptions_of(pairs)


async def test_the_sms_still_cuts_other_duties_and_a_release_with_nobody_left(
    client: httpx.AsyncClient,
) -> None:
    """Only a release that will move goats is sent whole: the Mover's long
    hand-written duty is still cut at 60 characters, and so is a release
    whose batch has nobody left in quarantine (it is shown as stored, the
    way the board shows it)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await worker_with_role(client, owner, "MOVER", "mover3@afu01-ind.in")
    team = json_object((await client.get("/api/team", headers=owner)).json())
    mover_role = next(
        json_int(role["id"]) for role in json_objects(team["roles"]) if role["code"] == "MOVER"
    )
    bought = today() - timedelta(days=44)
    in_kid, (doe, _open) = await buy_batch(client, owner, bought, count=2)
    emptied, (gone,) = await buy_batch(client, owner, bought, count=1)
    await recorded(client, owner, doe, today() - timedelta(days=138), bought)
    tag = (await tags_of([doe]))[doe]
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == gone).values(current_bucket="FOUNDATION")
        )
        await db.commit()
    long_title = "Shift the hay racks in the kidding shed before the evening feed and check water"
    assert len(long_title) > 60
    created = await client.post(
        "/api/tasks",
        json={
            "title": long_title,
            "due_date": iso(today()),
            "category": "OTHER",
            "assigned_role_id": mover_role,
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text

    recipient = await mover_recipient(
        client, owner, farm_id, "mover3@afu01-ind.in", "+919999900404"
    )
    lines = await digest_lines(farm_id, recipient)
    assert f"- [Batch #{in_kid}] {FOUNDATION_PHRASE}; except: {tag} -> DELIVERY" in lines
    assert f"- {f'[Batch #{emptied}] {FOUNDATION_PHRASE}'[:60]}" in lines
    assert f"- {long_title[:60]}" in lines
    board = await board_release(client, owner, emptied, "today")
    assert board["title"] == f"[Batch #{emptied}] {FOUNDATION_PHRASE}"
    assert display_args(board["title_args"]) == {}
