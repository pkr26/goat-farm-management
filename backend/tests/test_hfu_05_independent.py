"""hfu-05 independent verification: the repair of herd rounds opened before the fixes.

backend/scripts/repair_round_quarantine_targets.py settles every PENDING herd
round with a declared cohort in five passes (targets that left the herd,
recorded doses the round never credited, batch quarantine, kids below the
first-dose age, completion). These cases aim at what the implementer's own
file does not pin:

* rounds shaped exactly as HEAD's cadence declared them (title key, HEAD
  title text and args), one per seeded programme, over a released batch
  whose protocol was worked: each programme is credited by its own rule;
* a batch still in quarantine whose protocol PPR is already recorded is
  credited rather than excluded, and every target is settled by the FIRST
  pass that applies, with that pass's reason;
* a quarantine-only deworming round after a departure is skipped by the
  owner, and the dry-run writes nothing;
* the age gate reads the estimated birth date and stops on the exact
  first-dose day; it never touches a young-stock course round, whose kids
  are below the age on purpose;
* an under-age dose recorded before the upgrade is not credited (health-fu-05:
  no valid dose for the course); the age gate leaves the kid to the kids'
  course, which doses it at the first-dose age;
* partially dosed, culled and hand-excluded departures; farm scope and owner
  attribution per farm; closed rounds untouched; repeat runs on later days.

Rounds are declared the HEAD way (each listed animal a target, nothing
pre-credited) straight in the database; doses that predate the upgrade are
recorded before the round exists, so the upgraded code never credits them.
"""

import asyncio
import runpy
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update

from app.db import get_sessionmaker
from app.models import (
    Animal,
    Farm,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
    VaccineTemplate,
)
from app.services.health import template_names_for_task
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .quarantine_v2_legacy import seed_quarantine_drench
from .test_cadence import (
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    make_animal,
    round_target_ids,
    run_ensure,
    work_quarantine_protocol,
)
from .test_young_stock_course import FIRST_DOSE, make_kid, young_stock_rounds
from .type_helpers import Headers, json_int, json_object, json_objects

_SCRIPT = str(
    Path(__file__).resolve().parents[1] / "scripts" / "repair_round_quarantine_targets.py"
)

ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
DEPARTED = "Left the herd ({status}) before this repair (approved by the farm owner)"
# hfu-14: a HEAD round that said "— all animals" and stays open after the
# passes gets the title the fixed cadence gives it.
TITLE_UPDATED = " title_updated=True"

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def _load() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="hfu_05_independent_repair")


def _freeze(monkeypatch: pytest.MonkeyPatch, script: dict[str, Any], frozen: date) -> None:
    """Pin the farm business date the repair measures ages and credit by."""

    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    monkeypatch.setitem(script["repair"].__globals__, "today", frozen_today)


# HEAD's cadence (git show HEAD:backend/app/services/cadence.py): title key,
# English title and args exactly as it declared each herd round.
def _head_shape(programme: str, due: date) -> tuple[str, str, str, dict[str, Any]]:
    """(category, title_key, title, title_args) of a HEAD-declared round."""
    month = _MONTHS[due.month - 1]
    calendar_args: dict[str, Any] = {
        "month": month,
        "year": due.year,
        "due_date": due.isoformat(),
    }
    if programme == "PPR":
        return (
            "VACCINE",
            "ppr_vaccination_round",
            f"PPR annual vaccination round ({due.year}) — all animals",
            {"year": due.year, "due_date": due.isoformat()},
        )
    if programme == "FMD":
        return (
            "VACCINE",
            "fmd_vaccination_round",
            f"FMD vaccination round ({month} {due.year}) — all animals; "
            "close via a bucket/batch vaccine health event",
            calendar_args,
        )
    if programme == "ET+HS":
        return (
            "VACCINE",
            "et_hs_premonsoon_round",
            f"ET + HS pre-monsoon round ({due.year}) — all animals",
            calendar_args,
        )
    if programme == "Goat Pox":
        return ("VACCINE", "goat_pox_round", f"Goat Pox round ({due.year})", calendar_args)
    if programme == "CCPP":
        return ("VACCINE", "ccpp_round", f"CCPP round ({due.year})", calendar_args)
    assert programme == "Deworming"
    return (
        "DEWORMING",
        "deworming_round",
        f"Deworming round ({month} {due.year}) — adults; kids 1–6 months every 3 months",
        calendar_args,
    )


