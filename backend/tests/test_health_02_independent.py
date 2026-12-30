"""health-02 / health-13 independent verification (be-health-cadence-1, x-concurrency-2).

Herd vaccination/deworming rounds must leave a purchase batch's animals in
QUARANTINE to their 45-day protocol, credit genuinely recent doses of the
round's own programmes (never another programme's, never a stale or later
one), close a round whose every member is already covered, defer while only
quarantine stock exists, and the one-off repair script must not cost any
animal a dose its quarantine protocol never gives (CCPP, HS).

Every business date is pinned: the cadence sweep through the frozen
``app.services.cadence.today``, direct snapshots through an explicit
``snapshot_day``, and recorded doses through fixed past dates.
"""

import runpy
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update

from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
)
from app.services.health import template_names_for_task
from app.services.health_rounds import ensure_round_snapshot, round_counts
from app.utils import add_months, today, utcnow

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import deferral_rows
from .quarantine_v2_legacy import seed_pooled_baseline
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    herd_health_rounds,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_event_dates,
    run_ensure,
    work_quarantine_protocol,
)
from .type_helpers import Headers, json_int, json_object, json_objects

_REPAIR_SCRIPT = str(
    Path(__file__).resolve().parents[1] / "scripts" / "repair_round_quarantine_targets.py"
)

PPR_ROUND = "PPR annual vaccination round (2026) — all animals"
ET_HS_ROUND = "ET + HS pre-monsoon round (2026) — all animals"
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def _dose(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    template: str,
    on: date,
    *,
    event_type: str = "VACCINE",
    target: str | None = None,
) -> int:
    """One individual, template-linked off-round dose (camp/vet/earlier)."""
    recorded = await client.post(
        "/api/health/events",
        headers=headers,
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": event_type,
            "disease_target": target if target is not None else template,
            "schedule_template_name": template,
            "product_name": "Independent check dose",
            "date": on.isoformat(),
        },
    )
    assert recorded.status_code == 201, recorded.text
    return json_int(json_objects(recorded.json())[0]["id"])


async def _snapshot(
    farm_id: int, title: str, snapshot_day: date, *, category: str = "VACCINE"
) -> int:
    """A pending herd duty snapshotted on a pinned business day."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=snapshot_day,
            category=category,
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=snapshot_day)
        await db.commit()
        return task.id


async def _counts(task_id: int) -> tuple[int, int, int, int]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return await round_counts(db, round_)


async def _coverage(task_id: int) -> dict[tuple[int, str], int]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundCoverage).where(HealthRoundCoverage.task_id == task_id)
            )
        ).scalars()
        return {(row.animal_id, row.component): row.health_event_id for row in rows}


async def _targets(task_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id)
                    .where(HealthRoundTarget.task_id == task_id)
                    .order_by(HealthRoundTarget.animal_id)
                )
            ).scalars()
        )


async def _excluded(task_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(HealthRoundExclusion.animal_id)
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


async def _set_animals(animal_ids: list[int], **values: object) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id.in_(animal_ids)).values(**values))
        await db.commit()


async def _protocol_dose(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, batch_id: int, title_key: str
) -> list[int]:
    """Close one batch protocol duty the way the crew does, on its due day.
    quarantine-v2 round A, repair 1 (S2): the crew gives the day-4 drench
    first, so a batch vaccine is never held by an owed drench. Round B,
    repair 4: and before it the day-1 pooled dung sample (R4), so the batch is
    not owed the safety fluke drench either (IR20)."""
    if title_key != "quarantine_deworm" and any(
        task.purchase_batch_id == batch_id
        and task.title_key == "quarantine_deworm"
        and task.status == "PENDING"
        for task in await farm_tasks(farm_id)
    ):
        await seed_pooled_baseline(batch_id)
        await _protocol_dose(client, headers, farm_id, batch_id, "quarantine_deworm")
    duty = next(
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == title_key
    )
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


async def _progress(client: httpx.AsyncClient, headers: Headers, task_id: int) -> dict[str, Any]:
    read = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert read.status_code == 200, read.text
    return json_object(read.json())


# ---------------------------------------------------------------------------
# The finding's own scenario and its neighbours
# ---------------------------------------------------------------------------
async def test_finding_first_batch_on_24_nov_2026_gets_no_herd_round_on_arrival(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """be-health-cadence-1 failure scenario, on its own dates: the owner's
    first Osmanabadi batch arrives on 24 Nov 2026. Sweeps that day (repeated,
    as the 5-minute sweep does), the next day and at month end must not put a
    PPR or November Goat Pox round on the board; the protocol's own day-11 PPR
    and Goat Pox duties are the only schedule for these animals (re-baselined
    by quarantine-v2 round A, repair 1: S1). A founder that died earlier does
    not count as round-eligible stock."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2026, 11, 20))
    founder = await make_animal(client, headers, "DIED-FOUNDER")
    await _set_animals([json_int(founder["id"])], status="DEAD", status_date=date(2026, 11, 21))
    batch_id = await purchase_batch(client, headers, date(2026, 11, 24), count=4)

    for sweep_day in (
        date(2026, 11, 24),
        date(2026, 11, 24),
        date(2026, 11, 25),
        date(2026, 11, 30),
    ):
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)

    assert await herd_health_rounds(farm_id) == []
    async with get_sessionmaker()() as db:
        declared = (
            await db.execute(
                select(func.count()).select_from(HealthRound).where(HealthRound.farm_id == farm_id)
            )
        ).scalar_one()
        assert declared == 0
    protocol = {
        task.title_key: task.due_date
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    assert protocol["quarantine_ppr_vaccine"] == date(2026, 12, 4)
    assert protocol["quarantine_goat_pox_vaccine"] == date(2026, 12, 4)
    # The rest of the calendar (water, feed routine) still runs for the batch.
    assert await farm_tasks(farm_id, "WATER")


@pytest.mark.parametrize(
    ("batch_day", "sweep_day", "round_key", "protocol_key"),
    [
        # A late-May batch: the June deworming round plus the day-4 deworm.
        (date(2025, 5, 30), date(2025, 6, 2), "deworming_round", "quarantine_deworm"),
        # A late-February batch: the March FMD round plus the day-40 FMD.
        (date(2025, 2, 25), date(2025, 3, 3), "fmd_vaccination_round", "quarantine_fmd_vaccine"),
        # A late-November batch: the 15 December Goat Pox round plus the
        # day-30 Goat Pox (herd-vaccines-01-cadence re-baseline: the round
        # moved from November to 15 December).
        (date(2025, 11, 25), date(2025, 12, 16), "goat_pox_round", "quarantine_goat_pox_vaccine"),
    ],
    ids=["june-deworm", "march-fmd", "december-goat-pox"],
)
async def test_round_month_during_a_batch_quarantine_targets_only_the_established_herd(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    batch_day: date,
    sweep_day: date,
    round_key: str,
    protocol_key: str,
) -> None:
    """The finding's later-batch cases on a mixed farm: the round is issued
    for the established herd only, the arrivals keep exactly one course (their
    protocol duty), and the panel reports them instead of listing them.
    herd-vaccines-01-cadence re-baseline: there is no anniversary PPR round
    on the first sweep; the 15 December PPR round comes with the Goat Pox
    one, for the herd only, and no other sweep day here carries a PPR
    round (none is a session day for a farm's first rounds)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = sorted(
        [json_int((await make_animal(client, headers, f"HERD-{index}"))["id"]) for index in (1, 2)]
    )
    batch_id = await purchase_batch(client, headers, batch_day, count=3)
    arrivals = await _batch_animals(batch_id)
    assert len(arrivals) == 3

    freeze_business_date(monkeypatch, sweep_day)
    await run_ensure(farm_id)
    await run_ensure(farm_id)  # a second sweep visit must not duplicate anything

    (round_task,) = await herd_rounds(farm_id, round_key)
    assert round_task.status == "PENDING"
    assert await _targets(round_task.id) == herd
    assert await _counts(round_task.id) == (2, 0, 0, 2)
    ppr_rounds = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert len(ppr_rounds) == (1 if round_key == "goat_pox_round" else 0)
    for ppr in ppr_rounds:
        assert await _targets(ppr.id) == herd
    body = await _progress(client, headers, round_task.id)
    assert body["quarantine_animals"] == 3
    assert body["available_additions"] == 0
    assert {target["current_bucket"] for target in body["targets"]} == {"FOUNDATION"}
    protocol_duties = [
        task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == protocol_key
    ]
    assert len(protocol_duties) == 1 and protocol_duties[0].status == "PENDING"


async def test_batch_released_before_the_round_gets_ppr_credit_and_no_early_fmd_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch released a week before the September FMD round. Its day-10
    PPR is a complete course and is credited, so nobody is asked for a second
    live PPR dose. Its day-40 FMD (28 Aug) is a lone priming dose whose
    booster the per-animal schedule puts on 25 Sep (28 days, health-07),
    after this 10 Sep snapshot: the round credits it, so the bucket preview
    asks only the herd for FMD and the arrivals are not given a premature
    second dose 13 days after the first. Recording the herd's dose closes
    the round. The real booster is not lost: the arrivals' schedule shows it
    due on 25 Sep and OVERDUE after it (health-03's booster rounds are
    planned to schedule it).

    Re-baselined twice. Its first version expected the lone FMD dose to cover
    the round without saying why. Reviewer round 1 made it expect the round
    to give the arrivals FMD on 10 Sep as "their booster", but on that day
    their schedule says DONE with the booster 15 days ahead, so that dose is
    a premature second dose the schedule then counts as the booster
    (verification round 2: the round follows the schedule's booster date).

    herd-vaccines-01-cadence re-baseline: no anniversary PPR round comes
    with the September FMD round; the farm's first PPR round, at the next
    session (15 Sep), credits the arrivals' day-10 PPR as before.

    quarantine-v2 round A, repair 1 (S9): the protocol completes the FMD
    course in quarantine (dose 1 on day 11, 30 July; the booster on day 39,
    27 August), so the round credits the booster dose and the arrivals'
    schedule shows FMD done, with no booster left to give, on both days."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = sorted(
        [
            json_int((await make_animal(client, headers, f"SEPT-HERD-{index}"))["id"])
            for index in (1, 2)
        ]
    )
    batch_id = await purchase_batch(client, headers, date(2025, 7, 20), count=2)
    arrivals = await _batch_animals(batch_id)
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)

    freeze_business_date(monkeypatch, date(2025, 9, 10))
    await run_ensure(farm_id)

    (fmd,) = await herd_rounds(farm_id, "fmd_vaccination_round")
    assert await _targets(fmd.id) == sorted([*herd, *arrivals])
    assert len(protocol["quarantine_fmd_vaccine"]) == len(arrivals)
    assert len(protocol["quarantine_fmd_booster"]) == len(arrivals)
    fmd_coverage = await _coverage(fmd.id)
    assert set(fmd_coverage) == {(animal_id, "FMD") for animal_id in arrivals}
    assert set(fmd_coverage.values()) == set(protocol["quarantine_fmd_booster"])
    assert await _counts(fmd.id) == (4, 0, 2, 2)
    body = await _progress(client, headers, fmd.id)
    earlier = {target["animal_id"]: target["earlier_dose_components"] for target in body["targets"]}
    assert all(earlier[animal_id] == [] for animal_id in herd)
    assert all(earlier[animal_id] == ["FMD"] for animal_id in arrivals)
    assert body["quarantine_animals"] == 0
    for schedule_day, status in ((date(2025, 9, 10), "DONE"), (date(2025, 9, 26), "DONE")):
        monkeypatch.setattr(
            "app.services.health.today", lambda *_args, _day=schedule_day, **_kwargs: _day
        )
        for animal_id in arrivals:
            row = await _schedule_row(client, headers, animal_id, "FMD")
            # The course's booster was given on day 39 (27 August).
            assert (row["last_done"], row["booster_due"], row["status"]) == (
                "2025-08-27",
                "2025-08-27",
                status,
            )

    assert await herd_rounds(farm_id, "ppr_vaccination_round") == []

    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": fmd.id,
            "round_component": "FMD",
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["target_animal_ids"] == herd
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": herd,
            "type": "VACCINE",
            "disease_target": "FMD",
            "product_name": "Raksha-Ovac",
            "task_id": fmd.id,
            "date": "2025-09-10",
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    closed = await _task(fmd.id)
    assert closed.status == "DONE"
    assert await _counts(fmd.id) == (4, 0, 4, 0)

    freeze_business_date(monkeypatch, date(2025, 9, 15))
    await run_ensure(farm_id)
    (ppr,) = await herd_rounds(farm_id, "ppr_first_round")
    assert await _targets(ppr.id) == sorted([*herd, *arrivals])
    ppr_coverage = await _coverage(ppr.id)
    assert set(ppr_coverage) == {(animal_id, "PPR") for animal_id in arrivals}
    assert set(ppr_coverage.values()) == set(protocol["quarantine_ppr_vaccine"])


# ---------------------------------------------------------------------------
# Pre-credit: window, matching, latest dose
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("title", "category", "template", "snapshot_day", "boundary"),
    [
        # hfu-08 (register Q1): the reach rule. A dose is credited while its
        # repeat date (dose + repeat_months) reaches the programme's next
        # whole-herd round less 28 days. PPR repeats every 36 months and its
        # series is 15 December: a round on 15 June 2026 credits doses whose
        # repeat date is on or after 17 November 2026, from 17 November 2023.
        (PPR_ROUND, "VACCINE", "PPR", date(2026, 6, 15), date(2023, 11, 16)),
        # FMD repeats 6-monthly, series 1 March and 1 September: a round on
        # 31 May looks to 1 September less 28 days, 4 August: doses from
        # 4 February.
        (
            "FMD vaccination round (May 2026) — all animals",
            "VACCINE",
            "FMD",
            date(2026, 5, 31),
            date(2026, 2, 3),
        ),
        # Goat Pox repeats every 3 years (no booster), with PPR on 15
        # December. Deworming has no repeat since health-07 and is never
        # pre-credited (test_r3_june_deworming_round_...).
        (
            "Goat Pox round (2026) — all animals",
            "VACCINE",
            "Goat Pox",
            date(2026, 11, 30),
            date(2023, 11, 16),
        ),
    ],
    ids=["ppr-reach-15-december", "fmd-reach-1-september", "goat-pox-reach-15-december"],
)
async def test_precredit_window_is_exclusive_of_its_start_and_ends_on_the_snapshot_day(
    client: httpx.AsyncClient,
    title: str,
    category: str,
    template: str,
    snapshot_day: date,
    boundary: date,
) -> None:
    """A dose ON the boundary (the last day whose repeat date falls short of
    the next whole-herd round less 28 days) is stale; the next day counts; a
    dose on the snapshot day counts; a dose dated after the snapshot day
    (recorded later, back-dated) is not evidence the snapshot had; with two
    qualifying doses the coverage points at the latest.

    FMD has a booster interval, so its animals first get a primary dose a
    year before the snapshot (outside every window): only a dose completing
    a primed course can be credited (reviewer round 1), and the window
    itself is what this test checks."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    ids = [
        json_int((await make_animal(client, headers, f"WIN-{label}"))["id"])
        for label in ("BOUNDARY", "NEXT-DAY", "TWO-DOSES", "SAME-DAY", "AFTER")
    ]
    boundary_animal, next_day_animal, two_dose_animal, same_day_animal, after_animal = ids
    if template == "FMD":
        for animal_id in ids:
            await _dose(
                client,
                headers,
                animal_id,
                template,
                snapshot_day - timedelta(days=365),
                event_type=category,
            )
    await _dose(client, headers, boundary_animal, template, boundary, event_type=category)
    next_day = await _dose(
        client,
        headers,
        next_day_animal,
        template,
        boundary + timedelta(days=1),
        event_type=category,
    )
    await _dose(
        client,
        headers,
        two_dose_animal,
        template,
        boundary + timedelta(days=5),
        event_type=category,
    )
    latest = await _dose(
        client,
        headers,
        two_dose_animal,
        template,
        snapshot_day - timedelta(days=7),
        event_type=category,
    )
    same_day = await _dose(
        client, headers, same_day_animal, template, snapshot_day, event_type=category
    )
    await _dose(
        client,
        headers,
        after_animal,
        template,
        snapshot_day + timedelta(days=1),
        event_type=category,
    )

    task_id = await _snapshot(farm_id, title, snapshot_day, category=category)

    assert await _coverage(task_id) == {
        (next_day_animal, template): next_day,
        (two_dose_animal, template): latest,
        (same_day_animal, template): same_day,
    }
    assert await _counts(task_id) == (5, 0, 3, 2)
    assert (await _task(task_id)).status == "PENDING"


