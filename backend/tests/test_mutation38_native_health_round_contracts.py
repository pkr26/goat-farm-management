"""Actual stored round cohorts keep native admission and treatment evidence exact."""

import sys
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_sessionmaker
from app.models import HealthRound, HealthRoundCoverage, HealthRoundTarget, Task
from app.services.health import SEEDED_PROGRAMMES
from app.services.health_rounds import (
    dated_repeat_floor,
    earliest_reaching_dose_day,
    ensure_round_snapshot,
    is_herd_round,
    reach_threshold,
    recorded_components,
    require_round_targets,
    round_counts,
    round_is_complete,
)
from app.utils import add_months, today, utcnow

from . import test_health_safety
from .business_day import pin_business_day
from .conftest import owner_with_farm
from .test_cadence import purchase_batch, work_quarantine_protocol
from .test_health_extended import make_animal
from .test_health_safety import _seed_herd_round_task
from .type_helpers import Headers, json_int

# hfu-08 verification round 1: the reach rule reads the calendar (a round on
# day S looks to the programme's next whole-herd round after S), so a test
# whose doses are derived from today() pins the business day to a day of the
# FMD and ET cycles where its premise holds (pin_business_day).
MID_CYCLE = date(2026, 6, 15)
SEEDED = {programme.name: programme for programme in SEEDED_PROGRAMMES}


def pin_mid_cycle(monkeypatch: pytest.MonkeyPatch) -> date:
    """Pin the farm's business day to MID_CYCLE, for the app and for this
    module's and the round seeder's today()."""
    return pin_business_day(
        monkeypatch, MID_CYCLE, modules=(sys.modules[__name__], test_health_safety)
    )


async def _snapshot_pending_programme(
    db: AsyncSession, farm_id: int, title: str, category: str = "VACCINE"
) -> tuple[Task, HealthRound]:
    task = Task(
        farm_id=farm_id,
        title=title,
        due_date=today(),
        category=category,
        status="PENDING",
        auto_generated=True,
    )
    db.add(task)
    await db.flush()
    # Insertion owns the creation lock; retain the documented task mutex too.
    task = (await db.execute(select(Task).where(Task.id == task.id).with_for_update())).scalar_one()
    assert is_herd_round(task) is True
    try:
        round_ = await ensure_round_snapshot(db, task)
    except ValueError as exc:
        pytest.fail(f"A recognized pending herd programme must snapshot successfully: {exc}")
    return task, round_


@pytest.mark.parametrize(
    ("category", "title", "component"),
    [("VACCINE", "PPR round", "PPR"), ("DEWORMING", "Scheduled deworming", "Deworming")],
    ids=["vaccine", "deworming"],
)
async def test_native_pending_snapshot_retains_exact_farm_members_and_initial_provenance(
    client: httpx.AsyncClient, category: str, title: str, component: str
) -> None:
    headers = await owner_with_farm(client)
    first = await make_animal(client, headers, tag="NATIVE-SNAPSHOT-A")
    second = await make_animal(client, headers, tag="NATIVE-SNAPSHOT-B")
    other = await owner_with_farm(client, email="native-round-other@example.com")
    await make_animal(client, other, tag="NATIVE-SNAPSHOT-FOREIGN")
    async with get_sessionmaker()() as db:
        task, round_ = await _snapshot_pending_programme(
            db, int(headers["X-Farm-Id"]), title, category
        )
        assert round_.task_id == task.id and round_.farm_id == task.farm_id
        assert round_.required_components == [component]
        rows = list(
            (
                await db.execute(
                    select(HealthRoundTarget)
                    .where(HealthRoundTarget.task_id == task.id)
                    .order_by(HealthRoundTarget.animal_id)
                )
            ).scalars()
        )
        assert [row.animal_id for row in rows] == [first["id"], second["id"]]
        assert all(row.farm_id == task.farm_id for row in rows)
        assert all(row.added_at == round_.snapshot_at for row in rows)
        assert all(row.added_by_id is None and row.inclusion_reason is None for row in rows)
        assert await ensure_round_snapshot(db, task) is round_
        assert await round_counts(db, round_) == (2, 0, 0, 2)
        await db.commit()


async def test_native_snapshot_rejects_a_real_skipped_duty_without_backfilling(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, tag="NATIVE-SKIPPED-ROUND")
    task_id = await _seed_herd_round_task(headers, "PPR round", initialize=False)
    skipped = await client.post(
        f"/api/tasks/{task_id}/skip",
        headers=headers,
        json={"reason": "Programme postponed before any declared cohort"},
    )
    assert skipped.status_code == 200, skipped.text
    async with get_sessionmaker()() as db:
        task = (
            await db.execute(select(Task).where(Task.id == task_id).with_for_update())
        ).scalar_one()
        assert task.status == "SKIPPED" and task.skipped_at is not None
        with pytest.raises(ValueError, match="Only a pending herd health duty can start a round"):
            await ensure_round_snapshot(db, task)
        assert await db.get(HealthRound, task_id) is None
        assert (
            list(
                (
                    await db.execute(
                        select(HealthRoundTarget).where(HealthRoundTarget.task_id == task_id)
                    )
                ).scalars()
            )
            == []
        )