async def _head_round(
    farm_id: int,
    programme: str,
    animal_ids: list[int],
    *,
    due: date,
    status: str = "PENDING",
) -> int:
    """A round HEAD's cadence declared: every listed animal a target, nothing credited."""
    category, title_key, title, title_args = _head_shape(programme, due)
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            title_key=title_key,
            title_args=title_args,
            due_date=due,
            category=category,
            status=status,
            auto_generated=True,
            completed_at=utcnow() if status == "DONE" else None,
        )
        db.add(task)
        await db.flush()
        snapshot_at = utcnow()
        components = list(template_names_for_task(title, category))
        assert components, title
        db.add(
            HealthRound(
                farm_id=farm_id,
                task_id=task.id,
                snapshot_at=snapshot_at,
                required_components=components,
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


async def _purchase(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_day: date,
    *,
    count: int,
    avg_age_months: float = 10,
    sex: str = "F",
) -> tuple[int, list[int]]:
    """A real purchase batch (stub animals in QUARANTINE plus the protocol).

    ``sex``: herd-round-deferrals-and-spacing: a doe bought at 6 months or
    older may be in kid for 213 days, so the one deferral rule leaves her out
    of the day-30 goat pox; a test that needs every protocol dose given buys
    males."""
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": batch_day.isoformat(),
            "supplier": "Armoor shandy",
            "count": count,
            "avg_age_months": avg_age_months,
            "create_animals": True,
            "sex": sex,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    batch_id = json_int(json_object(resp.json())["id"])
    async with get_sessionmaker()() as db:
        animals = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
    assert len(animals) == count
    return batch_id, animals


async def _record_protocol_duty(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, batch_id: int, title_key: str
) -> list[int]:
    """Close one protocol vaccine/deworming duty the way the farm does (batch scope)."""
    (duty,) = [
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == title_key
    ]
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "task_id": duty.id,
            # herd-round-deferrals-and-spacing: reviewed on the day it is
            # recorded, as the writer judges the deferrals.
            "event_date": duty.due_date.isoformat(),
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": preview.json()["target_animal_ids"],
            "type": duty.category,
            "product_name": "Protocol dose",
            "task_id": duty.id,
            "date": duty.due_date.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    return [json_int(row["id"]) for row in json_objects(recorded.json())]


async def _dose(farm_id: int, animal_id: int, template_name: str, on: date) -> int:
    """A template-linked dose recorded outside any round (camp, off-round entry)."""
    kind = "DEWORMING" if template_name == "Deworming" else "VACCINE"
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == template_name))
        ).scalar_one()
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type=kind,
            disease_target=template_name,
            schedule_template_name=template.name,
            schedule_template_id=template.id,
        )
        db.add(event)
        await db.commit()
        return event.id


async def _cover(farm_id: int, task_id: int, animal_id: int, component: str, on: date) -> int:
    """A dose recorded through the round: coverage pointing at a real event."""
    event_id = await _dose(farm_id, animal_id, component, on)
    async with get_sessionmaker()() as db:
        db.add(
            HealthRoundCoverage(
                farm_id=farm_id,
                task_id=task_id,
                animal_id=animal_id,
                component=component,
                health_event_id=event_id,
            )
        )
        await db.commit()
    return event_id


async def _exclude_by_hand(
    farm_id: int, task_id: int, animal_id: int, reason: str, user_id: int
) -> None:
    async with get_sessionmaker()() as db:
        db.add(
            HealthRoundExclusion(
                farm_id=farm_id,
                task_id=task_id,
                animal_id=animal_id,
                reason=reason,
                recorded_by_id=user_id,
            )
        )
        await db.commit()


async def _set_status(animal_id: int, status: str) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == animal_id)
            .values(status=status, status_date=today() - timedelta(days=1))
        )
        await db.commit()


async def _owner_id(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm.owner_id


async def _coverage(task_id: int) -> list[tuple[int, str, int]]:
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(
                HealthRoundCoverage.animal_id,
                HealthRoundCoverage.component,
                HealthRoundCoverage.health_event_id,
            )
            .where(HealthRoundCoverage.task_id == task_id)
            .order_by(HealthRoundCoverage.animal_id, HealthRoundCoverage.component)
        )
        return [(int(a), str(c), int(e)) for a, c, e in rows.all()]


async def _exclusions(task_id: int) -> dict[int, tuple[str, int]]:
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(
                HealthRoundExclusion.animal_id,
                HealthRoundExclusion.reason,
                HealthRoundExclusion.recorded_by_id,
            ).where(HealthRoundExclusion.task_id == task_id)
        )
        return {int(a): (str(r), int(u)) for a, r, u in rows.all()}


async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def _evidence() -> tuple[int, int, list[tuple[int, str]]]:
    """Every coverage and exclusion row, and every task's status, database-wide."""
    async with get_sessionmaker()() as db:
        coverage = (
            await db.execute(select(func.count()).select_from(HealthRoundCoverage))
        ).scalar_one()
        exclusions = (
            await db.execute(select(func.count()).select_from(HealthRoundExclusion))
        ).scalar_one()
        statuses = (await db.execute(select(Task.id, Task.status).order_by(Task.id))).all()
        return int(coverage), int(exclusions), [(int(i), str(s)) for i, s in statuses]


def _line(
    farm_id: int,
    task_id: int,
    *,
    credited: int = 0,
    departed: int = 0,
    quarantine: str = "none",
    quarantine_targets: int = 0,
    quarantine_excluded: int = 0,
    age_gate: int = 0,
    completes: bool = False,
    suffix: str = "",
) -> str:
    return (
        f"farm={farm_id} task={task_id} credited={credited} departed_excluded={departed} "
        f"quarantine={quarantine} quarantine_targets={quarantine_targets} "
        f"quarantine_excluded={quarantine_excluded} age_gate_excluded={age_gate} "
        f"completes={completes}{suffix}"
    )


