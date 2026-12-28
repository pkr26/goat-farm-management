"""backend/scripts/repair_round_quarantine_targets.py: its batch quarantine pass.

Open herd rounds snapshotted before health-02 may target a purchase batch's
animals still in quarantine. Round evidence is append-only, so the script
settles them with owner-attributed exclusions (or a skip when the whole
cohort is batch quarantine), but only for a round the protocol settles: one
whose every component the protocol gives as a complete course (PPR,
deworming). It must be dry-run by default and exact about whom it touches.
The script's other passes (hfu-05: credit, targets that left the herd, the
first-dose age gate) are pinned in test_repair_prefix_herd_rounds.py.
"""

import runpy
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    Animal,
    Farm,
    HealthRound,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
)
from app.services.health import template_names_for_task
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_health_extended import make_animal, make_batch
from .type_helpers import Headers

_SCRIPT = str(
    Path(__file__).resolve().parents[1] / "scripts" / "repair_round_quarantine_targets.py"
)


def _load() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="repair_round_quarantine_targets_test")


async def _legacy_round(
    farm_id: int, title: str, animal_ids: list[int], *, due: date | None = None
) -> int:
    """A round declared the pre-health-02 way: every listed animal is a target."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=due or today(),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        snapshot_at = utcnow()
        db.add(
            HealthRound(
                farm_id=farm_id,
                task_id=task.id,
                snapshot_at=snapshot_at,
                required_components=list(template_names_for_task(title, "VACCINE")),
            )
        )
        await db.flush()
        for animal_id in animal_ids:
            db.add(
                HealthRoundTarget(
                    task_id=task.id, animal_id=animal_id, farm_id=farm_id, added_at=snapshot_at
                )
            )
        await db.commit()
        return task.id


async def _batch_ids(
    client: httpx.AsyncClient, headers: Headers, count: int, *, drenched: bool = False
) -> list[int]:
    """A batch's arrivals. ``drenched``: bought 11 days ago with its day-4
    drench in the log (quarantine-v2 round A, repair 1 re-baseline, S2/S3: a
    quarantine goat's vaccine, or a herd-round addition of hers, comes a week
    or more after her drench)."""
    if drenched:
        batch = await make_batch(
            client,
            headers,
            count=count,
            create_animals=True,
            date=(today() - timedelta(days=11)).isoformat(),
        )
        await seed_quarantine_drench(batch["id"])
    else:
        batch = await make_batch(client, headers, count=count, create_animals=True)
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch["id"])
                    .order_by(Animal.id)
                )
            ).scalars()
        )


async def _exclusions(task_id: int) -> list[HealthRoundExclusion]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(HealthRoundExclusion)
                    .where(HealthRoundExclusion.task_id == task_id)
                    .order_by(HealthRoundExclusion.animal_id)
                )
            ).scalars()
        )


async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def _owner_id(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm.owner_id


async def test_dry_run_reports_and_apply_excludes_only_batch_quarantine_targets(
    client: httpx.AsyncClient,
) -> None:
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = await make_animal(client, headers, tag="REPAIR-HERD")
    # Imported straight into QUARANTINE: no batch, no protocol -> stays a member.
    orphan = await make_animal(client, headers, tag="REPAIR-MIDQ", bucket="QUARANTINE")
    arrivals = await _batch_ids(client, headers, 2)
    task_id = await _legacy_round(
        farm_id,
        "PPR annual vaccination round (2026) — all animals",
        [herd["id"], orphan["id"], *arrivals],
    )
    lines: list[str] = []

    dry = await script["repair"](get_sessionmaker(), apply=False, emit=lines.append)
    assert (dry.rounds_scanned, dry.rounds_with_exclusions, dry.animals_excluded) == (1, 1, 2)
    assert dry.rounds_skipped == 0 and dry.rounds_completed == 0
    # hfu-14: the round stays open, so it also gets its "listed animals only" title.
    assert lines == [
        f"farm={farm_id} task={task_id} credited=0 departed_excluded=0 quarantine=exclude "
        "quarantine_targets=2 quarantine_excluded=2 age_gate_excluded=0 completes=False "
        "title_updated=True"
    ]
    assert await _exclusions(task_id) == []
    assert (await _task(task_id)).status == "PENDING"

    applied = await script["repair"](get_sessionmaker(), apply=True, emit=lines.append)
    assert (applied.rounds_with_exclusions, applied.animals_excluded) == (1, 2)
    rows = await _exclusions(task_id)
    owner_id = await _owner_id(farm_id)
    assert [row.animal_id for row in rows] == arrivals
    assert {row.recorded_by_id for row in rows} == {owner_id}
    assert {row.reason for row in rows} == {script["EXCLUSION_REASON"]}
    task = await _task(task_id)
    assert task.status == "PENDING"  # the established herd still needs its dose

    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["remaining_units"] == 2  # herd + orphan

    # Idempotent: a second run finds nothing left to settle.
    again = await script["repair"](get_sessionmaker(), apply=True, emit=lines.append)
    assert (again.rounds_scanned, again.animals_excluded, again.rounds_skipped) == (1, 0, 0)
    assert len(await _exclusions(task_id)) == 2


async def test_all_quarantine_round_is_skipped_by_the_owner(client: httpx.AsyncClient) -> None:
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    arrivals = await _batch_ids(client, headers, 3)
    task_id = await _legacy_round(
        farm_id, "PPR annual vaccination round (2026) — all animals", arrivals
    )

    totals = await script["repair"](get_sessionmaker(), apply=True, emit=lambda _line: None)

    assert (totals.rounds_skipped, totals.animals_excluded) == (1, 0)
    task = await _task(task_id)
    assert task.status == "SKIPPED"
    assert task.skipped_by_id == await _owner_id(farm_id)
    assert task.skip_reason == script["SKIP_REASON"]
    assert await _exclusions(task_id) == []


async def test_excluding_the_arrivals_completes_an_otherwise_covered_round(
    client: httpx.AsyncClient,
) -> None:
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = await make_animal(client, headers, tag="REPAIR-COVERED")
    arrivals = await _batch_ids(client, headers, 1)
    task_id = await _legacy_round(
        farm_id, "PPR annual vaccination round (2026) — all animals", [herd["id"], *arrivals]
    )
    dosed = await client.post(
        "/api/health/events",
        headers=headers,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": [herd["id"]],
            "type": "VACCINE",
            "disease_target": "PPR",
            "task_id": task_id,
        },
    )
    assert dosed.status_code == 201, dosed.text
    assert (await _task(task_id)).status == "PENDING"

    totals = await script["repair"](get_sessionmaker(), apply=True, emit=lambda _line: None)

    assert (totals.animals_excluded, totals.rounds_completed) == (1, 1)
    task = await _task(task_id)
    assert task.status == "DONE"
    assert task.completed_by_id == await _owner_id(farm_id)


async def test_farm_filter_and_due_date_fence_leave_other_rounds_untouched(
    client: httpx.AsyncClient,
) -> None:
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = await make_animal(client, headers, tag="REPAIR-FENCE")
    arrivals = await _batch_ids(client, headers, 1)
    future = await _legacy_round(
        farm_id,
        "PPR annual vaccination round (2026) — all animals",
        [herd["id"], *arrivals],
        due=today() + timedelta(days=5),
    )
    other = await owner_with_farm(client, email="repair-other@farm.in", farm_name="Other")
    other_farm = int(other["X-Farm-Id"])
    other_arrivals = await _batch_ids(client, other, 1)
    other_round = await _legacy_round(other_farm, "Goat Pox round (2026)", other_arrivals)

    lines: list[str] = []
    totals = await script["repair"](
        get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=lines.append
    )

    assert (totals.rounds_scanned, totals.rounds_not_due, totals.animals_excluded) == (1, 1, 0)
    assert lines == [
        f"farm={farm_id} task={future} credited=0 departed_excluded=0 quarantine=not-due "
        "quarantine_targets=1 quarantine_excluded=0 age_gate_excluded=0 completes=False "
        "title_updated=True not_due=True"
    ]
    assert await _exclusions(future) == []
    assert (await _task(future)).status == "PENDING"
    assert (await _task(other_round)).status == "PENDING"


async def test_an_arrival_already_dosed_through_the_round_is_left_alone(
    client: httpx.AsyncClient,
) -> None:
    """Only arrivals still missing a component are excluded: a recorded dose
    stays the evidence it is."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = await make_animal(client, headers, tag="REPAIR-PARTIAL")
    # herd-round-deferrals-and-spacing re-baseline: bucks, so the one deferral
    # rule's bought-doe clause (may be in kid: no PPR until a service, scan or
    # kidding dates her) does not leave the arrival out of her PPR dose.
    # quarantine-v2 round A, repair 1 re-baseline (S2): bought 11 days ago,
    # its day-4 drench a week old, so the round's PPR is not held.
    batch = await make_batch(
        client,
        headers,
        count=2,
        create_animals=True,
        sex="M",
        date=(today() - timedelta(days=11)).isoformat(),
    )
    await seed_quarantine_drench(batch["id"])
    async with get_sessionmaker()() as db:
        arrivals = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch["id"])
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    task_id = await _legacy_round(
        farm_id, "PPR annual vaccination round (2026) — all animals", [herd["id"], *arrivals]
    )
    dosed = await client.post(
        "/api/health/events",
        headers=headers,
        json={
            "scope": "batch",
            "purchase_batch_id": batch["id"],
            "expected_animal_ids": [arrivals[0]],
            "type": "VACCINE",
            "disease_target": "PPR",
            "task_id": task_id,
        },
    )
    assert dosed.status_code == 201, dosed.text
    assert [row["animal_id"] for row in dosed.json()] == [arrivals[0]]

    totals = await script["repair"](get_sessionmaker(), apply=True, emit=lambda _line: None)

    assert [row.animal_id for row in await _exclusions(task_id)] == [arrivals[1]]
    assert totals.animals_excluded == 1
    assert (await _task(task_id)).status == "PENDING"  # the herd doe is still due


