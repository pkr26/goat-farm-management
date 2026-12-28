"""animals-01 / UI-057 (UI decision 7) and animals-01-fu: bought goats leave
quarantine by sex.

At day 45 the release moved every bought goat to FOUNDATION, the pen the
board labels 'Purchased doelings 6-7 mo'. FOUNDATION's only manual exit was
BREEDING, so bought Bakrid top-up males lived on the doeling ration among
6-7-month doelings (Osmanabadi bucks reach puberty at about 6.5 months) and
could never reach the fattening pen. Now:

* the release moves a bought male (sex 'M') to MALE_KIDS and a bought female
  to FOUNDATION, and the hfu-02 hook still lists every released animal in
  the open herd rounds;
* FOUNDATION -> MALE_KIDS is a manual edge, so a male already released into
  FOUNDATION can be moved out by hand (the MALE_KIDS sex guard refuses a
  female);
* a male batch's release duty carries the title key
  'quarantine_release_males' and names MALE_KIDS;
* every pending release duty's title_args carry ``destinations``, the pens
  its batch's ACTIVE QUARANTINE animals go to by sex (computed when the duty
  is read, not frozen at batch creation), and its English title names the
  same pens; the release freezes both on the row;
* a data revision moves the pending release duties of male batches onto the
  new key and title (a keyless one, from before title keys, onto the title);
* the release duty is recognised by its shape, as services.tasks releases
  it, never by its key, so a keyless release names its pens too, and the
  owner's pristine-protocol check compares it up to the release step.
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
from sqlalchemy import Connection, select, text, update

from app.db import get_engine, get_sessionmaker
from app.models import Animal, Task
from app.services import tasks as task_service
from app.services.health_rounds import add_released_animals_to_open_rounds
from app.utils import today

from .conftest import BACKEND_DIR, owner_with_farm
from .test_e2e_lifecycle_audit import get_animal, try_move
from .test_hfu_02_release_rounds import (
    ARRIVAL,
    ET_HS_TITLE,
    RELEASE_DUE,
    herd,
    herd_round,
    release,
    targets,
    work_protocol,
)
from .type_helpers import JsonObject, json_int, json_object, json_objects

MIGRATION_FILE = "c2e4a6b8d0f1_release_males_to_male_kids.py"
MALE_KEY = "quarantine_release_males"
FEMALE_KEY = "quarantine_release"
OLD_RELEASE_PHRASE = "Day 45: 10% zinc sulfate footbath → release to FOUNDATION"
MALE_RELEASE_PHRASE = "Day 45: 10% zinc sulfate footbath → release to MALE_KIDS"
MIXED_RELEASE_PHRASE = (
    "Day 45: 10% zinc sulfate footbath → females to FOUNDATION, males to MALE_KIDS"
)


async def new_batch(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    sex: str,
    count: int = 3,
    batch_date: date | None = None,
) -> int:
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": (batch_date or today() - timedelta(days=44)).isoformat(),
            "supplier": "Nizamabad Bakrid market",
            "count": count,
            "sex": sex,
            "avg_age_months": 8,
            "avg_weight_kg": 20,
            "create_animals": True,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_int(json_object(resp.json())["id"])


async def batch_animals(batch_id: int) -> list[Animal]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal).where(Animal.purchase_batch_id == batch_id).order_by(Animal.id)
                )
            ).scalars()
        )


async def batch_tasks(batch_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(Task.purchase_batch_id == batch_id).order_by(Task.id)
                )
            ).scalars()
        )


async def release_task(batch_id: int) -> Task:
    (task,) = [task for task in await batch_tasks(batch_id) if task.category == "BUCKET_MOVE"]
    return task


async def finish_prerequisites(batch_id: int) -> int:
    """Every protocol duty but the release is DONE; returns the release id."""
    release_id = (await release_task(batch_id)).id
    async with get_sessionmaker()() as db:
        # quarantine-v2 round A, repair 1: a step the protocol already closed
        # (a goat-list step settled or re-planned away) stays as it is.
        await db.execute(
            update(Task)
            .where(
                Task.purchase_batch_id == batch_id,
                Task.id != release_id,
                Task.status == "PENDING",
            )
            .values(status="DONE", completed_at=text("timezone('UTC', now())"))
        )
        await db.commit()
    return release_id


async def set_sex(animal_id: int, sex: str) -> None:
    """A stub's sex corrected after the batch was bought."""
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == animal_id).values(sex=sex))
        await db.commit()


