"""Independent verification of health-01 (and the folded-in health-11).

Herd vaccination/deworming rounds must have a server-owned identity, so a
doe's tag, a purchase batch id or the herd's own PPR round can never cancel a
whole-herd FMD, ET+HS, Goat Pox, CCPP or deworming round, and the cadence's
dedupe memory (plus each round's target/exclusion evidence) must outlive the
terminal-task purge. The backfill floor is a farm-local calendar fact.

These tests were written by an independent tester from the audit findings
(be-health-cadence-3, x-time-money-units-2, domain-osmanabadi-telangana-1,
be-health-cadence-6, be-background-data-1, x-time-money-units-8,
x-time-money-units-5) and drive the real API where the product exposes the
path: breeding/ultrasound for the pre-kidding duty, purchases for quarantine
duties, task skip for an owner-skipped round, and GET /api/tasks for the board.
The background sweeps (cadence, retention) are invoked directly with pinned
business dates and pinned retention clocks.
"""

import asyncio
import calendar
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select, text, update

from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import (
    QUARANTINE_STEP_BY_KEY,
    Animal,
    Farm,
    HealthRound,
    HealthRoundExclusion,
    HealthRoundTarget,
    PurchaseBatch,
    Task,
    TaskStatus,
)
from app.services import retention
from app.services.cadence import (
    CADENCE_HERD_ROUND_KEYS,
    calendar_round_day,
    ensure_cadence_farm_batch,
    ensure_cadence_tasks,
)
from app.services.herd_series import FIRST_ROUND_KEYS
from app.services.retention import run_retention_sweep
from app.services.screening.s3 import ScreeningStorage

from .conftest import owner_with_farm, register
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

# The cadence's English fallback title (health-03 retitled the whole-herd
# vaccination rounds: they leave young kids to the kids' rounds).
FMD_TITLE = (
    "FMD vaccination round ({month} {year}) — listed animals only "
    "(young kids get it in the kids' rounds); "
    "close via a bucket/batch vaccine health event"
)
# health-08-worm-checks: the deworming round is the worm check (register Q8).
DEWORM_TITLE = (
    "Worm check ({month} {year}) — FAMACHA and Five Point Check, every goat from 1 month "
    "(list: 2 months+); one pooled dung sample per pen; deworm only by the rules: "
    "kid pens by the 3rd, all by the 5th"
)
PPR_TITLE = "PPR annual vaccination round ({year}) — all animals"
# herd-vaccines-01-cadence: the 15 December PPR round's title (the cadence's).
PPR_SERIES_TITLE = (
    "PPR round ({month} {year}) — listed animals only (young kids get it in the kids' rounds)"
)

# (round month, category, title key) — the calendar occurrences the cadence
# issues every year (cadence-jan27 removed the January CCPP and deworming
# rounds). herd-vaccines-01-cadence re-baseline: the Goat Pox round moved
# from November to 15 December, with the PPR round (no anniversary round);
# each comes on its series day (calendar_round_day).
CALENDAR_SERIES: tuple[tuple[int, str, str], ...] = (
    (3, "VACCINE", "fmd_vaccination_round"),
    (5, "VACCINE", "et_hs_premonsoon_round"),
    (6, "DEWORMING", "deworming_round"),
    (9, "VACCINE", "fmd_vaccination_round"),
    (12, "VACCINE", "goat_pox_round"),
    (12, "VACCINE", "ppr_vaccination_round"),
)

# The herd series an adult-only herd receives every year (the registry may
# grow, e.g. young-stock courses, but never loses these). cadence-jan27: the
# January CCPP round is no longer issued; its key stays registered for
# history (RETIRED_HERD_ROUND_KEYS).
ADULT_HERD_ROUND_KEYS = frozenset(
    {
        "fmd_vaccination_round",
        "et_hs_premonsoon_round",
        "goat_pox_round",
        "deworming_round",
        "ppr_vaccination_round",
    }
)

