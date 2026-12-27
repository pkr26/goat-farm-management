"""hfu-05: the owner-consented repair of herd rounds opened before the fixes.

backend/scripts/repair_round_quarantine_targets.py settles every PENDING herd
round that has a declared cohort, in five passes: targets that left the herd,
recorded doses the round never credited, batch quarantine (health-02, as
before), kids below the first-dose age (health-03), and completion. A round
declared before health-02 and health-03 snapshotted every ACTIVE animal and
credited nothing, and ensure_round_snapshot returns such a round unchanged, so
the fixes never reach it:

* D1: a batch released after its protocol PPR dose is asked for a second live
  PPR dose by a round declared on its arrival day;
* D2: kids aged 0-3 months stay listed for a live FMD, PPR or Goat Pox dose
  (ET + HS: 4 months) that the kids' course then repeats at the first-dose age;
* D3: a target that died or was sold keeps the round open forever.

Rounds here are declared the HEAD way (every listed animal a target, nothing
pre-credited) straight in the database; doses that predate the upgrade are
recorded before the round exists, so the upgraded code never credits them.
"""

import runpy
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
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
)
from app.services.health import template_names_for_task
from app.services.health_rounds import ensure_round_snapshot
from app.utils import today, utcnow

from .conftest import owner_with_farm
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    make_animal,
    purchase_batch,
    round_target_ids,
    run_ensure,
    work_quarantine_protocol,
)
from .test_young_stock_course import FIRST_DOSE, make_kid, seed_dose, young_stock_rounds
from .type_helpers import json_int

_SCRIPT = str(
    Path(__file__).resolve().parents[1] / "scripts" / "repair_round_quarantine_targets.py"
)

PPR_ROUND = "PPR annual vaccination round ({year}) — all animals"
GOAT_POX_ROUND = "Goat Pox round ({year})"
FMD_ROUND = "FMD vaccination round (September {year}) — all animals"
# hfu-14: the repair gives a round it leaves open the title the fixed code
# gives it, so a HEAD-era round still open after its passes reports this.
TITLE_UPDATED = " title_updated=True"
# What the repair names a month-less PPR round: its frozen
# ANNIVERSARY_PPR_TITLE (herd-vaccines-01-cadence deleted the cadence's
# anniversary round and its _PPR_TITLE_TEMPLATE).
POST_FIX_PPR_ROUND = (
    "PPR annual vaccination round ({year}) — listed animals only "
    "(young kids get it in the kids' rounds)"
)


def _load() -> dict[str, Any]:
    return runpy.run_path(_SCRIPT, run_name="repair_prefix_herd_rounds_test")


def _freeze_repair_day(
    monkeypatch: pytest.MonkeyPatch, script: dict[str, Any], frozen: date
) -> None:
    """Pin the farm business date the repair measures ages and credit by."""

    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    monkeypatch.setitem(script["repair"].__globals__, "today", frozen_today)