async def listed_release(
    client: httpx.AsyncClient, headers: dict[str, str], batch_id: int
) -> JsonObject:
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    tabs = resp.json()
    rows = json_objects(
        tabs["today"] + tabs["overdue"] + tabs["upcoming"] + tabs["awaiting"] + tabs["completed"]
    )
    (row,) = [
        row
        for row in rows
        if row["purchase_batch_id"] == batch_id and row["category"] == "BUCKET_MOVE"
    ]
    return row


async def detail_release(
    client: httpx.AsyncClient, headers: dict[str, str], batch_id: int
) -> JsonObject:
    resp = await client.get(f"/api/purchases/{batch_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    (row,) = [row for row in json_objects(resp.json()["tasks"]) if row["category"] == "BUCKET_MOVE"]
    return row


# ---------------------------------------------------------------------------
# The release moves each bought goat by sex
# ---------------------------------------------------------------------------
async def test_male_batch_release_puts_its_goats_in_male_kids(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M")
    release_id = await finish_prerequisites(batch_id)

    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text

    animals = await batch_animals(batch_id)
    assert animals and {animal.current_bucket for animal in animals} == {"MALE_KIDS"}


async def test_female_batch_release_still_goes_to_foundation(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="F")
    release_id = await finish_prerequisites(batch_id)

    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text

    animals = await batch_animals(batch_id)
    assert animals and {animal.current_bucket for animal in animals} == {"FOUNDATION"}


async def test_a_mixed_batch_splits_by_sex_and_the_release_records_both_pens(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M", count=3)
    corrected = (await batch_animals(batch_id))[0]
    await set_sex(corrected.id, "F")
    release_id = await finish_prerequisites(batch_id)

    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text

    placed = {animal.id: animal.current_bucket for animal in await batch_animals(batch_id)}
    assert placed.pop(corrected.id) == "FOUNDATION"
    assert set(placed.values()) == {"MALE_KIDS"}
    # The DONE duty keeps the pens its release used, in its args and title.
    row = await release_task(batch_id)
    assert row.status == "DONE"
    assert row.title_args["destinations"] == ["FOUNDATION", "MALE_KIDS"]
    assert row.title == f"[Batch #{batch_id}] {MIXED_RELEASE_PHRASE}"
    shown = json_object(done.json())
    assert shown["title_args"]["destinations"] == ["FOUNDATION", "MALE_KIDS"]
    assert shown["title"] == row.title


async def test_released_males_join_the_open_herd_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-02's release hook still runs for every released animal, males in
    MALE_KIDS included: the open pre-monsoon ET + HS round lists them."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    await herd(client, owner)
    batch_id = await new_batch(client, owner, sex="M", count=3, batch_date=ARRIVAL)
    arrivals = [animal.id for animal in await batch_animals(batch_id)]
    _protocol, release_id = await work_protocol(client, owner, farm_id, batch_id)
    et_hs = await herd_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 1, 15),
    )
    assert not set(arrivals) & set(await targets(et_hs))

    hooked: list[list[int]] = []
    real_hook = add_released_animals_to_open_rounds

    async def spy(*args: Any, **kwargs: Any) -> Any:
        hooked.append(list(args[3]))
        return await real_hook(*args, **kwargs)

    with patch.object(task_service, "add_released_animals_to_open_rounds", spy):
        await release(client, owner, monkeypatch, release_id, RELEASE_DUE)

    assert hooked == [arrivals]
    assert {animal.current_bucket for animal in await batch_animals(batch_id)} == {"MALE_KIDS"}
    assert set(arrivals) <= set(await targets(et_hs))


# ---------------------------------------------------------------------------
# FOUNDATION -> MALE_KIDS for males already released into FOUNDATION
# ---------------------------------------------------------------------------
async def test_a_released_male_in_foundation_moves_to_male_kids_by_hand(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    bucks = await new_batch(client, owner, sex="M", count=1)
    does = await new_batch(client, owner, sex="F", count=1)
    # Released before this fix: both sit in FOUNDATION.
    (male,) = await batch_animals(bucks)
    (female,) = await batch_animals(does)
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id.in_([male.id, female.id]))
            .values(current_bucket="FOUNDATION")
        )
        await db.commit()

    moved = await try_move(client, owner, male.id, "MALE_KIDS")
    assert moved.status_code == 200, moved.text
    assert (await get_animal(client, owner, male.id))["current_bucket"] == "MALE_KIDS"

    # The MALE_KIDS sex guard answers for a female, with its reason (the move
    # route reports every refused move as a 409 lifecycle conflict).
    refused = await try_move(client, owner, female.id, "MALE_KIDS")
    assert refused.status_code == 409, refused.text
    assert "Only male animals may enter MALE_KIDS" in refused.text
    assert (await get_animal(client, owner, female.id))["current_bucket"] == "FOUNDATION"