async def test_precredit_matches_only_the_rounds_own_component_templates(
    client: httpx.AsyncClient,
) -> None:
    """ET + HS round: an ET dose covers ET, an HS dose covers HS, and since
    hfu-08 a pre-kidding ET+TT dose covers ET too (register Q4: it counts as
    ET and TT everywhere); a standalone tetanus toxoid or another programme
    (Black Quarter, PPR) covers nothing, and a deworming event never stands
    in for a vaccine.

    ET and HS have a booster interval, so every animal here first gets a
    primary dose of the same programme a year earlier (outside the window):
    a credited dose must complete a primed course (reviewer round 1), and
    the template match is what this test checks. The doses come 24 days
    before the round, inside the reach rule's 28 days (hfu-08)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    snapshot_day = date(2026, 5, 4)
    dose_day = date(2026, 4, 10)
    primed_day = dose_day - timedelta(days=365)
    tags = ("PREKID", "TT", "HS", "BOTH", "BQ", "PPR-DEWORM")
    prekid, tetanus, hs_only, both, bq, other = [
        json_int((await make_animal(client, headers, f"MATCH-{tag}"))["id"]) for tag in tags
    ]
    prekid_doses = [
        await _dose(client, headers, prekid, "ET + TT pre-kidding", on, target="ET + TT")
        for on in (primed_day, dose_day)
    ]
    for on in (primed_day, dose_day):
        await _dose(client, headers, tetanus, "Tetanus (TT)", on)
        await _dose(client, headers, bq, "Black Quarter", on)
        await _dose(client, headers, other, "PPR", on)
        await _dose(client, headers, other, "Deworming", on, event_type="DEWORMING")
    await _dose(client, headers, hs_only, HS, primed_day)
    hs_event = await _dose(client, headers, hs_only, HS, dose_day)
    await _dose(client, headers, both, ET, primed_day)
    await _dose(client, headers, both, HS, primed_day)
    both_et = await _dose(client, headers, both, ET, dose_day)
    both_hs = await _dose(client, headers, both, HS, dose_day + timedelta(days=14))

    task_id = await _snapshot(farm_id, ET_HS_ROUND, snapshot_day)

    assert await _coverage(task_id) == {
        (prekid, ET): prekid_doses[-1],
        (hs_only, HS): hs_event,
        (both, ET): both_et,
        (both, HS): both_hs,
    }
    # 6 targets x 2 components = 12 units, 4 credited.
    assert await _counts(task_id) == (6, 0, 1, 8)


async def test_explicitly_added_quarantine_arrival_is_credited_from_its_protocol_dose(
    client: httpx.AsyncClient,
) -> None:
    """An operator may still add a batch animal still in quarantine. Its
    day-10 protocol PPR is credited at the addition (marked as an earlier
    dose), so the herd round never asks the crew for a second live PPR dose,
    and the arrival no longer counts as left-out quarantine stock."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = json_int((await make_animal(client, headers, "ADD-HERD"))["id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=20), count=2)
    arrivals = await _batch_animals(batch_id)
    ppr_events = await _protocol_dose(client, headers, farm_id, batch_id, "quarantine_ppr_vaccine")
    task_id = await _snapshot(farm_id, PPR_ROUND, today())
    assert await _targets(task_id) == [herd]
    before = await _progress(client, headers, task_id)
    assert (before["quarantine_animals"], before["available_additions"]) == (2, 0)

    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        # hfu-04: a batch animal still in quarantine needs the vet's order.
        json={
            "animal_ids": [arrivals[0]],
            "reason": "Vet wants this arrival on the round sheet",
            "quarantine_acknowledged": True,
        },
    )
    assert added.status_code == 200, added.text
    body = json_object(added.json())
    assert (body["quarantine_animals"], body["available_additions"]) == (1, 0)
    assert (body["total_targets"], body["covered_targets"], body["remaining_units"]) == (2, 1, 1)
    row = next(target for target in body["targets"] if target["animal_id"] == arrivals[0])
    assert row["covered_components"] == ["PPR"]
    assert row["earlier_dose_components"] == ["PPR"]
    assert row["current_bucket"] == "QUARANTINE"
    coverage = await _coverage(task_id)
    assert coverage == {(arrivals[0], "PPR"): coverage[(arrivals[0], "PPR")]}
    assert coverage[(arrivals[0], "PPR")] in ppr_events