async def _head_round(
    farm_id: int,
    title: str,
    animal_ids: list[int],
    *,
    due: date,
    added_by_hand: dict[int, int] | None = None,
    category: str = "VACCINE",
) -> int:
    """A round declared the pre-health-02 way: each listed animal a target,
    nothing pre-credited. ``added_by_hand`` maps animal id -> the user who
    added it with a reason."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=due,
            category=category,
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
                required_components=list(template_names_for_task(title, category)),
            )
        )
        await db.flush()
        for animal_id in animal_ids:
            added_by = (added_by_hand or {}).get(animal_id)
            db.add(
                HealthRoundTarget(
                    task_id=task.id,
                    animal_id=animal_id,
                    farm_id=farm_id,
                    added_at=snapshot_at,
                    added_by_id=added_by,
                    inclusion_reason="Vet asked to dose this animal now" if added_by else None,
                )
            )
        await db.commit()
        return task.id


async def _post_fix_round(farm_id: int, title: str, snapshot_day: date) -> int:
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=snapshot_day,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=snapshot_day)
        await db.commit()
        return task.id


async def _batch_animals(batch_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )


async def _set_status(animal_id: int, status: str) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == animal_id)
            .values(status=status, status_date=today() - timedelta(days=1))
        )
        await db.commit()


async def _cover(farm_id: int, task_id: int, animal_id: int, component: str, on: date) -> int:
    """A dose recorded through the round (coverage pointing at a real event)."""
    event_id = await seed_dose(farm_id, animal_id, component, on)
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


async def _exclusions(task_id: int) -> list[tuple[int, str, int]]:
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(
                HealthRoundExclusion.animal_id,
                HealthRoundExclusion.reason,
                HealthRoundExclusion.recorded_by_id,
            )
            .where(HealthRoundExclusion.task_id == task_id)
            .order_by(HealthRoundExclusion.animal_id)
        )
        return [(int(a), str(r), int(u)) for a, r, u in rows.all()]


async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def _owner_id(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    del client
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, int(headers["X-Farm-Id"]))
        assert farm is not None
        return farm.owner_id


async def _evidence_rows() -> tuple[int, int, int]:
    """Every coverage, exclusion and pending/terminal task row in the database."""
    async with get_sessionmaker()() as db:
        coverage = (
            await db.execute(select(func.count()).select_from(HealthRoundCoverage))
        ).scalar_one()
        exclusions = (
            await db.execute(select(func.count()).select_from(HealthRoundExclusion))
        ).scalar_one()
        pending = (
            await db.execute(select(func.count()).select_from(Task).where(Task.status == "PENDING"))
        ).scalar_one()
        return int(coverage), int(exclusions), int(pending)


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


async def _run(script: dict[str, Any], farm_id: int, *, apply: bool) -> tuple[Any, list[str]]:
    lines: list[str] = []
    emit: Callable[[str], None] = lines.append
    totals = await script["repair"](get_sessionmaker(), apply=apply, farm_ids=[farm_id], emit=emit)
    return totals, lines


# ---------------------------------------------------------------------------
# D1: released arrivals are credited with their protocol PPR dose.
# ---------------------------------------------------------------------------
async def test_released_arrivals_protocol_ppr_is_credited_and_closes_the_round(
    client: httpx.AsyncClient,
) -> None:
    """A HEAD-era PPR round snapshotted the batch on its arrival day. The
    day-10 PPR was recorded before the upgrade (nothing credited it) and the
    batch was released on day 45. The quarantine pass alone is silent for a
    released batch, so the overdue round asked for 3 second live PPR doses."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_day = today() - timedelta(days=50)
    batch_id = await purchase_batch(client, headers, batch_day, count=3)
    arrivals = await _batch_animals(batch_id)
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    ppr_events = protocol["quarantine_ppr_vaccine"]
    async with get_sessionmaker()() as db:
        released = (
            await db.execute(select(Animal.current_bucket).where(Animal.id.in_(arrivals)))
        ).scalars()
        assert set(released) == {"FOUNDATION"}
        rows = await db.execute(
            select(HealthEvent.id, HealthEvent.animal_id).where(HealthEvent.id.in_(ppr_events))
        )
        event_animal: dict[int, int | None] = {
            int(event_id): animal_id for event_id, animal_id in rows.all()
        }
    assert sorted(animal for animal in event_animal.values() if animal) == arrivals
    task_id = await _head_round(
        farm_id, PPR_ROUND.format(year=batch_day.year), arrivals, due=batch_day
    )
    before = await _evidence_rows()

    dry, lines = await _run(script, farm_id, apply=False)

    assert lines == [_line(farm_id, task_id, credited=3, completes=True)]
    assert (dry.coverage_credited, dry.rounds_completed, dry.rounds_changed) == (3, 1, 1)
    assert await _evidence_rows() == before
    assert (await _task(task_id)).status == "PENDING"

    applied, lines = await _run(script, farm_id, apply=True)

    assert lines == [_line(farm_id, task_id, credited=3, completes=True)]
    assert applied.coverage_credited == 3
    coverage = await _coverage(task_id)
    assert [(animal, component) for animal, component, _event in coverage] == [
        (animal, "PPR") for animal in arrivals
    ]
    # Each arrival is credited with its own protocol PPR event.
    assert {event: animal for animal, _component, event in coverage} == event_animal
    assert await _exclusions(task_id) == []
    task = await _task(task_id)
    assert task.status == "DONE"
    assert task.completed_by_id == await _owner_id(client, headers)

    # Idempotent: nothing is left to settle.
    again, lines = await _run(script, farm_id, apply=True)
    assert lines == []
    assert (again.rounds_scanned, again.rounds_changed) == (0, 0)