DIAGNOSTIC = Path(__file__).resolve().parents[1] / "scripts" / "diagnose_suppressed_herd_rounds.sql"
DIAGNOSTIC_NOW_ANCHOR = "SELECT now() AS as_of"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _stub_permanent_object_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retention runs here never contact object storage."""
    monkeypatch.setattr(ScreeningStorage, "delete_permanently", lambda _storage, _keys: None)


def _settings(**overrides: Any) -> Settings:
    return Settings(environment="development", s3_bucket="test-bucket", **overrides)


def freeze_cadence_date(monkeypatch: pytest.MonkeyPatch, frozen: date) -> None:
    """Pin the farm-local business date the cadence sweep decides on (any zone)."""

    def frozen_today(timezone_name: str = "Asia/Kolkata") -> date:
        del timezone_name
        return frozen

    monkeypatch.setattr("app.services.cadence.today", frozen_today)


def freeze_retention_clock(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    monkeypatch.setattr(retention, "utcnow", lambda: instant)


async def run_sweep(farm_id: int) -> None:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        await ensure_cadence_tasks(db, farm)


async def run_retention(settings: Settings | None = None) -> int:
    async with get_sessionmaker()() as db:
        summary = await run_retention_sweep(db, settings or _settings())
    return summary.terminal_tasks


async def all_farm_tasks(farm_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        rows = (
            (await db.execute(select(Task).where(Task.farm_id == farm_id).order_by(Task.id)))
            .scalars()
            .all()
        )
    return list(rows)


async def herd_series(farm_id: int, title_key: str) -> list[Task]:
    return [
        task
        for task in await all_farm_tasks(farm_id)
        if task.title_key == title_key and task.animal_id is None and task.purchase_batch_id is None
    ]


def occurrence_of(task: Task) -> tuple[str, Any]:
    return (str(task.title_args.get("month")), task.title_args.get("year"))


async def add_animal(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    sex: str = "F",
    bucket: str = "FOUNDATION",
    date_of_birth: str | None = None,
    weight_kg: float | None = None,
    weight_date: str | None = None,
) -> JsonObject:
    payload: dict[str, Any] = {
        "tag_number": tag,
        "sex": sex,
        "source": "PURCHASED",
        "current_bucket": bucket,
        "historical_import_reason": "Independent health-01 fixture",
    }
    if date_of_birth is not None:
        payload["date_of_birth"] = date_of_birth
    if weight_kg is not None:
        payload["weight_kg"] = weight_kg
        payload["weight_date"] = weight_date
    resp = await client.post("/api/animals", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def set_farm_created(farm_id: int, created_at: datetime) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(created_at=created_at))
        await db.commit()


async def set_animals_created(farm_id: int, created_at: datetime) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.farm_id == farm_id).values(created_at=created_at)
        )
        await db.commit()


async def seed_task(
    farm_id: int,
    *,
    category: str,
    title: str,
    due_date: date,
    status: str = TaskStatus.PENDING.value,
    title_key: str | None = None,
    title_args: dict[str, Any] | None = None,
    animal_id: int | None = None,
    purchase_batch_id: int | None = None,
    finished_at: datetime | None = None,
) -> int:
    """A raw duty row; terminal statuses carry the matching timestamp."""
    stamp = finished_at or datetime(due_date.year, due_date.month, due_date.day, 6, 0)
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            title_key=title_key,
            title_args=dict(title_args) if title_args is not None else {},
            due_date=due_date,
            category=category,
            status=status,
            animal_id=animal_id,
            purchase_batch_id=purchase_batch_id,
            auto_generated=True,
            completed_at=(
                stamp if status in (TaskStatus.DONE.value, TaskStatus.VERIFIED.value) else None
            ),
            verified_at=stamp if status == TaskStatus.VERIFIED.value else None,
            skipped_at=stamp if status == TaskStatus.SKIPPED.value else None,
        )
        db.add(task)
        await db.commit()
        return task.id


async def seed_batch(farm_id: int, batch_date: date) -> int:
    async with get_sessionmaker()() as db:
        batch = PurchaseBatch(farm_id=farm_id, date=batch_date, count=1, sex="F")
        db.add(batch)
        await db.commit()
        return batch.id


async def established_farm(
    client: httpx.AsyncClient,
    email: str,
    *,
    since: datetime = datetime(2024, 1, 1),
    tags: tuple[str, ...] = ("HERD-1",),
) -> tuple[Headers, int, list[int]]:
    """A farm whose (registered-now) stock is aged to a long-standing herd."""
    headers = await owner_with_farm(client, email=email, farm_name=f"Farm {email}")
    farm_id = int(headers["X-Farm-Id"])
    animal_ids = [json_int((await add_animal(client, headers, tag))["id"]) for tag in tags]
    await set_farm_created(farm_id, since)
    await set_animals_created(farm_id, since)
    return headers, farm_id, animal_ids


async def board(client: httpx.AsyncClient, headers: Headers) -> list[JsonObject]:
    """Every duty across the GET /api/tasks tabs."""
    resp = await client.get("/api/tasks", headers=headers)
    assert resp.status_code == 200, resp.text
    tabs = resp.json()
    return json_objects(
        tabs["today"] + tabs["overdue"] + tabs["upcoming"] + tabs["awaiting"] + tabs["completed"]
    )


async def complete_all_pending(farm_id: int, completed_at: datetime) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(Task.farm_id == farm_id, Task.status == TaskStatus.PENDING.value)
            .values(status=TaskStatus.DONE.value, completed_at=completed_at)
        )
        await db.commit()


def month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


# ---------------------------------------------------------------------------
# Identity dedupe: end-to-end through the API
# ---------------------------------------------------------------------------


async def test_e2e_pregnant_doe_with_year_tag_never_cancels_herd_fmd_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """x-time-money-units-2 / domain-osmanabadi-telangana-1 failure scenario,
    through the real breeding API: a purchased doe tagged with the purchase
    year is confirmed pregnant, so her pre-kidding ET+TT duty (VACCINE, title
    carries the tag) falls due inside September. The 1 September sweep must
    still issue the whole-herd FMD round, snapshot every ACTIVE animal into
    it, show it on the board, and never duplicate it on later sweeps."""
    headers = await owner_with_farm(client, email="h01-e2e-doe@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    doe = await add_animal(
        client,
        headers,
        "NZB-2025-014",
        date_of_birth="2022-01-10",
        weight_kg=30.0,
        weight_date="2025-01-10",
    )
    buck = await add_animal(
        client,
        headers,
        "OSM-BUCK-7",
        sex="M",
        bucket="BREEDING",
        date_of_birth="2021-06-01",
        weight_kg=42.0,
        weight_date="2025-01-10",
    )
    created = await client.post(
        "/api/breeding",
        json={"doe_id": doe["id"], "buck_id": buck["id"], "breeding_date": "2025-06-02"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    breeding = json_object(created.json())
    confirmed = await client.post(
        f"/api/breeding/{breeding['id']}/ultrasound",
        json={"pregnant": True, "kid_count": 2, "date": breeding["ultrasound_date"]},
        headers=headers,
    )
    assert confirmed.status_code == 200, confirmed.text
    assert json_object(confirmed.json())["expected_kidding_date"] == "2025-10-30"
    pre_kidding = [
        task for task in await board(client, headers) if task["title_key"] == "pre_kidding_vaccine"
    ]
    assert [(t["title"], t["due_date"], t["category"]) for t in pre_kidding] == [
        ("Pre-kidding ET+TT vaccine: NZB-2025-014", "2025-09-20", "VACCINE")
    ]

    freeze_cadence_date(monkeypatch, date(2025, 9, 1))
    await run_sweep(farm_id)

    herd_fmd = [
        task
        for task in await board(client, headers)
        if task["title_key"] == "fmd_vaccination_round"
        and task["animal_id"] is None
        and task["title_args"].get("month") == "September"
    ]
    assert [(t["title"], t["due_date"], t["status"]) for t in herd_fmd] == [
        (FMD_TITLE.format(month="September", year=2025), "2025-09-01", "PENDING")
    ]
    assert herd_fmd[0]["title_args"]["year"] == 2025
    round_id = json_int(herd_fmd[0]["id"])
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, round_id) is not None
        targets = set(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id).where(HealthRoundTarget.task_id == round_id)
                )
            ).scalars()
        )
    # The round snapshots the herd (eligibility rules may later narrow it,
    # but never to animals outside the farm, and the adult buck is in it).
    assert json_int(buck["id"]) in targets
    assert targets <= {json_int(doe["id"]), json_int(buck["id"])}

    # Sweeps every few minutes, later in the month and on its last day: one round.
    for day in (date(2025, 9, 1), date(2025, 9, 20), date(2025, 9, 30)):
        freeze_cadence_date(monkeypatch, day)
        await run_sweep(farm_id)
    september = [
        task
        for task in await herd_series(farm_id, "fmd_vaccination_round")
        if occurrence_of(task) == ("September", 2025)
    ]
    assert [task.id for task in september] == [round_id]


async def test_e2e_purchase_batch_whose_id_contains_the_year_never_cancels_deworming(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """be-health-cadence-3 failure scenario through POST /api/purchases/new:
    batch ids are a global serial, so batch #2025 prefixes its quarantine
    duties '[Batch #2025] …'. Its Day-4 DEWORMING duty falls in June 2025 and
    used to remove the herd's June 2025 deworming round (and the late
    backfill re-ran the same probe, so it never came back)."""
    headers = await owner_with_farm(client, email="h01-e2e-batch@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await add_animal(client, headers, "RESIDENT-1")
    async with get_sessionmaker()() as db:
        await db.execute(
            text("SELECT setval(pg_get_serial_sequence('purchase_batches', 'id'), 2025, false)")
        )
        await db.commit()
    purchase = await client.post(
        "/api/purchases/new",
        json={"date": "2025-06-01", "count": 2, "sex": "F", "create_animals": True},
        headers=headers,
    )
    assert purchase.status_code == 201, purchase.text
    assert json_object(purchase.json())["id"] == 2025
    deworm_duties = [
        task
        for task in await board(client, headers)
        if task["category"] == "DEWORMING" and task["purchase_batch_id"] == 2025
    ]
    # quarantine-v2 round A, repair 1 re-baseline (S1): the v2 day-4 drench
    # step's title, from QUARANTINE_STEPS.
    assert [(t["title"], t["due_date"]) for t in deworm_duties] == [
        (
            f"[Batch #2025] {QUARANTINE_STEP_BY_KEY['quarantine_deworm'].title}",
            "2025-06-04",
        )
    ]

    # Current-month path: the June sweep issues the round.
    freeze_cadence_date(monkeypatch, date(2025, 6, 15))
    await run_sweep(farm_id)
    june = [
        task
        for task in await herd_series(farm_id, "deworming_round")
        if occurrence_of(task) == ("June", 2025)
    ]
    assert [(task.title, task.due_date) for task in june] == [
        (DEWORM_TITLE.format(month="June", year=2025), date(2025, 6, 15))
    ]
    # The quarantine batch's own vaccine duties never stand in for any herd
    # round either: the herd's next sweep still issues nothing twice.
    freeze_cadence_date(monkeypatch, date(2025, 6, 30))
    await run_sweep(farm_id)
    assert len(await herd_series(farm_id, "deworming_round")) == 1


async def test_late_backfill_recovers_a_round_masked_by_a_batch_duty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backfill path used the same substring probe, so a masked round was
    lost for the whole cycle. A farm visited only after March must still get
    the March FMD round, overdue, once. health-08-worm-checks re-baseline: the
    June deworming round this used is a worm check now, issued in its own
    month only, so a vaccination round stands in: a batch's day-40 FMD duty
    with the year in its batch id masked the March FMD round the same way."""
    _headers, farm_id, _ = await established_farm(client, "h01-backfill-batch@farm.in")
    batch_id = await seed_batch(farm_id, date(2026, 2, 1))
    await seed_task(
        farm_id,
        category="VACCINE",
        title="[Batch #12026] Day 40: vaccinate FMD (killed, SC)",
        due_date=date(2026, 3, 12),
        status=TaskStatus.DONE.value,
        title_key="quarantine_fmd_vaccine",
        title_args={"batch_id": 12026, "day": 40, "due_date": "2026-03-12"},
        purchase_batch_id=batch_id,
    )
    for day in (date(2026, 4, 2), date(2026, 4, 2), date(2026, 5, 10)):
        freeze_cadence_date(monkeypatch, day)
        await run_sweep(farm_id)
    march = [
        task
        for task in await herd_series(farm_id, "fmd_vaccination_round")
        if occurrence_of(task) == ("March", 2026)
    ]
    # herd-round-deferrals-and-spacing re-baseline: by the 10 May sweep the
    # May ET + HS round asks the goat's ET, so the one deferral rule holds her
    # FMD until 7 days after it (FMD_CLOSTRIDIAL_SPACING, register CAL-FMD):
    # her last unit is deferred and the overdue March round closes, owing
    # her FMD at a later session. It was still issued once, overdue.
    assert [(task.due_date, task.status) for task in march] == [(date(2026, 3, 31), "DONE")]
    # The June worm check comes in June, and only then.
    assert await herd_series(farm_id, "deworming_round") == []