# ---------------------------------------------------------------------------
# Auto-close, idempotency, PPR anniversary
# ---------------------------------------------------------------------------
async def test_fully_precovered_ppr_round_closes_once_and_anchors_the_anniversary(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every eligible animal had PPR at a department camp six weeks ago and a
    batch is in quarantine: the sweep's PPR round closes DONE from that
    evidence (no actor), repeated sweeps never re-issue it or duplicate its
    coverage, the task reads back normally, and the next PPR round comes a
    year later (the round's own 12 months). Since health-07 PPR repeats every
    3 years, and since hfu-08 a round credits a dose while its repeat date
    reaches the coming 15 December less 28 days (register Q1): the rounds of
    April 2027 and April 2028 close from the camp doses too (their repeat
    date, 1 March 2029, reaches 17 November 2028), and the one of April 2029,
    37 months after the camp, is uncredited by the now-stale camp doses.

    herd-vaccines-01-cadence re-baseline: no anniversary round; the PPR
    round is the 15 December series round. The batch is in quarantine on
    15 Dec 2026, whose round closes from the camp doses (their repeat date,
    1 March 2029, reaches 17 November 2027), as does 15 Dec 2027's (it
    reaches 17 November 2028); 15 Dec 2028's looks to 17 November 2029,
    past it, so it is uncredited. The day before a series day issues
    nothing."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = [
        json_int((await make_animal(client, headers, f"CAMP-{index}"))["id"]) for index in (1, 2)
    ]
    camp = [await _dose(client, headers, animal_id, "PPR", date(2026, 3, 1)) for animal_id in herd]
    await purchase_batch(client, headers, date(2026, 12, 1), count=2)

    for sweep_day in (date(2026, 12, 15), date(2026, 12, 15), date(2026, 12, 31)):
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)

    (ppr,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert (ppr.due_date, ppr.status, ppr.completed_by_id) == (date(2026, 12, 15), "DONE", None)
    assert sorted((await _coverage(ppr.id)).values()) == sorted(camp)
    assert await _targets(ppr.id) == sorted(herd)
    read = await client.get(f"/api/tasks/{ppr.id}", headers=headers)
    assert read.status_code == 200, read.text
    assert read.json()["status"] == "DONE" and read.json()["completed_by_id"] is None
    body = await _progress(client, headers, ppr.id)
    assert body["task_status"] == "DONE" and body["remaining_units"] == 0

    freeze_business_date(monkeypatch, date(2027, 12, 14))
    await run_ensure(farm_id)
    assert len(await herd_rounds(farm_id, "ppr_vaccination_round")) == 1

    freeze_business_date(monkeypatch, date(2027, 12, 15))
    await run_ensure(farm_id)
    rounds = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert len(rounds) == 2
    second = max(rounds, key=lambda task: task.id)
    assert (second.status, second.completed_by_id) == ("DONE", None)
    assert sorted((await _coverage(second.id)).values()) == sorted(camp)

    freeze_business_date(monkeypatch, date(2028, 12, 15))
    await run_ensure(farm_id)
    rounds = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert len(rounds) == 3
    renewed = max(rounds, key=lambda task: task.id)
    assert renewed.status == "PENDING"
    assert await _coverage(renewed.id) == {}


async def test_start_route_refuses_quarantine_only_then_declares_the_eligible_herd(
    client: httpx.AsyncClient,
) -> None:
    """POST /start on a quarantine-only farm is a 422 that leaves nothing
    behind; once an established animal exists the same duty starts and
    declares only it. Another farm can neither start nor read the duty."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=3), count=2)
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=PPR_ROUND,
            due_date=today(),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        task_id = task.id
    refused = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert refused.status_code == 422, refused.text
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, task_id) is None
        assert (
            await db.execute(
                select(func.count())
                .select_from(HealthRoundTarget)
                .where(HealthRoundTarget.task_id == task_id)
            )
        ).scalar_one() == 0

    other = await owner_with_farm(client, email="h02-other@farm.in", farm_name="Other farm")
    await make_animal(client, other, "OTHER-FARM-DOE")
    foreign = await client.post(f"/api/health/rounds/{task_id}/start", headers=other)
    assert foreign.status_code == 404, foreign.text
    assert (await client.get(f"/api/health/rounds/{task_id}", headers=other)).status_code == 404

    herd = json_int((await make_animal(client, headers, "LATER-HERD"))["id"])
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 200, started.text
    body = json_object(started.json())
    assert [target["animal_id"] for target in body["targets"]] == [herd]
    assert body["quarantine_animals"] == len(await _batch_animals(batch_id))
    assert body["task_status"] == "PENDING"


async def test_progress_reports_only_active_batch_quarantine_of_this_farm(
    client: httpx.AsyncClient,
) -> None:
    """quarantine_animals counts ACTIVE non-member batch animals still in
    QUARANTINE: not a dead arrival, not a released one (an ordinary possible
    addition now), and never another farm's batch.

    hfu-08 re-baseline: the batch is bought at 10 months, and a 10-month-old
    with no PPR dose is the kids' 4-month round's to dose since the 240-day
    catch-up (register Q6), so the herd round leaves it to the course; the
    released arrival here is an adult (its estimated birth date two years
    back), the herd round's possible addition as before."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = json_int((await make_animal(client, headers, "COUNT-HERD"))["id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=4), count=3)
    dead, released, isolated = await _batch_animals(batch_id)
    other = await owner_with_farm(client, email="h02-count@farm.in", farm_name="Count farm")
    await make_animal(client, other, "COUNT-OTHER-HERD")
    await purchase_batch(client, other, today() - timedelta(days=4), count=2)
    task_id = await _snapshot(farm_id, PPR_ROUND, today())

    await _set_animals([dead], status="DEAD", status_date=today())
    await _set_animals(
        [released], current_bucket="FOUNDATION", estimated_dob=today() - timedelta(days=730)
    )

    body = await _progress(client, headers, task_id)
    assert body["quarantine_animals"] == 1
    assert body["available_additions"] == 1
    assert [target["animal_id"] for target in body["targets"]] == [herd]
    assert isolated not in await _targets(task_id)


async def test_deferred_january_rounds_reach_the_batch_after_release_ccpp_still_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A farm stocked only by a batch: the rounds of its quarantine months
    are deferred through quarantine, then issued after release. The day-4
    deworm closes the deworming round, but what the protocol does not give
    stays due for every released arrival, so the deferral never costs it.

    cadence-jan27 re-baseline: January has no CCPP or deworming round any
    more (register CAL-CCPP and Q8), so the batch is a May one: May's ET + HS
    round is deferred and issued late after release, asking HS (and the ET
    booster now due) of every arrival. health-07 re-baseline: June's
    deworming round credits no earlier drench (deworming has no repeat
    interval, register CAL-DEWORMING), so it asks both arrivals too.
    herd-vaccines-01-cadence re-baseline: the May round asks ET only, so it
    asks each arrival its ET booster and no HS (2 units, not 4).
    quarantine-v2 round A, repair 1 (S9): the protocol completes the ET
    course in quarantine (dose 1 on day 4, 8 May; the booster on day 25, 29
    May), so the May round, issued late after release, credits both
    arrivals' ET and has nothing left to ask: it closes on issue."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2026, 4, 1))
    batch_id = await purchase_batch(client, headers, date(2026, 5, 5), count=2)
    await age_animal_introduction(farm_id, date(2026, 5, 5))
    arrivals = await _batch_animals(batch_id)
    for sweep_day in (date(2026, 5, 5), date(2026, 5, 20), date(2026, 6, 10)):
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)
        assert await herd_health_rounds(farm_id) == []

    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    freeze_business_date(monkeypatch, date(2026, 6, 25))
    await run_ensure(farm_id)
    await run_ensure(farm_id)

    assert await herd_rounds(farm_id, "ccpp_round") == []
    (et_hs,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert (et_hs.status, et_hs.due_date) == ("DONE", date(2026, 5, 31))
    assert await _targets(et_hs.id) == arrivals
    # The quarantine's ET + TT booster (29 May) completed both arrivals'
    # courses: the round credits ET for both and asks nothing.
    assert et_hs.title_args["components"] == [ET]
    assert await _counts(et_hs.id) == (2, 0, 2, 0)
    (deworm,) = await herd_rounds(farm_id, "deworming_round")
    assert deworm.title_args["month"] == "June"
    assert deworm.status == "PENDING"
    assert await _counts(deworm.id) == (2, 0, 0, 2)


# ---------------------------------------------------------------------------
# The one-off repair script must not cost any animal a dose the protocol
# never gives.
# ---------------------------------------------------------------------------
def _repair() -> dict[str, Any]:
    return runpy.run_path(_REPAIR_SCRIPT, run_name="repair_round_quarantine_targets_h02_test")


async def _legacy_round(
    farm_id: int,
    title: str,
    animal_ids: list[int],
    *,
    due: date,
    category: str = "VACCINE",
    status: str = "PENDING",
    title_key: str | None = None,
    title_args: dict[str, object] | None = None,
) -> int:
    """A round declared the pre-health-02 way: every listed animal a target."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=due,
            category=category,
            status=status,
            auto_generated=True,
            title_key=title_key,
            title_args=dict(title_args or {}),
            completed_at=utcnow() if status == "DONE" else None,
            skipped_at=utcnow() if status == "SKIPPED" else None,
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
            db.add(
                HealthRoundTarget(
                    task_id=task.id, animal_id=animal_id, farm_id=farm_id, added_at=snapshot_at
                )
            )
        await db.commit()
        return task.id


async def test_repair_never_skips_away_a_ccpp_round_the_protocol_does_not_give(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A January CCPP round snapshotted before the fix holds only a January
    batch in quarantine. The quarantine protocol has no CCPP. Under the new
    rule the round would have been deferred and issued after release; the
    repair must not instead skip it ("the protocol covers them"), because a
    skipped occurrence is never re-issued and the arrivals then go the whole
    year without CCPP."""
    script = _repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 12, 1))
    batch_id = await purchase_batch(client, headers, date(2026, 1, 5), count=2)
    await age_animal_introduction(farm_id, date(2026, 1, 5))
    arrivals = await _batch_animals(batch_id)
    ccpp = await _legacy_round(
        farm_id,
        "CCPP round (2026)",
        arrivals,
        due=date(2026, 1, 5),
        title_key="ccpp_round",
        title_args={"month": "January", "year": 2026, "due_date": "2026-01-05"},
    )

    await script["repair"](get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=print)
    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    freeze_business_date(monkeypatch, date(2026, 2, 25))
    await run_ensure(farm_id)

    open_ccpp: list[int] = []
    for task in await herd_rounds(farm_id, "ccpp_round"):
        if task.status != "PENDING":
            continue
        excluded = set(await _excluded(task.id))
        open_ccpp.extend(
            animal_id for animal_id in await _targets(task.id) if animal_id not in excluded
        )
    assert sorted(open_ccpp) == arrivals, (
        f"released arrivals {arrivals} have no open CCPP round after the repair "
        f"(legacy round {ccpp} is {(await _task(ccpp)).status}: "
        f"{(await _task(ccpp)).skip_reason!r})"
    )