async def _run(
    script: dict[str, Any], farm_ids: list[int] | None, *, apply: bool
) -> tuple[Any, list[str]]:
    lines: list[str] = []
    emit: Callable[[str], None] = lines.append
    totals = await script["repair"](get_sessionmaker(), apply=apply, farm_ids=farm_ids, emit=emit)
    return totals, lines


# ---------------------------------------------------------------------------
# D1 over HEAD-shaped rounds of every seeded programme.
# ---------------------------------------------------------------------------
async def test_head_cadence_rounds_credit_a_released_batch_by_each_programmes_rule(
    client: httpx.AsyncClient,
) -> None:
    """HEAD's cadence declared each round on the batch's arrival day, listing
    the batch. The protocol was worked before the upgrade (day-4 deworming,
    day-10 PPR, day-20 ET+TT, day-30 Goat Pox, day-40 FMD) and the batch was
    released on day 45; today is day 50.

    health-07 (register H07-VALUES):

    * PPR and Goat Pox (day 30; no booster, a live vaccine) complete a
      course: credited, the rounds close;
    * FMD (day 40) is a lone dose whose booster date (dose + 28 days: day
      68) is still ahead: credited, it closes;
    * deworming has no repeat interval, so a round credits no earlier
      drench (register CAL-DEWORMING): the day-4 drench is not credited, and
      the round gets the current code's title, the worm check's
      (health-08-worm-checks re-baseline: HEAD's deworming title was current
      before it);
    * the day-20 ET dose's booster fell due on day 48, so the ET + HS round's
      ET dose is now the booster, and HS was never given: nothing credited;
    * CCPP was never given: nothing credited.

    quarantine-v2 round A, repair 1 re-baseline (S1, S9): PPR, Goat Pox and
    FMD dose 1 come on day 11 and the FMD booster on day 39, so FMD's course
    is complete; ET + TT on days 4 and 25 complete ET's, so the ET + HS round
    credits each arrival's ET by the day-25 booster and still asks HS (not
    complete); deworming and CCPP as before.
    """
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    batch_day = today() - timedelta(days=50)
    # herd-round-deferrals-and-spacing re-baseline: bucks, so every protocol
    # dose is given (a bought doe may be in kid: no day-30 goat pox).
    batch_id, arrivals = await _purchase(client, headers, batch_day, count=2, sex="M")
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    rounds = {
        programme: await _head_round(farm_id, programme, arrivals, due=batch_day)
        for programme in ("PPR", "Deworming", "Goat Pox", "FMD", "ET+HS", "CCPP")
    }
    before = await _evidence()

    dry, dry_lines = await _run(script, [farm_id], apply=False)
    assert await _evidence() == before

    applied, lines = await _run(script, [farm_id], apply=True)

    closing = ("PPR", "Goat Pox", "FMD")
    assert (
        lines
        == dry_lines
        == [
            _line(farm_id, rounds["PPR"], credited=2, completes=True),
            # Nothing credited (no worm check credits an earlier drench); its
            # HEAD-era deworming title becomes the worm check's.
            _line(farm_id, rounds["Deworming"], suffix=TITLE_UPDATED),
            _line(farm_id, rounds["Goat Pox"], credited=2, completes=True),
            _line(farm_id, rounds["FMD"], credited=2, completes=True),
            # ET credited by the day-25 booster, HS never given; its "— all
            # animals" title is replaced. CCPP's title is current.
            _line(farm_id, rounds["ET+HS"], credited=2, suffix=TITLE_UPDATED),
        ]
    ), lines
    assert (applied.coverage_credited, applied.rounds_completed) == (8, 3)
    assert (dry.coverage_credited, dry.rounds_completed) == (8, 3)
    protocol_key = {
        "PPR": "quarantine_ppr_vaccine",
        "Goat Pox": "quarantine_goat_pox_vaccine",
        # The course's booster is its latest dose.
        "FMD": "quarantine_fmd_booster",
    }
    for programme in closing:
        task_id = rounds[programme]
        coverage = await _coverage(task_id)
        assert [animal for animal, _c, _e in coverage] == arrivals
        # Each coverage row points at that arrival's own protocol dose.
        assert {event for _a, _c, event in coverage} == set(protocol[protocol_key[programme]])
        assert await _exclusions(task_id) == {}
        task = await _task(task_id)
        assert (task.status, task.completed_by_id) == ("DONE", owner_id)
    for programme in ("Deworming", "CCPP"):
        assert await _coverage(rounds[programme]) == []
        assert await _exclusions(rounds[programme]) == {}
        assert (await _task(rounds[programme])).status == "PENDING"
    et_hs_coverage = await _coverage(rounds["ET+HS"])
    assert {component for _a, component, _e in et_hs_coverage} == {ET}
    assert {event for _a, _c, event in et_hs_coverage} == set(protocol["quarantine_et_booster"])
    assert await _exclusions(rounds["ET+HS"]) == {}
    assert (await _task(rounds["ET+HS"])).status == "PENDING"
    # The worker's round panel agrees: ET + HS still asks HS of both.
    progress = await client.get(f"/api/health/rounds/{rounds['ET+HS']}", headers=headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["remaining_units"] == 2

    again, lines = await _run(script, [farm_id], apply=True)
    assert (lines, again.rounds_changed) == ([], 0)


async def test_quarantine_arrivals_with_their_protocol_ppr_are_credited_not_excluded(
    client: httpx.AsyncClient,
) -> None:
    """Day 20 of the quarantine: the day-11 PPR was recorded before the
    upgrade (after the day-4 drench: quarantine-v2 round A, repair 1
    re-baseline, S1, S2). The credit pass runs before the quarantine pass, so
    the arrivals are credited with their real dose (no permanent exclusion),
    and with the herd doe dosed through the round the PPR round closes."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_day = today() - timedelta(days=20)
    batch_id, arrivals = await _purchase(client, headers, batch_day, count=2)
    await seed_quarantine_drench(batch_id)
    ppr_events = await _record_protocol_duty(
        client, headers, farm_id, batch_id, "quarantine_ppr_vaccine"
    )
    doe = json_int((await make_animal(client, headers, "Q20-DOE"))["id"])
    task_id = await _head_round(farm_id, "PPR", [doe, *arrivals], due=batch_day)
    doe_dose = await _cover(farm_id, task_id, doe, "PPR", today() - timedelta(days=5))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=2, completes=True)]
    assert await _exclusions(task_id) == {}
    coverage = await _coverage(task_id)
    assert (doe, "PPR", doe_dose) in coverage
    assert {event for animal, _c, event in coverage if animal in arrivals} == set(ppr_events)
    assert (await _task(task_id)).status == "DONE"


# ---------------------------------------------------------------------------
# Pass order: each target is settled by the first pass that applies.
# ---------------------------------------------------------------------------
async def test_each_target_is_settled_by_the_first_pass_that_applies(
    client: httpx.AsyncClient,
) -> None:
    """One overdue HEAD PPR round lists: a doe dosed through the round, a kid
    that died (also below the age), a living one-month kid, a released batch
    with its protocol PPR, a batch two days into quarantine and a one-month
    kid bought in that batch's sister lot. Departed first, then credit, then
    quarantine (the purchased kid is a quarantine arrival before it is a kid),
    then the age gate; nothing is left, so the owner's repair closes it."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    released_batch, released = await _purchase(
        client, headers, today() - timedelta(days=50), count=2
    )
    await work_quarantine_protocol(client, headers, farm_id, released_batch)
    _q_batch, in_quarantine = await _purchase(client, headers, today() - timedelta(days=2), count=2)
    _k_batch, (bought_kid,) = await _purchase(
        client, headers, today() - timedelta(days=2), count=1, avg_age_months=1
    )
    doe = json_int((await make_animal(client, headers, "ORDER-DOE"))["id"])
    dead_kid = json_int(
        (await make_kid(client, headers, "ORDER-DEAD", sex="M", born=today() - timedelta(days=30)))[
            "id"
        ]
    )
    young_kid = json_int(
        (await make_kid(client, headers, "ORDER-KID", sex="F", born=today() - timedelta(days=30)))[
            "id"
        ]
    )
    task_id = await _head_round(
        farm_id,
        "PPR",
        [doe, dead_kid, young_kid, *released, *in_quarantine, bought_kid],
        due=today() - timedelta(days=2),
    )
    await _cover(farm_id, task_id, doe, "PPR", today() - timedelta(days=1))
    await _set_status(dead_kid, "DEAD")
    before = await _evidence()

    _dry, dry_lines = await _run(script, [farm_id], apply=False)
    assert await _evidence() == before
    totals, lines = await _run(script, [farm_id], apply=True)

    expected = _line(
        farm_id,
        task_id,
        credited=2,
        departed=1,
        quarantine="exclude",
        quarantine_targets=3,
        quarantine_excluded=3,
        age_gate=1,
        completes=True,
    )
    assert lines == dry_lines == [expected]
    exclusions = await _exclusions(task_id)
    assert exclusions == {
        dead_kid: (DEPARTED.format(status="dead"), owner_id),
        young_kid: (script["AGE_GATE_REASON"], owner_id),
        **dict.fromkeys(in_quarantine, (script["EXCLUSION_REASON"], owner_id)),
        bought_kid: (script["EXCLUSION_REASON"], owner_id),
    }
    assert sorted(animal for animal, _c, _e in await _coverage(task_id)) == sorted([doe, *released])
    task = await _task(task_id)
    assert (task.status, task.completed_by_id) == ("DONE", owner_id)
    assert (totals.departed_excluded, totals.animals_excluded, totals.age_gate_excluded) == (
        1,
        3,
        1,
    )