@pytest.mark.parametrize(("round_month", "category", "title_key"), CALENDAR_SERIES)
async def test_no_foreign_year_bearing_duty_masks_any_calendar_round(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    round_month: int,
    category: str,
    title_key: str,
) -> None:
    """Every calendar series, current-month path: per-animal (keyed and
    legacy key-less), per-batch, the herd's PPR round, and another keyed
    herd programme of the same category, all due in the round month and all
    carrying the year, must not stand in for the herd round.
    herd-vaccines-01-cadence re-baseline: the sweep runs on the series day
    (the 15th for the December rounds); the month-less legacy PPR row (an
    anniversary round's) stands in for neither December round."""
    _headers, farm_id, animal_ids = await established_farm(
        client, f"h01-mask-{round_month}-{title_key}@farm.in"
    )
    year = 2027
    batch_id = await seed_batch(farm_id, date(year, round_month, 1))
    due = date(year, round_month, 18)
    await seed_task(
        farm_id,
        category=category,
        title=f"Pre-kidding ET+TT vaccine: OSM-{year}-07",
        due_date=due,
        title_key="pre_kidding_vaccine",
        title_args={"tag": f"OSM-{year}-07", "due_date": due.isoformat()},
        animal_id=animal_ids[0],
    )
    await seed_task(
        farm_id,
        category=category,
        title=f"Pre-kidding ET+TT vaccine booster: OSM-{year}-07",
        due_date=due,
        animal_id=animal_ids[0],
    )
    await seed_task(
        farm_id,
        category=category,
        title=f"[Batch #{year}] Day 40: vaccinate FMD (killed, SC)",
        due_date=due,
        title_key="quarantine_fmd_vaccine",
        title_args={"batch_id": year, "day": 40, "due_date": due.isoformat()},
        purchase_batch_id=batch_id,
    )
    if category == "VACCINE":
        await seed_task(
            farm_id,
            category=category,
            title=PPR_TITLE.format(year=year),
            due_date=date(year, round_month, 1),
            status=TaskStatus.DONE.value,
            title_key="ppr_vaccination_round",
            title_args={"year": year, "due_date": date(year, round_month, 1).isoformat()},
        )

    series_day = date(year, round_month, calendar_round_day(title_key, round_month))
    freeze_cadence_date(monkeypatch, series_day)
    await run_sweep(farm_id)
    await run_sweep(farm_id)

    month_name = calendar.month_name[round_month]
    rounds = [
        task
        for task in await herd_series(farm_id, title_key)
        if occurrence_of(task) == (month_name, year)
    ]
    assert [(task.due_date, task.category, task.status) for task in rounds] == [
        (series_day, category, "PENDING")
    ]
    async with get_sessionmaker()() as db:
        assert await db.get(HealthRound, rounds[0].id) is not None