async def test_repair_never_bars_arrivals_from_the_hs_half_of_the_premonsoon_round(
    client: httpx.AsyncClient,
) -> None:
    """A mixed pre-monsoon ET + HS round from before the fix. The protocol
    gives ET + TT, never HS. Excluding the arrivals is permanent (targets and
    exclusions are append-only, so they cannot be re-added after release, as
    docs/domain.md tells the owner to do for HS): once released, the round's
    HS review must still reach them."""
    script = _repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = json_int((await make_animal(client, headers, "MONSOON-HERD"))["id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=5), count=2)
    arrivals = await _batch_animals(batch_id)
    task_id = await _legacy_round(farm_id, ET_HS_ROUND, [herd, *arrivals], due=today())

    await script["repair"](get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=print)
    # Release (the batch leaves quarantine for FOUNDATION).
    await _set_animals(arrivals, current_bucket="FOUNDATION")

    re_add = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        json={"animal_ids": [arrivals[0]], "reason": "Released; needs HS"},
    )
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": HS,
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    reachable = set(preview.json()["target_animal_ids"])
    assert set(arrivals) <= reachable, (
        f"released arrivals {arrivals} cannot receive HS through round {task_id}: "
        f"excluded={await _excluded(task_id)}, re-add -> {re_add.status_code} {re_add.text}"
    )


async def test_repair_keeps_an_operators_deliberate_ccpp_addition_of_an_arrival(
    client: httpx.AsyncClient,
) -> None:
    """After the fix the CCPP round declares only the established herd. The
    owner deliberately adds an arrival still in quarantine, because its
    protocol gives no CCPP. Running the repair afterwards must not reverse
    that attributed decision with an exclusion claiming the protocol covers
    it: the arrival would then never get CCPP this cycle. Re-baselined by
    quarantine-v2 round A, repair 1 (S3): the addition comes on day 11, after
    the day-4 drench (no addition within 7 days of it, nor while it is owed)."""
    script = _repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = json_int((await make_animal(client, headers, "CCPP-HERD"))["id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=10), count=2)
    await _protocol_dose(client, headers, farm_id, batch_id, "quarantine_deworm")
    arrival = (await _batch_animals(batch_id))[0]
    task_id = await _snapshot(farm_id, "CCPP round (2026)", today())
    assert await _targets(task_id) == [herd]
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        # hfu-04: a batch animal still in quarantine needs the vet's order.
        json={
            "animal_ids": [arrival],
            "reason": "Quarantine protocol has no CCPP; dose now",
            "quarantine_acknowledged": True,
        },
    )
    assert added.status_code == 200, added.text

    await script["repair"](get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=print)

    assert await _excluded(task_id) == [], (
        f"the repair excluded the owner's deliberate CCPP addition {arrival} from round {task_id}"
    )


async def test_repair_touches_only_open_rounds_and_still_quarantined_arrivals(
    client: httpx.AsyncClient,
) -> None:
    """A pending DEWORMING round: the still-quarantined arrival is excluded,
    the released one (same batch, now FOUNDATION) stays a member; DONE and
    SKIPPED rounds with quarantine targets are history and are left alone; a
    dry run before the apply writes nothing."""
    script = _repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = json_int((await make_animal(client, headers, "DEWORM-HERD"))["id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=6), count=2)
    released, isolated = await _batch_animals(batch_id)
    await _set_animals([released], current_bucket="FOUNDATION")
    members = [herd, released, isolated]
    deworm = await _legacy_round(
        farm_id, "Deworming round (June 2026) — adults", members, due=today(), category="DEWORMING"
    )
    done = await _legacy_round(farm_id, PPR_ROUND, members, due=today(), status="DONE")
    skipped = await _legacy_round(
        farm_id, "Goat Pox round (2026)", members, due=today(), status="SKIPPED"
    )

    dry = await script["repair"](
        get_sessionmaker(), apply=False, farm_ids=[farm_id], emit=lambda _line: None
    )
    assert (dry.rounds_scanned, dry.animals_excluded) == (1, 1)
    assert await _excluded(deworm) == []

    await script["repair"](
        get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=lambda _line: None
    )
    assert await _excluded(deworm) == [isolated]
    assert (await _task(deworm)).status == "PENDING"
    assert await _excluded(done) == [] and (await _task(done)).status == "DONE"
    assert await _excluded(skipped) == [] and (await _task(skipped)).status == "SKIPPED"


# ---------------------------------------------------------------------------
# Verification round 2: a booster programme's round dose must not land
# inside the booster interval of the quarantine protocol's priming dose.
# ---------------------------------------------------------------------------
# The seeded booster interval of FMD, ET and HS (4 weeks since health-07;
# Goat Pox, a live vaccine, has none): the app's own date for the second dose.
_BOOSTER_DAYS = 28


async def _schedule_row(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, template: str
) -> dict[str, Any]:
    """The animal's per-animal schedule row for one programme."""
    read = await client.get(f"/api/health/schedule/{animal_id}", headers=headers)
    assert read.status_code == 200, read.text
    (row,) = [row for row in json_objects(read.json()["rows"]) if row["template_name"] == template]
    return row


def _demanded(body: dict[str, Any], component: str) -> set[int]:
    """Animals a PENDING round still asks to dose with ``component``."""
    if body["task_status"] != "PENDING":
        return set()
    return {
        json_int(target["animal_id"])
        for target in json_objects(body["targets"])
        if component not in target["covered_components"] and target["exclusion_reason"] is None
    }


async def _premature_boosters(
    client: httpx.AsyncClient,
    headers: Headers,
    body: dict[str, Any],
    animal_ids: list[int],
    template: str,
    reference: date,
) -> dict[int, dict[str, Any]]:
    """Animals the round doses now although their own schedule's next dose
    of ``template`` (the booster after a lone priming dose) is still ahead."""
    demanded = _demanded(body, template)
    premature: dict[int, dict[str, Any]] = {}
    for animal_id in animal_ids:
        row = await _schedule_row(client, headers, animal_id, template)
        next_due = date.fromisoformat(row["next_due"]) if row["next_due"] else None
        if animal_id in demanded and next_due is not None and next_due > reference:
            premature[animal_id] = row
    return premature


@pytest.mark.parametrize(
    ("title", "template", "protocol_key", "days_ago", "booster_ahead"),
    [
        # quarantine-v2 round A, repair 1 (S9): the protocol completes the
        # FMD course in quarantine (dose 1 on day 11, the booster on day 39),
        # so added on day 45 nothing of FMD is due for months.
        (
            "FMD vaccination round (September 2026) — all animals",
            "FMD",
            "quarantine_fmd_booster",
            44,
            True,
        ),
        # The ET + TT course too (day 4, and the booster on day 25).
        (ET_HS_ROUND, ET, "quarantine_et_booster", 44, True),
        # The old control (added on the day a lone dose's booster fell due,
        # day 48) gives the same answer now: the course is complete.
        (ET_HS_ROUND, ET, "quarantine_et_booster", 47, True),
    ],
    ids=["fmd", "et-ahead", "et-control"],
)
async def test_r2_released_arrivals_added_as_the_panel_note_says_get_no_premature_booster(
    client: httpx.AsyncClient,
    title: str,
    template: str,
    protocol_key: str,
    days_ago: int,
    booster_ahead: bool,
) -> None:
    """The round panel tells the owner, while a batch is in quarantine, to add
    the arrivals after release "while the round is open" because "the round
    gives ... the booster for their single quarantine dose of FMD, ET or Goat
    Pox". Release is day 45, five days after the day-40 FMD dose and 25
    after the day-20 ET + TT. The app's own schedule puts that booster 28
    days after the priming dose (health-07, register Q6), and
    health_rounds.py promises the round and the schedule
    never disagree. Following the note must therefore not make the round ask
    for the booster while the animal's schedule still says it is ahead."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    for index in (1, 2):
        await make_animal(client, headers, f"R2-NOTE-HERD-{index}")
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=days_ago), count=2)
    arrivals = await _batch_animals(batch_id)
    task_id = await _snapshot(farm_id, title, today())
    during = await _progress(client, headers, task_id)
    # The panel shows the quarantine note (quarantine_animals > 0) now.
    assert during["quarantine_animals"] == len(arrivals)
    assert set(arrivals).isdisjoint(await _targets(task_id))

    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    assert len(protocol[protocol_key]) == len(arrivals)
    priming_day = next(
        task.due_date
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.title_key == protocol_key
    )
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        json={"animal_ids": arrivals, "reason": "Released from quarantine, as the panel says"},
    )
    if added.status_code != 200:
        # Refusing the addition until the booster is due is also safe.
        assert added.status_code in (409, 422), added.text
        return
    body = json_object(added.json())
    for animal_id in arrivals:
        row = await _schedule_row(client, headers, animal_id, template)
        # The course's booster (protocol_key) was its last dose and the
        # booster the schedule shows (S9).
        assert row["last_done"] == priming_day.isoformat()
        assert row["booster_due"] == priming_day.isoformat()
        assert (date.fromisoformat(row["next_due"]) > today()) is booster_ahead
    premature = await _premature_boosters(client, headers, body, arrivals, template, today())
    assert premature == {}, (
        f"round {task_id} asks released arrivals {sorted(premature)} for {template} "
        f"{(today() - priming_day).days} days after their quarantine priming dose of "
        f"{priming_day}, while their own schedule says the booster is due on "
        f"{sorted({row['booster_due'] for row in premature.values()})}: "
        f"remaining_units={body['remaining_units']}"
    )


@pytest.mark.parametrize(
    ("farm_created", "batch_day", "round_key", "occurrence_month", "template", "protocol_key"),
    [
        # A first batch on 20 Jan: FMD dose 1 on day 11 (30 Jan) and its
        # booster on day 39 (27 Feb, quarantine-v2 round A, repair 1: S9),
        # released 5 Mar; the first sweep of March after release issues the
        # March FMD round. (The owner's November Goat Pox timeline: Goat Pox
        # has no booster since health-07, test_r2_a_live_goat_pox_...)
        (
            date(2025, 1, 15),
            date(2025, 1, 20),
            "fmd_vaccination_round",
            "March",
            "FMD",
            "quarantine_fmd_booster",
        ),
    ],
    ids=["march-fmd"],
)
async def test_r2_deferred_round_issued_at_release_gives_no_booster_before_its_date(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    farm_created: date,
    batch_day: date,
    round_key: str,
    occurrence_month: str,
    template: str,
    protocol_key: str,
) -> None:
    """The deferral path this change introduced: a farm stocked only by its
    first batch gets its deferred rounds on the first sweep after release.
    A booster programme's lone protocol dose is not credited, so the round
    asks for a dose at once: FMD 5 days after the day-40 dose. The animals'
    own schedule says the booster is still 23 days ahead (28 days since
    health-07); once the round's dose is recorded the schedule counts two
    doses and never asks for the real booster."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, farm_created)
    batch_id = await purchase_batch(client, headers, batch_day, count=3)
    arrivals = await _batch_animals(batch_id)
    freeze_business_date(monkeypatch, batch_day)
    await run_ensure(farm_id)
    assert await herd_health_rounds(farm_id) == []

    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    duties = {
        task.title_key: task.due_date
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    release_day = duties["quarantine_release"]
    priming_day = duties[protocol_key]
    assert (release_day - batch_day).days == 44
    freeze_business_date(monkeypatch, release_day)
    await run_ensure(farm_id)
    await run_ensure(farm_id)

    rounds = [
        task
        for task in await herd_rounds(farm_id, round_key)
        if task.title_args.get("month") == occurrence_month
    ]
    assert len(rounds) == 1
    body = await _progress(client, headers, rounds[0].id)
    assert sorted(json_int(t["animal_id"]) for t in json_objects(body["targets"])) == arrivals

    # Read the animals' own schedule on the release day.
    monkeypatch.setattr("app.services.health.today", lambda *_args, **_kwargs: release_day)
    for animal_id in arrivals:
        row = await _schedule_row(client, headers, animal_id, template)
        assert row["last_done"] == priming_day.isoformat()
        assert row["status"] == "DONE"
        # S9: the course completed in quarantine; the next dose is the
        # six-monthly repeat.
        assert row["next_due"] == add_months(priming_day, 6).isoformat()
    premature = await _premature_boosters(client, headers, body, arrivals, template, release_day)
    assert premature == {}, (
        f"the deferred {occurrence_month} {template} round {rounds[0].id} "
        f"(due {rounds[0].due_date}, status {rounds[0].status}) asks every released "
        f"arrival {sorted(premature)} for {template} on {release_day}, "
        f"{(release_day - priming_day).days} days after their quarantine dose of "
        f"{priming_day}; their schedule's booster is due "
        f"{sorted({row['next_due'] for row in premature.values()})}"
    )


async def test_r2_a_live_goat_pox_protocol_dose_is_a_whole_course_on_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """health-07 (register Q3): live Goat Pox has no booster. The owner's
    timeline a year back (first batch 24 Nov, day-30 Goat Pox on 23 Dec,
    released 7 Jan): the deferred November Goat Pox round issued at release
    credits every arrival's protocol dose and asks nothing of them, no
    booster round ever asks Goat Pox, and their schedule shows the dose
    DONE with the next one 3 years on.
    herd-vaccines-01-cadence re-baseline: the deferred round is the
    15 December one (December 2025, issued late at release)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 11, 20))
    # herd-round-deferrals-and-spacing re-baseline: bucks, so the day-30 goat
    # pox is given (a bought doe may be in kid and the one deferral rule leaves
    # her out of the live vaccine).
    batch_id = await purchase_batch(client, headers, date(2025, 11, 24), count=2, sex="M")
    arrivals = await _batch_animals(batch_id)
    freeze_business_date(monkeypatch, date(2025, 11, 24))
    await run_ensure(farm_id)
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    duties = {
        task.title_key: task.due_date
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    release_day = duties["quarantine_release_males"]
    priming_day = duties["quarantine_goat_pox_vaccine"]
    freeze_business_date(monkeypatch, release_day)
    await run_ensure(farm_id)
    await run_ensure(farm_id)

    (round_task,) = [
        task
        for task in await herd_rounds(farm_id, "goat_pox_round")
        if task.title_args.get("month") == "December"
    ]
    assert await _targets(round_task.id) == arrivals
    assert set((await _coverage(round_task.id)).values()) == set(
        protocol["quarantine_goat_pox_vaccine"]
    )
    assert (await _task(round_task.id)).status == "DONE"
    assert [
        task
        for task in await herd_rounds(farm_id, "young_stock_booster_round")
        if "Goat Pox" in task.title_args["components"]
    ] == []
    monkeypatch.setattr("app.services.health.today", lambda *_args, **_kwargs: release_day)
    for animal_id in arrivals:
        row = await _schedule_row(client, headers, animal_id, "Goat Pox")
        assert (row["last_done"], row["booster_due"], row["next_due"], row["status"]) == (
            priming_day.isoformat(),
            None,
            add_months(priming_day, 36).isoformat(),
            "DONE",
        )


async def _dose_through_round(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    component: str,
    bucket: str,
    on: date,
) -> list[int]:
    """Record every dose the round still asks for in one bucket, as the crew
    does from the round panel; returns the animals dosed. A round already
    closed from earlier doses asks for nothing."""
    if (await _task(task_id)).status != "PENDING":
        return []
    preview = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": component,
        },
        headers=headers,
    )
    assert preview.status_code == 200, preview.text
    asked = [json_int(animal_id) for animal_id in preview.json()["target_animal_ids"]]
    if not asked:
        return []
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": asked,
            "type": "VACCINE",
            "disease_target": component,
            "product_name": "Round dose",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    return asked


@pytest.mark.parametrize(
    ("farm_created", "batch_day", "round_key", "occurrence_month", "template", "protocol_key"),
    [
        # A first batch on 20 Jan: day-40 FMD on 28 Feb, released 5 Mar.
        # (Goat Pox has no booster since health-07.)
        (
            date(2025, 1, 15),
            date(2025, 1, 20),
            "fmd_vaccination_round",
            "March",
            "FMD",
            "quarantine_fmd_vaccine",
        ),
    ],
    ids=["march-fmd"],
)
async def test_r2_doing_every_dose_the_deferred_round_asks_keeps_a_real_booster(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    farm_created: date,
    batch_day: date,
    round_key: str,
    occurrence_month: str,
    template: str,
    protocol_key: str,
) -> None:
    """The consequence of the early "booster", end to end. The crew records
    every dose the deferred round asks for on the day it appears (it is
    already overdue). Ten days after the booster date the arrivals' own
    schedule must show a real primary course: either a second dose at least
    three weeks after the quarantine priming dose (research-validation: FMD
    booster 28 days later; ET+TT/FMD boosters about day 42 of quarantine), or
    the booster still owed (OVERDUE). A second dose days after the first is no
    booster, yet the schedule then counts the course complete and never asks
    for the real one."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, farm_created)
    batch_id = await purchase_batch(client, headers, batch_day, count=2)
    arrivals = await _batch_animals(batch_id)
    freeze_business_date(monkeypatch, batch_day)
    await run_ensure(farm_id)
    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    duties = {
        task.title_key: task.due_date
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    release_day = duties["quarantine_release"]
    priming_day = duties[protocol_key]
    freeze_business_date(monkeypatch, release_day)
    await run_ensure(farm_id)
    (round_task,) = [
        task
        for task in await herd_rounds(farm_id, round_key)
        if task.title_args.get("month") == occurrence_month
    ]

    asked = await _dose_through_round(
        client, headers, round_task.id, template, "FOUNDATION", release_day
    )

    check_day = priming_day + timedelta(days=_BOOSTER_DAYS + 10)
    monkeypatch.setattr("app.services.health.today", lambda *_args, **_kwargs: check_day)
    broken: dict[int, tuple[str, str, str]] = {}
    for animal_id in arrivals:
        row = await _schedule_row(client, headers, animal_id, template)
        second_dose_gap = (date.fromisoformat(row["last_done"]) - priming_day).days
        if not (second_dose_gap >= 21 or row["status"] == "OVERDUE"):
            broken[animal_id] = (row["last_done"], row["status"], row["next_due"])
    assert broken == {}, (
        f"after the crew gave the {template} dose the deferred {occurrence_month} round "
        f"{round_task.id} asked of {asked} on {release_day}, "
        f"{(release_day - priming_day).days} days after the quarantine priming dose of "
        f"{priming_day}, the schedule on {check_day} counts the primary course complete "
        f"with no real booster (last_done, status, next_due): {broken}"
    )


@pytest.mark.parametrize(
    ("batch_day", "round_day", "round_key", "template", "protocol_key"),
    [
        # Released 1 Sep, five days after the day-40 FMD dose: the
        # September FMD round's first sweep that day snapshots them.
        (
            date(2025, 7, 19),
            date(2025, 9, 1),
            "fmd_vaccination_round",
            "FMD",
            "quarantine_fmd_vaccine",
        ),
        # (Released before the November Goat Pox round: no booster since
        # health-07, the day-30 dose is the whole course.)
    ],
    ids=["september-fmd"],
)
async def test_r2_round_snapshotted_just_after_release_asks_no_early_booster(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    batch_day: date,
    round_day: date,
    round_key: str,
    template: str,
    protocol_key: str,
) -> None:
    """The plan's own effect for the ordinary snapshot path on a mixed farm
    ("an animal released after its day-40 FMD is not re-dosed in the March
    round"; the finding: "animals released from quarantine just before a round
    are dosed again"). The arrivals are released the day the round month's
    first sweep runs, so the snapshot declares them; the round must not ask
    for their booster-programme dose while their own schedule still puts the
    booster 23 days ahead (28 days since health-07)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, batch_day - timedelta(days=30))
    herd = sorted(
        [
            json_int((await make_animal(client, headers, f"R2-SNAP-HERD-{index}"))["id"])
            for index in (1, 2)
        ]
    )
    await age_animal_introduction(farm_id, batch_day - timedelta(days=30))
    batch_id = await purchase_batch(client, headers, batch_day, count=2)
    arrivals = await _batch_animals(batch_id)
    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    duties = {
        task.title_key: task.due_date
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    assert duties["quarantine_release"] == round_day
    priming_day = duties[protocol_key]

    freeze_business_date(monkeypatch, round_day)
    await run_ensure(farm_id)
    (round_task,) = await herd_rounds(farm_id, round_key)
    assert await _targets(round_task.id) == sorted([*herd, *arrivals])
    body = await _progress(client, headers, round_task.id)

    monkeypatch.setattr("app.services.health.today", lambda *_args, **_kwargs: round_day)
    premature = await _premature_boosters(client, headers, body, arrivals, template, round_day)
    assert premature == {}, (
        f"round {round_task.id} ({round_task.title}) snapshotted on {round_day} asks the "
        f"just-released arrivals {sorted(premature)} for {template} "
        f"{(round_day - priming_day).days} days after their quarantine priming dose of "
        f"{priming_day}; their schedule's booster is due "
        f"{sorted({row['next_due'] for row in premature.values()})}"
    )


async def test_r2_repair_applied_twice_records_each_change_once(
    client: httpx.AsyncClient,
) -> None:
    """The one-off repair may be re-run (an interrupted run, a second farm
    added to the list): a second --apply records nothing new, never fails on
    the append-only exclusion key, and leaves the first run's result as is."""
    script = _repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = json_int((await make_animal(client, headers, "R2-TWICE-HERD"))["id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=6), count=2)
    arrivals = await _batch_animals(batch_id)
    mixed = await _legacy_round(farm_id, PPR_ROUND, [herd, *arrivals], due=today())
    only_arrivals = await _legacy_round(
        farm_id,
        "Deworming round (June 2026) — adults",
        arrivals,
        due=today(),
        category="DEWORMING",
    )

    first = await script["repair"](
        get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=lambda _line: None
    )
    assert (first.rounds_with_exclusions, first.animals_excluded, first.rounds_skipped) == (1, 2, 1)
    second = await script["repair"](
        get_sessionmaker(), apply=True, farm_ids=[farm_id], emit=lambda _line: None
    )
    assert (
        second.rounds_with_exclusions,
        second.animals_excluded,
        second.rounds_skipped,
        second.rounds_completed,
    ) == (0, 0, 0, 0)
    assert await _excluded(mixed) == arrivals
    assert (await _task(mixed)).status == "PENDING"
    assert await _counts(mixed) == (3, 2, 0, 1)
    assert (await _task(only_arrivals)).status == "SKIPPED"
    assert await _excluded(only_arrivals) == []


# ---------------------------------------------------------------------------
# Verification round 3
# ---------------------------------------------------------------------------
ET_HS_TITLE_2026 = ET_HS_ROUND
# health-08-worm-checks: the June round is the worm check (register Q8).
DEWORMING_JUNE_2026 = (
    "Worm check (June 2026) — FAMACHA and Five Point Check, every goat from 1 month "
    "(list: 2 months+); one pooled dung sample per pen; deworm only by the rules: "
    "kid pens by the 3rd, all by the 5th"
)
CCPP_ROUND = "CCPP round (2026)"


async def _vet_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    template: str,
    on: date,
    *,
    next_due: date | None,
    event_type: str = "VACCINE",
) -> int:
    """An individual dose, optionally with a vet-ordered next-due date."""
    payload: dict[str, Any] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": event_type,
        "disease_target": template,
        "schedule_template_name": template,
        "product_name": "Round-3 check dose",
        "date": on.isoformat(),
    }
    if next_due is not None:
        payload["next_due_date"] = next_due.isoformat()
        payload["next_due_authority"] = "Farm vet prescription"
    recorded = await client.post("/api/health/events", headers=headers, json=payload)
    assert recorded.status_code == 201, recorded.text
    return json_int(json_objects(recorded.json())[0]["id"])


def _freeze_schedule_day(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    monkeypatch.setattr("app.services.health.today", lambda *_args, _day=day, **_kwargs: _day)


async def test_r3_premonsoon_round_never_counts_an_et_dose_whose_vet_ordered_repeat_is_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bakrid finishing males on concentrate: the farm vet orders an early
    ET repeat (research-validation: males held past 8 months get an ET
    booster every 6 months), so each male's April booster carries a vet-set
    next due date of 29 April. The seeded ET template repeats yearly, so the
    dose itself reaches the 1 May pre-monsoon round's next round (hfu-08's
    reach rule: dose + 12 months on or after 3 April 2027).

    The per-animal schedule honours the vet's date and shows ET OVERDUE on
    1 May. Before health-02 the round asked every animal for ET. The round
    must not now mark the vet-ordered male as covered for ET by the April
    dose, or the crew skips the very ET dose the vet ordered for the highest
    enterotoxaemia-risk animals: a dated repeat counts only while its date is
    more than 28 days ahead and, while no duty asks on that date, reaches the
    next round less 28 days or belongs to a dose from the 28 days before the
    round whose own repeat reaches (register Q1, hfu-08 verification round
    1). The control male (same doses, no
    vet date) is rightly credited: his schedule is DONE until next April.

    hfu-08 re-baseline: the doses were 20 October and 14 November 2025, the
    vet's date 25 April. Under the reach rule a 14 November dose no longer
    reaches the next May round (register Q1, the D1 case), so the control
    would be asked too; the doses move to March and April.

    dated-repeats-and-young-stock-guards re-baseline: the control male is in
    MALE_KIDS, a meat male, so his schedule shows the farm protocol's
    finisher ET repeat (register KNOWN-GAP: 3 months after the course's 5
    April dose, on the 1st), 1 July 2026, instead of the template's yearly
    date. He is still DONE on 1 May and still credited: the round credits a
    protocol date more than 28 days after its day."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    vet_male = json_int((await make_animal(client, headers, "R3-ET-VET", sex="M"))["id"])
    plain_male = json_int((await make_animal(client, headers, "R3-ET-PLAIN", sex="M"))["id"])
    for male, vet_due in ((vet_male, date(2026, 4, 29)), (plain_male, None)):
        await _vet_dose(client, headers, male, ET, date(2026, 3, 1), next_due=None)
        await _vet_dose(client, headers, male, ET, date(2026, 4, 5), next_due=vet_due)

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    (premonsoon,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert await _targets(premonsoon.id) == sorted([vet_male, plain_male])

    _freeze_schedule_day(monkeypatch, date(2026, 5, 1))
    vet_row = await _schedule_row(client, headers, vet_male, ET)
    plain_row = await _schedule_row(client, headers, plain_male, ET)
    assert (vet_row["next_due"], vet_row["status"]) == ("2026-04-29", "OVERDUE")
    assert (plain_row["next_due"], plain_row["status"]) == ("2026-07-01", "DONE")

    credited = {
        animal_id for animal_id, component in await _coverage(premonsoon.id) if component == ET
    }
    assert plain_male in credited
    assert vet_male not in credited, (
        "the 1 May ET+HS round marks the vet-ordered male covered for ET by his "
        "5 Apr dose although his schedule shows the vet's 29 Apr repeat OVERDUE"
    )


async def test_r3_june_deworming_round_never_counts_a_dose_whose_vet_ordered_repeat_is_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A heavy Haemonchus burden in April: the vet drenches a doe on 15 April
    and orders the repeat for 13 May. The round must not mark her covered by
    the very dose whose repeat is due. health-07 re-baseline (register
    CAL-DEWORMING, H07-TIERS): the deworming template has no repeat interval,
    so the 1 June round credits no earlier drench at all and asks all three
    does; deworming is TRIGGERED, so her schedule shows the vet's lapsed
    repeat UPCOMING (never OVERDUE), and the doe with no vet date and the one
    whose vet-set repeat is still ahead (15 July) read DONE."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    overdue_doe = json_int((await make_animal(client, headers, "R3-DW-OVERDUE"))["id"])
    plain_doe = json_int((await make_animal(client, headers, "R3-DW-PLAIN"))["id"])
    ahead_doe = json_int((await make_animal(client, headers, "R3-DW-AHEAD"))["id"])
    for doe, vet_due in (
        (overdue_doe, date(2026, 5, 13)),
        (plain_doe, None),
        (ahead_doe, date(2026, 7, 15)),
    ):
        await _vet_dose(
            client,
            headers,
            doe,
            "Deworming",
            date(2026, 4, 15),
            next_due=vet_due,
            event_type="DEWORMING",
        )

    freeze_business_date(monkeypatch, date(2026, 6, 1))
    await run_ensure(farm_id)
    (june,) = await herd_rounds(farm_id, "deworming_round")
    assert june.title == DEWORMING_JUNE_2026
    assert await _targets(june.id) == sorted([overdue_doe, plain_doe, ahead_doe])

    _freeze_schedule_day(monkeypatch, date(2026, 6, 1))
    statuses = {
        doe: (await _schedule_row(client, headers, doe, "Deworming"))["status"]
        for doe in (overdue_doe, plain_doe, ahead_doe)
    }
    assert statuses == {overdue_doe: "UPCOMING", plain_doe: "DONE", ahead_doe: "DONE"}

    assert await _coverage(june.id) == {}
    assert (await _task(june.id)).status == "PENDING"
    assert await _counts(june.id) == (3, 0, 0, 3)


async def test_r3_owner_timeline_sweeps_through_quarantine_and_release_issue_each_round_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner's first batch (24 Nov, the farm's only stock), swept as the
    5-minute sweep does: repeatedly on arrival day and through the 45 days of
    quarantine nothing herd-level is issued. After release, repeated sweeps
    issue each deferred round exactly once:

    * the December Goat Pox and PPR rounds close DONE from the protocol (live
      Goat Pox has no booster since health-07);
    * no January deworming or CCPP round (cadence-jan27 re-baseline: the
      calendar has none since the owner's register of 18 December 2026);
    * nothing from before the farm's stock (Sept FMD, May ET+HS) is backfilled;
    * the 1 March FMD round asks the arrivals for FMD, never credited away.

    quarantine-v2 round A, repair 1 (S9): the courses are complete in
    quarantine (ET + TT on days 4 and 25, 27 Nov and 18 Dec; FMD on days 11
    and 39, 4 Dec and 1 Jan), so no young-stock booster round lists the
    released goats (health-03 used to give each lone day-20 ET + TT and
    day-40 FMD dose its own February booster round, which the March FMD
    round then left them to). The FMD booster of 1 Jan reaches 1 July, short
    of the September round, so the 1 March round asks them, as the herd."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 11, 20))
    batch_id = await purchase_batch(client, headers, date(2025, 11, 24), count=3)
    arrivals = await _batch_animals(batch_id)

    for sweep_day in (
        date(2025, 11, 24),
        date(2025, 11, 24),
        date(2025, 11, 25),
        date(2025, 12, 1),
        date(2025, 12, 31),
        date(2026, 1, 1),
        date(2026, 1, 6),
    ):
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)
    assert await herd_health_rounds(farm_id) == []

    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    # quarantine-v2 round A (S1): FMD dose 1 on day 11 and its booster on
    # day 39; ET + TT on days 4 and 25.
    assert {
        key: await round_event_dates(ids)
        for key, ids in protocol.items()
        if key
        in (
            "quarantine_et_dose1",
            "quarantine_et_booster",
            "quarantine_fmd_vaccine",
            "quarantine_fmd_booster",
        )
    } == {
        "quarantine_et_dose1": {date(2025, 11, 27)},
        "quarantine_et_booster": {date(2025, 12, 18)},
        "quarantine_fmd_vaccine": {date(2025, 12, 4)},
        "quarantine_fmd_booster": {date(2026, 1, 1)},
    }
    for sweep_day in (
        date(2026, 1, 7),
        date(2026, 1, 7),
        date(2026, 1, 7),
        date(2026, 1, 8),
        date(2026, 1, 31),
        date(2026, 2, 1),
        date(2026, 2, 15),
    ):
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)

    by_key: dict[str | None, list[Task]] = {}
    for task in await herd_health_rounds(farm_id):
        by_key.setdefault(task.title_key, []).append(task)
    # quarantine-v2 round A, repair 1 (S9): no young-stock booster round; the
    # quarantine courses are complete. herd-round-deferrals-and-spacing
    # re-baseline: January's kids' 4-month round lists the 10-month arrivals
    # too (their goat pox is still owed, below), credits their protocol FMD
    # and PPR, and closes at once.
    assert sorted(key or "" for key in by_key) == [
        "goat_pox_round",
        "ppr_vaccination_round",
        "young_stock_first_dose_round",
    ]
    assert all(len(tasks) == 1 for tasks in by_key.values())
    (goat_pox,) = by_key["goat_pox_round"]
    (ppr,) = by_key["ppr_vaccination_round"]
    for closed, programme in (
        (goat_pox, "quarantine_goat_pox_vaccine"),
        (ppr, "quarantine_ppr_vaccine"),
    ):
        assert (closed.status, closed.completed_by_id) == ("DONE", None), closed.title
        assert set((await _coverage(closed.id)).values()) == set(protocol[programme])
    # herd-round-deferrals-and-spacing re-baseline: the does were bought as
    # adults 11 days before their day-11 goat pox (quarantine-v2 round A), so
    # they may be in kid: the one deferral rule left them out of the live
    # vaccine (its duty closed with no dose), and the December round, which
    # lists them at release, leaves them out too (owed once no pregnancy can
    # still run).
    assert protocol["quarantine_goat_pox_vaccine"] == []
    (kids_round,) = by_key["young_stock_first_dose_round"]
    assert (kids_round.status, kids_round.completed_by_id) == ("DONE", None)
    assert await _counts(kids_round.id) == (3, 0, 0, 0)
    assert await _coverage(kids_round.id) == {
        **{
            (animal_id, "FMD"): event_id
            for animal_id, event_id in zip(
                arrivals, protocol["quarantine_fmd_booster"], strict=True
            )
        },
        **{
            (animal_id, "PPR"): event_id
            for animal_id, event_id in zip(
                arrivals, protocol["quarantine_ppr_vaccine"], strict=True
            )
        },
    }
    for closed in (goat_pox, kids_round):
        assert {key: row.reason for key, row in (await deferral_rows(closed.id)).items()} == {
            (animal_id, "Goat Pox"): "LIVE_VACCINE_POSSIBLE_PREGNANCY" for animal_id in arrivals
        }

    for sweep_day in (date(2026, 3, 1), date(2026, 3, 1), date(2026, 3, 2)):
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)
    # quarantine-v2 round A, repair 1 (S9): no booster round is open, so the
    # 1 March FMD round asks the arrivals itself; nothing is deferred and
    # nothing is credited (the 1 Jan booster does not reach the September
    # round).
    march = [
        task for task in await herd_health_rounds(farm_id) if task.due_date == date(2026, 3, 1)
    ]
    assert [task.title_key for task in march] == ["fmd_vaccination_round"]
    (fmd_round,) = march
    assert fmd_round.status == "PENDING"
    assert await _targets(fmd_round.id) == arrivals
    assert await _counts(fmd_round.id) == (3, 0, 0, 3)
    assert await _coverage(fmd_round.id) == {}
    assert await deferral_rows(fmd_round.id) == {}
    _freeze_schedule_day(monkeypatch, date(2026, 3, 1))
    row = await _schedule_row(client, headers, arrivals[0], "FMD")
    assert (row["last_done"], row["booster_due"], row["next_due"], row["status"]) == (
        "2026-01-01",
        "2026-01-01",
        "2026-07-01",
        "DONE",
    )
    # Goat Pox, PPR, January's kids' round and March's FMD round, each once.
    assert len(await herd_health_rounds(farm_id)) == 4


async def test_r3_eligibility_probe_is_per_farm(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A farm stocked only by a batch in quarantine defers its herd rounds
    even when another farm on the same sweep has an established herd; the
    other farm's rounds target only its own herd and report only its own
    quarantine stock.
    herd-vaccines-01-cadence re-baseline: on 1 November the mixed farm's
    rounds are its first PPR and Goat Pox rounds (it has had no 15 December
    round), not a November Goat Pox round and an anniversary PPR round."""
    only_batch = await owner_with_farm(client, email="r3-a@farm.in", farm_name="R3 batch farm")
    mixed = await owner_with_farm(client, email="r3-b@farm.in", farm_name="R3 mixed farm")
    only_batch_id = int(only_batch["X-Farm-Id"])
    mixed_id = int(mixed["X-Farm-Id"])
    await purchase_batch(client, only_batch, date(2026, 10, 28), count=2)
    herd = json_int((await make_animal(client, mixed, "R3-MIXED-HERD"))["id"])
    mixed_batch = await purchase_batch(client, mixed, date(2026, 10, 28), count=3)

    freeze_business_date(monkeypatch, date(2026, 11, 1))
    for farm_id in (only_batch_id, mixed_id, only_batch_id):
        await run_ensure(farm_id)

    assert await herd_health_rounds(only_batch_id) == []
    rounds = await herd_health_rounds(mixed_id)
    assert {task.title_key for task in rounds} == {"goat_pox_first_round", "ppr_first_round"}
    for task in rounds:
        assert await _targets(task.id) == [herd]
        body = await _progress(client, mixed, task.id)
        assert body["quarantine_animals"] == len(await _batch_animals(mixed_batch))
        assert body["available_additions"] == 0


async def test_r3_arrival_added_to_a_ccpp_round_in_quarantine_is_dosed_through_it(
    client: httpx.AsyncClient,
) -> None:
    """CCPP is not in the quarantine protocol, so an owner may still add an
    arrival to the CCPP round by hand. Nothing is pre-credited for it; the
    crew doses it through the round by batch scope (which offers only the
    added member, not its unadded batch-mate) and the herd by bucket scope;
    the round then closes, and neither dose reads as an earlier
    (pre-credited) dose."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    herd = json_int((await make_animal(client, headers, "R3-CCPP-HERD"))["id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=12), count=2)
    arrival, _other = await _batch_animals(batch_id)
    await _protocol_dose(client, headers, farm_id, batch_id, "quarantine_ppr_vaccine")
    task_id = await _snapshot(farm_id, CCPP_ROUND, today())
    assert await _targets(task_id) == [herd]

    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        # hfu-04: a batch animal still in quarantine needs the vet's order.
        json={
            "animal_ids": [arrival],
            "reason": "Quarantine protocol has no CCPP",
            "quarantine_acknowledged": True,
        },
    )
    assert added.status_code == 200, added.text
    body = json_object(added.json())
    assert (body["total_targets"], body["covered_targets"], body["remaining_units"]) == (2, 0, 2)
    assert body["quarantine_animals"] == 1
    assert await _coverage(task_id) == {}

    for scope in (
        {"scope": "batch", "purchase_batch_id": batch_id},
        {"scope": "bucket", "bucket": "FOUNDATION"},
    ):
        preview = await client.post(
            "/api/health/events/preview",
            headers=headers,
            json={**scope, "task_id": task_id, "round_component": "CCPP"},
        )
        assert preview.status_code == 200, preview.text
        expected = preview.json()["target_animal_ids"]
        assert expected == ([arrival] if scope["scope"] == "batch" else [herd])
        recorded = await client.post(
            "/api/health/events",
            headers=headers,
            json={
                **scope,
                "expected_animal_ids": expected,
                "type": "VACCINE",
                "disease_target": "CCPP",
                "product_name": "CCPP vaccine",
                "task_id": task_id,
                "date": today().isoformat(),
            },
        )
        assert recorded.status_code == 201, recorded.text
    assert (await _task(task_id)).status == "DONE"
    final = await _progress(client, headers, task_id)
    assert {
        json_int(target["animal_id"]): (
            target["covered_components"],
            target["earlier_dose_components"],
        )
        for target in final["targets"]
    } == {herd: (["CCPP"], []), arrival: (["CCPP"], [])}


# ---------------------------------------------------------------------------
# Verification round 4
# ---------------------------------------------------------------------------
def _round_view(body: dict[str, Any]) -> dict[int, tuple[list[str], list[str]]]:
    """Each target's (covered, earlier-dose) components from a progress read."""
    return {
        json_int(target["animal_id"]): (
            list(target["covered_components"]),
            list(target["earlier_dose_components"]),
        )
        for target in json_objects(body["targets"])
    }


async def _round_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    component: str,
    on: date,
    *,
    category: str = "VACCINE",
    bucket: str = "FOUNDATION",
) -> list[int]:
    """Dose the round's open members for one component by bucket scope, the
    way the round panel does: preview, then record exactly that set."""
    preview = await client.post(
        "/api/health/events/preview",
        headers=headers,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": component,
        },
    )
    assert preview.status_code == 200, preview.text
    expected = [json_int(animal_id) for animal_id in preview.json()["target_animal_ids"]]
    recorded = await client.post(
        "/api/health/events",
        headers=headers,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": expected,
            "type": category,
            "disease_target": component,
            "product_name": "Round-4 round dose",
            "task_id": task_id,
            "date": on.isoformat(),
        },
    )
    assert recorded.status_code == 201, recorded.text
    return expected