async def test_a_quarantine_only_deworming_round_is_skipped_after_a_departure(
    client: httpx.AsyncClient,
) -> None:
    """A HEAD deworming round listed a doe (since dead) and a batch on day 2
    of its quarantine, before the day-4 protocol deworming. Once the dead doe
    is excluded the whole open cohort is batch quarantine, so the owner's
    repair skips the round; the dry-run writes nothing, a re-run is silent."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    batch_day = today() - timedelta(days=2)
    _batch, arrivals = await _purchase(client, headers, batch_day, count=2)
    doe = json_int((await make_animal(client, headers, "SKIP-DOE"))["id"])
    task_id = await _head_round(farm_id, "Deworming", [doe, *arrivals], due=batch_day)
    await _set_status(doe, "DEAD")
    before = await _evidence()
    expected = _line(farm_id, task_id, departed=1, quarantine="skip", quarantine_targets=2)

    _dry, dry_lines = await _run(script, [farm_id], apply=False)
    assert dry_lines == [expected]
    assert await _evidence() == before

    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [expected]
    assert (totals.rounds_skipped, totals.departed_excluded) == (1, 1)
    assert await _exclusions(task_id) == {doe: (DEPARTED.format(status="dead"), owner_id)}
    task = await _task(task_id)
    assert (task.status, task.skipped_by_id, task.skip_reason) == (
        "SKIPPED",
        owner_id,
        script["SKIP_REASON"],
    )
    # hfu-14 R1: the dead doe was a member too, so not "every round member".
    assert task.skip_reason is not None
    assert task.skip_reason.startswith("Every remaining round member was in purchase-batch")
    again, lines = await _run(script, [farm_id], apply=True)
    assert (lines, again.rounds_scanned) == ([], 0)


# ---------------------------------------------------------------------------
# D2: the age gate's boundaries.
# ---------------------------------------------------------------------------
async def test_age_gate_reads_the_estimated_birth_date_and_its_exact_first_dose_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 2 Nov 2025: a kid born 2 Jul is exactly 4 months old (the Goat Pox
    and PPR first-dose age since health-07; its first dose is due today:
    kept); one born 3 Jul is a day short (excluded); an animal known only by
    an estimated birth date in September is excluded; an animal with no
    birth date at all has no age to check (kept).
    herd-vaccines-01-cadence re-baseline: the Goat Pox round's current title
    is the 15 December template's, so HEAD's Goat Pox round is retitled too
    (title_updated)."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    due_today = json_int(
        (await make_kid(client, headers, "AGE-DUE", sex="F", born=date(2025, 7, 2)))["id"]
    )
    day_short = json_int(
        (await make_kid(client, headers, "AGE-SHORT", sex="M", born=date(2025, 7, 3)))["id"]
    )
    estimated = json_int(
        (await make_animal(client, headers, "AGE-EST", estimated_dob="2025-09-01"))["id"]
    )
    undated = json_int((await make_animal(client, headers, "AGE-NONE"))["id"])
    listed = [due_today, day_short, estimated, undated]
    pox = await _head_round(farm_id, "Goat Pox", listed, due=date(2025, 11, 1))
    ppr = await _head_round(farm_id, "PPR", listed, due=date(2025, 11, 1))
    _freeze(monkeypatch, script, date(2025, 11, 2))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [
        _line(farm_id, pox, age_gate=2, suffix=TITLE_UPDATED),
        _line(farm_id, ppr, age_gate=2, suffix=TITLE_UPDATED),
    ]
    reason = script["AGE_GATE_REASON"]
    for task_id in (pox, ppr):
        assert await _exclusions(task_id) == {
            day_short: (reason, owner_id),
            estimated: (reason, owner_id),
        }
        assert (await _task(task_id)).status == "PENDING"


async def test_a_young_stock_course_round_is_never_age_gated(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """January 2026's 4-month kids' round lists kids that reach the age
    within its one-week lead, so on 2 Jan they are still below it on
    purpose. The repair must leave that round alone (it only settles a dead
    kid), and the post-fix whole-herd rounds the sweep declared too."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    await make_animal(client, headers, "YS-DOE")
    kid = json_int(
        (await make_kid(client, headers, "YS-KID", sex="F", born=date(2025, 9, 5)))["id"]
    )
    dying = json_int(
        (await make_kid(client, headers, "YS-DYING", sex="M", born=date(2025, 9, 4)))["id"]
    )
    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    (first,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ]
    assert {kid, dying} <= set(await round_target_ids(first.id))
    _freeze(monkeypatch, script, date(2026, 1, 2))
    before = await _evidence()

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == []
    assert await _evidence() == before

    await _set_status(dying, "DEAD")
    _totals, lines = await _run(script, [farm_id], apply=True)

    first_lines = [line for line in lines if f" task={first.id} " in line]
    assert first_lines == [_line(farm_id, first.id, departed=1)]
    assert set(await _exclusions(first.id)) == {dying}
    assert (await _task(first.id)).status == "PENDING"
    # Every line is a departure only: no round lost a living kid to the gate.
    assert all(" age_gate_excluded=0 " in line for line in lines), lines