async def test_credit_leaves_the_rest_of_the_herd_asked(client: httpx.AsyncClient) -> None:
    """Crediting is additive: the established doe with no recorded dose is
    still asked, so the round stays open."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_day = today() - timedelta(days=50)
    batch_id = await purchase_batch(client, headers, batch_day, count=2)
    arrivals = await _batch_animals(batch_id)
    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    herd = json_int((await make_animal(client, headers, "CREDIT-HERD"))["id"])
    task_id = await _head_round(
        farm_id, PPR_ROUND.format(year=batch_day.year), [herd, *arrivals], due=batch_day
    )

    _totals, lines = await _run(script, farm_id, apply=True)

    assert lines == [_line(farm_id, task_id, credited=2, suffix=TITLE_UPDATED)]
    assert [animal for animal, _c, _e in await _coverage(task_id)] == arrivals
    assert (await _task(task_id)).status == "PENDING"
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["remaining_units"] == 1


# ---------------------------------------------------------------------------
# D2: kids below the first-dose age leave the herd round for their course.
# ---------------------------------------------------------------------------
async def test_newborns_leave_the_herd_round_and_the_kids_course_doses_them(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The November Goat Pox round declared on 1 Nov listed a kid born on
    1 Oct. Dosing it from that list gives a live dose at one month, and the
    course doses the kid again at 4 months (the early dose is no valid
    primary dose). The repair excludes only the kid; a round whose remaining
    target is a newborn closes; the kid's 4-month round still asks for it."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    owner_id = await _owner_id(client, headers)
    adult = json_int((await make_animal(client, headers, "POX-ADULT"))["id"])
    kid = json_int(
        (await make_kid(client, headers, "POX-KID", sex="F", born=date(2025, 10, 1)))["id"]
    )
    pox = await _head_round(
        farm_id, GOAT_POX_ROUND.format(year=2025), [adult, kid], due=date(2025, 11, 1)
    )
    # The adult's PPR (no booster) on 1 Sep is recent: credited; the kid is
    # left, and is the round's only remaining target.
    ppr_dose = await seed_dose(farm_id, adult, "PPR", date(2025, 9, 1))
    ppr = await _head_round(
        farm_id, PPR_ROUND.format(year=2025), [adult, kid], due=date(2025, 11, 1)
    )
    _freeze_repair_day(monkeypatch, script, date(2025, 11, 2))
    before = await _evidence_rows()

    _dry, dry_lines = await _run(script, farm_id, apply=False)
    assert await _evidence_rows() == before

    totals, lines = await _run(script, farm_id, apply=True)

    assert (
        lines
        == dry_lines
        == [
            _line(farm_id, pox, age_gate=1),
            _line(farm_id, ppr, credited=1, age_gate=1, completes=True),
        ]
    )
    assert totals.age_gate_excluded == 2
    reason = script["AGE_GATE_REASON"]
    assert await _exclusions(pox) == [(kid, reason, owner_id)]
    assert (await _task(pox)).status == "PENDING"  # the adult still needs Goat Pox
    assert await _exclusions(ppr) == [(kid, reason, owner_id)]
    assert await _coverage(ppr) == [(adult, "PPR", ppr_dose)]
    ppr_task = await _task(ppr)
    assert (ppr_task.status, ppr_task.completed_by_id) == ("DONE", owner_id)

    # The kid reaches 4 months on 1 Feb 2026 (health-07): its first-dose
    # round lists it and asks for every 4-month dose, Goat Pox and PPR
    # included. dated-repeats-and-young-stock-guards re-baseline (register
    # Q6, H08-GAP: February is a worm-check month, so the kids' round holding
    # FMD, PPR and Goat Pox is issued from the 10th, a week after the kid
    # pens' drench).
    freeze_business_date(monkeypatch, date(2026, 2, 10))
    await run_ensure(farm_id)
    (first,) = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ]
    assert kid in await round_target_ids(first.id)
    assert [row for row in await _coverage(first.id) if row[0] == kid] == []

    # A second --apply finds nothing left to settle.
    _again, lines = await _run(script, farm_id, apply=True)
    assert lines == []


async def test_age_gate_spares_deworming_and_kids_already_dosed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Since health-07 every round is gated by its programmes' first-dose
    ages (register Q5): the repair's age gate excludes the one-month kid
    from the CCPP round (CCPP's placeholder 3 months). The deworming round
    keeps every age here (the repair's age gate settles vaccine rounds only).
    A kid that already holds the round's dose keeps its recorded evidence."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(client, headers)
    kid = json_int(
        (await make_kid(client, headers, "CCPP-KID", sex="M", born=date(2025, 10, 1)))["id"]
    )
    dosed = json_int(
        (await make_kid(client, headers, "DOSED-KID", sex="M", born=date(2025, 10, 1)))["id"]
    )
    adult = json_int((await make_animal(client, headers, "CCPP-ADULT"))["id"])
    ccpp = await _head_round(farm_id, "CCPP round (2026)", [adult, kid], due=date(2025, 11, 1))
    deworm = await _head_round(
        farm_id,
        "Deworming round (November 2025) — adults; kids 1–6 months every 3 months",
        [adult, kid],
        due=date(2025, 11, 1),
        category="DEWORMING",
    )
    pox = await _head_round(
        farm_id, GOAT_POX_ROUND.format(year=2025), [adult, dosed], due=date(2025, 11, 1)
    )
    event_id = await _cover(farm_id, pox, dosed, "Goat Pox", date(2025, 11, 1))
    _freeze_repair_day(monkeypatch, script, date(2025, 11, 2))

    _totals, lines = await _run(script, farm_id, apply=True)

    assert lines == [_line(farm_id, ccpp, age_gate=1)]
    assert await _exclusions(ccpp) == [(kid, script["AGE_GATE_REASON"], owner_id)]
    for task_id in (deworm, pox):
        assert await _exclusions(task_id) == []
    assert await _coverage(pox) == [(dosed, "Goat Pox", event_id)]


async def test_et_hs_round_gates_at_four_months(client: httpx.AsyncClient) -> None:
    """ET + HS is gated at the oldest first-dose age of its programmes, HS's
    4 months since health-07 (ET's is 2), as the fixed snapshot is: a kid of
    three and a half months leaves it (its ET comes from the kids' rounds)."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(client, headers)
    adult = json_int((await make_animal(client, headers, "ETHS-ADULT"))["id"])
    kid = json_int(
        (await make_kid(client, headers, "ETHS-KID", sex="F", born=today() - timedelta(days=105)))[
            "id"
        ]
    )
    grower = json_int(
        (
            await make_kid(
                client, headers, "ETHS-GROWER", sex="F", born=today() - timedelta(days=130)
            )
        )["id"]
    )
    task_id = await _head_round(
        farm_id,
        "ET + HS pre-monsoon round (2026) — all animals",
        [adult, kid, grower],
        due=today(),
    )

    _totals, lines = await _run(script, farm_id, apply=True)

    assert lines == [_line(farm_id, task_id, age_gate=1, suffix=TITLE_UPDATED)]
    # hfu-14 R2: the kids' rounds give the course doses (ET), not HS.
    reason = (
        "Below the first-dose age: the kids' vaccination rounds give the course doses "
        "(health-03 repair, approved by the farm owner)"
    )
    assert script["AGE_GATE_REASON"] == reason
    assert await _exclusions(task_id) == [(kid, reason, owner_id)]


@pytest.mark.parametrize(
    ("days_since_arrival", "booster_ahead"),
    [(50, True), (70, False)],
    ids=["booster-still-ahead", "booster-due"],
)
async def test_a_lone_protocol_fmd_dose_counts_only_until_its_booster_date(
    client: httpx.AsyncClient, days_since_arrival: int, booster_ahead: bool
) -> None:
    """The day-40 protocol FMD dose primes the course; its booster falls due
    28 days later. Released on day 45, the arrivals owe nothing before that
    date: a round dose now would be a premature second dose. From that date
    the round's FMD dose is their booster, so the round keeps asking."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    arrival_day = today() - timedelta(days=days_since_arrival)
    batch_id = await purchase_batch(client, headers, arrival_day, count=2)
    arrivals = await _batch_animals(batch_id)
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    task_id = await _head_round(
        farm_id, FMD_ROUND.format(year=arrival_day.year), arrivals, due=arrival_day
    )

    _totals, lines = await _run(script, farm_id, apply=True)

    if booster_ahead:
        assert lines == [_line(farm_id, task_id, credited=2, completes=True)]
        assert {event for _a, _c, event in await _coverage(task_id)} == set(
            protocol["quarantine_fmd_vaccine"]
        )
        assert (await _task(task_id)).status == "DONE"
    else:
        # Only the title changes: the lone dose is not credited.
        assert lines == [_line(farm_id, task_id, suffix=TITLE_UPDATED)]
        assert await _coverage(task_id) == []
        assert (await _task(task_id)).status == "PENDING"


# ---------------------------------------------------------------------------
# D3: targets that left the herd no longer hold the round open.
# ---------------------------------------------------------------------------
async def test_departed_targets_are_excluded_and_the_round_closes(
    client: httpx.AsyncClient,
) -> None:
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(client, headers)
    ids = [
        json_int((await make_animal(client, headers, f"LEFT-{index}"))["id"]) for index in range(5)
    ]
    dosed, died, sold, dosed_then_died, still_here = ids
    # PPR: the only target without a dose died -> the round closes.
    ppr = await _head_round(farm_id, PPR_ROUND.format(year=2026), [dosed, died], due=today())
    dose = await _cover(farm_id, ppr, dosed, "PPR", today())
    # FMD: a sold target is excluded; a target dosed through the round before
    # it died keeps its recorded dose; the herd doe still needs FMD.
    fmd = await _head_round(
        farm_id, FMD_ROUND.format(year=2026), [sold, dosed_then_died, still_here], due=today()
    )
    fmd_dose = await _cover(farm_id, fmd, dosed_then_died, "FMD", today())
    await _set_status(died, "DEAD")
    await _set_status(sold, "SOLD")
    await _set_status(dosed_then_died, "DEAD")
    before = await _evidence_rows()

    _dry, dry_lines = await _run(script, farm_id, apply=False)
    assert await _evidence_rows() == before

    totals, lines = await _run(script, farm_id, apply=True)

    assert (
        lines
        == dry_lines
        == [
            _line(farm_id, ppr, departed=1, completes=True),
            _line(farm_id, fmd, departed=1, suffix=TITLE_UPDATED),
        ]
    )
    assert totals.departed_excluded == 2
    assert await _exclusions(ppr) == [
        (died, "Left the herd (dead) before this repair (approved by the farm owner)", owner_id)
    ]
    assert await _coverage(ppr) == [(dosed, "PPR", dose)]
    ppr_task = await _task(ppr)
    assert (ppr_task.status, ppr_task.completed_by_id) == ("DONE", owner_id)
    assert await _exclusions(fmd) == [
        (sold, "Left the herd (sold) before this repair (approved by the farm owner)", owner_id)
    ]
    assert await _coverage(fmd) == [(dosed_then_died, "FMD", fmd_dose)]
    assert (await _task(fmd)).status == "PENDING"

    _again, lines = await _run(script, farm_id, apply=True)
    assert lines == []


# ---------------------------------------------------------------------------
# An operator's deliberate addition is never changed.
# ---------------------------------------------------------------------------
async def test_targets_added_by_hand_are_never_excluded(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid the vet asked to dose early and an animal added by hand that has
    since died keep their attributed additions; the round reports the
    departed one so the owner can decide by hand."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(client, headers)
    adult = json_int((await make_animal(client, headers, "HAND-ADULT"))["id"])
    departed = json_int((await make_animal(client, headers, "HAND-LEFT"))["id"])
    kid = json_int(
        (await make_kid(client, headers, "HAND-KID", sex="F", born=date(2025, 10, 1)))["id"]
    )
    pox = await _head_round(
        farm_id,
        GOAT_POX_ROUND.format(year=2025),
        [adult, departed, kid],
        due=date(2025, 11, 1),
        added_by_hand={departed: owner_id, kid: owner_id},
    )
    await _set_status(departed, "SOLD")
    _freeze_repair_day(monkeypatch, script, date(2025, 11, 2))

    totals, lines = await _run(script, farm_id, apply=True)

    assert lines == [_line(farm_id, pox, suffix=" departed_added_by_hand=1")]
    assert totals.rounds_changed == 0
    assert await _exclusions(pox) == []
    assert (await _task(pox)).status == "PENDING"


# ---------------------------------------------------------------------------
# Rounds declared by the fixed code, and rounds not due yet.
# ---------------------------------------------------------------------------
async def test_a_round_declared_after_the_fix_is_left_alone(
    client: httpx.AsyncClient,
) -> None:
    """The fixed snapshot already leaves out batch quarantine and kids below
    the first-dose age and credits recent doses: nothing is left to repair."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adult = json_int((await make_animal(client, headers, "POST-ADULT"))["id"])
    dosed = json_int((await make_animal(client, headers, "POST-DOSED"))["id"])
    await seed_dose(farm_id, dosed, "PPR", today() - timedelta(days=30))
    await make_kid(client, headers, "POST-KID", sex="F", born=today() - timedelta(days=30))
    await purchase_batch(client, headers, today() - timedelta(days=5), count=2)
    ppr = await _post_fix_round(farm_id, POST_FIX_PPR_ROUND.format(year=today().year), today())
    pox = await _post_fix_round(farm_id, GOAT_POX_ROUND.format(year=today().year), today())
    assert await round_target_ids(ppr) == [adult, dosed]
    assert await round_target_ids(pox) == [adult, dosed]
    before = await _evidence_rows()

    dry, lines = await _run(script, farm_id, apply=False)
    assert (lines, dry.rounds_scanned, dry.rounds_changed) == ([], 2, 0)
    applied, lines = await _run(script, farm_id, apply=True)
    assert (lines, applied.rounds_changed) == ([], 0)
    assert await _evidence_rows() == before


async def test_a_round_not_due_yet_is_reported_and_left_unchanged(
    client: httpx.AsyncClient,
) -> None:
    """The API's due-date fence: a round due later cannot be worked yet, so
    the repair records nothing and says what it would do today."""
    script = _load()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    dosed = json_int((await make_animal(client, headers, "LATER-DOSED"))["id"])
    died = json_int((await make_animal(client, headers, "LATER-DIED"))["id"])
    await seed_dose(farm_id, dosed, "PPR", today() - timedelta(days=30))
    later = await _head_round(
        farm_id, PPR_ROUND.format(year=2026), [dosed, died], due=today() + timedelta(days=3)
    )
    await _set_status(died, "DEAD")
    before = await _evidence_rows()

    totals, lines = await _run(script, farm_id, apply=True)

    assert lines == [
        _line(farm_id, later, credited=1, departed=1, completes=True, suffix=" not_due=True")
    ]
    assert (totals.rounds_not_due, totals.rounds_changed, totals.coverage_credited) == (1, 0, 0)
    assert await _evidence_rows() == before
    assert (await _task(later)).status == "PENDING"


def test_main_reports_every_pass_and_rounds_left_to_the_owner(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load()
    totals = script["RepairTotals"](
        rounds_scanned=4,
        rounds_changed=2,
        coverage_credited=5,
        departed_excluded=1,
        age_gate_excluded=2,
        rounds_completed=1,
        rounds_not_due=1,
        rounds_departed_added_by_hand=1,
    )

    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return totals

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", "7"]) == 0
    captured = capsys.readouterr()
    assert (
        "Herd round repair dry-run: rounds_scanned=4 changed=2 credited=5 "
        "departed_excluded=1 quarantine_excluded=0 quarantine_skipped=0 "
        "age_gate_excluded=2 completed=1 not_due=1 manual=0"
    ) in captured.out
    assert "1 round(s) are not due yet" in captured.err
    assert "1 round(s) still list an animal that left the herd" in captured.err
    assert "--apply" in captured.err