async def test_native_empty_farm_is_not_completed_treatment_evidence(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="PPR round",
            due_date=today(),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        # health-02: an empty cohort could never be completed, so no snapshot
        # is minted for it at all.
        with pytest.raises(ValueError, match="No active animal outside batch quarantine"):
            await ensure_round_snapshot(db, task)
        await db.rollback()
    async with get_sessionmaker()() as db:
        # A retained empty declaration (legacy shape) is still no evidence of
        # a completed treatment round.
        task = Task(
            farm_id=farm_id,
            title="PPR round",
            due_date=today(),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        round_ = HealthRound(
            farm_id=farm_id, task_id=task.id, snapshot_at=utcnow(), required_components=["PPR"]
        )
        db.add(round_)
        await db.flush()
        assert await round_counts(db, round_) == (0, 0, 0, 0)
        assert await round_is_complete(db, round_) is False
        await db.rollback()


@pytest.mark.parametrize("target", ["", "   "], ids=["empty", "whitespace"])
async def test_native_blank_evidence_names_one_actual_required_component(
    client: httpx.AsyncClient, target: str
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, tag="NATIVE-COMPONENT")
    async with get_sessionmaker()() as db:
        _, round_ = await _snapshot_pending_programme(
            db, int(headers["X-Farm-Id"]), "ET + HS pre-monsoon round"
        )
        try:
            components = recorded_components(round_, target, "Haemorrhagic Septicaemia (HS)")
        except ValueError as exc:
            pytest.fail(f"Blank evidence can name its actual selected HS component: {exc}")
        assert components == ["Haemorrhagic Septicaemia (HS)"]
        with pytest.raises(ValueError, match="required round component"):
            recorded_components(round_, target, "PPR")
        assert recorded_components(round_, "ET + HS", None) == round_.required_components


async def _record_round_component(
    client: httpx.AsyncClient, headers: Headers, task_id: int, component: str
) -> list[int]:
    reviewed = await client.post(
        "/api/health/events/preview",
        headers=headers,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "round_component": component,
        },
    )
    assert reviewed.status_code == 200, reviewed.text
    ids: list[int] = reviewed.json()["target_animal_ids"]
    recorded = await client.post(
        "/api/health/events",
        headers=headers,
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": task_id,
            "expected_animal_ids": ids,
            "type": "VACCINE",
            "disease_target": component,
            "schedule_template_name": component,
        },
    )
    assert recorded.status_code == 201, recorded.text
    assert [event["animal_id"] for event in recorded.json()] == ids
    return ids


async def test_native_round_admission_and_coverage_use_the_exact_exclusion_cohort(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    first = await make_animal(client, headers, tag="NATIVE-COHORT-A")
    second = await make_animal(client, headers, tag="NATIVE-COHORT-B")
    third = await make_animal(client, headers, tag="NATIVE-COHORT-C")
    async with get_sessionmaker()() as db:
        first_task, _ = await _snapshot_pending_programme(
            db, int(headers["X-Farm-Id"]), "ET + HS pre-monsoon round"
        )
        second_task, _ = await _snapshot_pending_programme(
            db, int(headers["X-Farm-Id"]), "PPR round"
        )
        task_a_id, task_b_id = first_task.id, second_task.id
        await db.commit()
    for task_id, animal_id in ((task_a_id, first["id"]), (task_b_id, second["id"])):
        excluded = await client.post(
            f"/api/health/rounds/{task_id}/exclusions",
            headers=headers,
            json={"animal_ids": [animal_id], "reason": "Vet deferred this exact round membership"},
        )
        assert excluded.status_code == 200, excluded.text
    expected = [second["id"], third["id"]]
    hs = "Haemorrhagic Septicaemia (HS)"
    assert await _record_round_component(client, headers, task_a_id, hs) == expected
    async with get_sessionmaker()() as db:
        round_a = await db.get(HealthRound, task_a_id)
        assert round_a is not None
        assert await round_counts(db, round_a) == (3, 1, 0, 2)
        # Two actual HS events already cover these members. A duplicate check
        # is about existence, independent of how many prior rows are returned.
        with pytest.raises(ValueError, match="already recorded"):
            await require_round_targets(db, round_a, expected, [hs])
        assert await round_is_complete(db, round_a) is False
    assert (
        await _record_round_component(client, headers, task_a_id, "Enterotoxaemia (ET)") == expected
    )
    async with get_sessionmaker()() as db:
        round_a = await db.get(HealthRound, task_a_id)
        task_a = await db.get(Task, task_a_id)
        assert round_a is not None and task_a is not None
        assert await round_counts(db, round_a) == (3, 1, 2, 0)
        assert await round_is_complete(db, round_a) is True
        assert task_a.status == "DONE" and task_a.completed_at is not None


async def _record_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    template: str,
    on: date,
    *,
    event_type: str = "VACCINE",
    vet_next_due: date | None = None,
    vet_confirmed: bool = False,
) -> int:
    payload: dict[str, object] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": event_type,
        "disease_target": template,
        "schedule_template_name": template,
        "product_name": "Off-round dose",
        "date": on.isoformat(),
    }
    if vet_next_due is not None:
        payload["next_due_date"] = vet_next_due.isoformat()
        payload["next_due_authority"] = "Farm vet prescription"
    if vet_confirmed:
        # hfu-16: a vet date closer to the dose than the programme's
        # earliest booster ask is saved only once confirmed.
        payload["next_due_short_acknowledged"] = True
    recorded = await client.post("/api/health/events", headers=headers, json=payload)
    assert recorded.status_code == 201, recorded.text
    return json_int(recorded.json()[0]["id"])