async def test_r4_premonsoon_round_asks_each_animal_only_for_what_its_schedule_says_is_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end through the API, on the 1 May 2026 ET+HS round.

    * A Bakrid male: ET primed (Oct + Nov 2025), the November booster carries
      the vet's 6-monthly next-due of 25 April, so ET is OVERDUE on 1 May; a
      department-camp HS dose on 21 April (lone, booster due 19 May, 28 days
      since health-07) is still protecting him. The round must ask him for
      ET only.
    * A doe: ET primed in March and April 2026, no vet date (ET DONE until
      next April), no HS at all. The round must ask her for HS only.
      (hfu-08 re-baseline: her doses were October and November 2025; under
      the reach rule a November dose no longer reaches the next May round,
      register Q1, so the round would ask her ET too.)

    The round's preview for each component must offer exactly those animals,
    the crew's two doses must close the round, and afterwards each animal's
    schedule must agree with what the round recorded (ET DONE for the male,
    HS primed-but-booster-ahead for the doe). The panel must list as
    "earlier dose" only the pre-credited component, never the crew's dose.

    dated-repeats-and-young-stock-guards re-baseline: the doe is in
    FOUNDATION with no service, a young female the farm protocol repeats ET
    for every 4 months (register KNOWN-GAP), so her schedule shows 1 August
    2026 (4 months after the 5 April dose, on the 1st) instead of the
    template's yearly date; still DONE on 1 May, and the round still credits
    her ET (the date is more than 28 days after the round's day).

    herd-vaccines-01-cadence re-baseline: the 1 May round asks ET only (no
    cadence round asks HS), so HS goes through an HS round the farm declares
    the same day: the May round asks the male ET and credits the doe's; the
    farm's HS round credits the male's camp dose and asks the doe HS. Each
    crew dose closes its round, and the schedules agree as before."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    male = json_int((await make_animal(client, headers, "R4-ETHS-MALE", sex="M"))["id"])
    doe = json_int((await make_animal(client, headers, "R4-ETHS-DOE"))["id"])
    await _vet_dose(client, headers, male, ET, date(2025, 10, 20), next_due=None)
    await _vet_dose(client, headers, male, ET, date(2025, 11, 14), next_due=date(2026, 4, 25))
    await _vet_dose(client, headers, doe, ET, date(2026, 3, 1), next_due=None)
    await _vet_dose(client, headers, doe, ET, date(2026, 4, 5), next_due=None)
    camp_hs = await _dose(client, headers, male, HS, date(2026, 4, 21))

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    (premonsoon,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert premonsoon.title_args["components"] == [ET]
    assert await _targets(premonsoon.id) == sorted([male, doe])
    assert set(await _coverage(premonsoon.id)) == {(doe, ET)}
    assert await _counts(premonsoon.id) == (2, 0, 1, 1)
    hs_round = await _snapshot(farm_id, "HS round (2026)", date(2026, 5, 1))
    assert await _targets(hs_round) == sorted([male, doe])
    coverage = await _coverage(hs_round)
    assert set(coverage) == {(male, HS)}
    assert coverage[(male, HS)] == camp_hs
    assert await _counts(hs_round) == (2, 0, 1, 1)

    body = await _progress(client, headers, premonsoon.id)
    assert body["task_status"] == "PENDING"
    assert _round_view(body) == {male: ([], []), doe: ([ET], [ET])}
    assert _demanded(body, ET) == {male}
    hs_body = await _progress(client, headers, hs_round)
    assert hs_body["task_status"] == "PENDING"
    assert _round_view(hs_body) == {male: ([HS], [HS]), doe: ([], [])}
    assert _demanded(hs_body, HS) == {doe}

    _freeze_schedule_day(monkeypatch, date(2026, 5, 1))
    male_et = await _schedule_row(client, headers, male, ET)
    male_hs = await _schedule_row(client, headers, male, HS)
    doe_et = await _schedule_row(client, headers, doe, ET)
    assert (male_et["next_due"], male_et["status"]) == ("2026-04-25", "OVERDUE")
    assert (male_hs["booster_due"], male_hs["status"]) == ("2026-05-19", "DONE")
    assert (doe_et["next_due"], doe_et["status"]) == ("2026-08-01", "DONE")

    # The Bakrid male is in MALE_KIDS: FOUNDATION, the doelings' pen, takes
    # no new male (UI decision 7).
    assert await _round_dose(
        client, headers, premonsoon.id, ET, date(2026, 5, 1), bucket="MALE_KIDS"
    ) == [male]
    assert (await _task(premonsoon.id)).status == "DONE"
    assert await _round_dose(client, headers, hs_round, HS, date(2026, 5, 1)) == [doe]
    assert (await _task(hs_round)).status == "DONE"
    final = await _progress(client, headers, premonsoon.id)
    assert _round_view(final) == {male: ([ET], []), doe: ([ET], [ET])}
    hs_final = await _progress(client, headers, hs_round)
    assert _round_view(hs_final) == {male: ([HS], [HS]), doe: ([HS], [])}

    male_et_after = await _schedule_row(client, headers, male, ET)
    assert (male_et_after["last_done"], male_et_after["status"]) == ("2026-05-01", "DONE")
    doe_hs_after = await _schedule_row(client, headers, doe, HS)
    assert (doe_hs_after["last_done"], doe_hs_after["booster_due"], doe_hs_after["status"]) == (
        "2026-05-01",
        "2026-05-29",
        "DONE",
    )


async def test_r4_same_day_doses_the_round_reads_its_latest_entry_the_schedule_reads_as_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two FMD entries for one animal on the same day (a worker's entry and
    the vet's own entry with a next-due date). The September round reads the
    latest entry by (date, id):

    * the vet's entry recorded second, its 15 August date passed: the round
      asks, and the schedule is OVERDUE;
    * the vet's entry recorded first, the worker's plain entry second: the
      round counts the plain entry.

    health-07 (register H07-VALUES): the schedule reads entries less than 14
    days apart as one dose and takes the vet's date from either, so it shows
    the second animal OVERDUE on 15 August too. hfu-08 brings the same rule
    to the round's credit: it reads the two entries as one dose with the
    vet's passed date and asks both animals (before, it credited the plain
    second entry, which the schedule did not)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    vet_last = json_int((await make_animal(client, headers, "R4-FMD-VET-LAST"))["id"])
    vet_first = json_int((await make_animal(client, headers, "R4-FMD-VET-FIRST"))["id"])
    dose_day = date(2026, 7, 1)
    vet_due = date(2026, 8, 15)
    await _vet_dose(client, headers, vet_last, "FMD", dose_day, next_due=None)
    await _vet_dose(client, headers, vet_last, "FMD", dose_day, next_due=vet_due)
    await _vet_dose(client, headers, vet_first, "FMD", dose_day, next_due=vet_due)
    plain_second = await _vet_dose(client, headers, vet_first, "FMD", dose_day, next_due=None)

    freeze_business_date(monkeypatch, date(2026, 9, 1))
    await run_ensure(farm_id)
    (september,) = await herd_rounds(farm_id, "fmd_vaccination_round")
    assert await _targets(september.id) == sorted([vet_last, vet_first])

    _freeze_schedule_day(monkeypatch, date(2026, 9, 1))
    last_row = await _schedule_row(client, headers, vet_last, "FMD")
    first_row = await _schedule_row(client, headers, vet_first, "FMD")
    assert (last_row["next_due"], last_row["status"]) == ("2026-08-15", "OVERDUE")
    assert (first_row["next_due"], first_row["status"]) == ("2026-08-15", "OVERDUE")

    assert plain_second
    assert await _coverage(september.id) == {}
    assert (await _task(september.id)).status == "PENDING"
    assert await _counts(september.id) == (2, 0, 0, 2)


async def test_r4_a_vet_date_on_another_programme_never_ends_this_programmes_credit(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A doe primed for ET in March and April (ET DONE until next April on
    her schedule) gets a tetanus shot with a vet-set next-due date that has
    passed by 1 May. Tetanus is another programme: the ET+HS round's ET
    credit is decided by her latest ET-containing dose alone, so ET stays
    credited from the April dose and the round asks her only for HS.

    hfu-08 re-baseline (register Q4): a pre-kidding ET+TT dose is an ET dose
    now, so it is no other programme. A second doe's pre-kidding dose with a
    vet-set next-due date that has passed by 1 May is her latest ET dose:
    her schedule shows ET OVERDUE, and the round asks her for ET too. (The
    first doe's ET doses were October and November 2025, which under the
    reach rule no longer reach the next May round.)"""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = json_int((await make_animal(client, headers, "R4-TT-DOE"))["id"])
    await _vet_dose(client, headers, doe, ET, date(2026, 3, 1), next_due=None)
    april = await _vet_dose(client, headers, doe, ET, date(2026, 4, 5), next_due=None)
    await _vet_dose(
        client, headers, doe, "Tetanus (TT)", date(2026, 4, 12), next_due=date(2026, 4, 27)
    )
    pregnant = json_int((await make_animal(client, headers, "R4-PREKID-DOE"))["id"])
    await _vet_dose(client, headers, pregnant, ET, date(2026, 2, 20), next_due=None)
    await _vet_dose(client, headers, pregnant, ET, date(2026, 3, 20), next_due=None)
    await _vet_dose(
        client,
        headers,
        pregnant,
        "ET + TT pre-kidding",
        date(2026, 4, 10),
        next_due=date(2026, 4, 25),
    )

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    (premonsoon,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    _freeze_schedule_day(monkeypatch, date(2026, 5, 1))
    et_row = await _schedule_row(client, headers, doe, ET)
    assert (et_row["last_done"], et_row["status"]) == ("2026-04-05", "DONE")
    pregnant_row = await _schedule_row(client, headers, pregnant, ET)
    assert (pregnant_row["last_done"], pregnant_row["next_due"], pregnant_row["status"]) == (
        "2026-04-10",
        "2026-04-25",
        "OVERDUE",
    )
    assert await _coverage(premonsoon.id) == {(doe, ET): april}
    body = await _progress(client, headers, premonsoon.id)
    assert _demanded(body, ET) == {pregnant}
    assert _demanded(body, HS) == {doe, pregnant}


@pytest.mark.parametrize(
    "redrench_due_offset_days",
    [
        pytest.param(-5, id="vet-repeat-passed-before-release"),
        pytest.param(0, id="vet-repeat-due-on-release-day"),
        pytest.param(12, id="vet-repeat-still-ahead"),
    ],
)
async def test_r4_deferred_deworming_round_follows_a_vet_ordered_quarantine_redrench(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    redrench_due_offset_days: int,
) -> None:
    """The owner's first batch (24 Nov, the farm's only stock). Research
    (WormBoss quarantine drench, research-validation.md) has the vet check
    egg counts about 14 days after the day-4 drench and re-drench a
    positive animal. Here one arrival is re-drenched on 12 Dec with a
    vet-ordered repeat date relative to release day.

    On release the deferred June deworming round is issued. Its batch
    mates are credited from the day-4 protocol drench; the re-drenched
    arrival's latest dose is the vet's, so the round credits it only while
    the vet's repeat is still ahead, exactly as its schedule shows DONE or
    OVERDUE. Repeated sweeps never issue a second round.

    cadence-jan27 re-baseline: this used the January round (a batch of
    24 Nov, re-drenched 12 Dec, released 7 Jan); January has no deworming
    round any more (register Q8), so the batch comes on 24 Apr, is
    re-drenched on 12 May and released on 7 Jun, into June's round.

    health-07 re-baseline (register CAL-DEWORMING, H07-TIERS): deworming has
    no repeat interval, so the June round credits no earlier drench, the
    day-4 protocol drench and the vet's re-drench alike: it asks all three
    arrivals. The re-drenched arrival's schedule reads DONE until the vet's
    repeat date and UPCOMING after it (TRIGGERED, never OVERDUE)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2026, 4, 20))
    batch_id = await purchase_batch(client, headers, date(2026, 4, 24), count=3)
    arrivals = await _batch_animals(batch_id)
    release_day = next(
        task.due_date
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id and task.category == "BUCKET_MOVE"
    )
    assert release_day == date(2026, 6, 7)
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    redrenched, *mates = arrivals
    vet_repeat = release_day + timedelta(days=redrench_due_offset_days)
    redrench = await _vet_dose(
        client,
        headers,
        redrenched,
        "Deworming",
        date(2026, 5, 12),
        next_due=vet_repeat,
        event_type="DEWORMING",
    )

    for _ in range(3):
        freeze_business_date(monkeypatch, release_day)
        await run_ensure(farm_id)
    (june,) = await herd_rounds(farm_id, "deworming_round")
    assert june.title_args is not None and june.title_args["month"] == "June"
    assert await _targets(june.id) == arrivals

    _freeze_schedule_day(monkeypatch, release_day)
    row = await _schedule_row(client, headers, redrenched, "Deworming")
    assert (row["last_done"], row["next_due"]) == ("2026-05-12", vet_repeat.isoformat())
    assert row["status"] == ("DONE" if vet_repeat >= release_day else "UPCOMING")

    assert await _coverage(june.id) == {}
    body = await _progress(client, headers, june.id)
    assert _demanded(body, "Deworming") == {redrenched, *mates}
    assert await _counts(june.id) == (3, 0, 0, 3)
    assert redrench and protocol["quarantine_deworm"]