# ---------------------------------------------------------------------------
# The release duty names the pens
# ---------------------------------------------------------------------------
async def test_a_male_batch_release_duty_uses_the_male_key_and_names_male_kids(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M")

    stored = await release_task(batch_id)
    assert stored.title_key == MALE_KEY
    assert stored.title == f"[Batch #{batch_id}] {MALE_RELEASE_PHRASE}"
    # Destinations are read-time facts, never frozen at batch creation.
    assert "destinations" not in stored.title_args

    for row in (
        await listed_release(client, owner, batch_id),
        await detail_release(client, owner, batch_id),
    ):
        assert row["title_key"] == MALE_KEY
        assert row["title_args"]["destinations"] == ["MALE_KIDS"]
        assert row["title_args"]["batch_id"] == batch_id
        assert row["title"] == f"[Batch #{batch_id}] {MALE_RELEASE_PHRASE}"


async def test_a_female_batch_release_duty_keeps_its_key_and_names_foundation(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="F")

    stored = await release_task(batch_id)
    assert stored.title_key == FEMALE_KEY
    assert stored.title == f"[Batch #{batch_id}] {OLD_RELEASE_PHRASE}"
    for row in (
        await listed_release(client, owner, batch_id),
        await detail_release(client, owner, batch_id),
    ):
        assert row["title_key"] == FEMALE_KEY
        assert row["title_args"]["destinations"] == ["FOUNDATION"]
        assert row["title"] == f"[Batch #{batch_id}] {OLD_RELEASE_PHRASE}"


async def test_destinations_follow_the_batchs_quarantine_animals_when_read(
    client: httpx.AsyncClient,
) -> None:
    """A sex corrected after purchase changes the pens the duty names; an
    animal no longer ACTIVE in QUARANTINE no longer counts."""
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M", count=2)
    first, second = await batch_animals(batch_id)
    await set_sex(first.id, "F")

    for row in (
        await listed_release(client, owner, batch_id),
        await detail_release(client, owner, batch_id),
    ):
        assert row["title_args"]["destinations"] == ["FOUNDATION", "MALE_KIDS"]
        assert row["title"] == f"[Batch #{batch_id}] {MIXED_RELEASE_PHRASE}"

    # The only male dies: the duty now names FOUNDATION alone.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == second.id).values(status="DEAD", status_date=today())
        )
        await db.commit()
    row = await listed_release(client, owner, batch_id)
    assert row["title_args"]["destinations"] == ["FOUNDATION"]
    assert row["title"] == f"[Batch #{batch_id}] {OLD_RELEASE_PHRASE}"