async def _schedule_status(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, template: str
) -> tuple[str, str | None]:
    schedule = await client.get(f"/api/health/schedule/{animal_id}", headers=headers)
    assert schedule.status_code == 200, schedule.text
    (row,) = [row for row in schedule.json()["rows"] if row["template_name"] == template]
    return row["status"], row["next_due"]


async def _coverage_rows(task_id: int) -> list[tuple[int, str, int]]:
    async with get_sessionmaker()() as db:
        return [
            (row.animal_id, row.component, row.health_event_id)
            for row in (
                await db.execute(
                    select(HealthRoundCoverage)
                    .where(HealthRoundCoverage.task_id == task_id)
                    .order_by(HealthRoundCoverage.animal_id, HealthRoundCoverage.component)
                )
            ).scalars()
        ]


async def test_native_snapshot_credits_only_a_matching_dose_that_reaches_the_next_round(
    client: httpx.AsyncClient,
) -> None:
    """FMD repeats every 6 months, so a dose whose repeat date reaches the
    next whole-herd FMD round (1 March or 1 September) less 28 days is
    credited (earliest_reaching_dose_day); one the day before, or a dose of
    another programme, is not. Every FMD animal here completed its primary
    course a year earlier, so only the window decides. (hfu-08 re-baseline,
    register Q1, the reach rule: before, a dose dated after the snapshot day
    less half the repeat interval, 3 months, was credited.)"""
    headers = await owner_with_farm(client)
    stale = await make_animal(client, headers, tag="CREDIT-STALE")
    recent = await make_animal(client, headers, tag="CREDIT-RECENT")
    other = await make_animal(client, headers, tag="CREDIT-OTHER-PROGRAMME")
    threshold = reach_threshold("FMD", today(), 6)
    assert threshold is not None
    boundary = earliest_reaching_dose_day(threshold, 6)
    for primed in (stale, recent):
        await _record_dose(client, headers, primed["id"], "FMD", add_months(today(), -12))
    await _record_dose(client, headers, stale["id"], "FMD", boundary - timedelta(days=1))
    credited = await _record_dose(client, headers, recent["id"], "FMD", boundary)
    await _record_dose(client, headers, other["id"], "PPR", today() - timedelta(days=2))
    async with get_sessionmaker()() as db:
        task, round_ = await _snapshot_pending_programme(
            db, int(headers["X-Farm-Id"]), "FMD vaccination round"
        )
        assert round_.required_components == ["FMD"]
        assert await round_counts(db, round_) == (3, 0, 1, 2)
        assert task.status == "PENDING"
        task_id = task.id
        await db.commit()
    assert await _coverage_rows(task_id) == [(recent["id"], "FMD", credited)]