async def test_an_under_age_dose_from_before_the_upgrade_is_left_to_the_course_which_redoses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 1 Oct 2025 had PPR at 19 days (off-round, before the
    upgrade). The dose is no valid primary dose (since health-07 the course
    counts PPR from 2026-01-25, 7 days before its 4 months), so the repair
    no longer credits it (health-fu-05 R8; before, today's window credited
    it): the age gate excludes the one-month-old kid instead, the round
    closes, and the February 4-month kids' round still lists the kid and
    asks it for PPR.

    dated-repeats-and-young-stock-guards re-baseline (H08-GAP): February is a
    worm-check month, so that round is given from the 10th and the sweep
    runs on 10 February."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    owner_id = await _owner_id(farm_id)
    doe = json_int((await make_animal(client, headers, "EARLY-DOE"))["id"])
    kid = json_int(
        (await make_kid(client, headers, "EARLY-KID", sex="F", born=date(2025, 10, 1)))["id"]
    )
    early = await _dose(farm_id, kid, "PPR", date(2025, 10, 20))
    task_id = await _head_round(farm_id, "PPR", [doe, kid], due=date(2025, 11, 1))
    await _cover(farm_id, task_id, doe, "PPR", date(2025, 11, 1))
    _freeze(monkeypatch, script, date(2025, 11, 2))

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, age_gate=1, completes=True)]
    assert [row for row in await _coverage(task_id) if row[2] == early] == []
    assert await _exclusions(task_id) == {kid: (script["AGE_GATE_REASON"], owner_id)}
    task = await _task(task_id)
    assert (task.status, task.completed_by_id) == ("DONE", owner_id)

    freeze_business_date(monkeypatch, date(2026, 2, 10))
    await run_ensure(farm_id)
    (first,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ]
    assert kid in await round_target_ids(first.id)
    assert [row for row in await _coverage(first.id) if row[0] == kid and row[1] == "PPR"] == []


