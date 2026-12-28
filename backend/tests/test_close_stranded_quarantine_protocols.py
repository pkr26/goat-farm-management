"""backend/scripts/close_stranded_quarantine_protocols.py (health-09).

Batches an owner's history correction stranded before the fix: a PENDING
protocol duty, and none of the batch's ACTIVE animals in QUARANTINE. The
script runs the app's own closure (close_quarantine_protocol_if_unoccupied)
on each, dry-run unless --apply, and touches nothing else.
"""

from __future__ import annotations

import runpy
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import HISTORY_OVERRIDE_REASON_PREFIX, Animal, BucketMove, Task
from app.utils import today

from .conftest import owner_with_farm
from .test_breeding_extended import post_kidding
from .test_breeding_unrecorded_service import buy_batch, kids_of, recorded
from .type_helpers import Headers, json_int, json_object

_SCRIPT = str(
    Path(__file__).resolve().parents[1] / "scripts" / "close_stranded_quarantine_protocols.py"
)
LEFT_QUARANTINE = "No batch animals remain in quarantine (owner history correction)"
LEFT_QUARANTINE_AFTER_WORK = (
    "No batch animals remain in quarantine (owner history correction); its protocol had started"
)


def _load() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="close_stranded_quarantine_protocols_test")


async def _batch(
    client: httpx.AsyncClient, owner: Headers, *, count: int, days_ago: int
) -> tuple[int, list[int]]:
    created = await client.post(
        "/api/purchases/new",
        json={
            "date": (today() - timedelta(days=days_ago)).isoformat(),
            "supplier": "Bodhan market",
            "count": count,
            "sex": "F",
            "avg_age_months": 10,
            "create_animals": True,
        },
        headers=owner,
    )
    assert created.status_code == 201, created.text
    batch_id = json_int(json_object(created.json())["id"])
    async with get_sessionmaker()() as db:
        ids = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    return batch_id, ids


async def _strand(animal_id: int, *, status: str | None = None) -> None:
    """What the pre-fix correction (or a departure after it) left behind:
    the animal out of quarantine (or out of the herd), the batch's duties
    untouched by any closure."""
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        if status is None:
            db.add(
                BucketMove(
                    farm_id=animal.farm_id,
                    animal_id=animal.id,
                    from_bucket="QUARANTINE",
                    to_bucket="FOUNDATION" if animal.sex == "F" else "MALE_KIDS",
                    effective_date=today(),
                    reason=f"{HISTORY_OVERRIDE_REASON_PREFIX}pre-fix correction",
                )
            )
            animal.current_bucket = "FOUNDATION" if animal.sex == "F" else "MALE_KIDS"
        else:
            animal.status = status
            animal.status_date = today()
        await db.commit()


async def _duties(batch_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task).where(Task.purchase_batch_id == batch_id).order_by(Task.id)
                )
            ).scalars()
        )


