"""Independent tests for animals-01 / UI-057 (UI decision 7) and animals-01-fu.

Written against the specification, not the implementation:

* the day-45 release moves a bought male (sex 'M') to MALE_KIDS and a bought
  female to FOUNDATION, through the real API, recording auditable moves, and
  the hfu-02 hook still receives every released animal;
* the release duty names its pens on every read path (task board, single
  task, dashboard, batch detail for the attributed and the schedule-only
  reader), computed from the batch's ACTIVE QUARANTINE animals at read time,
  and the duty keeps the pens it used once done;
* a pending release duty that predates title keys (title_key NULL) is still
  the batch's release (services.tasks treats every batch-linked BUCKET_MOVE
  as one), so it must not tell the crew FOUNDATION while the server records
  the males in MALE_KIDS, and the owner's pristine-protocol override must
  keep accepting it;
* the data revision touches only PENDING, auto-generated release duties of
  male batches, in both directions;
* the manual edges: FOUNDATION -> MALE_KIDS for a male only, nothing new out
  of MALE_KIDS, a bought breeding buck goes MALE_KIDS -> BREEDING by hand;
* a born-on-farm import never enters QUARANTINE, while a goat bought earlier
  may still be imported mid-quarantine and leaves it by hand;
* decision 7's female-only FOUNDATION: once release-by-sex ships, the server
  refuses a male's new entry into FOUNDATION.

Every business date that matters is pinned (ARRIVAL / RELEASE_DUE and the
release route's ``today``) or derived from the server's own ``today()``.
"""

from __future__ import annotations

from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Connection, func, select, text, update

from app.db import get_engine, get_sessionmaker
from app.models import Animal, BucketMove, Task
from app.models.lifecycle import LEGAL_BUCKET_TRANSITIONS
from app.services import tasks as task_service
from app.services.health_rounds import add_released_animals_to_open_rounds
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm
from .quarantine_v2_b_helpers import negative_rbpt
from .test_e2e_lifecycle_audit import get_animal, try_move
from .test_health_extended import worker_with_role
from .test_hfu_02_release_rounds import ARRIVAL, RELEASE_DUE, release, work_protocol
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

STEP = "Day 45: 10% zinc sulfate footbath → "
FOUNDATION_PHRASE = f"{STEP}release to FOUNDATION"
MALE_KIDS_PHRASE = f"{STEP}release to MALE_KIDS"
MIXED_PHRASE = f"{STEP}females to FOUNDATION, males to MALE_KIDS"
FEMALE_KEY = "quarantine_release"
MALE_KEY = "quarantine_release_males"
MIGRATION_FILE = "c2e4a6b8d0f1_release_males_to_male_kids.py"
RELEASE_REASON = "45-day quarantine complete"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def new_batch(
    client: httpx.AsyncClient,
    headers: Headers,
    *,
    sex: str,
    count: int = 2,
    batch_date: date | None = None,
    avg_age_months: float = 8,
    avg_weight_kg: float = 20,
) -> int:
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": (batch_date or today() - timedelta(days=50)).isoformat(),
            "supplier": "Armoor weekly shandy",
            "count": count,
            "sex": sex,
            "avg_age_months": avg_age_months,
            "avg_weight_kg": avg_weight_kg,
            "create_animals": True,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_int(json_object(resp.json())["id"])


async def animals_of(batch_id: int) -> list[Animal]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal).where(Animal.purchase_batch_id == batch_id).order_by(Animal.id)
                )
            ).scalars()
        )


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


async def set_animal(animal_id: int, **values: object) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == animal_id).values(**values))
        await db.commit()


async def set_task(task_id: int, **values: object) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Task).where(Task.id == task_id).values(**values))
        await db.commit()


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


async def moves_of(animal_ids: list[int]) -> list[tuple[int, str | None, str, str | None, date]]:
    async with get_sessionmaker()() as db:
        return [
            (row.animal_id, row.from_bucket, row.to_bucket, row.reason, row.effective_date)
            for row in (
                await db.execute(
                    select(BucketMove)
                    .where(BucketMove.animal_id.in_(animal_ids))
                    .order_by(BucketMove.animal_id, BucketMove.id)
                )
            ).scalars()
        ]


async def import_animal(
    client: httpx.AsyncClient, headers: Headers, **fields: Any
) -> httpx.Response:
    payload: dict[str, Any] = {
        "sex": "F",
        "source": "PURCHASED",
        "current_bucket": "FOUNDATION",
        "historical_import_reason": "On the farm before Herdly (paper register)",
        "date_of_birth": (today() - timedelta(days=500)).isoformat(),
    }
    payload.update(fields)
    return await client.post("/api/animals", json=payload, headers=headers)