# ---------------------------------------------------------------------------
# D3: departures.
# ---------------------------------------------------------------------------
async def test_departures_settle_partially_dosed_and_leave_hand_exclusions_alone(
    client: httpx.AsyncClient,
) -> None:
    """ET + HS round: a culled doe that had only ET through the round is
    excluded (its ET stays recorded); a doe sold and excluded by hand keeps
    that exclusion and its reason; a doe that had both doses before she was
    sold is not excluded (her doses count); the herd buck is fully dosed. The
    round closes."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    culled, sold, dosed_sold, buck = [
        json_int((await make_animal(client, headers, f"ETHS-{index}"))["id"]) for index in range(4)
    ]
    task_id = await _head_round(
        farm_id, "ET+HS", [culled, sold, dosed_sold, buck], due=today() - timedelta(days=3)
    )
    culled_et = await _cover(farm_id, task_id, culled, ET, today() - timedelta(days=3))
    for animal in (dosed_sold, buck):
        for component in (ET, HS):
            await _cover(farm_id, task_id, animal, component, today() - timedelta(days=3))
    await _exclude_by_hand(farm_id, task_id, sold, "Sold at the Nizamabad market", owner_id)
    await _set_status(culled, "CULLED")
    await _set_status(sold, "SOLD")
    await _set_status(dosed_sold, "SOLD")

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, departed=1, completes=True)]
    assert await _exclusions(task_id) == {
        culled: (DEPARTED.format(status="culled"), owner_id),
        sold: ("Sold at the Nizamabad market", owner_id),
    }
    assert (culled, ET, culled_et) in await _coverage(task_id)
    assert len(await _coverage(task_id)) == 5
    assert (await _task(task_id)).status == "DONE"


async def test_every_pass_keeps_to_the_named_farm_and_its_own_owner(
    client: httpx.AsyncClient,
) -> None:
    """Two farms, each with a HEAD PPR round over a dosed doe (dose recorded
    off-round), a dead doe and a newborn kid, plus a CLOSED HEAD round with
    the same animals. --farm-id repairs only the named farm; --all-farms then
    repairs the other, attributed to that farm's own owner. Closed rounds
    stay history."""
    script = _load()
    farms: list[tuple[int, int, int, int]] = []
    for name in ("alpha", "beta"):
        headers = await owner_with_farm(client, f"{name}@farm.in", f"{name.title()} Farm")
        farm_id = int(headers["X-Farm-Id"])
        dosed = json_int((await make_animal(client, headers, f"{name}-DOSED"))["id"])
        dead = json_int((await make_animal(client, headers, f"{name}-DEAD"))["id"])
        kid = json_int(
            (
                await make_kid(
                    client, headers, f"{name}-KID", sex="F", born=today() - timedelta(days=30)
                )
            )["id"]
        )
        await _dose(farm_id, dosed, "PPR", today() - timedelta(days=20))
        open_round = await _head_round(
            farm_id, "PPR", [dosed, dead, kid], due=today() - timedelta(days=25)
        )
        closed = await _head_round(
            farm_id, "Goat Pox", [dosed, dead, kid], due=today() - timedelta(days=25), status="DONE"
        )
        await _set_status(dead, "DEAD")
        farms.append((farm_id, open_round, closed, await _owner_id(farm_id)))
    (alpha, alpha_round, alpha_closed, alpha_owner), (beta, beta_round, beta_closed, beta_owner) = (
        farms
    )
    assert alpha_owner != beta_owner
    expected = {
        alpha: _line(alpha, alpha_round, credited=1, departed=1, age_gate=1, completes=True),
        beta: _line(beta, beta_round, credited=1, departed=1, age_gate=1, completes=True),
    }

    totals, lines = await _run(script, [alpha], apply=True)

    assert (lines, totals.rounds_scanned) == ([expected[alpha]], 1)
    assert await _coverage(beta_round) == []
    assert await _exclusions(beta_round) == {}
    assert (await _task(beta_round)).status == "PENDING"

    totals, lines = await _run(script, None, apply=True)

    assert (lines, totals.rounds_scanned) == ([expected[beta]], 1)
    for task_id, owner in ((alpha_round, alpha_owner), (beta_round, beta_owner)):
        assert {user for _reason, user in (await _exclusions(task_id)).values()} == {owner}
        task = await _task(task_id)
        assert (task.status, task.completed_by_id) == ("DONE", owner)
    for closed in (alpha_closed, beta_closed):
        assert await _coverage(closed) == []
        assert await _exclusions(closed) == {}


# ---------------------------------------------------------------------------
# Repeat runs on later days.
# ---------------------------------------------------------------------------
async def test_repeat_runs_on_later_days_record_nothing_new(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner runs the repair on 2 Nov, again in mid-December and again in
    mid-January when the kid is past three months: the later runs find
    nothing to settle and never re-exclude or re-credit.
    herd-vaccines-01-cadence re-baseline: the first run also gives HEAD's
    Goat Pox round its current (15 December template's) title; the later
    runs find it current."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adult = json_int((await make_animal(client, headers, "REPEAT-ADULT"))["id"])
    kid = json_int(
        (await make_kid(client, headers, "REPEAT-KID", sex="M", born=date(2025, 10, 1)))["id"]
    )
    pox = await _head_round(farm_id, "Goat Pox", [adult, kid], due=date(2025, 11, 1))
    _freeze(monkeypatch, script, date(2025, 11, 2))
    _totals, lines = await _run(script, [farm_id], apply=True)
    assert lines == [_line(farm_id, pox, age_gate=1, suffix=TITLE_UPDATED)]
    settled = await _evidence()

    for later in (date(2025, 12, 15), date(2026, 1, 15)):
        _freeze(monkeypatch, script, later)
        for apply in (False, True):
            totals, lines = await _run(script, [farm_id], apply=apply)
            assert (lines, totals.rounds_changed) == ([], 0)
        assert await _evidence() == settled
    assert set(await _exclusions(pox)) == {kid}
    assert (await _task(pox)).status == "PENDING"


# ---------------------------------------------------------------------------
# Booster boundary, quarantine ET, the due-date fence and deciding again.
# ---------------------------------------------------------------------------
async def test_a_lone_fmd_dose_is_credited_up_to_the_day_before_its_booster_date(
    client: httpx.AsyncClient,
) -> None:
    """FMD's booster falls 28 days after a lone first dose (health-07). A
    doe dosed 27 days ago owes nothing before tomorrow (credited); one dosed
    28 days ago is due her booster today, so the round's FMD dose is that
    booster (still asked)."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    ahead, due_today = [
        json_int((await make_animal(client, headers, f"FMD-{index}"))["id"]) for index in range(2)
    ]
    ahead_dose = await _dose(farm_id, ahead, "FMD", today() - timedelta(days=27))
    await _dose(farm_id, due_today, "FMD", today() - timedelta(days=28))
    task_id = await _head_round(
        farm_id, "FMD", [ahead, due_today], due=today() - timedelta(days=30)
    )

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE_UPDATED)]
    assert await _coverage(task_id) == [(ahead, "FMD", ahead_dose)]
    assert (await _task(task_id)).status == "PENDING"