async def test_r4_started_deworming_round_skips_quarantine_and_asks_the_vet_ordered_repeat(
    client: httpx.AsyncClient,
) -> None:
    """An operator's own herd deworming duty, started from the round panel
    (the start route, pre-credited as of the farm's business date):

    * the batch in quarantine is left to its protocol and only reported;
    * health-07 (register CAL-DEWORMING): deworming has no repeat interval,
      so no earlier drench is credited: a doe drenched 20 days ago is asked,
      and so is a doe whose vet-ordered repeat fell due 3 days ago (her
      schedule shows UPCOMING: deworming is TRIGGERED, never OVERDUE).

    Excluding both by hand with a reason then closes the round, attributed
    to the person who excluded them, not to nobody."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    plain = json_int((await make_animal(client, headers, "R4-START-PLAIN"))["id"])
    repeat_due = json_int((await make_animal(client, headers, "R4-START-REPEAT"))["id"])
    day = today()
    drench_day = day - timedelta(days=20)
    await _vet_dose(
        client, headers, plain, "Deworming", drench_day, next_due=None, event_type="DEWORMING"
    )
    await _vet_dose(
        client,
        headers,
        repeat_due,
        "Deworming",
        drench_day,
        next_due=day - timedelta(days=3),
        event_type="DEWORMING",
    )
    batch_id = await purchase_batch(client, headers, day - timedelta(days=5), count=2)
    assert len(await _batch_animals(batch_id)) == 2
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="Deworming round — all animals (operator duty)",
            due_date=day,
            category="DEWORMING",
            status="PENDING",
            auto_generated=False,
        )
        db.add(task)
        await db.commit()
        task_id = task.id

    before = await _progress(client, headers, task_id)
    assert (before["initialized"], before["available_additions"], before["quarantine_animals"]) == (
        False,
        2,
        2,
    )
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 200, started.text
    body = json_object(started.json())
    assert body["task_status"] == "PENDING"
    assert (body["total_targets"], body["covered_targets"], body["remaining_units"]) == (2, 0, 2)
    assert body["quarantine_animals"] == 2
    assert _round_view(body) == {plain: ([], []), repeat_due: ([], [])}
    assert await _coverage(task_id) == {}
    row = await _schedule_row(client, headers, repeat_due, "Deworming")
    assert (row["next_due"], row["status"]) == ((day - timedelta(days=3)).isoformat(), "UPCOMING")

    excluded = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        headers=headers,
        json={"animal_ids": [repeat_due], "reason": "Vet repeat drench given on her own duty"},
    )
    assert excluded.status_code == 200, excluded.text
    assert (await _task(task_id)).status == "PENDING"
    excluded = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        headers=headers,
        json={"animal_ids": [plain], "reason": "Drenched 20 days ago, no worm check due"},
    )
    assert excluded.status_code == 200, excluded.text
    closed = await _task(task_id)
    assert closed.status == "DONE"
    assert closed.completed_by_id is not None