async def test_native_et_hs_snapshot_credits_the_quarantine_et_course_and_asks_hs(
    client: httpx.AsyncClient,
) -> None:
    """quarantine-v2 round A, repair 1 re-baseline (S1, S9): released batch
    animals got ET + TT on quarantine days 4 and 25, a completed ET course
    (two doses 14 or more days apart), so the pre-monsoon ET + HS round
    credits their ET by the day-25 booster and asks HS only, exactly what the
    per-animal schedule asks (v1 gave one lone day-20 dose, not credited;
    this test was
    test_native_et_hs_snapshot_does_not_credit_a_lone_quarantine_et_tt_priming_dose)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    batch_id = await purchase_batch(client, headers, today() - timedelta(days=50))
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    assert len(protocol["quarantine_et_dose1"]) == len(protocol["quarantine_et_booster"]) == 3
    async with get_sessionmaker()() as db:
        task, round_ = await _snapshot_pending_programme(
            db, farm_id, "ET + HS pre-monsoon round (2026) — all animals"
        )
        assert await round_counts(db, round_) == (3, 0, 0, 3)
        task_id = task.id
        await db.commit()
    rows = await _coverage_rows(task_id)
    assert {component for _animal, component, _event in rows} == {"Enterotoxaemia (ET)"}
    assert {event for _animal, _component, event in rows} == set(protocol["quarantine_et_booster"])


# health-07 (register H07-VALUES): FMD and ET are boosted 4 weeks (28 days)
# after the first dose; Goat Pox, a live vaccine, has no booster.
BOOSTER_ROUNDS = pytest.mark.parametrize(
    ("template", "title"),
    [
        ("Enterotoxaemia (ET)", "ET + HS pre-monsoon round (2026) — all animals"),
        ("FMD", "FMD vaccination round"),
    ],
    ids=["et", "fmd"],
)


@BOOSTER_ROUNDS
async def test_native_booster_programme_credits_a_lone_dose_only_until_its_booster_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, template: str, title: str
) -> None:
    """A booster programme's lone first dose follows the per-animal
    schedule's booster date (dose + 4 weeks = 28 days as seeded). While
    that date is still after the snapshot day the animal owes nothing, so the
    dose is credited (a round dose now would be a premature second dose the
    schedule then counts as the booster). On the booster date and after it,
    the lone dose is not credited: the round's dose is the booster. A recent
    dose after an earlier one (the primary course) is credited; the earlier
    dose may be older than the window, and the latest dose in the window is
    the one credited. (Pinned to MID_CYCLE, where each credited dose's
    repeat reaches the next FMD or ET round less 28 days.)"""
    pin_mid_cycle(monkeypatch)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    lone = await make_animal(client, headers, tag="BOOSTER-LONE")
    due_today = await make_animal(client, headers, tag="BOOSTER-DUE-TODAY")
    ahead = await make_animal(client, headers, tag="BOOSTER-AHEAD")
    fresh = await make_animal(client, headers, tag="BOOSTER-FRESH")
    primed = await make_animal(client, headers, tag="BOOSTER-PRIMED")
    course = await make_animal(client, headers, tag="BOOSTER-COURSE")
    await _record_dose(client, headers, lone["id"], template, today() - timedelta(days=40))
    await _record_dose(client, headers, due_today["id"], template, today() - timedelta(days=28))
    credited_ahead = await _record_dose(
        client, headers, ahead["id"], template, today() - timedelta(days=27)
    )
    credited_fresh = await _record_dose(
        client, headers, fresh["id"], template, today() - timedelta(days=6)
    )
    await _record_dose(client, headers, primed["id"], template, add_months(today(), -14))
    credited_after_priming = await _record_dose(
        client, headers, primed["id"], template, today() - timedelta(days=40)
    )
    await _record_dose(client, headers, course["id"], template, today() - timedelta(days=60))
    credited_booster = await _record_dose(
        client, headers, course["id"], template, today() - timedelta(days=30)
    )
    async with get_sessionmaker()() as db:
        task, _round = await _snapshot_pending_programme(db, farm_id, title)
        task_id = task.id
        await db.commit()
    assert await _coverage_rows(task_id) == sorted(
        [
            (ahead["id"], template, credited_ahead),
            (fresh["id"], template, credited_fresh),
            (primed["id"], template, credited_after_priming),
            (course["id"], template, credited_booster),
        ]
    )
    # The round follows the per-animal schedule's booster date: it asks for
    # a dose only from the animal whose booster is overdue there and the one
    # whose booster falls due today; every credited animal still has its
    # booster ahead (or a completed course).
    schedule_rows: dict[int, tuple[str, str | None]] = {}
    for animal in (lone, due_today, ahead, fresh, primed, course):
        schedule = await client.get(f"/api/health/schedule/{animal['id']}", headers=headers)
        assert schedule.status_code == 200, schedule.text
        (row,) = [row for row in schedule.json()["rows"] if row["template_name"] == template]
        schedule_rows[animal["id"]] = (row["status"], row["next_due"])
    assert schedule_rows[lone["id"]][0] == "OVERDUE"
    assert schedule_rows[due_today["id"]] == ("DONE", today().isoformat())
    assert schedule_rows[ahead["id"]] == ("DONE", (today() + timedelta(days=1)).isoformat())
    assert schedule_rows[fresh["id"]] == ("DONE", (today() + timedelta(days=22)).isoformat())
    assert schedule_rows[primed["id"]][0] == "DONE"
    assert schedule_rows[course["id"]][0] == "DONE"


@pytest.mark.parametrize(
    ("template", "title", "category"),
    [
        ("PPR", "PPR round", "VACCINE"),
        ("Goat Pox", "Goat Pox round (2026)", "VACCINE"),
        ("CCPP", "CCPP round (2026)", "VACCINE"),
    ],
    ids=["ppr", "goat-pox", "ccpp"],
)
async def test_native_programme_without_a_booster_credits_a_lone_recent_dose(
    client: httpx.AsyncClient, template: str, title: str, category: str
) -> None:
    """PPR, Goat Pox (live vaccines, no booster since health-07) and CCPP
    have no booster interval: one recent dose is a complete course, so the
    round never asks for a second (live above all) dose."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    animal = await make_animal(client, headers, tag="NO-BOOSTER")
    dose = await _record_dose(
        client, headers, animal["id"], template, today() - timedelta(days=20), event_type=category
    )
    async with get_sessionmaker()() as db:
        task, round_ = await _snapshot_pending_programme(db, farm_id, title, category)
        assert await round_counts(db, round_) == (1, 0, 1, 0)
        task_id = task.id
        await db.commit()
    assert await _coverage_rows(task_id) == [(animal["id"], template, dose)]