@pytest.mark.parametrize(
    "status",
    [
        TaskStatus.PENDING.value,
        TaskStatus.DONE.value,
        TaskStatus.SKIPPED.value,
        TaskStatus.VERIFIED.value,
    ],
)
async def test_identity_row_in_any_status_dedupes_its_occurrence(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    # herd-vaccines-01-cadence re-baseline: the Goat Pox round is the
    # 15 December one, so the identity row is December 2026's (the farm is
    # stocked from 16 December 2025, after the 2025 round), swept on its day,
    # at the month's end and in January, when its occurrence is still the
    # latest and a missing row would be issued late.
    _headers, farm_id, _ = await established_farm(
        client, f"h01-status-{status}@farm.in", since=datetime(2025, 12, 16)
    )
    existing = await seed_task(
        farm_id,
        category="VACCINE",
        title="Goat Pox round (2026)",
        due_date=date(2026, 12, 16),
        status=status,
        title_key="goat_pox_round",
        title_args={"month": "December", "year": 2026, "due_date": "2026-12-16"},
    )
    for day in (date(2026, 12, 15), date(2026, 12, 31), date(2027, 1, 15)):
        freeze_cadence_date(monkeypatch, day)
        await run_sweep(farm_id)
    assert [task.id for task in await herd_series(farm_id, "goat_pox_round")] == [existing]


async def test_skipped_round_via_api_is_never_reissued(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner skips the September FMD round through the API (vaccine not
    available). Later sweeps in that month and the next must not re-issue
    it; the following September still gets its own round."""
    headers, farm_id, _ = await established_farm(client, "h01-skip-api@farm.in")
    freeze_cadence_date(monkeypatch, date(2026, 9, 1))
    await run_sweep(farm_id)
    september = [
        task
        for task in await herd_series(farm_id, "fmd_vaccination_round")
        if occurrence_of(task) == ("September", 2026)
    ]
    assert len(september) == 1
    skipped = await client.post(
        f"/api/tasks/{september[0].id}/skip",
        json={"reason": "FMD vaccine out of stock at the veterinary hospital"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    assert json_object(skipped.json())["status"] == "SKIPPED"

    for day in (date(2026, 9, 2), date(2026, 9, 30), date(2026, 10, 1), date(2027, 2, 27)):
        freeze_cadence_date(monkeypatch, day)
        await run_sweep(farm_id)
    fmd = await herd_series(farm_id, "fmd_vaccination_round")
    assert sorted((occurrence_of(task), task.status) for task in fmd) == [
        (("March", 2026), "PENDING"),
        (("September", 2026), "SKIPPED"),
    ]

    freeze_cadence_date(monkeypatch, date(2027, 9, 1))
    await run_sweep(farm_id)
    fmd = await herd_series(farm_id, "fmd_vaccination_round")
    assert sorted(occurrence_of(task) for task in fmd) == [
        ("March", 2026),
        ("March", 2027),
        ("September", 2026),
        ("September", 2027),
    ]


async def test_identity_is_farm_scoped(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tenancy: another farm's identity row (or legacy row) never stands in
    for this farm's round, and this farm's sweep never writes to the other."""
    _ha, farm_a, _ = await established_farm(client, "h01-tenant-a@farm.in")
    _hb, farm_b, _ = await established_farm(client, "h01-tenant-b@farm.in")
    b_round = await seed_task(
        farm_b,
        category="VACCINE",
        title=FMD_TITLE.format(month="September", year=2026),
        due_date=date(2026, 9, 1),
        status=TaskStatus.DONE.value,
        title_key="fmd_vaccination_round",
        title_args={"month": "September", "year": 2026, "due_date": "2026-09-01"},
    )
    # health-08-worm-checks re-baseline: a worm check is issued in its own
    # month only, so the sweep runs on 1 October and the legacy row is
    # October's (it was June's, met by the late backfill).
    await seed_task(
        farm_b,
        category="DEWORMING",
        title="Legacy deworming round 2026",
        due_date=date(2026, 10, 10),
        status=TaskStatus.DONE.value,
    )
    freeze_cadence_date(monkeypatch, date(2026, 10, 1))
    await run_sweep(farm_a)
    a_fmd = [
        task
        for task in await herd_series(farm_a, "fmd_vaccination_round")
        if occurrence_of(task) == ("September", 2026)
    ]
    assert len(a_fmd) == 1
    a_october = [
        task
        for task in await herd_series(farm_a, "deworming_round")
        if occurrence_of(task) == ("October", 2026)
    ]
    assert [task.due_date for task in a_october] == [date(2026, 10, 1)]
    b_tasks = await all_farm_tasks(farm_b)
    assert len(b_tasks) == 2
    await run_sweep(farm_b)
    b_fmd = [
        task
        for task in await herd_series(farm_b, "fmd_vaccination_round")
        if occurrence_of(task) == ("September", 2026)
    ]
    assert [task.id for task in b_fmd] == [b_round]
    # Farm B's legacy key-less October row still stands for its own October check.
    assert not [
        task
        for task in await herd_series(farm_b, "deworming_round")
        if occurrence_of(task) == ("October", 2026)
    ]


async def test_legacy_keyless_herd_rows_keep_the_old_rule_only_within_category_and_year(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Legacy fallback (title_key NULL, herd-level): same category + due in
    the month + year in title still dedupes. It must not leak across
    categories, years, or onto per-batch legacy rows."""
    _headers, farm_id, _ = await established_farm(client, "h01-legacy@farm.in")
    # Suppresses June 2026 deworming (same category, month, year).
    await seed_task(
        farm_id,
        category="DEWORMING",
        title="Deworming done by operator June 2026",
        due_date=date(2026, 6, 12),
        status=TaskStatus.DONE.value,
    )
    # VACCINE legacy row in May with the year: suppresses ET+HS May 2026.
    await seed_task(
        farm_id,
        category="VACCINE",
        title="ET HS vaccination 2026 (paper record)",
        due_date=date(2026, 5, 5),
        status=TaskStatus.DONE.value,
    )
    # A legacy herd row naming another year never suppresses this year's round.
    await seed_task(
        farm_id,
        category="VACCINE",
        title="FMD 2025 booster (late entry)",
        due_date=date(2026, 9, 1),
        status=TaskStatus.DONE.value,
    )
    # A legacy key-less row tied to a purchase batch is not herd-level.
    batch_id = await seed_batch(farm_id, date(2026, 3, 1))
    await seed_task(
        farm_id,
        category="VACCINE",
        title="[Batch #2026] Day 10: vaccinate PPR",
        due_date=date(2026, 3, 10),
        status=TaskStatus.DONE.value,
        purchase_batch_id=batch_id,
    )
    freeze_cadence_date(monkeypatch, date(2026, 9, 14))
    await run_sweep(farm_id)

    created = {
        (task.title_key, occurrence_of(task)): task.due_date
        for task in await all_farm_tasks(farm_id)
        if task.title_key in CADENCE_HERD_ROUND_KEYS
    }
    # herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox rounds are
    # the 15 December series rounds (December 2025 is their latest
    # occurrence on 14 September 2026, issued late), not a November Goat Pox
    # round and an anniversary PPR round.
    assert created == {
        ("fmd_vaccination_round", ("September", 2026)): date(2026, 9, 14),
        ("fmd_vaccination_round", ("March", 2026)): date(2026, 3, 31),
        ("goat_pox_round", ("December", 2025)): date(2025, 12, 31),
        ("ppr_vaccination_round", ("December", 2025)): date(2025, 12, 31),
    }


async def test_malformed_identity_args_never_fail_the_sweep(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Args are compared as text: a keyed herd row with non-scalar or
    differently typed args neither crashes the sweep nor suppresses a round
    it does not name; a year stored as a JSON string still names its year."""
    _headers, farm_id, _ = await established_farm(client, "h01-malformed@farm.in")
    await seed_task(
        farm_id,
        category="VACCINE",
        title="FMD vaccination round — imported",
        due_date=date(2026, 9, 2),
        title_key="fmd_vaccination_round",
        title_args={"month": ["September"], "year": {"value": 2026}},
    )
    stringly = await seed_task(
        farm_id,
        category="DEWORMING",
        title="Deworming round — imported",
        due_date=date(2026, 6, 20),
        status=TaskStatus.DONE.value,
        title_key="deworming_round",
        title_args={"month": "June", "year": "2026"},
    )
    freeze_cadence_date(monkeypatch, date(2026, 9, 3))
    await run_sweep(farm_id)
    september = [
        task
        for task in await herd_series(farm_id, "fmd_vaccination_round")
        if occurrence_of(task) == ("September", 2026)
    ]
    assert [task.due_date for task in september] == [date(2026, 9, 3)]
    june = [
        task
        for task in await herd_series(farm_id, "deworming_round")
        if task.due_date.month == 6 and task.due_date.year == 2026
    ]
    assert [task.id for task in june] == [stringly]


async def test_january_rounds_roll_over_the_year_boundary(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Last January's identity never blocked this January, and 31 December
    did not issue January early. cadence-jan27 re-baseline: January has no
    round now (register CAL-CCPP and Q8), so last January's rows stay
    history and neither 31 December nor 1 January issues a January round."""
    _headers, farm_id, _ = await established_farm(client, "h01-january@farm.in")
    for title_key, category, title in (
        ("ccpp_round", "VACCINE", "CCPP round (2026)"),
        ("deworming_round", "DEWORMING", DEWORM_TITLE.format(month="January", year=2026)),
    ):
        await seed_task(
            farm_id,
            category=category,
            title=title,
            due_date=date(2026, 1, 2),
            status=TaskStatus.DONE.value,
            title_key=title_key,
            title_args={"month": "January", "year": 2026, "due_date": "2026-01-02"},
        )
    freeze_cadence_date(monkeypatch, date(2026, 12, 31))
    await run_sweep(farm_id)
    january = [
        (task.title_key, occurrence_of(task))
        for task in await all_farm_tasks(farm_id)
        if task.title_key in ("ccpp_round", "deworming_round")
        and task.title_args.get("month") == "January"
    ]
    assert sorted(january) == [
        ("ccpp_round", ("January", 2026)),
        ("deworming_round", ("January", 2026)),
    ]
    freeze_cadence_date(monkeypatch, date(2027, 1, 1))
    await run_sweep(farm_id)
    await run_sweep(farm_id)
    january = [
        (task.title_key, occurrence_of(task))
        for task in await all_farm_tasks(farm_id)
        if task.title_key in ("ccpp_round", "deworming_round")
        and task.title_args.get("month") == "January"
    ]
    assert sorted(january) == [
        ("ccpp_round", ("January", 2026)),
        ("deworming_round", ("January", 2026)),
    ]


async def test_registry_covers_every_herd_round_the_cadence_issues(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retention protects only CADENCE_HERD_ROUND_KEYS; any herd-level
    vaccination/deworming duty the cadence materializes over a full year must
    be registered there, or its dedupe memory is purged at the ordinary
    horizon."""
    _headers, farm_id, _ = await established_farm(client, "h01-registry@farm.in")
    for month in range(1, 13):
        freeze_cadence_date(monkeypatch, date(2027, month, 1))
        await run_sweep(farm_id)
    herd_health = {
        task.title_key
        for task in await all_farm_tasks(farm_id)
        if task.category in ("VACCINE", "DEWORMING")
        and task.animal_id is None
        and task.purchase_batch_id is None
    }
    assert herd_health <= CADENCE_HERD_ROUND_KEYS
    assert herd_health >= ADULT_HERD_ROUND_KEYS


# ---------------------------------------------------------------------------
# health-11: farm-local backfill floor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("registered_utc", "expect_march"),
    [
        # 23:59:59 IST on 31 March: the herd stood in March.
        (datetime(2026, 3, 31, 18, 29, 59), True),
        # 00:00 IST on 1 April: arrived in April.
        (datetime(2026, 3, 31, 18, 30, 0), False),
        # 05:29 IST on 1 April (the end of the finding's window).
        (datetime(2026, 3, 31, 23, 59, 0), False),
    ],
)
async def test_first_animal_registration_is_dated_in_farm_local_time(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    registered_utc: datetime,
    expect_march: bool,
) -> None:
    """x-time-money-units-5: only the first animal's farm-local date matters;
    the farm itself was registered long before."""
    headers = await owner_with_farm(client, email=f"h01-ist-{registered_utc:%H%M%S}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await add_animal(client, headers, "IST-EDGE-1")
    await set_farm_created(farm_id, datetime(2025, 1, 1))
    await set_animals_created(farm_id, registered_utc)
    freeze_cadence_date(monkeypatch, date(2026, 4, 1))
    await run_sweep(farm_id)
    march = [
        task
        for task in await herd_series(farm_id, "fmd_vaccination_round")
        if occurrence_of(task) == ("March", 2026)
    ]
    assert [task.due_date for task in march] == ([date(2026, 3, 31)] if expect_march else [])
    # Nothing older than the herd is ever backfilled.
    older = [
        task
        for task in await all_farm_tasks(farm_id)
        if task.title_key in CADENCE_HERD_ROUND_KEYS and task.due_date < date(2026, 3, 31)
    ]
    assert older == []


@pytest.mark.parametrize(
    ("farm_registered_utc", "expect_may"),
    [
        # 23:00 IST on 31 May: the farm existed in May.
        (datetime(2026, 5, 31, 17, 30), True),
        # 02:00 IST on 1 June (UTC still says 31 May).
        (datetime(2026, 5, 31, 20, 30), False),
    ],
)
async def test_farm_registration_is_dated_in_farm_local_time(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    farm_registered_utc: datetime,
    expect_may: bool,
) -> None:
    """The farm row's own created_at is converted too. The goats were bought
    on 20 May (a farm-dated purchase batch) but the farm was registered
    afterwards, so the floor is the farm's local registration date: a farm
    registered at 02:00 IST on 1 June is not handed May's ET+HS round as an
    overdue duty, while one registered at 23:00 IST on 31 May is."""
    headers = await owner_with_farm(client, email=f"h01-farm-{farm_registered_utc:%H%M}@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await add_animal(client, headers, "LOCAL-1")
    await seed_batch(farm_id, date(2026, 5, 20))
    await set_farm_created(farm_id, farm_registered_utc)
    await set_animals_created(farm_id, farm_registered_utc)
    freeze_cadence_date(monkeypatch, date(2026, 6, 2))
    await run_sweep(farm_id)
    et_hs = await herd_series(farm_id, "et_hs_premonsoon_round")
    assert [(task.due_date, occurrence_of(task)) for task in et_hs] == (
        [(date(2026, 5, 31), ("May", 2026))] if expect_may else []
    )


async def test_non_indian_farm_timezone_uses_its_own_calendar(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The conversion uses the farm's zone, not a hard-coded IST offset: an
    animal registered at 2026-03-31 16:00 UTC is already 1 April in Asia/Tokyo
    (no March round) but still 31 March 17:00 on a Europe/London farm."""
    headers = await register(client, "h01-tokyo@farm.in")
    resp = await client.post(
        "/api/auth/farms",
        json={"name": "Tokyo Farm", "timezone": "Asia/Tokyo"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    tokyo = headers | {"X-Farm-Id": str(resp.json()["id"])}
    tokyo_id = int(tokyo["X-Farm-Id"])
    await add_animal(client, tokyo, "TOKYO-1")
    resp = await client.post(
        "/api/auth/farms",
        json={"name": "London Farm", "timezone": "Europe/London"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    utc_farm = headers | {"X-Farm-Id": str(resp.json()["id"])}
    utc_id = int(utc_farm["X-Farm-Id"])
    await add_animal(client, utc_farm, "UTC-1")
    instant = datetime(2026, 3, 31, 16, 0)  # 01:00 on 1 April in Tokyo
    for farm_id in (tokyo_id, utc_id):
        await set_farm_created(farm_id, instant)
        await set_animals_created(farm_id, instant)
    freeze_cadence_date(monkeypatch, date(2026, 4, 1))
    await run_sweep(tokyo_id)
    await run_sweep(utc_id)
    assert await herd_series(tokyo_id, "fmd_vaccination_round") == []
    utc_march = await herd_series(utc_id, "fmd_vaccination_round")
    assert [(task.due_date, occurrence_of(task)) for task in utc_march] == [
        (date(2026, 3, 31), ("March", 2026))
    ]


# ---------------------------------------------------------------------------
# Retention: the cadence's dedupe memory and the round evidence
# ---------------------------------------------------------------------------


async def test_every_herd_series_survives_the_terminal_purge_in_every_terminal_status(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each registered series, DONE/SKIPPED/VERIFIED, 401 days after it went
    terminal (past the 400-day purge) is kept; a non-cadence herd duty and
    per-batch/per-animal rows of the same keys are purged; at 1,201 days the
    rounds go too."""
    _headers, farm_id, animal_ids = await established_farm(client, "h01-ret-matrix@farm.in")
    now = datetime(2029, 6, 15, 12, 0)
    kept_at = now - timedelta(days=401)
    expired_at = now - timedelta(days=1201)
    batch_id = await seed_batch(farm_id, date(2027, 1, 1))
    kept: set[int] = set()
    expired: set[int] = set()
    purged: set[int] = set()
    statuses = (TaskStatus.DONE.value, TaskStatus.SKIPPED.value, TaskStatus.VERIFIED.value)
    for index, title_key in enumerate(sorted(CADENCE_HERD_ROUND_KEYS)):
        status = statuses[index % len(statuses)]
        category = "DEWORMING" if title_key == "deworming_round" else "VACCINE"
        args = {"month": "May", "year": 2028, "due_date": "2028-05-10"}
        kept.add(
            await seed_task(
                farm_id,
                category=category,
                title=f"{title_key} 2028",
                due_date=kept_at.date(),
                status=status,
                title_key=title_key,
                title_args=args,
                finished_at=kept_at,
            )
        )
        expired.add(
            await seed_task(
                farm_id,
                category=category,
                title=f"{title_key} 2026",
                due_date=expired_at.date(),
                status=status,
                title_key=title_key,
                title_args=args,
                finished_at=expired_at,
            )
        )
        purged.add(
            await seed_task(
                farm_id,
                category=category,
                title=f"{title_key} batch copy",
                due_date=kept_at.date(),
                status=status,
                title_key=title_key,
                title_args=args,
                purchase_batch_id=batch_id,
                finished_at=kept_at,
            )
        )
        purged.add(
            await seed_task(
                farm_id,
                category=category,
                title=f"{title_key} animal copy",
                due_date=kept_at.date(),
                status=status,
                title_key=title_key,
                title_args=args,
                animal_id=animal_ids[0],
                finished_at=kept_at,
            )
        )
    for title_key, category in (
        ("hoof_trimming_round", "HOOF_TRIMMING"),
        ("monthly_weighing_round", "WEIGHING"),
        ("morning_feed_routine", "FEED"),
        ("quarantine_fmd_vaccine", "VACCINE"),
    ):
        purged.add(
            await seed_task(
                farm_id,
                category=category,
                title=f"{title_key} done",
                due_date=kept_at.date(),
                status=TaskStatus.DONE.value,
                title_key=title_key,
                finished_at=kept_at,
            )
        )
    # A non-cadence duty younger than the 400-day floor is kept (the old
    # 365-day default would have purged it).
    young = await seed_task(
        farm_id,
        category="OTHER",
        title="manual chore",
        due_date=(now - timedelta(days=399)).date(),
        status=TaskStatus.DONE.value,
        finished_at=now - timedelta(days=399),
    )

    freeze_retention_clock(monkeypatch, now)
    deleted = await run_retention()

    remaining = {task.id for task in await all_farm_tasks(farm_id)}
    assert remaining == kept | {young}
    assert deleted == len(expired) + len(purged)


async def test_retention_keeps_each_farms_rounds_and_purges_each_farms_chores(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tenancy across the purge: both farms keep their herd rounds and round
    evidence; both lose their ordinary aged duties."""
    _ha, farm_a, animals_a = await established_farm(client, "h01-ret-a@farm.in")
    _hb, farm_b, _ = await established_farm(client, "h01-ret-b@farm.in")
    # health-08-worm-checks re-baseline: a worm check is issued in its own
    # month only, so the sweep runs on 1 October (the October check; the
    # September FMD round is then the late one). It ran on 1 September.
    freeze_cadence_date(monkeypatch, date(2026, 10, 1))
    await run_sweep(farm_a)
    await run_sweep(farm_b)
    a_round = next(
        task
        for task in await herd_series(farm_a, "fmd_vaccination_round")
        if occurrence_of(task) == ("September", 2026)
    )
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_a)
        assert farm is not None
        db.add(
            HealthRoundExclusion(
                farm_id=farm_a,
                task_id=a_round.id,
                animal_id=animals_a[0],
                reason="Kidded 3 days ago — vet deferred FMD",
                recorded_by_id=farm.owner_id,
            )
        )
        await db.commit()
    async with get_sessionmaker()() as db:
        targets_before = set(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id).where(
                        HealthRoundTarget.task_id == a_round.id
                    )
                )
            ).scalars()
        )
    assert targets_before
    completed = datetime(2026, 9, 1, 4, 30)
    await complete_all_pending(farm_a, completed)
    await complete_all_pending(farm_b, completed)

    freeze_retention_clock(monkeypatch, datetime(2027, 10, 20, 12, 0))  # 414 days later
    await run_retention()

    for farm_id in (farm_a, farm_b):
        left = await all_farm_tasks(farm_id)
        assert left, farm_id
        assert all(
            task.title_key in CADENCE_HERD_ROUND_KEYS and task.animal_id is None for task in left
        ), [(task.title_key, task.animal_id) for task in left]
        # All five calendar occurrences of the cycle plus PPR, completed 414
        # days ago, are still the farm's dedupe memory (cadence-jan27 removed
        # the January CCPP and deworming occurrences: seven before).
        assert {task.title_key for task in left} == ADULT_HERD_ROUND_KEYS
        assert len(left) == 6
    async with get_sessionmaker()() as db:
        exclusion = (
            await db.execute(
                select(HealthRoundExclusion).where(HealthRoundExclusion.task_id == a_round.id)
            )
        ).scalar_one()
        assert exclusion.reason == "Kidded 3 days ago — vet deferred FMD"
        targets_after = set(
            (
                await db.execute(
                    select(HealthRoundTarget.animal_id).where(
                        HealthRoundTarget.task_id == a_round.id
                    )
                )
            ).scalars()
        )
        assert targets_after == targets_before
        assert await db.get(HealthRound, a_round.id) is not None


@pytest.mark.parametrize(
    ("terminal_days", "cadence_days"),
    [(None, None), (400, 400)],
    ids=["shipped-defaults", "minimum-allowed"],
)
async def test_two_years_of_sweeps_never_reissue_any_round(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    terminal_days: int | None,
    cadence_days: int | None,
) -> None:
    """End-to-end coupling across the 2028 leap year, with the shipped
    defaults and with the shortest configuration the settings accept: the
    cadence sweep and the retention sweep run on the 1st and the last day of
    every month from Sep 2026 to Oct 2028; workers finish every duty at 10:00
    IST on the day it appears and retention runs at 17:30 IST. Every row the
    cadence ever creates is recorded, so a round that is purged and then
    re-issued is caught even though the purge removed the first copy: each
    herd round occurrence is issued exactly once and PPR exactly once a year
    (the old 365-day purge re-issued March and September 2027).
    herd-vaccines-01-cadence re-baseline: PPR is the 15 December series
    round (identity month and year; with sweeps on the 1st and the month's
    end it comes on 31 December), and the farm's first PPR and Goat Pox
    rounds (stocked 1 August 2026, before any 15 December round) come once,
    on the 1 September 2026 session, by their session identity."""
    overrides: dict[str, int] = {}
    if terminal_days is not None and cadence_days is not None:
        overrides = {
            "retention_terminal_task_days": terminal_days,
            "retention_cadence_round_days": cadence_days,
        }
    settings = _settings(**overrides)
    _headers, farm_id, _ = await established_farm(
        client, f"h01-two-years-{terminal_days}@farm.in", since=datetime(2026, 8, 1)
    )
    days: list[date] = []
    cursor = date(2026, 9, 1)
    while cursor <= date(2028, 10, 1):
        days.append(cursor)
        days.append(month_end(cursor.year, cursor.month))
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    issued: dict[int, tuple[str, str, date]] = {}
    hoof_dues: dict[int, date] = {}

    async def sweep_and_record(completed_at: datetime) -> None:
        await run_sweep(farm_id)
        for task in await all_farm_tasks(farm_id):
            if task.title_key in CADENCE_HERD_ROUND_KEYS and task.animal_id is None:
                identity = (
                    f"{task.title_args.get('month')} {task.title_args.get('year')}"
                    if task.title_key not in FIRST_ROUND_KEYS.values()
                    else str(task.title_args.get("session"))
                )
                issued.setdefault(task.id, (str(task.title_key), identity, task.due_date))
            if task.title_key == "hoof_trimming_round":
                hoof_dues.setdefault(task.id, task.due_date)
        await complete_all_pending(farm_id, completed_at)

    for day in days:
        freeze_cadence_date(monkeypatch, day)
        # Morning sweep; the crew finishes everything by 10:00 IST.
        await sweep_and_record(datetime(day.year, day.month, day.day, 4, 30))
        # The daily retention pass at 17:30 IST ...
        freeze_retention_clock(monkeypatch, datetime(day.year, day.month, day.day, 12, 0))
        await run_retention(settings)
        # ... is followed minutes later by the next cadence pass that day.
        await sweep_and_record(datetime(day.year, day.month, day.day, 13, 0))

    identities = [(key, identity) for key, identity, _due in issued.values()]
    assert len(identities) == len(set(identities)), sorted(
        identity for identity in identities if identities.count(identity) > 1
    )
    for key, identity, due in issued.values():
        if key in FIRST_ROUND_KEYS.values():
            assert due == date.fromisoformat(identity), (key, identity)
        else:
            month_name, year = identity.split(" ")
            assert (due.year, due.month) == (int(year), list(calendar.month_name).index(month_name))
    fmd = sorted(
        (due, identity) for key, identity, due in issued.values() if key == "fmd_vaccination_round"
    )
    assert [identity for _due, identity in fmd] == [
        "September 2026",
        "March 2027",
        "September 2027",
        "March 2028",
        "September 2028",
    ]
    ppr = sorted(due for key, _identity, due in issued.values() if key == "ppr_vaccination_round")
    assert ppr == [date(2026, 12, 31), date(2027, 12, 31)]
    first_rounds = sorted(
        (key, identity)
        for key, identity, _due in issued.values()
        if key in FIRST_ROUND_KEYS.values()
    )
    assert first_rounds == [
        ("goat_pox_first_round", "2026-09-01"),
        ("ppr_first_round", "2026-09-01"),
    ]
    # x-time-money-units-8: the 6-monthly hoof round keeps its interval.
    hoof = sorted(hoof_dues.values())
    assert all(later - earlier >= timedelta(days=182) for earlier, later in pairwise(hoof))


async def test_march_round_completed_on_day_one_survives_29_february(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """be-health-cadence-6 example: FMD completed 1 Mar 2027 used to be purged
    on 29 Feb 2028 and backfilled as an overdue 'March 2027' round next to
    the next day's March 2028 round."""
    _headers, farm_id, _ = await established_farm(
        client, "h01-leap-march@farm.in", since=datetime(2026, 12, 1)
    )
    freeze_cadence_date(monkeypatch, date(2027, 3, 1))
    await run_sweep(farm_id)
    await complete_all_pending(farm_id, datetime(2027, 3, 1, 4, 30))
    freeze_retention_clock(monkeypatch, datetime(2028, 2, 29, 12, 0))
    await run_retention()
    freeze_cadence_date(monkeypatch, date(2028, 2, 29))
    await run_sweep(farm_id)
    freeze_cadence_date(monkeypatch, date(2028, 3, 1))
    await run_sweep(farm_id)
    await run_sweep(farm_id)
    march = sorted(
        (occurrence_of(task), task.status, task.due_date)
        for task in await herd_series(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "March"
    )
    assert march == [
        (("March", 2027), "DONE", date(2027, 3, 1)),
        (("March", 2028), "PENDING", date(2028, 3, 1)),
    ]


async def test_buck_rotation_is_not_reissued_a_day_early_after_a_leap_year_purge(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """x-time-money-units-8: buck rotation dedupes on a 365-day lookback of
    task history. Under the old 365-day purge a rotation completed on its
    due day was deleted on the leap-year anniversary eve and re-issued a day
    early; with the 400-day floor the history survives."""
    headers = await owner_with_farm(client, email="h01-buck@farm.in")
    farm_id = int(headers["X-Farm-Id"])
    await add_animal(
        client,
        headers,
        "OLD-BUCK-1",
        sex="M",
        bucket="BREEDING",
        date_of_birth="2022-01-01",
        weight_kg=45.0,
        weight_date="2025-01-01",
    )
    await set_farm_created(farm_id, datetime(2026, 1, 1))
    await set_animals_created(farm_id, datetime(2026, 1, 1))
    freeze_cadence_date(monkeypatch, date(2027, 3, 1))
    await run_sweep(farm_id)
    rotations = [t for t in await all_farm_tasks(farm_id) if t.category == "BUCK_ROTATION"]
    assert [t.due_date for t in rotations] == [date(2027, 3, 1)]
    await complete_all_pending(farm_id, datetime(2027, 3, 1, 4, 30))
    freeze_retention_clock(monkeypatch, datetime(2028, 2, 29, 12, 0))
    await run_retention()
    freeze_cadence_date(monkeypatch, date(2028, 2, 29))
    await run_sweep(farm_id)
    rotations = [t for t in await all_farm_tasks(farm_id) if t.category == "BUCK_ROTATION"]
    assert [(t.due_date, t.status) for t in rotations] == [(date(2027, 3, 1), "DONE")]


def test_settings_from_environment_enforce_the_floors(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment's env file is what boots: the old 365 default (or the
    finding's 90) must refuse, 400/1200 must load, and an inverted pair must
    refuse with a message naming the variable."""
    for name in ("GOATFARM_RETENTION_TERMINAL_TASK_DAYS", "GOATFARM_RETENTION_CADENCE_ROUND_DAYS"):
        monkeypatch.delenv(name, raising=False)
    defaults = _settings()
    assert (defaults.retention_terminal_task_days, defaults.retention_cadence_round_days) == (
        400,
        1200,
    )
    for bad in ("365", "90", "399"):
        monkeypatch.setenv("GOATFARM_RETENTION_TERMINAL_TASK_DAYS", bad)
        with pytest.raises(ValidationError):
            _settings()
    monkeypatch.setenv("GOATFARM_RETENTION_TERMINAL_TASK_DAYS", "400")
    monkeypatch.setenv("GOATFARM_RETENTION_CADENCE_ROUND_DAYS", "399")
    with pytest.raises(ValidationError):
        _settings()
    monkeypatch.setenv("GOATFARM_RETENTION_TERMINAL_TASK_DAYS", "900")
    monkeypatch.setenv("GOATFARM_RETENTION_CADENCE_ROUND_DAYS", "800")
    with pytest.raises(ValidationError, match="GOATFARM_RETENTION_CADENCE_ROUND_DAYS"):
        _settings()
    monkeypatch.setenv("GOATFARM_RETENTION_CADENCE_ROUND_DAYS", "900")
    assert _settings().retention_cadence_round_days == 900


# ---------------------------------------------------------------------------
# The read-only pre-deploy diagnostic
# ---------------------------------------------------------------------------


async def diagnose(as_of_utc: str) -> list[dict[str, Any]]:
    sql = DIAGNOSTIC.read_text(encoding="utf-8")
    assert sql.count(DIAGNOSTIC_NOW_ANCHOR) == 1
    pinned = sql.replace(DIAGNOSTIC_NOW_ANCHOR, f"SELECT TIMESTAMPTZ '{as_of_utc}' AS as_of")
    async with get_sessionmaker()() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        connection = await db.connection()
        rows = (await connection.exec_driver_sql(pinned)).mappings().all()
        await db.rollback()
    return [dict(row) for row in rows]


async def herd_round_identities(farm_id: int) -> dict[tuple[str, str], date]:
    return {
        (str(task.title_key), f"{task.title_args['month']} {task.title_args['year']}"): (
            task.due_date
        )
        for task in await all_farm_tasks(farm_id)
        if task.title_key in CADENCE_HERD_ROUND_KEYS
        and task.animal_id is None
        and task.purchase_batch_id is None
        and "month" in task.title_args
    }


async def test_diagnostic_matches_the_sweep_across_farms_and_on_a_local_month_start(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pinned at 19:00 UTC on 28 Feb 2027 — already 00:30 IST on 1 March
    2027 — the diagnostic must date the farm locally (March's FMD round is
    the current month, 'due today' on 1 March), list each masked round once
    with every masking row, skip a farm whose rounds carry identities, skip
    an occurrence before the farm's first animal, and predict exactly what
    the sweep then creates.

    cadence-jan27 re-baseline: this pinned the January CCPP round on a local
    new year (19:00 UTC on 31 December). January has no round now (register
    CAL-CCPP and Q8), so the same checks run on the first local day of
    March, where the UTC date (28 February) would still put March's latest
    occurrence in 2026, before farm A's first animal.

    herd-vaccines-01-cadence re-baseline: the Goat Pox round is the
    15 December one, so the masked occurrence is December 2026's, masked by
    the herd's own 15 December PPR round (which stands for its own
    occurrence by its identity); farm B is stocked from 1 January 2027, so
    no December 2026 round of its own is due late on 1 March either."""
    _ha, farm_a, animals_a = await established_farm(
        client, "h01-diag-a@farm.in", since=datetime(2026, 4, 15)
    )
    _hb, farm_b, _ = await established_farm(
        client, "h01-diag-b@farm.in", since=datetime(2027, 1, 1)
    )
    batch_a = await seed_batch(farm_a, date(2026, 4, 15))
    # Two masking rows for FMD March 2027 (one SKIPPED per-animal, one batch).
    mask_ids = [
        await seed_task(
            farm_a,
            category="VACCINE",
            title="Pre-kidding ET+TT vaccine: OSM-2027-03",
            due_date=date(2027, 3, 20),
            status=TaskStatus.SKIPPED.value,
            title_key="pre_kidding_vaccine",
            animal_id=animals_a[0],
        ),
        await seed_task(
            farm_a,
            category="VACCINE",
            title="[Batch #2027] Day 30: vaccinate Goat Pox (live viral, SC)",
            due_date=date(2027, 3, 5),
            title_key="quarantine_goat_pox_vaccine",
            purchase_batch_id=batch_a,
        ),
    ]
    # December 2026 Goat Pox masked by the herd's own PPR round.
    await seed_task(
        farm_a,
        category="VACCINE",
        title=PPR_SERIES_TITLE.format(month="December", year=2026),
        due_date=date(2026, 12, 15),
        status=TaskStatus.DONE.value,
        title_key="ppr_vaccination_round",
        title_args={
            "month": "December",
            "year": 2026,
            "due_date": "2026-12-15",
            "components": ["PPR"],
        },
    )
    # March 2026 is before farm A's first animal (15 April 2026): never listed.
    await seed_task(
        farm_a,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine: OSM-2026-03",
        due_date=date(2026, 3, 20),
        title_key="pre_kidding_vaccine",
        animal_id=animals_a[0],
    )
    # Farm A already holds every other in-window round under its identity.
    for title_key, category, month, year, due in (
        ("et_hs_premonsoon_round", "VACCINE", "May", 2026, date(2026, 5, 31)),
        ("deworming_round", "DEWORMING", "June", 2026, date(2026, 6, 30)),
        ("fmd_vaccination_round", "VACCINE", "September", 2026, date(2026, 9, 1)),
    ):
        await seed_task(
            farm_a,
            category=category,
            title=f"{title_key} {month} {year}",
            due_date=due,
            status=TaskStatus.DONE.value,
            title_key=title_key,
            title_args={"month": month, "year": year},
        )
    # Farm B: the same March masking row, but its FMD round already exists.
    await seed_task(
        farm_b,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine: OSM-2027-03",
        due_date=date(2027, 3, 20),
        title_key="pre_kidding_vaccine",
    )
    await seed_task(
        farm_b,
        category="VACCINE",
        title=FMD_TITLE.format(month="March", year=2027),
        due_date=date(2027, 3, 1),
        title_key="fmd_vaccination_round",
        title_args={"month": "March", "year": 2027, "due_date": "2027-03-01"},
    )

    as_of = "2027-02-28 19:00:00+00"
    rows = await diagnose(as_of)
    a_rows = [row for row in rows if row["farm_id"] == farm_a]
    assert not [row for row in rows if row["farm_id"] == farm_b]
    assert [
        (row["series"], row["occurrence"], row["due_date_after_deploy"], row["appears_as"])
        for row in a_rows
    ] == [
        ("goat_pox_round", "December 2026", date(2026, 12, 31), "overdue"),
        ("fmd_vaccination_round", "March 2027", date(2027, 3, 1), "due today"),
    ]
    assert list(a_rows[1]["masking_task_ids"]) == sorted(mask_ids)

    freeze_cadence_date(monkeypatch, date(2027, 3, 1))
    before_a = await herd_round_identities(farm_a)
    before_b = await herd_round_identities(farm_b)
    await run_sweep(farm_a)
    await run_sweep(farm_b)
    after_a = await herd_round_identities(farm_a)
    new_a = {key: value for key, value in after_a.items() if key not in before_a}
    predicted = {
        (str(row["series"]), str(row["occurrence"])): row["due_date_after_deploy"] for row in a_rows
    }
    # Every predicted round is created with the predicted due date, and the
    # sweep creates no other herd round (no January round exists to add).
    assert new_a == predicted
    after_b = await herd_round_identities(farm_b)
    assert ("fmd_vaccination_round", "March 2027") in before_b
    assert [key for key in after_b if key not in before_b] == []
    assert [row for row in await diagnose(as_of) if row["farm_id"] in (farm_a, farm_b)] == []


async def test_diagnostic_and_sweep_agree_for_a_farm_with_an_unknown_timezone(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A corrupt legacy farm.timezone falls back to Asia/Kolkata in both the
    sweep (utils.today/business_date) and the diagnostic."""
    _headers, farm_id, animals = await established_farm(
        client, "h01-diag-tz@farm.in", since=datetime(2025, 1, 1)
    )
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(timezone="Mars/Olympus"))
        await db.commit()
    await seed_task(
        farm_id,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine booster: NZB-2026-014",
        due_date=date(2026, 9, 25),
        title_key="pre_kidding_vaccine_booster",
        animal_id=animals[0],
    )
    # 31 Aug 20:00 UTC is 1 Sep 01:30 IST.
    rows = [row for row in await diagnose("2026-08-31 20:00:00+00") if row["farm_id"] == farm_id]
    assert [(row["series"], row["occurrence"], row["appears_as"]) for row in rows] == [
        ("fmd_vaccination_round", "September 2026", "due today")
    ]
    assert rows[0]["due_date_after_deploy"] == date(2026, 9, 1)
    freeze_cadence_date(monkeypatch, date(2026, 9, 1))
    await run_sweep(farm_id)
    identities = await herd_round_identities(farm_id)
    assert identities[("fmd_vaccination_round", "September 2026")] == date(2026, 9, 1)


# ---------------------------------------------------------------------------
# Repeat and concurrent sweeps through the production entry point
# ---------------------------------------------------------------------------


async def test_concurrent_sweeps_issue_each_unmasked_round_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The background sweep runs every few minutes and may overlap itself:
    three concurrent passes over a farm whose rounds used to be masked must
    still create each herd round occurrence exactly once."""
    _headers, farm_id, animal_ids = await established_farm(client, "h01-concurrent@farm.in")
    await seed_task(
        farm_id,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine: NZB-2026-014",
        due_date=date(2026, 9, 20),
        title_key="pre_kidding_vaccine",
        animal_id=animal_ids[0],
    )
    freeze_cadence_date(monkeypatch, date(2026, 9, 1))
    await asyncio.gather(run_sweep(farm_id), run_sweep(farm_id), run_sweep(farm_id))
    rounds = [
        (task.title_key, occurrence_of(task))
        for task in await all_farm_tasks(farm_id)
        if task.title_key in CADENCE_HERD_ROUND_KEYS
        and task.title_key != "ppr_vaccination_round"
        and task.animal_id is None
    ]
    assert len(rounds) == len(set(rounds))
    assert ("fmd_vaccination_round", ("September", 2026)) in rounds
    ppr = await herd_series(farm_id, "ppr_vaccination_round")
    assert len(ppr) == 1


async def test_background_batch_entry_point_heals_every_farm_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ensure_cadence_farm_batch is what production runs. Two tenants, one
    whose September FMD round was masked by a doe's tag and one already
    holding its round: the masked farm gets the round, the other gets none,
    and a second page over the same farms changes nothing."""
    _ha, farm_a, animals_a = await established_farm(client, "h01-batch-a@farm.in")
    _hb, farm_b, _ = await established_farm(client, "h01-batch-b@farm.in")
    await seed_task(
        farm_a,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine booster: OSM-2026-07",
        due_date=date(2026, 9, 12),
        title_key="pre_kidding_vaccine_booster",
        animal_id=animals_a[0],
    )
    b_round = await seed_task(
        farm_b,
        category="VACCINE",
        title=FMD_TITLE.format(month="September", year=2026),
        due_date=date(2026, 9, 1),
        title_key="fmd_vaccination_round",
        title_args={"month": "September", "year": 2026, "due_date": "2026-09-01"},
    )
    freeze_cadence_date(monkeypatch, date(2026, 9, 5))
    for _ in range(2):
        async with get_sessionmaker()() as db:
            visited, last = await ensure_cadence_farm_batch(db, batch_size=10)
        assert visited >= 2 and last >= max(farm_a, farm_b)
    a_sep = [
        task.due_date
        for task in await herd_series(farm_a, "fmd_vaccination_round")
        if occurrence_of(task) == ("September", 2026)
    ]
    assert a_sep == [date(2026, 9, 5)]
    b_sep = [
        task.id
        for task in await herd_series(farm_b, "fmd_vaccination_round")
        if occurrence_of(task) == ("September", 2026)
    ]
    assert b_sep == [b_round]