async def test_quarantine_arrivals_et_dose_is_credited_and_the_hs_round_stays_manual(
    client: httpx.AsyncClient,
) -> None:
    """Day 30 of the quarantine: the day-4 ET + TT dose 1's booster date (day
    32) is still ahead, so the ET half of the HEAD ET + HS round is credited.
    HS, which the protocol never gives, keeps the arrivals listed: the round
    is left to the owner (manual), with no exclusion. quarantine-v2 round A,
    repair 1 re-baseline (S1): v1's day-20 ET + Tetanus dose."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_day = today() - timedelta(days=30)
    batch_id, arrivals = await _purchase(client, headers, batch_day, count=2)
    et_events = await _record_protocol_duty(
        client, headers, farm_id, batch_id, "quarantine_et_dose1"
    )
    task_id = await _head_round(farm_id, "ET+HS", arrivals, due=batch_day)

    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [
        _line(
            farm_id,
            task_id,
            credited=2,
            quarantine="manual",
            quarantine_targets=2,
            suffix=f'{TITLE_UPDATED} not_settled_by_protocol="{ET}; {HS}"',
        )
    ]
    assert totals.rounds_manual == 1
    assert {(component, event) for _a, component, event in await _coverage(task_id)} == {
        (ET, event) for event in et_events
    }
    assert await _exclusions(task_id) == {}
    assert (await _task(task_id)).status == "PENDING"


async def test_a_round_not_due_yet_is_repaired_on_its_due_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A HEAD Goat Pox round due 10 Nov lists a newborn and an adult. Run on
    2 Nov, the repair reports what it would do and writes nothing; run again
    on the due date (as docs/deployment.md tells the owner), it excludes the
    kid. (herd-vaccines-01-cadence re-baseline: each report also names the
    Goat Pox round's new title, the 15 December template's.)"""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    adult = json_int((await make_animal(client, headers, "LATER-ADULT"))["id"])
    kid = json_int(
        (await make_kid(client, headers, "LATER-KID", sex="F", born=date(2025, 10, 1)))["id"]
    )
    pox = await _head_round(farm_id, "Goat Pox", [adult, kid], due=date(2025, 11, 10))
    _freeze(monkeypatch, script, date(2025, 11, 2))
    before = await _evidence()

    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, pox, age_gate=1, suffix=TITLE_UPDATED + " not_due=True")]
    assert (totals.rounds_not_due, totals.rounds_changed, totals.age_gate_excluded) == (1, 0, 0)
    assert await _evidence() == before

    _freeze(monkeypatch, script, date(2025, 11, 10))
    totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, pox, age_gate=1, suffix=TITLE_UPDATED)]
    assert await _exclusions(pox) == {kid: (script["AGE_GATE_REASON"], owner_id)}