def test_main_is_a_dry_run_unless_apply_is_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load()
    seen: dict[str, object] = {}
    totals = script["RepairTotals"](
        rounds_scanned=2, rounds_changed=1, rounds_with_exclusions=1, animals_excluded=3
    )

    def fake_run(coroutine: Any) -> object:
        frame = coroutine.cr_frame
        seen.update(frame.f_locals)
        coroutine.close()
        return totals

    module_globals = script["main"].__globals__
    monkeypatch.setitem(module_globals, "asyncio", SimpleNamespace(run=fake_run))

    assert script["main"](["--farm-id", "7"]) == 0
    assert seen["apply"] is False and seen["farm_ids"] == [7]
    captured = capsys.readouterr()
    assert "Herd round repair dry-run: rounds_scanned=2 changed=1" in captured.out
    assert "quarantine_excluded=3" in captured.out
    assert "--apply" in captured.err

    assert script["main"](["--all-farms", "--apply"]) == 0
    assert seen["apply"] is True and seen["farm_ids"] is None
    assert "Herd round repair applied" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [["--apply"], [], ["--all-farms", "--farm-id", "7"]],
    ids=["apply-without-scope", "no-scope", "both-scopes"],
)
def test_main_requires_an_explicit_farm_scope(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every exclusion is recorded as the farm owner's: the farms it touches
    are always named (--farm-id) or explicitly all (--all-farms)."""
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


def test_main_reports_rounds_left_for_a_manual_decision(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load()
    totals = script["RepairTotals"](rounds_scanned=3, rounds_manual=2)

    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return totals

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", "7"]) == 0
    captured = capsys.readouterr()
    assert "manual=2" in captured.out
    assert "2 round(s) need a manual decision" in captured.err


@pytest.mark.parametrize(
    ("title", "unsettled"),
    [
        # The protocol never gives CCPP or HS.
        ("CCPP round (2026)", ["CCPP"]),
        (
            "ET + HS pre-monsoon round (2026) — all animals",
            ["Enterotoxaemia (ET)", "Haemorrhagic Septicaemia (HS)"],
        ),
        # The protocol gives one priming dose; the round's dose is the booster.
        # (Live Goat Pox has no booster since health-07: its protocol dose is a
        # complete course the protocol settles.)
        ("FMD vaccination round (March 2026) — all animals", ["FMD"]),
    ],
    ids=["ccpp", "et-hs", "fmd"],
)
async def test_a_round_the_protocol_does_not_settle_is_left_for_a_manual_decision(
    client: httpx.AsyncClient, title: str, unsettled: list[str]
) -> None:
    """An exclusion is permanent, so the repair never claims the protocol
    covers a programme it does not complete: the arrivals stay members (the
    round can still dose them after release), and the round is reported."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = await make_animal(client, headers, tag="MANUAL-HERD")
    arrivals = await _batch_ids(client, headers, 2)
    mixed = await _legacy_round(farm_id, title, [herd["id"], *arrivals])
    quarantine_only = await _legacy_round(farm_id, title, arrivals)
    lines: list[str] = []

    totals = await script["repair"](
        get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=lines.append
    )

    assert (totals.rounds_scanned, totals.rounds_manual) == (2, 2)
    assert (totals.rounds_skipped, totals.rounds_with_exclusions, totals.animals_excluded) == (
        0,
        0,
        0,
    )
    reason = "; ".join(unsettled)
    # hfu-14: an open HEAD-era round that said "— all animals" gets the
    # "listed animals only" title.
    retitled = " title_updated=True" if "— all animals" in title else ""
    assert lines == [
        f"farm={farm_id} task={task_id} credited=0 departed_excluded=0 quarantine=manual "
        "quarantine_targets=2 quarantine_excluded=0 age_gate_excluded=0 completes=False"
        f'{retitled} not_settled_by_protocol="{reason}"'
        for task_id in (mixed, quarantine_only)
    ]
    for task_id in (mixed, quarantine_only):
        assert await _exclusions(task_id) == []
        task = await _task(task_id)
        assert task.status == "PENDING" and task.skip_reason is None


async def test_protocol_settles_only_programmes_it_gives_as_a_complete_course(
    client: httpx.AsyncClient,
) -> None:
    """Derived from the protocol and the templates' booster intervals (live
    Goat Pox has none since health-07)."""
    script = _load()
    async with get_sessionmaker()() as db:
        assert await script["protocol_settled_components"](db) == frozenset(
            {"PPR", "Goat Pox", "Deworming"}
        )


async def test_an_operators_deliberate_addition_is_never_excluded(
    client: httpx.AsyncClient,
) -> None:
    """An arrival the owner added by hand, with a reason, is a decision the
    repair does not reverse, even on a round the protocol settles."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = await make_animal(client, headers, tag="DELIBERATE-HERD")
    snapshotted, added = await _batch_ids(client, headers, 2, drenched=True)
    task_id = await _legacy_round(
        farm_id, "PPR annual vaccination round (2026) — all animals", [herd["id"], snapshotted]
    )
    response = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        # hfu-04: a batch animal still in quarantine needs the vet's order.
        json={
            "animal_ids": [added],
            "reason": "Vet asked to vaccinate this arrival now",
            "quarantine_acknowledged": True,
        },
    )
    assert response.status_code == 200, response.text

    totals = await script["repair"](
        get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=lambda _line: None
    )

    assert totals.animals_excluded == 1
    assert [row.animal_id for row in await _exclusions(task_id)] == [snapshotted]
    assert (await _task(task_id)).status == "PENDING"


def test_script_ships_in_the_image_the_migrate_service_runs() -> None:
    """The documented production path borrows the one-shot migrate service."""
    repo = Path(__file__).resolve().parents[2]
    dockerfile = (repo / "Dockerfile").read_text()
    assert (
        "COPY backend/scripts/repair_round_quarantine_targets.py "
        "./scripts/repair_round_quarantine_targets.py"
    ) in dockerfile
    assert (
        "!backend/scripts/repair_round_quarantine_targets.py"
        in (repo / ".dockerignore").read_text()
    )