async def test_native_deworming_round_credits_no_earlier_drench(
    client: httpx.AsyncClient,
) -> None:
    """health-07 (register CAL-DEWORMING): deworming has no repeat interval,
    so a round credits no earlier drench, however recent: the round asks
    every animal it lists."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    animal = await make_animal(client, headers, tag="NO-DRENCH-CREDIT")
    await _record_dose(
        client,
        headers,
        animal["id"],
        "Deworming",
        today() - timedelta(days=20),
        event_type="DEWORMING",
    )
    async with get_sessionmaker()() as db:
        task, round_ = await _snapshot_pending_programme(
            db, farm_id, "Scheduled deworming", "DEWORMING"
        )
        assert await round_counts(db, round_) == (1, 0, 0, 1)
        task_id = task.id
        await db.commit()
    assert await _coverage_rows(task_id) == []


async def test_native_fully_precovered_round_closes_done_without_an_actor(
    client: httpx.AsyncClient,
) -> None:
    """Every target already holds a qualifying recent dose: starting the round
    closes it from that evidence, attributed to nobody, instead of asking the
    crew to dose the herd again."""
    headers = await owner_with_farm(client)
    first = await make_animal(client, headers, tag="PRECOVERED-A")
    second = await make_animal(client, headers, tag="PRECOVERED-B")
    for animal in (first, second):
        await _record_dose(client, headers, animal["id"], "PPR", today() - timedelta(days=10))
    task_id = await _seed_herd_round_task(
        headers, "PPR vaccination round — all animals", initialize=False
    )
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["task_status"] == "DONE"
    assert (body["total_targets"], body["covered_targets"], body["remaining_units"]) == (2, 2, 0)
    assert {tuple(target["earlier_dose_components"]) for target in body["targets"]} == {("PPR",)}
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        assert task.status == "DONE" and task.completed_by_id is None
        assert task.completed_at is not None


async def test_native_snapshot_leaves_batch_quarantine_to_its_protocol(
    client: httpx.AsyncClient,
) -> None:
    """A purchase batch in quarantine is never part of a herd cohort; a farm
    whose only animals are such a batch gets no (uncompletable) cohort."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await purchase_batch(client, headers, today() - timedelta(days=2))
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="PPR round",
            due_date=today(),
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        with pytest.raises(ValueError, match="No active animal outside batch quarantine"):
            await ensure_round_snapshot(db, task)
        await db.rollback()
    herd = await make_animal(client, headers, tag="ESTABLISHED-HERD")
    async with get_sessionmaker()() as db:
        task, round_ = await _snapshot_pending_programme(db, farm_id, "PPR round")
        targets = list(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id).where(HealthRoundTarget.task_id == task.id)
                )
            ).scalars()
        )
        assert targets == [herd["id"]]
        assert await round_counts(db, round_) == (1, 0, 0, 1)
        await db.commit()