async def make_keyless(task_id: int, batch_id: int) -> None:
    """The release duty as the code before b7c1d5e9f3a2 wrote it: no title
    key, empty args, the FOUNDATION text."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.id == task_id)
            .values(
                title_key=None,
                title_args={},
                title=f"[Batch #{batch_id}] {OLD_RELEASE_PHRASE}",
            )
        )
        await db.commit()


async def test_a_keyless_release_names_its_pens_when_read_and_when_done(
    client: httpx.AsyncClient,
) -> None:
    """The release is recognised by its shape, as services.tasks releases it,
    not by its title key: a release generated before title keys moves its
    batch by sex all the same, so its title (shown as written by the client,
    which has no key to render) names the pens on every read and keeps the
    pens it used once done."""
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M", count=3)
    corrected = (await batch_animals(batch_id))[0]
    await set_sex(corrected.id, "F")
    release_id = await finish_prerequisites(batch_id)
    await make_keyless(release_id, batch_id)

    for row in (
        await listed_release(client, owner, batch_id),
        await detail_release(client, owner, batch_id),
    ):
        assert row["title_key"] is None
        assert row["title_args"]["destinations"] == ["FOUNDATION", "MALE_KIDS"]
        assert row["title"] == f"[Batch #{batch_id}] {MIXED_RELEASE_PHRASE}"

    done = await client.post(f"/api/tasks/{release_id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    placed = {animal.id: animal.current_bucket for animal in await batch_animals(batch_id)}
    assert placed.pop(corrected.id) == "FOUNDATION"
    assert set(placed.values()) == {"MALE_KIDS"}
    stored = await release_task(batch_id)
    assert stored.title_key is None
    assert stored.title_args == {"destinations": ["FOUNDATION", "MALE_KIDS"]}
    assert stored.title == f"[Batch #{batch_id}] {MIXED_RELEASE_PHRASE}"


async def test_a_keyless_male_batch_release_is_still_a_pristine_protocol(
    client: httpx.AsyncClient,
) -> None:
    """The owner's override compares the batch's duties with
    quarantine_schedule(batch) up to the release step, not the pens it
    names: a keyless release written before release by sex still names
    FOUNDATION, and its untouched batch may still be overridden. A started
    protocol is still refused."""
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M", count=2)
    await make_keyless((await release_task(batch_id)).id, batch_id)
    first, second = await batch_animals(batch_id)
    override = {
        "to_bucket": "MALE_KIDS",
        "reason": "Quarantine done on paper before Herdly",
        "history_override": True,
    }
    moved = await client.post(f"/api/animals/{first.id}/move", json=override, headers=owner)
    assert moved.status_code == 200, moved.text

    started = await new_batch(client, owner, sex="M", count=1)
    await make_keyless((await release_task(started)).id, started)
    await finish_prerequisites(started)
    (late,) = await batch_animals(started)
    refused = await client.post(f"/api/animals/{late.id}/move", json=override, headers=owner)
    assert refused.status_code == 409, refused.text
    assert "protocol has started" in refused.text
    assert (await get_animal(client, owner, first.id))["current_bucket"] == "MALE_KIDS"
    assert (await get_animal(client, owner, second.id))["current_bucket"] == "QUARANTINE"


async def test_a_manual_duty_or_other_protocol_duty_carries_no_destinations(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    batch_id = await new_batch(client, owner, sex="M")
    resp = await client.get(f"/api/purchases/{batch_id}", headers=owner)
    assert resp.status_code == 200, resp.text
    for row in json_objects(resp.json()["tasks"]):
        if row["category"] != "BUCKET_MOVE":
            assert "destinations" not in row["title_args"], row


# ---------------------------------------------------------------------------
# The data revision, both directions
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    path = BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    spec = spec_from_file_location("animals_01_migration", path)
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def _run(connection: Connection, direction: str) -> None:
    migration = _load_migration()
    with Operations.context(MigrationContext.configure(connection)):
        getattr(migration, direction)()


def _task(connection: Connection, task_id: int) -> tuple[Any, ...]:
    return tuple(
        connection.execute(
            text("SELECT title_key, title, status FROM tasks WHERE id = :id"), {"id": task_id}
        ).one()
    )


def _set_task(connection: Connection, task_id: int, **values: object) -> None:
    assignments = ", ".join(f"{name} = :{name}" for name in values)
    connection.execute(
        text(f"UPDATE tasks SET {assignments} WHERE id = :id"),
        {"id": task_id, **values},
    )


async def test_the_revision_moves_pending_male_release_duties_and_back(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    male_pending = await new_batch(client, owner, sex="M")
    male_done = await new_batch(client, owner, sex="M")
    male_edited = await new_batch(client, owner, sex="M")
    female_pending = await new_batch(client, owner, sex="F")
    ids = {
        name: (await release_task(batch)).id
        for name, batch in (
            ("male_pending", male_pending),
            ("male_done", male_done),
            ("male_edited", male_edited),
            ("female_pending", female_pending),
        )
    }
    old_title = {
        name: f"[Batch #{batch}] {OLD_RELEASE_PHRASE}"
        for name, batch in (
            ("male_pending", male_pending),
            ("male_done", male_done),
            ("female_pending", female_pending),
        )
    }

    def arrange(connection: Connection) -> None:
        # Rows as the previous release wrote them.
        for name in ("male_pending", "male_done", "female_pending"):
            _set_task(connection, ids[name], title_key=FEMALE_KEY, title=old_title[name])
        connection.execute(
            text(
                "UPDATE tasks SET status = 'DONE', completed_at = timezone('UTC', now()) "
                "WHERE id = :id"
            ),
            {"id": ids["male_done"]},
        )
        # A legacy supplier prefix, with the old key and text.
        _set_task(
            connection,
            ids["male_edited"],
            title_key=FEMALE_KEY,
            title=f"[Old supplier #{male_edited}] {OLD_RELEASE_PHRASE}",
        )

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(arrange)

            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(_task, ids["male_pending"]) == (
                MALE_KEY,
                f"[Batch #{male_pending}] {MALE_RELEASE_PHRASE}",
                "PENDING",
            )
            assert await connection.run_sync(_task, ids["male_edited"]) == (
                MALE_KEY,
                f"[Old supplier #{male_edited}] {MALE_RELEASE_PHRASE}",
                "PENDING",
            )
            # History and female batches are left alone.
            assert await connection.run_sync(_task, ids["male_done"]) == (
                FEMALE_KEY,
                old_title["male_done"],
                "DONE",
            )
            assert await connection.run_sync(_task, ids["female_pending"]) == (
                FEMALE_KEY,
                old_title["female_pending"],
                "PENDING",
            )
            # Idempotent.
            await connection.run_sync(_run, "upgrade")
            assert (await connection.run_sync(_task, ids["male_pending"]))[0] == MALE_KEY

            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(_task, ids["male_pending"]) == (
                FEMALE_KEY,
                old_title["male_pending"],
                "PENDING",
            )
            assert await connection.run_sync(_task, ids["male_edited"]) == (
                FEMALE_KEY,
                f"[Old supplier #{male_edited}] {OLD_RELEASE_PHRASE}",
                "PENDING",
            )
            assert await connection.run_sync(_task, ids["female_pending"]) == (
                FEMALE_KEY,
                old_title["female_pending"],
                "PENDING",
            )

            # And up again: the same result as the first upgrade.
            await connection.run_sync(_run, "upgrade")
            assert (await connection.run_sync(_task, ids["male_pending"]))[:2] == (
                MALE_KEY,
                f"[Batch #{male_pending}] {MALE_RELEASE_PHRASE}",
            )
        finally:
            await transaction.rollback()


async def test_the_revision_rewrites_keyless_pending_male_releases_and_back(
    client: httpx.AsyncClient,
) -> None:
    """A PENDING release generated before title keys (key NULL, args '{}')
    of a male batch with the exact old ending gets the MALE_KIDS ending and
    stays keyless; the downgrade restores it byte for byte. A keyless DONE
    release, a keyless female batch's release and a keyless title someone
    changed are left alone both ways."""
    owner = await owner_with_farm(client)
    male_pending = await new_batch(client, owner, sex="M")
    male_done = await new_batch(client, owner, sex="M")
    male_other = await new_batch(client, owner, sex="M")
    female_pending = await new_batch(client, owner, sex="F")
    batches = {
        "male_pending": male_pending,
        "male_done": male_done,
        "male_other": male_other,
        "female_pending": female_pending,
    }
    ids = {name: (await release_task(batch)).id for name, batch in batches.items()}
    old_title = {name: f"[Batch #{batch}] {OLD_RELEASE_PHRASE}" for name, batch in batches.items()}
    old_title["male_other"] += " (pen 3)"

    def rows(connection: Connection) -> dict[str, tuple[Any, ...]]:
        return {
            name: tuple(
                connection.execute(
                    text(
                        "SELECT title_key, title, status, title_args::text FROM tasks "
                        "WHERE id = :id"
                    ),
                    {"id": task_id},
                ).one()
            )
            for name, task_id in ids.items()
        }

    def arrange(connection: Connection) -> None:
        for name, task_id in ids.items():
            _set_task(connection, task_id, title_key=None, title=old_title[name])
            connection.execute(
                text("UPDATE tasks SET title_args = '{}'::jsonb WHERE id = :id"), {"id": task_id}
            )
        connection.execute(
            text(
                "UPDATE tasks SET status = 'DONE', completed_at = timezone('UTC', now()) "
                "WHERE id = :id"
            ),
            {"id": ids["male_done"]},
        )

    async with get_engine().connect() as connection:
        transaction = await connection.begin()
        try:
            await connection.run_sync(arrange)
            before = await connection.run_sync(rows)

            await connection.run_sync(_run, "upgrade")
            after = await connection.run_sync(rows)
            assert after["male_pending"] == (
                None,
                f"[Batch #{male_pending}] {MALE_RELEASE_PHRASE}",
                "PENDING",
                "{}",
            )
            for untouched in ("male_done", "male_other", "female_pending"):
                assert after[untouched] == before[untouched], untouched
            # Idempotent.
            await connection.run_sync(_run, "upgrade")
            assert await connection.run_sync(rows) == after

            await connection.run_sync(_run, "downgrade")
            assert await connection.run_sync(rows) == before
        finally:
            await transaction.rollback()


def _as_written_before_release_by_sex(connection: Connection, task_id: int, title: str) -> None:
    _set_task(connection, task_id, title_key=FEMALE_KEY, title=title)


async def test_the_pristine_protocol_check_accepts_a_migrated_male_batch(
    client: httpx.AsyncClient,
) -> None:
    """The owner's history override compares a batch's duties with
    quarantine_schedule(batch), the release up to its step. A male batch's
    pending release as the previous release wrote it (the 'quarantine_release'
    key and the FOUNDATION text) leaves the batch pristine, and so does the
    same row after the c2e4a6b8d0f1 upgrade has moved it to the males' key and
    the MALE_KIDS text (tests-fu-01: this test now runs the revision)."""
    owner = await owner_with_farm(client)
    override = {
        "to_bucket": "MALE_KIDS",
        "reason": "History override: bought last year, quarantine done on paper",
        "history_override": True,
    }
    for migrated in (False, True):
        batch_id = await new_batch(client, owner, sex="M", count=1)
        release_id = (await release_task(batch_id)).id
        old_title = f"[Batch #{batch_id}] {OLD_RELEASE_PHRASE}"
        async with get_engine().begin() as connection:
            await connection.run_sync(_as_written_before_release_by_sex, release_id, old_title)
            if migrated:
                await connection.run_sync(_run, "upgrade")
        stored = await release_task(batch_id)
        assert (stored.title_key, stored.title, stored.status) == (
            (MALE_KEY, f"[Batch #{batch_id}] {MALE_RELEASE_PHRASE}", "PENDING")
            if migrated
            else (FEMALE_KEY, old_title, "PENDING")
        )
        (male,) = await batch_animals(batch_id)
        moved = await client.post(f"/api/animals/{male.id}/move", json=override, headers=owner)
        assert moved.status_code == 200, (migrated, moved.text)
        assert (await get_animal(client, owner, male.id))["current_bucket"] == "MALE_KIDS"


def test_restore_floor_knows_the_new_revision() -> None:
    import subprocess

    script = BACKEND_DIR / "scripts" / "restore_floor.sh"
    allowed = subprocess.run(
        ["bash", str(script), "c2e4a6b8d0f1"], capture_output=True, text=True, check=False
    )
    assert allowed.returncode == 0, allowed.stderr