async def test_apply_decides_again_after_a_dose_recorded_since_the_dry_run(
    client: httpx.AsyncClient,
) -> None:
    """The dry-run sees one off-round dose to credit and one doe still owing
    PPR. The crew then doses that doe through the health form (per animal),
    which credits the open HEAD round itself; --apply then credits the other
    dose and closes the round, rather than replaying the dry-run's plan."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    camp, owing = [
        json_int((await make_animal(client, headers, f"AGAIN-{index}"))["id"]) for index in range(2)
    ]
    camp_dose = await _dose(farm_id, camp, "PPR", today() - timedelta(days=20))
    task_id = await _head_round(farm_id, "PPR", [camp, owing], due=today() - timedelta(days=25))

    _dry, lines = await _run(script, [farm_id], apply=False)
    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE_UPDATED)]

    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": owing,
            "type": "VACCINE",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "date": today().isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    (owing_event,) = [json_int(row["id"]) for row in json_objects(recorded.json())]
    assert await _coverage(task_id) == [(owing, "PPR", owing_event)]

    _totals, lines = await _run(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, completes=True)]
    assert sorted(await _coverage(task_id)) == sorted(
        [(camp, "PPR", camp_dose), (owing, "PPR", owing_event)]
    )
    task = await _task(task_id)
    assert (task.status, task.completed_by_id) == ("DONE", owner_id)


async def test_two_concurrent_applies_record_each_change_once(
    client: httpx.AsyncClient,
) -> None:
    """Two operators start --apply at the same moment. The farm queue mutex
    serializes them per round and the second decides again under the locks:
    every credit, exclusion and completion is recorded once, and between them
    the two runs report each change once."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    camp, owing, dead = [
        json_int((await make_animal(client, headers, f"RACE-{index}"))["id"]) for index in range(3)
    ]
    kid = json_int(
        (await make_kid(client, headers, "RACE-KID", sex="F", born=today() - timedelta(days=40)))[
            "id"
        ]
    )
    await _dose(farm_id, camp, "PPR", today() - timedelta(days=20))
    await _dose(farm_id, camp, "Goat Pox", today() - timedelta(days=20))
    ppr = await _head_round(farm_id, "PPR", [camp, dead, kid], due=today() - timedelta(days=25))
    pox = await _head_round(
        farm_id, "Goat Pox", [camp, owing, dead, kid], due=today() - timedelta(days=25)
    )
    await _set_status(dead, "DEAD")

    first: list[str] = []
    second: list[str] = []
    results = await asyncio.gather(
        script["repair"](get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=first.append),
        script["repair"](get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=second.append),
    )

    assert sorted([*first, *second]) == sorted(
        [
            _line(farm_id, ppr, credited=1, departed=1, age_gate=1, completes=True),
            # The camp's lone Goat Pox dose: its booster is 5 days ahead.
            # herd-vaccines-01-cadence: and the round's new title, once.
            _line(farm_id, pox, credited=1, departed=1, age_gate=1, suffix=TITLE_UPDATED),
        ]
    )
    assert sum(result.departed_excluded for result in results) == 2
    assert set(await _exclusions(ppr)) == {dead, kid}
    assert set(await _exclusions(pox)) == {dead, kid}
    assert [animal for animal, _c, _e in await _coverage(ppr)] == [camp]
    assert [animal for animal, _c, _e in await _coverage(pox)] == [camp]
    assert (await _task(ppr)).status == "DONE"
    assert (await _task(pox)).status == "PENDING"