async def test_native_explicit_addition_is_credited_like_a_snapshot_member(
    client: httpx.AsyncClient,
) -> None:
    """A member added by hand gets the same credit for a recent dose, as of
    the addition day: its recent ET booster (after an ET primary dose last
    year) covers the ET half of the pre-monsoon round, so only HS is asked of
    it, and the panel says so. A released arrival's lone quarantine ET+TT
    dose 20 days ago still has its booster 8 days ahead (28 days since
    health-07), so it covers ET as well (no premature second dose). One
    whose lone ET dose is 30 days old is past its booster date: the round
    gives it the ET booster as well as HS."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, tag="ADD-HERD")
    task_id = await _seed_herd_round_task(headers, "ET + HS pre-monsoon round (2026) — all animals")
    arrival = await make_animal(client, headers, tag="ADD-RELEASED")
    booster_ahead = await make_animal(client, headers, tag="ADD-BOOSTER-AHEAD")
    booster_due = await make_animal(client, headers, tag="ADD-BOOSTER-OVERDUE")
    await _record_dose(
        client, headers, arrival["id"], "Enterotoxaemia (ET)", add_months(today(), -12)
    )
    et_dose = await _record_dose(
        client, headers, arrival["id"], "Enterotoxaemia (ET)", today() - timedelta(days=20)
    )
    priming_dose = await _record_dose(
        client, headers, booster_ahead["id"], "Enterotoxaemia (ET)", today() - timedelta(days=20)
    )
    await _record_dose(
        client, headers, booster_due["id"], "Enterotoxaemia (ET)", today() - timedelta(days=30)
    )
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        json={
            "animal_ids": [arrival["id"], booster_ahead["id"], booster_due["id"]],
            "reason": "Released from quarantine batch",
        },
    )
    assert added.status_code == 200, added.text
    body = added.json()
    assert (body["total_targets"], body["covered_targets"], body["remaining_units"]) == (4, 0, 6)
    for credited in (arrival, booster_ahead):
        row = next(target for target in body["targets"] if target["animal_id"] == credited["id"])
        assert row["covered_components"] == ["Enterotoxaemia (ET)"]
        assert row["earlier_dose_components"] == ["Enterotoxaemia (ET)"]
    lone = next(target for target in body["targets"] if target["animal_id"] == booster_due["id"])
    assert (lone["covered_components"], lone["earlier_dose_components"]) == ([], [])
    assert await _coverage_rows(task_id) == sorted(
        [
            (arrival["id"], "Enterotoxaemia (ET)", et_dose),
            (booster_ahead["id"], "Enterotoxaemia (ET)", priming_dose),
        ]
    )


@BOOSTER_ROUNDS
async def test_native_booster_programme_follows_a_vet_set_next_due_on_the_latest_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, template: str, title: str
) -> None:
    """A vet-set next-due date on the animal's latest dose is authoritative,
    exactly as on the per-animal schedule. On a lone dose it replaces the
    computed booster date (dose + 28 days as seeded) in both directions: a
    later vet date keeps the dose credited past the computed date (no dose
    before the vet's date), a sooner one ends the credit early.

    On a completed course it is a dated repeat (hfu-08 verification round
    1, register Q1): no duty asks for it on its date yet, so the round
    credits it only once the date reaches the programme's next whole-herd
    round less 28 days (dated_repeat_floor): COURSE-AHEAD's date is that
    day, COURSE-BETWEEN's a day short of it, which the round asks now
    though the schedule still shows it DONE (given early, never late). A
    dose from the 28 days before the round whose own repeat reaches
    (COURSE-RECENT, 20 days old) keeps its credit while its date is more than
    28 days ahead. A date already due is asked, and an earlier dose without
    a vet date never stands in for the vet-ordered one. Pinned to
    MID_CYCLE.

    dated-repeats-and-young-stock-guards re-baseline (register KNOWN-GAP):
    a boosted FMD or ET course's vet date now has a duty that asks for it on
    its date (the booster-and-repeat round of its month), so the round
    credits it while the date is more than 28 days after the round
    (dated_repeat_credited's asked_on_date), whatever the reach floor:
    COURSE-BETWEEN, a day short of the floor, is credited too."""
    day = pin_mid_cycle(monkeypatch)
    threshold = reach_threshold(template, day, SEEDED[template].repeat_months)
    assert threshold is not None
    floor = dated_repeat_floor(day, threshold)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    lone_later = await make_animal(client, headers, tag="VET-LONE-LATER")
    lone_sooner = await make_animal(client, headers, tag="VET-LONE-SOONER")
    lone_today = await make_animal(client, headers, tag="VET-LONE-TODAY")
    course_due = await make_animal(client, headers, tag="VET-COURSE-DUE")
    course_ahead = await make_animal(client, headers, tag="VET-COURSE-AHEAD")
    course_between = await make_animal(client, headers, tag="VET-COURSE-BETWEEN")
    course_recent = await make_animal(client, headers, tag="VET-COURSE-RECENT")
    masked = await make_animal(client, headers, tag="VET-MASKS-EARLIER")
    # Computed booster date 12 days ago; the vet's date is 10 days ahead.
    credited_lone = await _record_dose(
        client,
        headers,
        lone_later["id"],
        template,
        day - timedelta(days=40),
        vet_next_due=day + timedelta(days=10),
    )
    # Computed booster date 18 days ahead; the vet's date has passed / is today.
    # Nine and ten days after the dose, under the 21-day threshold (hfu-16):
    # the vet's confirmed date.
    await _record_dose(
        client,
        headers,
        lone_sooner["id"],
        template,
        day - timedelta(days=10),
        vet_next_due=day - timedelta(days=1),
        vet_confirmed=True,
    )
    await _record_dose(
        client,
        headers,
        lone_today["id"],
        template,
        day - timedelta(days=10),
        vet_next_due=day,
        vet_confirmed=True,
    )
    for primed in (course_due, course_ahead, course_between, course_recent, masked):
        await _record_dose(client, headers, primed["id"], template, add_months(day, -14))
    await _record_dose(
        client,
        headers,
        course_due["id"],
        template,
        day - timedelta(days=40),
        vet_next_due=day - timedelta(days=3),
    )
    credited_course = await _record_dose(
        client,
        headers,
        course_ahead["id"],
        template,
        day - timedelta(days=40),
        vet_next_due=floor,
    )
    credited_between = await _record_dose(
        client,
        headers,
        course_between["id"],
        template,
        day - timedelta(days=40),
        vet_next_due=floor - timedelta(days=1),
    )
    credited_recent = await _record_dose(
        client,
        headers,
        course_recent["id"],
        template,
        day - timedelta(days=20),
        vet_next_due=day + timedelta(days=40),
    )
    # A completed-course dose inside the window, then the vet-ordered repeat
    # (24 days after it: over the 21-day threshold, no confirmation needed).
    await _record_dose(client, headers, masked["id"], template, day - timedelta(days=50))
    await _record_dose(
        client,
        headers,
        masked["id"],
        template,
        day - timedelta(days=25),
        vet_next_due=day - timedelta(days=1),
    )
    async with get_sessionmaker()() as db:
        task, _round = await _snapshot_pending_programme(db, farm_id, title)
        task_id = task.id
        await db.commit()
    assert await _coverage_rows(task_id) == sorted(
        [
            (lone_later["id"], template, credited_lone),
            (course_ahead["id"], template, credited_course),
            (course_between["id"], template, credited_between),
            (course_recent["id"], template, credited_recent),
        ]
    )
    assert await _schedule_status(client, headers, lone_later["id"], template) == (
        "DONE",
        (day + timedelta(days=10)).isoformat(),
    )
    assert await _schedule_status(client, headers, course_ahead["id"], template) == (
        "DONE",
        floor.isoformat(),
    )
    assert await _schedule_status(client, headers, course_between["id"], template) == (
        "DONE",
        (floor - timedelta(days=1)).isoformat(),
    )
    assert await _schedule_status(client, headers, course_recent["id"], template) == (
        "DONE",
        (day + timedelta(days=40)).isoformat(),
    )
    assert await _schedule_status(client, headers, lone_sooner["id"], template) == (
        "OVERDUE",
        (day - timedelta(days=1)).isoformat(),
    )
    assert await _schedule_status(client, headers, lone_today["id"], template) == (
        "DONE",
        day.isoformat(),
    )
    assert await _schedule_status(client, headers, course_due["id"], template) == (
        "OVERDUE",
        (day - timedelta(days=3)).isoformat(),
    )
    assert await _schedule_status(client, headers, masked["id"], template) == (
        "OVERDUE",
        (day - timedelta(days=1)).isoformat(),
    )


@pytest.mark.parametrize(
    ("template", "title", "category", "lapsed", "credits"),
    [
        ("PPR", "PPR round", "VACCINE", "OVERDUE", True),
        ("Goat Pox", "Goat Pox round (2026)", "VACCINE", "OVERDUE", True),
        # health-07 (register H07-TIERS): CCPP is CONDITIONAL and deworming
        # TRIGGERED, so a lapsed date reads UPCOMING, never OVERDUE; and a
        # deworming round credits no earlier drench (no repeat interval,
        # register CAL-DEWORMING).
        ("CCPP", "CCPP round (2026)", "VACCINE", "UPCOMING", True),
        ("Deworming", "Scheduled deworming", "DEWORMING", "UPCOMING", False),
    ],
    ids=["ppr", "goat-pox", "ccpp", "deworming"],
)
async def test_native_programme_without_a_booster_follows_a_vet_set_next_due(
    client: httpx.AsyncClient,
    template: str,
    title: str,
    category: str,
    lapsed: str,
    credits: bool,
) -> None:
    """A recent dose whose vet-ordered repeat is still ahead covers the round;
    on the vet's date, or once it has passed (the schedule shows the repeat
    due, then OVERDUE or, for a programme not given by age, UPCOMING), the
    round asks for the dose. An older dose in the window never stands in for
    a later dose whose vet-ordered repeat is due: a heavy-burden drench
    repeated on the vet's date is not skipped. (hfu-08 re-baseline, register
    Q1: AHEAD's dose is 20 days old, from the 28 days before the round, and
    its own repeat reaches the next round, so its vet-ordered repeat covers
    the round while it is more than PRECREDIT_REACH_TOLERANCE_DAYS, 28,
    ahead: 40 days here, 10 before, which the round now asks. An older
    dose's date must also reach the next round less 28 days, verification
    round 1.)"""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    ahead = await make_animal(client, headers, tag="VET-REPEAT-AHEAD")
    due_today = await make_animal(client, headers, tag="VET-REPEAT-TODAY")
    passed = await make_animal(client, headers, tag="VET-REPEAT-PASSED")
    masked = await make_animal(client, headers, tag="VET-REPEAT-MASKS")
    day = today()
    credited = await _record_dose(
        client,
        headers,
        ahead["id"],
        template,
        day - timedelta(days=20),
        event_type=category,
        vet_next_due=day + timedelta(days=40),
    )
    await _record_dose(
        client,
        headers,
        due_today["id"],
        template,
        day - timedelta(days=20),
        event_type=category,
        vet_next_due=day,
    )
    await _record_dose(
        client,
        headers,
        passed["id"],
        template,
        day - timedelta(days=20),
        event_type=category,
        vet_next_due=day - timedelta(days=1),
    )
    await _record_dose(
        client, headers, masked["id"], template, day - timedelta(days=40), event_type=category
    )
    await _record_dose(
        client,
        headers,
        masked["id"],
        template,
        day - timedelta(days=20),
        event_type=category,
        vet_next_due=day - timedelta(days=1),
    )
    async with get_sessionmaker()() as db:
        task, round_ = await _snapshot_pending_programme(db, farm_id, title, category)
        assert await round_counts(db, round_) == ((4, 0, 1, 3) if credits else (4, 0, 0, 4))
        task_id = task.id
        await db.commit()
    assert await _coverage_rows(task_id) == ([(ahead["id"], template, credited)] if credits else [])
    assert (await _schedule_status(client, headers, ahead["id"], template))[0] == "DONE"
    assert await _schedule_status(client, headers, due_today["id"], template) == (
        "DONE",
        day.isoformat(),
    )
    for overdue in (passed, masked):
        assert await _schedule_status(client, headers, overdue["id"], template) == (
            lapsed,
            (day - timedelta(days=1)).isoformat(),
        )


async def test_native_explicit_addition_follows_a_vet_set_next_due(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A member added by hand is credited by the same rule as a snapshot
    member: an ET course whose vet-ordered repeat has passed is asked for ET
    (and HS); one whose vet date reaches the next May round less 28 days
    (dated_repeat_floor) is asked only for HS; one a day short of it is
    asked for both, since no duty asks on that date yet; a dose 20 days old
    whose own repeat reaches keeps its credit while its date is more than
    28 days ahead. (hfu-08 re-baseline, register Q1, verification round 1;
    pinned to MID_CYCLE.)

    dated-repeats-and-young-stock-guards re-baseline (register KNOWN-GAP):
    the booster-and-repeat round of its month now asks a boosted course's
    vet date on that date, so BETWEEN's date, more than 28 days after the
    round, is credited like AHEAD's: asked only for HS."""
    day = pin_mid_cycle(monkeypatch)
    et = "Enterotoxaemia (ET)"
    threshold = reach_threshold(et, day, SEEDED[et].repeat_months)
    assert threshold is not None
    floor = dated_repeat_floor(day, threshold)
    headers = await owner_with_farm(client)
    await make_animal(client, headers, tag="ADD-VET-HERD")
    task_id = await _seed_herd_round_task(headers, "ET + HS pre-monsoon round (2026) — all animals")
    due = await make_animal(client, headers, tag="ADD-VET-DUE", sex="M")
    ahead = await make_animal(client, headers, tag="ADD-VET-AHEAD", sex="M")
    between = await make_animal(client, headers, tag="ADD-VET-BETWEEN", sex="M")
    recent = await make_animal(client, headers, tag="ADD-VET-RECENT", sex="M")
    for male in (due, ahead, between, recent):
        await _record_dose(client, headers, male["id"], et, add_months(day, -7))
    await _record_dose(
        client,
        headers,
        due["id"],
        et,
        day - timedelta(days=40),
        vet_next_due=day - timedelta(days=2),
    )
    credited = await _record_dose(
        client,
        headers,
        ahead["id"],
        et,
        day - timedelta(days=40),
        vet_next_due=floor,
    )
    credited_between = await _record_dose(
        client,
        headers,
        between["id"],
        et,
        day - timedelta(days=40),
        vet_next_due=floor - timedelta(days=1),
    )
    credited_recent = await _record_dose(
        client,
        headers,
        recent["id"],
        et,
        day - timedelta(days=20),
        vet_next_due=day + timedelta(days=40),
    )
    added = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        headers=headers,
        json={
            "animal_ids": [due["id"], ahead["id"], between["id"], recent["id"]],
            "reason": "Bought-in finishing males",
        },
    )
    assert added.status_code == 200, added.text
    body = added.json()
    # The herd member and DUE owe ET and HS, AHEAD, BETWEEN and RECENT HS.
    assert (body["total_targets"], body["covered_targets"], body["remaining_units"]) == (5, 0, 7)
    rows = {target["animal_id"]: target for target in body["targets"]}
    assert rows[due["id"]]["earlier_dose_components"] == []
    assert rows[between["id"]]["earlier_dose_components"] == [et]
    assert rows[ahead["id"]]["earlier_dose_components"] == [et]
    assert rows[recent["id"]]["earlier_dose_components"] == [et]
    assert await _coverage_rows(task_id) == sorted(
        [
            (ahead["id"], et, credited),
            (between["id"], et, credited_between),
            (recent["id"], et, credited_recent),
        ]
    )