async def _tag(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal.tag_number


async def _run(
    script: dict[str, Any], farm_id: int, *, apply: bool, verbose: bool = False
) -> tuple[Any, list[str]]:
    lines: list[str] = []
    totals = await script["repair"](
        get_sessionmaker(), apply=apply, farm_ids=[farm_id], emit=lines.append, verbose=verbose
    )
    return totals, lines


async def test_dry_run_reports_the_stranded_batch_and_apply_closes_only_it(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    stranded, (goat,) = await _batch(client, owner, count=1, days_ago=50)
    occupied, _ids = await _batch(client, owner, count=2, days_ago=50)
    await _strand(goat)
    script = _load()

    dry, lines = await _run(script, farm_id, apply=False, verbose=True)
    tag = await _tag(goat)
    assert lines[0] == (
        # quarantine-v2 re-baseline: the protocol v2's 14 steps (13 once one
        # is done, below).
        f"farm={farm_id} batch={stranded} closed=14 release_kept=False "
        f'outside_quarantine="{tag}" reason="{LEFT_QUARANTINE}"'
    )
    assert len(lines) == 15 and all(line.startswith("  closed task=") for line in lines[1:])
    assert (dry.batches_scanned, dry.batches_closed, dry.duties_closed) == (1, 1, 14)
    assert dry.batches_applied == 0
    assert all(duty.status == "PENDING" for duty in await _duties(stranded))

    applied, lines = await _run(script, farm_id, apply=True)
    assert lines == [
        f"farm={farm_id} batch={stranded} closed=14 release_kept=False "
        f'outside_quarantine="{tag}" reason="{LEFT_QUARANTINE}"'
    ]
    assert (applied.batches_closed, applied.duties_closed, applied.batches_applied) == (1, 14, 1)
    closed = await _duties(stranded)
    assert all(
        duty.status == "SKIPPED"
        and duty.skipped_by_id is None
        and duty.skip_reason == LEFT_QUARANTINE
        for duty in closed
    )
    assert all(duty.status == "PENDING" for duty in await _duties(occupied))
    animal = await client.get(f"/api/animals/{goat}", headers=owner)
    assert animal.json()["animal"]["current_bucket"] == "FOUNDATION"

    again, lines = await _run(script, farm_id, apply=True)
    assert lines == [] and again.batches_scanned == 0

    # The closure is the app's own: the owner's correction still reopens it.
    back = await client.post(
        f"/api/animals/{goat}/move",
        json={"to_bucket": "QUARANTINE", "history_override": True, "reason": "Put her back"},
        headers=owner,
    )
    assert back.status_code == 200, back.text
    assert all(duty.status == "PENDING" for duty in await _duties(stranded))


async def test_a_protocol_worked_before_the_last_goat_left_closes_as_started(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    batch_id, (first, second) = await _batch(client, owner, count=2, days_ago=50)
    inspection = next(duty for duty in await _duties(batch_id) if duty.category == "QUARANTINE")
    done = await client.post(f"/api/tasks/{inspection.id}/complete", headers=owner)
    assert done.status_code == 200, done.text
    await _strand(first)
    await _strand(second, status="DEAD")

    totals, lines = await _run(_load(), farm_id, apply=True)
    assert totals.duties_closed == 13
    assert lines == [
        f"farm={farm_id} batch={batch_id} closed=13 release_kept=False "
        f'outside_quarantine="{await _tag(first)}" reason="{LEFT_QUARANTINE_AFTER_WORK}"'
    ]
    after = await _duties(batch_id)
    assert [duty.status for duty in after].count("DONE") == 1
    assert all(
        duty.skip_reason == LEFT_QUARANTINE_AFTER_WORK for duty in after if duty.status != "DONE"
    )


async def test_kids_born_in_quarantine_keep_their_release(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    bought = today() - timedelta(days=50)
    batch_id, (dam,) = await buy_batch(client, owner, bought, count=1)
    record = await recorded(client, owner, dam, bought - timedelta(days=130), bought)
    kidded = await post_kidding(
        client,
        owner,
        record["id"],
        date=(bought + timedelta(days=2)).isoformat(),
        kids=[{"sex": "M"}],
    )
    assert kidded.status_code == 201, kidded.text
    await _strand(dam)

    totals, lines = await _run(_load(), farm_id, apply=True)
    assert totals.releases_kept == 1
    assert lines == [
        f"farm={farm_id} batch={batch_id} closed=13 release_kept=True "
        f'outside_quarantine="{await _tag(dam)}" reason="{LEFT_QUARANTINE}"'
    ]
    duties = await _duties(batch_id)
    (release,) = [duty for duty in duties if duty.category == "BUCKET_MOVE"]
    assert release.status == "PENDING"
    released = await client.post(f"/api/tasks/{release.id}/complete", headers=owner)
    assert released.status_code == 200, released.text
    (kid,) = await kids_of(dam)
    assert kid.current_bucket == "MALE_KIDS"


async def test_only_the_named_farm_is_touched(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    other = await owner_with_farm(client, email="other-h09@farm.in", farm_name="Other Farm")
    _mine, (goat,) = await _batch(client, owner, count=1, days_ago=50)
    theirs, (their_goat,) = await _batch(client, other, count=1, days_ago=50)
    await _strand(goat)
    await _strand(their_goat)

    totals, _lines = await _run(_load(), int(owner["X-Farm-Id"]), apply=True)
    assert totals.batches_closed == 1
    assert all(duty.status == "PENDING" for duty in await _duties(theirs))


def test_main_is_a_dry_run_unless_apply_is_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load()
    seen: dict[str, object] = {}
    totals = script["RepairTotals"](
        batches_scanned=2, batches_closed=1, duties_closed=10, releases_kept=1
    )

    def fake_run(coroutine: Any) -> object:
        seen.update(coroutine.cr_frame.f_locals)
        coroutine.close()
        return totals

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", "7"]) == 0
    assert seen["apply"] is False and seen["farm_ids"] == [7]
    captured = capsys.readouterr()
    assert (
        "Stranded quarantine repair dry-run: batches_scanned=2 batches_closed=1 "
        "duties_closed=10 releases_kept=1"
    ) in captured.out
    assert "--apply" in captured.err
    assert "kids born in quarantine" in captured.err

    assert script["main"](["--all-farms", "--apply"]) == 0
    assert seen["apply"] is True and seen["farm_ids"] is None
    assert "Stranded quarantine repair applied" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [["--apply"], [], ["--all-farms", "--farm-id", "7"], ["--farm-id", "0"]],
    ids=["apply-without-scope", "no-scope", "both-scopes", "farm-zero"],
)
def test_main_requires_an_explicit_farm_scope(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load()
    ran: list[object] = []

    def fake_run(coroutine: Any) -> object:
        ran.append(coroutine)
        coroutine.close()
        return script["RepairTotals"]()

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    with pytest.raises(SystemExit) as refused:
        script["main"](argv)
    assert refused.value.code == 2
    assert ran == []
    assert "--farm-id" in capsys.readouterr().err


def test_script_ships_in_the_image_the_migrate_service_runs() -> None:
    """The documented production path borrows the one-shot migrate service."""
    repo = Path(__file__).resolve().parents[2]
    assert (
        "COPY backend/scripts/close_stranded_quarantine_protocols.py "
        "./scripts/close_stranded_quarantine_protocols.py"
    ) in (repo / "Dockerfile").read_text()
    assert (
        "!backend/scripts/close_stranded_quarantine_protocols.py"
        in (repo / ".dockerignore").read_text()
    )
    deployment = (repo / "docs" / "deployment.md").read_text()
    assert "scripts/close_stranded_quarantine_protocols.py --farm-id 7 --verbose" in deployment
    assert "scripts/close_stranded_quarantine_protocols.py --farm-id 7 --apply" in deployment