# ---------------------------------------------------------------------------
# The release, end to end through the API
# ---------------------------------------------------------------------------
async def test_a_male_batch_worked_through_the_api_is_released_to_male_kids_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failure scenario of decision 7, end to end: a Bakrid top-up batch
    of three males is bought on ARRIVAL, the crew works every protocol duty
    through the API, and the day-45 release puts the males in MALE_KIDS (not
    among FOUNDATION's doelings). Each move is audited, the DONE duty keeps
    the pen it used, and a repeat completion changes nothing."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id = await new_batch(client, owner, sex="M", count=3, batch_date=ARRIVAL)
    ids = [animal.id for animal in await animals_of(batch_id)]
    _events, release_id = await work_protocol(client, owner, farm_id, batch_id)

    pending = await board_release(client, owner, batch_id)
    assert pending["title_key"] == MALE_KEY
    assert pending["title_args"]["destinations"] == ["MALE_KIDS"]
    assert pending["title"] == f"[Batch #{batch_id}] {MALE_KIDS_PHRASE}"

    await release(client, owner, monkeypatch, release_id, RELEASE_DUE)

    assert {animal.current_bucket for animal in await animals_of(batch_id)} == {"MALE_KIDS"}
    release_moves = [move for move in await moves_of(ids) if move[1] == "QUARANTINE"]
    assert release_moves == [
        (animal_id, "QUARANTINE", "MALE_KIDS", RELEASE_REASON, RELEASE_DUE) for animal_id in ids
    ]
    done = await release_row(batch_id)
    assert done.status == "DONE"
    assert done.title == f"[Batch #{batch_id}] {MALE_KIDS_PHRASE}"
    assert done.title_args["destinations"] == ["MALE_KIDS"]
    assert done.title_args["batch_id"] == batch_id

    # A double tap on the tablet: refused, and nothing is moved or retitled.
    again = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert again.status_code >= 400, again.text
    assert [move for move in await moves_of(ids) if move[1] == "QUARANTINE"] == release_moves
    assert (await release_row(batch_id)).title == done.title


async def test_a_single_male_bought_through_add_animal_is_released_to_male_kids(
    client: httpx.AsyncClient,
) -> None:
    """'New purchase (arrives into quarantine)' for one male: the managed
    one-head batch's release duty is the male one and the release takes him
    to MALE_KIDS."""
    owner = await owner_with_farm(client)
    created = await client.post(
        "/api/animals",
        json={
            "tag_number": "BAKRID-01",
            "sex": "M",
            "source": "PURCHASED",
            "current_bucket": "QUARANTINE",
            "purchase_date": (today() - timedelta(days=50)).isoformat(),
            "purchase_price": 9000,
            "seller_name": "Bodhan shandy",
            "estimated_dob": (today() - timedelta(days=270)).isoformat(),
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    animal_id = json_int(json_object(created.json())["id"])
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None and animal.purchase_batch_id is not None
        batch_id = animal.purchase_batch_id

    row = await board_release(client, owner, batch_id)
    assert row["title_key"] == MALE_KEY
    assert row["title_args"]["destinations"] == ["MALE_KIDS"]
    assert row["title"].endswith(MALE_KIDS_PHRASE)

    release_id = await finish_prerequisites(batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert (await get_animal(client, owner, animal_id))["current_bucket"] == "MALE_KIDS"


async def test_a_mixed_release_hands_every_released_goat_to_the_round_hook(
    client: httpx.AsyncClient,
) -> None:
    """hfu-02's hook must still run for every released animal when the
    release splits by sex: the females going to FOUNDATION and the males
    going to MALE_KIDS, in one call, after the moves are persisted."""
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="F", count=4)
    animals = await animals_of(batch_id)
    # Two stubs were bucks after all (sex corrected after purchase).
    for animal in animals[:2]:
        await set_animal(animal.id, sex="M")
    release_id = await finish_prerequisites(batch_id)

    seen: list[tuple[list[int], dict[int, str]]] = []
    real_hook = add_released_animals_to_open_rounds

    async def spy(*args: Any, **kwargs: Any) -> Any:
        db = args[0]
        released = list(args[3])
        rows = (
            await db.execute(
                select(Animal.id, Animal.current_bucket).where(Animal.id.in_(released))
            )
        ).all()
        buckets: dict[int, str] = {int(row[0]): str(row[1]) for row in rows}
        seen.append((released, buckets))
        return await real_hook(*args, **kwargs)

    with patch.object(task_service, "add_released_animals_to_open_rounds", spy):
        done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text

    ids = [animal.id for animal in animals]
    assert len(seen) == 1
    released, buckets_seen_by_hook = seen[0]
    assert sorted(released) == sorted(ids)
    # The hook reads the pens, so it must see the by-sex moves already made.
    assert buckets_seen_by_hook == {
        ids[0]: "MALE_KIDS",
        ids[1]: "MALE_KIDS",
        ids[2]: "FOUNDATION",
        ids[3]: "FOUNDATION",
    }
    shown = json_object(done.json())
    assert shown["title_args"]["destinations"] == ["FOUNDATION", "MALE_KIDS"]
    assert shown["title"] == f"[Batch #{batch_id}] {MIXED_PHRASE}"


async def test_a_held_male_blocks_the_whole_release_and_nothing_moves(
    client: httpx.AsyncClient,
) -> None:
    """Release by sex stays all or nothing: one male under a movement
    restriction blocks the release, the females are not moved alone and the
    duty keeps its read-time pens (no frozen destinations on the row)."""
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M", count=3)
    animals = await animals_of(batch_id)
    await set_animal(animals[0].id, sex="F")
    await set_animal(
        animals[1].id, movement_restricted=True, restriction_reason="Suspected PPR, vet hold"
    )
    release_id = await finish_prerequisites(batch_id)

    blocked = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert blocked.status_code in (400, 409, 422), blocked.text
    assert {animal.current_bucket for animal in await animals_of(batch_id)} == {"QUARANTINE"}
    stored = await release_row(batch_id)
    assert stored.status == "PENDING"
    assert "destinations" not in stored.title_args
    assert stored.title == f"[Batch #{batch_id}] {MALE_KIDS_PHRASE}"


# ---------------------------------------------------------------------------
# The duty names its pens on every read path
# ---------------------------------------------------------------------------
async def test_every_read_path_names_the_release_pens(client: httpx.AsyncClient) -> None:
    """The board, the single-duty read, the dashboard's overdue list, the
    batch detail for the owner and for the Vet (schedule-only rows) and the
    Animal Mover's board all show the pens the release will use, so no
    screen tells the crew 'Foundation' for a male batch."""
    owner = await owner_with_farm(client)
    vet = await worker_with_role(client, owner, "VET", "vet@animals01.in")
    mover = await worker_with_role(client, owner, "MOVER", "mover@animals01.in")
    batch_id = await new_batch(client, owner, sex="M", count=2)
    release_id = (await release_row(batch_id)).id
    expected_title = f"[Batch #{batch_id}] {MALE_KIDS_PHRASE}"

    rows: dict[str, JsonObject] = {
        "board": await board_release(client, owner, batch_id),
        "detail": await detail_release(client, owner, batch_id),
        "vet detail": await detail_release(client, vet, batch_id),
        "mover board": await board_release(client, mover, batch_id),
    }
    single = await client.get(f"/api/tasks/{release_id}", headers=owner)
    assert single.status_code == 200, single.text
    rows["single"] = json_object(single.json())
    dashboard = await client.get("/api/dashboard", headers=owner)
    assert dashboard.status_code == 200, dashboard.text
    (rows["dashboard"],) = [
        row
        for row in json_objects(
            json_object(dashboard.json())["todays_tasks"]
            + json_object(dashboard.json())["overdue_tasks"]
        )
        if row["id"] == release_id
    ]
    for where, row in rows.items():
        assert row["title_key"] == MALE_KEY, where
        assert row["title_args"].get("destinations") == ["MALE_KIDS"], where
        assert row["title"] == expected_title, where


async def test_destinations_are_per_batch_and_name_a_quarantine_born_kids_pen(
    client: httpx.AsyncClient,
) -> None:
    """Two batches in the ward at once: each duty names only its own goats'
    pens. An animal that already left QUARANTINE does not count. A male kid
    of no batch born in quarantine to a bought doe leaves with her batch's
    release, to MALE_KIDS while his dam is not in RECOVERY, so (animals-fu-01)
    the doe batch's duty names that pen for him: it reads like a mixed batch
    ("females to FOUNDATION, males to MALE_KIDS"), never "release to
    FOUNDATION" alone."""
    owner = await owner_with_farm(client)
    does = await new_batch(client, owner, sex="F", count=2)
    bucks = await new_batch(client, owner, sex="M", count=2)
    (dam, _other_doe) = await animals_of(does)
    async with get_sessionmaker()() as db:
        db.add(
            Animal(
                farm_id=int(owner["X-Farm-Id"]),
                tag_number="QKID-M",
                sex="M",
                source="BORN",
                current_bucket="QUARANTINE",
                status="ACTIVE",
                dam_id=dam.id,
                date_of_birth=today() - timedelta(days=5),
                breed="Osmanabadi",
            )
        )
        await db.commit()
    # One buck left quarantine early (an owner's override, say).
    first_buck = (await animals_of(bucks))[0]
    await set_animal(first_buck.id, current_bucket="MALE_KIDS")

    doe_row = await board_release(client, owner, does)
    buck_row = await board_release(client, owner, bucks)
    assert doe_row["title_key"] == FEMALE_KEY
    assert doe_row["title_args"]["destinations"] == ["FOUNDATION", "MALE_KIDS"]
    assert "exceptions" not in doe_row["title_args"]
    assert doe_row["title"] == f"[Batch #{does}] {MIXED_PHRASE}"
    assert buck_row["title_args"]["destinations"] == ["MALE_KIDS"]

    # Every buck out of quarantine: nothing left to name, so the row is
    # shown as stored (the client then uses the key's own pen).
    for animal in await animals_of(bucks):
        await set_animal(animal.id, current_bucket="MALE_KIDS")
    empty = await board_release(client, owner, bucks)
    assert "destinations" not in empty["title_args"]
    assert empty["title"] == f"[Batch #{bucks}] {MALE_KIDS_PHRASE}"


async def test_the_pens_never_leak_across_farms(client: httpx.AsyncClient) -> None:
    """The read-time probe is tenant-scoped: another farm's goats never
    change this farm's duty."""
    alpha = await owner_with_farm(client)
    beta = await owner_with_farm(client, "beta@farm.in", "Beta Farm")
    alpha_batch = await new_batch(client, alpha, sex="F", count=1)
    beta_batch = await new_batch(client, beta, sex="M", count=1)
    alpha_row = await board_release(client, alpha, alpha_batch)
    beta_row = await board_release(client, beta, beta_batch)
    assert alpha_row["title_args"]["destinations"] == ["FOUNDATION"]
    assert beta_row["title_args"]["destinations"] == ["MALE_KIDS"]
    cross = await client.get(f"/api/purchases/{beta_batch}", headers=alpha)
    assert cross.status_code == 404, cross.text


# ---------------------------------------------------------------------------
# A release duty from before title keys existed
# ---------------------------------------------------------------------------
async def keyless_male_batch(client: httpx.AsyncClient, owner: Headers) -> tuple[int, int]:
    """A male batch whose PENDING release duty predates title keys
    (b7c1d5e9f3a2 added the column with no backfill): key NULL, no args,
    and the only text the old code ever wrote, 'release to FOUNDATION'."""
    batch_id = await new_batch(client, owner, sex="M", count=2)
    release = await release_row(batch_id)
    await set_task(
        release.id,
        title_key=None,
        title_args={},
        title=f"[Batch #{batch_id}] {FOUNDATION_PHRASE}",
    )
    return batch_id, release.id


async def test_a_keyless_pending_release_of_a_male_batch_never_says_foundation(
    client: httpx.AsyncClient,
) -> None:
    """The release moves by sex whatever the duty's key: services.tasks
    treats every batch-linked BUCKET_MOVE as the release. A keyless legacy
    duty therefore must not tell the crew 'release to FOUNDATION' (the
    client shows a keyless title verbatim) while the server records the
    males in MALE_KIDS: the records and the pens would disagree, which is
    exactly the animals-01-fu failure."""
    owner = await owner_with_farm(client)
    batch_id, _release_id = await keyless_male_batch(client, owner)
    row = await board_release(client, owner, batch_id)
    assert "release to FOUNDATION" not in row["title"], row
    assert "MALE_KIDS" in row["title"] or row["title_args"].get("destinations") == ["MALE_KIDS"]


async def test_the_owners_override_still_accepts_a_pristine_keyless_male_batch(
    client: httpx.AsyncClient,
) -> None:
    """Regression guard against the -base tree: the owner's history override
    compares the batch's duties with quarantine_schedule(batch). Before this
    change a pristine keyless male batch matched (both said FOUNDATION), so
    the override was accepted; the new MALE_KIDS schedule text must not
    turn that into a refusal."""
    owner = await owner_with_farm(client)
    batch_id, _release_id = await keyless_male_batch(client, owner)
    (male, _other) = await animals_of(batch_id)
    moved = await client.post(
        f"/api/animals/{male.id}/move",
        json={
            "to_bucket": "MALE_KIDS",
            "reason": "Quarantine done on paper before Herdly",
            "history_override": True,
        },
        headers=owner,
    )
    assert moved.status_code == 200, moved.text


# ---------------------------------------------------------------------------
# The data revision over realistic rows
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("animals_01_independent_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _rows(connection: Connection, ids: list[int]) -> dict[int, tuple[Any, ...]]:
    return {
        int(row[0]): tuple(row[1:])
        for row in connection.execute(
            text(
                "SELECT id, title_key, title, status, title_args::text FROM tasks "
                "WHERE id = ANY(:ids) ORDER BY id"
            ),
            {"ids": ids},
        ).all()
    }


def _write(connection: Connection, task_id: int, **values: object) -> None:
    assignments = ", ".join(f"{name} = :{name}" for name in values)
    connection.execute(
        text(f"UPDATE tasks SET {assignments} WHERE id = :id"), {"id": task_id, **values}
    )


async def test_the_revision_leaves_every_row_outside_its_guard_alone(
    client: httpx.AsyncClient,
) -> None:
    """Upgrade and downgrade over the rows a live farm holds: only a PENDING,
    auto-generated release duty of a male batch with the exact old (or, on
    the way down, new) ending moves. A SKIPPED or VERIFIED duty is history;
    a manual duty a person titled like the release, another protocol duty,
    a female batch's duty and a title someone edited are never touched, and
    title_args are never rewritten."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    male = await new_batch(client, owner, sex="M")
    male_skipped = await new_batch(client, owner, sex="M")
    male_verified = await new_batch(client, owner, sex="M")
    male_edited = await new_batch(client, owner, sex="M")
    female = await new_batch(client, owner, sex="F")
    pending_id = (await release_row(male)).id
    skipped_id = (await release_row(male_skipped)).id
    verified_id = (await release_row(male_verified)).id
    edited_id = (await release_row(male_edited)).id
    female_id = (await release_row(female)).id
    async with get_sessionmaker()() as db:
        other_protocol_id = (
            await db.execute(
                select(Task.id)
                .where(Task.purchase_batch_id == male, Task.category != "BUCKET_MOVE")
                .order_by(Task.id)
                .limit(1)
            )
        ).scalar_one()
        manual = Task(
            farm_id=farm_id,
            title=f"[Batch #{male}] {FOUNDATION_PHRASE}",
            title_key=FEMALE_KEY,
            title_args={},
            due_date=today(),
            category="BUCKET_MOVE",
            status="PENDING",
            auto_generated=False,
            purchase_batch_id=male,
        )
        db.add(manual)
        await db.commit()
        manual_id = manual.id

    old = {
        pending_id: f"[Batch #{male}] {FOUNDATION_PHRASE}",
        skipped_id: f"[Batch #{male_skipped}] {FOUNDATION_PHRASE}",
        verified_id: f"[Batch #{male_verified}] {FOUNDATION_PHRASE}",
        edited_id: f"[Batch #{male_edited}] {FOUNDATION_PHRASE} (pen 3)",
        female_id: f"[Batch #{female}] {FOUNDATION_PHRASE}",
    }
    ids = [*old, manual_id, other_protocol_id]

    def arrange(connection: Connection) -> None:
        for task_id, title in old.items():
            _write(connection, task_id, title_key=FEMALE_KEY, title=title)
        connection.execute(
            text(
                "UPDATE tasks SET status = 'SKIPPED', skipped_at = timezone('UTC', now()), "
                "skip_reason = 'Batch sold on' WHERE id = :id"
            ),
            {"id": skipped_id},
        )
        connection.execute(
            text(
                "UPDATE tasks SET status = 'VERIFIED', completed_at = timezone('UTC', now()), "
                "verified_at = timezone('UTC', now()) WHERE id = :id"
            ),
            {"id": verified_id},
        )

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(arrange)
            before = await connection.run_sync(_rows, ids)

            await connection.run_sync(_run, "upgrade")
            after = await connection.run_sync(_rows, ids)
            assert after[pending_id][:3] == (
                MALE_KEY,
                f"[Batch #{male}] {MALE_KIDS_PHRASE}",
                "PENDING",
            )
            assert after[pending_id][3] == before[pending_id][3]  # title_args untouched
            for untouched in (skipped_id, verified_id, edited_id, female_id, manual_id):
                assert after[untouched] == before[untouched], untouched
            assert after[other_protocol_id] == before[other_protocol_id]

            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_rows, ids) == before

            # A DONE male-key duty is history: the downgrade keeps the key and
            # the text of the release that actually ran.
            await connection.run_sync(_run, "upgrade")
            await connection.run_sync(
                lambda c: c.execute(
                    text(
                        "UPDATE tasks SET status = 'DONE', completed_at = timezone('UTC', now()) "
                        "WHERE id = :id"
                    ),
                    {"id": pending_id},
                )
            )
            await connection.run_sync(_run, "downgrade")
            assert (await connection.run_sync(_rows, [pending_id]))[pending_id][:3] == (
                MALE_KEY,
                f"[Batch #{male}] {MALE_KIDS_PHRASE}",
                "DONE",
            )
        finally:
            await transaction.rollback()


# ---------------------------------------------------------------------------
# Manual moves
# ---------------------------------------------------------------------------
def test_the_manual_edges_around_foundation_and_male_kids_are_exactly_these() -> None:
    """The edges decision 7 and animals-01 add, and nothing wider: FOUNDATION
    exits by hand only to BREEDING or (a male) MALE_KIDS; MALE_KIDS gains no
    way back into FOUNDATION; QUARANTINE's manual exits are FOUNDATION and the
    two kid pens (the batch fence in the move route keeps batch animals on
    their duty)."""
    manual_out = {
        source: {
            target
            for (from_bucket, target), contexts in LEGAL_BUCKET_TRANSITIONS.items()
            if from_bucket == source and "manual" in contexts
        }
        for source in ("FOUNDATION", "MALE_KIDS", "QUARANTINE")
    }
    assert manual_out["FOUNDATION"] == {"BREEDING", "MALE_KIDS"}
    assert manual_out["MALE_KIDS"] == {"BREEDING"}
    assert manual_out["QUARANTINE"] == {"FOUNDATION", "MALE_KIDS", "FEMALE_KIDS"}
    assert LEGAL_BUCKET_TRANSITIONS[("QUARANTINE", "MALE_KIDS")] == frozenset(
        {"manual", "quarantine_release"}
    )
    assert LEGAL_BUCKET_TRANSITIONS[("FOUNDATION", "MALE_KIDS")] == frozenset({"manual"})


async def test_foundation_to_male_kids_by_hand_honours_holds_and_is_one_way(
    client: httpx.AsyncClient,
) -> None:
    """A male the old release put in FOUNDATION moves out by hand, but not
    while under a movement restriction; a female is refused with the sex
    reason; nobody goes back from MALE_KIDS to FOUNDATION; and a doeling in
    FOUNDATION still cannot be sent to FEMALE_KIDS by the new rules."""
    owner = await owner_with_farm(client)
    bucks = await new_batch(client, owner, sex="M", count=2)
    does = await new_batch(client, owner, sex="F", count=1)
    held, free = await animals_of(bucks)
    (doe,) = await animals_of(does)
    for animal_id in (held.id, free.id, doe.id):
        await set_animal(animal_id, current_bucket="FOUNDATION")
    await set_animal(
        held.id, movement_restricted=True, restriction_reason="Suspected PPR, vet hold"
    )

    refused_hold = await try_move(client, owner, held.id, "MALE_KIDS")
    assert refused_hold.status_code == 409, refused_hold.text
    assert "movement restriction" in refused_hold.text
    assert (await get_animal(client, owner, held.id))["current_bucket"] == "FOUNDATION"

    moved = await try_move(client, owner, free.id, "MALE_KIDS")
    assert moved.status_code == 200, moved.text
    back = await try_move(client, owner, free.id, "FOUNDATION")
    assert back.status_code == 409, back.text
    assert (await get_animal(client, owner, free.id))["current_bucket"] == "MALE_KIDS"

    female = await try_move(client, owner, doe.id, "MALE_KIDS")
    assert female.status_code in (409, 422), female.text
    assert "Only male animals may enter MALE_KIDS" in female.text
    sideways = await try_move(client, owner, doe.id, "FEMALE_KIDS")
    assert sideways.status_code == 409, sideways.text
    assert (await get_animal(client, owner, doe.id))["current_bucket"] == "FOUNDATION"


async def test_a_bought_breeding_buck_goes_on_from_male_kids_to_breeding_by_hand(
    client: httpx.AsyncClient,
) -> None:
    """Decision 7: no purpose field; a bought sire is released to MALE_KIDS
    like any bought male and the owner moves him on to BREEDING through the
    existing manual edge once he meets the sire gate."""
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M", count=1, avg_age_months=16, avg_weight_kg=34)
    release_id = await finish_prerequisites(batch_id)
    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    (buck,) = await animals_of(batch_id)
    assert buck.current_bucket == "MALE_KIDS"

    # quarantine-v2 round B, repair 5 (B3): only once tested negative.
    await negative_rbpt(int(owner["X-Farm-Id"]), buck.id, today())
    to_breeding = await try_move(client, owner, buck.id, "BREEDING")
    assert to_breeding.status_code == 200, to_breeding.text
    assert (await get_animal(client, owner, buck.id))["current_bucket"] == "BREEDING"


# ---------------------------------------------------------------------------
# Entry modes
# ---------------------------------------------------------------------------
async def test_a_goat_bought_earlier_may_still_be_imported_mid_quarantine_and_leave_by_hand(
    client: httpx.AsyncClient,
) -> None:
    """The plan keeps the PURCHASED historical import into QUARANTINE (a goat
    bought before Herdly, still mid-quarantine); with no batch it leaves by
    hand, a male to MALE_KIDS. A born-on-farm import is refused there
    whatever its sex, and nothing is written."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = await import_animal(
        client,
        owner,
        tag_number="MIDQ-M",
        sex="M",
        current_bucket="QUARANTINE",
        purchase_date=(today() - timedelta(days=20)).isoformat(),
    )
    assert bought.status_code == 201, bought.text
    bought_id = json_int(json_object(bought.json())["id"])
    assert json_object(bought.json())["current_bucket"] == "QUARANTINE"

    born = await import_animal(
        client,
        owner,
        tag_number="HOME-Q",
        sex="M",
        source="BORN",
        current_bucket="QUARANTINE",
        date_of_birth=(today() - timedelta(days=120)).isoformat(),
    )
    assert born.status_code == 422, born.text
    async with get_sessionmaker()() as db:
        assert (
            await db.execute(
                select(func.count()).where(Animal.farm_id == farm_id, Animal.tag_number == "HOME-Q")
            )
        ).scalar_one() == 0

    moved = await try_move(client, owner, bought_id, "MALE_KIDS")
    assert moved.status_code == 200, moved.text


async def test_a_non_owner_still_cannot_add_a_goat_already_on_the_farm(
    client: httpx.AsyncClient,
) -> None:
    """Both 'already on the farm' modes stay owner-only on the server: the
    Farm Manager's historical import is refused (403), as before."""
    owner = await owner_with_farm(client)
    manager = await worker_with_role(client, owner, "MANAGER", "manager@animals01.in")
    attempt = await import_animal(
        client,
        manager,
        tag_number="HOME-NO",
        sex="F",
        source="BORN",
        current_bucket="FEMALE_KIDS",
        date_of_birth=(today() - timedelta(days=120)).isoformat(),
    )
    assert attempt.status_code == 403, attempt.text


# ---------------------------------------------------------------------------
# Decision 7: FOUNDATION is the doelings' pen
# ---------------------------------------------------------------------------
async def test_a_male_is_never_put_into_foundation_once_release_by_sex_ships(
    client: httpx.AsyncClient,
) -> None:
    """DECISION 7 scope for this cluster: 'after that, FOUNDATION is
    female-only by server guard'. Bought males released before the fix are
    moved out by hand (they are not moved automatically), but no male may
    newly enter FOUNDATION: not through the owner's 'already on the farm'
    import, and not by a manual move out of QUARANTINE."""
    owner = await owner_with_farm(client)
    imported = await import_animal(
        client,
        owner,
        tag_number="OLD-BUCK",
        sex="M",
        current_bucket="FOUNDATION",
        purchase_date=(today() - timedelta(days=400)).isoformat(),
    )
    assert imported.status_code in (409, 422), imported.text

    stranded = await import_animal(
        client,
        owner,
        tag_number="MIDQ-BUCK",
        sex="M",
        current_bucket="QUARANTINE",
        purchase_date=(today() - timedelta(days=20)).isoformat(),
    )
    assert stranded.status_code == 201, stranded.text
    stranded_id = json_int(json_object(stranded.json())["id"])
    to_foundation = await try_move(client, owner, stranded_id, "FOUNDATION")
    assert to_foundation.status_code in (409, 422), to_foundation.text
    assert (await get_animal(client, owner, stranded_id))["current_bucket"] == "QUARANTINE"


# ---------------------------------------------------------------------------
# Round 2: the remediation (keyless releases, FOUNDATION's sex guard) and the
# paths around it
# ---------------------------------------------------------------------------
async def stored_release(task_id: int) -> tuple[Any, ...]:
    async with get_sessionmaker()() as db:
        return tuple(
            (
                await db.execute(
                    text(
                        "SELECT title_key, title, title_args::text, status, completed_at "
                        "FROM tasks WHERE id = :id"
                    ),
                    {"id": task_id},
                )
            ).one()
        )


async def test_r2_reading_the_release_pens_never_writes_the_duty(
    client: httpx.AsyncClient,
) -> None:
    """The pens are a read-time fact: the board, the single-duty read, the
    dashboard and both batch-detail shapes name them, but none of those reads
    may write them onto the stored row (only the release itself freezes the
    pens it used), however often the tablets poll."""
    owner = await owner_with_farm(client)
    vet = await worker_with_role(client, owner, "VET", "vet-r2@animals01.in")
    batch_id = await new_batch(client, owner, sex="M", count=2)
    release_id = (await release_row(batch_id)).id
    before = await stored_release(release_id)

    for _poll in range(2):
        assert (await board_release(client, owner, batch_id))["title_args"]["destinations"] == [
            "MALE_KIDS"
        ]
        single = await client.get(f"/api/tasks/{release_id}", headers=owner)
        assert single.status_code == 200, single.text
        assert (await detail_release(client, owner, batch_id))["title_args"]["destinations"] == [
            "MALE_KIDS"
        ]
        assert (await detail_release(client, vet, batch_id))["title_args"]["destinations"] == [
            "MALE_KIDS"
        ]
        dashboard = await client.get("/api/dashboard", headers=owner)
        assert dashboard.status_code == 200, dashboard.text

    after = await stored_release(release_id)
    assert after == before
    assert "destinations" not in str(after[2])


async def test_r2_a_buck_the_old_release_left_in_foundation_still_serves_until_moved(
    client: httpx.AsyncClient,
) -> None:
    """Decision 7 leaves the bucks an older release put among the doelings
    where they are (one may be a planned sire) and only closes FOUNDATION to
    new males. Such a buck must keep his working life until the owner moves
    him: he is still offered as a sire and a service with him is recorded.
    He then leaves by hand to BREEDING, and never comes back."""
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M", count=1, avg_age_months=16, avg_weight_kg=34)
    (buck,) = await animals_of(batch_id)
    # The release as the pre-fix code ran it: DONE, and the buck in FOUNDATION.
    release_id = await finish_prerequisites(batch_id)
    await set_task(release_id, status="DONE", completed_at=text("timezone('UTC', now())"))
    await set_animal(buck.id, current_bucket="FOUNDATION")
    # quarantine-v2 round B, repair 5 (B3): a bought sire is tested first.
    await negative_rbpt(int(owner["X-Farm-Id"]), buck.id, today() - timedelta(days=1))
    doe = await import_animal(
        client,
        owner,
        tag_number="DOE-R2",
        date_of_birth=(today() - timedelta(days=600)).isoformat(),
        weight_kg=27.0,
        weight_date=(today() - timedelta(days=10)).isoformat(),
        purchase_date=(today() - timedelta(days=400)).isoformat(),
    )
    assert doe.status_code == 201, doe.text
    doe_id = json_int(json_object(doe.json())["id"])

    candidates = await client.get(
        "/api/breeding/candidates", params={"kind": "buck"}, headers=owner
    )
    assert candidates.status_code == 200, candidates.text
    assert buck.id in [
        json_int(row["id"]) for row in json_objects(json_object(candidates.json())["candidates"])
    ]
    served = await client.post(
        "/api/breeding",
        json={
            "doe_id": doe_id,
            "buck_id": buck.id,
            "breeding_date": (today() - timedelta(days=1)).isoformat(),
        },
        headers=owner,
    )
    assert served.status_code == 201, served.text

    to_breeding = await try_move(client, owner, buck.id, "BREEDING")
    assert to_breeding.status_code == 200, to_breeding.text
    assert (await get_animal(client, owner, buck.id))["current_bucket"] == "BREEDING"
    # No edge leads from BREEDING back to FOUNDATION, and the sex guard would
    # refuse it anyway, even on the owner's history override.
    back = await client.post(
        f"/api/animals/{buck.id}/move",
        json={
            "to_bucket": "FOUNDATION",
            "reason": "Back to the doelings",
            "history_override": True,
        },
        headers=owner,
    )
    assert back.status_code in (409, 422), back.text
    assert "Only female animals may enter FOUNDATION" in back.text
    assert (await get_animal(client, owner, buck.id))["current_bucket"] == "BREEDING"


async def test_r2_the_owners_override_of_a_pristine_batch_follows_each_goats_sex(
    client: httpx.AsyncClient,
) -> None:
    """The owner's history override may take a goat out of a batch whose
    protocol has not started. For a buck it must not choose the doelings'
    pen (and a refusal leaves the goat and its protocol untouched), while a
    doe of a pristine batch still goes to FOUNDATION exactly as before."""
    owner = await owner_with_farm(client)
    bucks = await new_batch(client, owner, sex="M", count=1)
    does = await new_batch(client, owner, sex="F", count=1)
    (buck,) = await animals_of(bucks)
    (doe,) = await animals_of(does)

    async def override(animal_id: int, to_bucket: str) -> httpx.Response:
        return await client.post(
            f"/api/animals/{animal_id}/move",
            json={
                "to_bucket": to_bucket,
                "reason": "Quarantine done on paper before Herdly",
                "history_override": True,
            },
            headers=owner,
        )

    async def protocol(batch_id: int) -> list[tuple[str, str]]:
        async with get_sessionmaker()() as db:
            return [
                (row.category, row.status)
                for row in (
                    await db.execute(
                        select(Task).where(Task.purchase_batch_id == batch_id).order_by(Task.id)
                    )
                ).scalars()
            ]

    protocol_before = await protocol(bucks)
    refused = await override(buck.id, "FOUNDATION")
    assert refused.status_code in (409, 422), refused.text
    assert "Only female animals may enter FOUNDATION" in refused.text
    assert (await get_animal(client, owner, buck.id))["current_bucket"] == "QUARANTINE"
    assert await protocol(bucks) == protocol_before

    to_male_kids = await override(buck.id, "MALE_KIDS")
    assert to_male_kids.status_code == 200, to_male_kids.text
    assert (await get_animal(client, owner, buck.id))["current_bucket"] == "MALE_KIDS"

    to_foundation = await override(doe.id, "FOUNDATION")
    assert to_foundation.status_code == 200, to_foundation.text
    assert (await get_animal(client, owner, doe.id))["current_bucket"] == "FOUNDATION"


async def test_r2_a_keyless_supplier_titled_release_of_bucks_names_male_kids_through_to_done(
    client: httpx.AsyncClient,
) -> None:
    """A release written before both title keys and RT-HIJ-3 carries the
    supplier prefix and no key or args. The crew reads it verbatim, so the
    Vet's schedule, the owner's board and the finished duty must all name
    MALE_KIDS for a batch of bucks, keeping the prefix the row has."""
    owner = await owner_with_farm(client)
    vet = await worker_with_role(client, owner, "VET", "vet-r2-legacy@animals01.in")
    batch_id = await new_batch(client, owner, sex="M", count=2)
    release_id = await finish_prerequisites(batch_id)
    prefix = f"[Armoor weekly shandy #{batch_id}] "
    await set_task(release_id, title_key=None, title_args={}, title=f"{prefix}{FOUNDATION_PHRASE}")

    for row in (
        await board_release(client, owner, batch_id),
        await detail_release(client, vet, batch_id),
    ):
        assert row["title_key"] is None
        assert row["title"] == f"{prefix}{MALE_KIDS_PHRASE}"
        assert row["title_args"] == {"destinations": ["MALE_KIDS"]}

    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    assert {animal.current_bucket for animal in await animals_of(batch_id)} == {"MALE_KIDS"}
    title_key, title, title_args, status, _completed_at = await stored_release(release_id)
    assert (title_key, title, status) == (None, f"{prefix}{MALE_KIDS_PHRASE}", "DONE")
    assert title_args == '{"destinations": ["MALE_KIDS"]}'


async def test_r2_the_entry_pens_the_field_guide_promises_for_goats_already_on_the_farm(
    client: httpx.AsyncClient,
) -> None:
    """docs/field-workflows.md 'Born here': Male kids or Female kids for a
    grower, Foundation for a doeling, Breeding for a mature doe or buck. The
    server must accept exactly those, and refuse a buck in the doelings' pen
    and a male in Female kids, writing nothing for a refusal."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])

    def born(tag: str, sex: str, bucket: str, days_old: int, **extra: Any) -> dict[str, Any]:
        return {
            "tag_number": tag,
            "sex": sex,
            "source": "BORN",
            "current_bucket": bucket,
            "date_of_birth": (today() - timedelta(days=days_old)).isoformat(),
            **extra,
        }

    accepted = {
        "BORN-DOELING": born("BORN-DOELING", "F", "FOUNDATION", 200),
        "BORN-GROWER-M": born("BORN-GROWER-M", "M", "MALE_KIDS", 150),
        "BORN-GROWER-F": born("BORN-GROWER-F", "F", "FEMALE_KIDS", 150),
        "BORN-SIRE": born(
            "BORN-SIRE",
            "M",
            "BREEDING",
            420,
            weight_kg=28.0,
            weight_date=(today() - timedelta(days=3)).isoformat(),
        ),
    }
    for tag, fields in accepted.items():
        resp = await import_animal(client, owner, **fields)
        assert resp.status_code == 201, (tag, resp.text)
        assert json_object(resp.json())["current_bucket"] == fields["current_bucket"], tag

    refused = {
        "BORN-BUCK-F": born("BORN-BUCK-F", "M", "FOUNDATION", 200),
        "BOUGHT-BUCK-FK": {
            "tag_number": "BOUGHT-BUCK-FK",
            "sex": "M",
            "current_bucket": "FEMALE_KIDS",
            "purchase_date": (today() - timedelta(days=300)).isoformat(),
        },
    }
    for tag, fields in refused.items():
        resp = await import_animal(client, owner, **fields)
        assert resp.status_code in (409, 422), (tag, resp.text)
    async with get_sessionmaker()() as db:
        written = set(
            (
                await db.execute(
                    select(Animal.tag_number).where(
                        Animal.farm_id == farm_id, Animal.tag_number.in_(list(refused))
                    )
                )
            ).scalars()
        )
    assert written == set()
