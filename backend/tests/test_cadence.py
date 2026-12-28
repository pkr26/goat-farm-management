"""Recurring husbandry cadence (services/cadence.ensure_cadence_tasks).

Domain rules under test:
- The seasonal calendar rounds (FMD Sep/Mar, the ET round in May, PPR and Goat Pox
  on 15 December: herd-vaccines-01-cadence; the worm checks of Jun/Aug/Oct and the
  February pre-kidding check) fire once per (category, month, year) and are
  herd-level; a farm's first PPR and Goat Pox rounds come at its 1st and 15th
  sessions until its first 15 December round (the test_herd_vaccines_01 files).
  January has no round (cadence-jan27: tests/test_cadence_jan27.py). A worm
  check is issued in its own month only
  (health-08-worm-checks: tests/test_health_08_worm_checks.py).
- Interval rounds (hoof trimming, disinfection, weighing) respect their
  lookback windows; a round due inside the window — including an
  operator-scheduled one due in the coming weeks — suppresses the next. The
  external-parasite check (February, October) and the seasonal FAMACHA round
  have their own rules (health-08-worm-checks).
- The daily feed-room routine and the daily water check dedupe on
  (title_key, due date, any status) — a manually titled lookalike never
  suppresses the auto round (2026-10-01 audit, 03-6).
- Feed reorder (feeding-05): ONE grouped FEED_REORDER duty per farm counts
  the ingredients below a level the manager set (seeded levels are NULL and
  never alert); a pending engine duty (title_key) suppresses a second one,
  a manually titled lookalike never does.
- Buck rotation fires per male ≥ GOAT_PROFILE.buck_rotation_age_months with a
  365-day dedupe, coalescing dob/estimated_dob for the age math.
- A farm with no ACTIVE animals is a complete no-op.
- GET /api/tasks is read-only; the background sweep (run_ensure here)
  materializes the cadence idempotently, and every generated duty carries
  its localization key (title_key/title_args).

Business dates are frozen through the same monkeypatched ``today`` helper the
health suite uses (the farm-local business-date indirection), so no test
depends on the wall clock.
"""

from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_sessionmaker
from app.models import (
    Animal,
    Farm,
    FeedInventory,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundTarget,
    PurchaseBatch,
    Task,
    TaskStatus,
    VaccineDeferral,
)
from app.services.cadence import ensure_cadence_tasks
from app.services.health_rounds import round_counts
from app.utils import utcnow

from .conftest import owner_with_farm
from .type_helpers import Headers, json_int, json_object, json_objects

FMD_TITLE_TEMPLATE = (
    "FMD vaccination round ({month} {year}) — listed animals only "
    "(young kids get it in the kids' rounds); "
    "close via a bucket/batch vaccine health event"
)
# health-08-worm-checks: the deworming round is the worm check (register Q8).
DEWORM_TITLE_TEMPLATE = (
    "Worm check ({month} {year}) — FAMACHA and Five Point Check, every goat from 1 month "
    "(list: 2 months+); one pooled dung sample per pen; deworm only by the rules: "
    "kid pens by the 3rd, all by the 5th"
)
HOOF_TITLE = "Hoof trimming round (6-monthly) — trim all ages, heel to toe"
DISINFECTION_TITLE = "Shed disinfection round — disinfect + lime; extra attention to kidding pens"
WEIGHING_TITLE = "Monthly weighing round — record weights; grow-out buckets first"
ROUTINE_TITLE = (
    "Morning routine: sweep bunks before the 6:30 AM feeding; check and refill water troughs"
)
# herd-vaccines-01-cadence: the 15 December PPR and Goat Pox rounds and the
# 1 May ET round (key et_hs_premonsoon_round kept).
PPR_TITLE_TEMPLATE = (
    "PPR round ({month} {year}) — listed animals only (young kids get it in the kids' rounds)"
)
GOAT_POX_TITLE_TEMPLATE = (
    "Goat Pox round ({month} {year}) — listed animals only (young kids get it in the kids' rounds)"
)
ET_TITLE_TEMPLATE = (
    "ET pre-monsoon round ({year}) — listed animals only "
    "(young kids get it in the kids' rounds); finish by 31 May"
)
# A month-less PPR row from the deleted anniversary rule (legacy history).
LEGACY_PPR_TITLE = (
    "PPR annual vaccination round ({year}) — listed animals only "
    "(young kids get it in the kids' rounds)"
)


def freeze_business_date(monkeypatch: pytest.MonkeyPatch, frozen: date) -> date:
    """Pin the farm-local business date every service decision uses."""

    def frozen_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    monkeypatch.setattr("app.services.cadence.today", frozen_today)
    return frozen


async def make_animal(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    *,
    sex: str = "F",
    date_of_birth: str | None = None,
    estimated_dob: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "tag_number": tag,
        "sex": sex,
        "source": "PURCHASED",
        # FOUNDATION, the doelings' pen, takes no new male (UI decision 7);
        # buck rotation reads sex and age, not the pen.
        "current_bucket": "MALE_KIDS" if sex == "M" else "FOUNDATION",
        "historical_import_reason": "Cadence test fixture",
    }
    if date_of_birth is not None:
        payload["date_of_birth"] = date_of_birth
    if estimated_dob is not None:
        payload["estimated_dob"] = estimated_dob
    resp = await client.post("/api/animals", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return json_object(resp.json())


async def load_farm(farm_id: int) -> Farm:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm


async def run_ensure(farm_id: int) -> None:
    farm = await load_farm(farm_id)
    async with get_sessionmaker()() as db:
        await ensure_cadence_tasks(db, farm)


async def farm_tasks(farm_id: int, category: str | None = None) -> list[Task]:
    async with get_sessionmaker()() as db:
        stmt = select(Task).where(Task.farm_id == farm_id)
        if category is not None:
            stmt = stmt.where(Task.category == category)
        rows = (await db.execute(stmt.order_by(Task.id))).scalars().all()
    return list(rows)


async def seed_history_task(
    farm_id: int,
    *,
    category: str,
    title: str,
    due_date: date,
    status: str = TaskStatus.DONE.value,
    animal_id: int | None = None,
    title_key: str | None = None,
    purchase_batch_id: int | None = None,
    title_args: dict[str, Any] | None = None,
) -> None:
    """A pre-existing duty standing in for history created by earlier rounds."""
    async with get_sessionmaker()() as db:
        db.add(
            Task(
                farm_id=farm_id,
                title=title,
                due_date=due_date,
                category=category,
                status=status,
                animal_id=animal_id,
                purchase_batch_id=purchase_batch_id,
                title_key=title_key,
                title_args=dict(title_args) if title_args is not None else {},
                auto_generated=True,
                completed_at=utcnow() if status == TaskStatus.DONE.value else None,
                skipped_at=utcnow() if status == TaskStatus.SKIPPED.value else None,
            )
        )
        await db.commit()


async def set_reorder_level(farm_id: int, ingredient: str, level: float | None) -> None:
    """The manager's alert level (feeding-05 seeds NULL: no alerts)."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(FeedInventory)
            .where(FeedInventory.farm_id == farm_id, FeedInventory.ingredient == ingredient)
            .values(reorder_level=level)
        )
        await db.commit()


async def set_inventory(farm_id: int, ingredient: str, qty: float) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(FeedInventory)
            .where(FeedInventory.farm_id == farm_id, FeedInventory.ingredient == ingredient)
            .values(qty_on_hand=qty)
        )
        await db.commit()


# ---------------------------------------------------------------------------
# Calendar vaccination/deworming rounds
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("frozen", "category", "expected_title"),
    [
        (
            date(2026, 3, 3),
            "VACCINE",
            FMD_TITLE_TEMPLATE.format(month="March", year=2026),
        ),
        (
            date(2026, 9, 14),
            "VACCINE",
            FMD_TITLE_TEMPLATE.format(month="September", year=2026),
        ),
        (date(2026, 5, 2), "VACCINE", ET_TITLE_TEMPLATE.format(year=2026)),
        (
            date(2026, 12, 16),
            "VACCINE",
            GOAT_POX_TITLE_TEMPLATE.format(month="December", year=2026),
        ),
        (date(2026, 12, 16), "VACCINE", PPR_TITLE_TEMPLATE.format(month="December", year=2026)),
        (
            date(2026, 6, 15),
            "DEWORMING",
            DEWORM_TITLE_TEMPLATE.format(month="June", year=2026),
        ),
        (
            date(2026, 8, 3),
            "DEWORMING",
            DEWORM_TITLE_TEMPLATE.format(month="August", year=2026),
        ),
        (
            date(2026, 10, 1),
            "DEWORMING",
            DEWORM_TITLE_TEMPLATE.format(month="October", year=2026),
        ),
    ],
)
async def test_calendar_round_fires_in_month(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    frozen: date,
    category: str,
    expected_title: str,
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "C-001")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, frozen)

    await run_ensure(farm_id)
    rounds = [t for t in await farm_tasks(farm_id, category) if t.title == expected_title]
    assert len(rounds) == 1
    assert rounds[0].due_date == frozen
    assert rounds[0].animal_id is None
    assert rounds[0].auto_generated

    # A second board load in the same month must not mint a second round.
    await run_ensure(farm_id)
    rounds = [t for t in await farm_tasks(farm_id, category) if t.title == expected_title]
    assert len(rounds) == 1


async def test_no_vaccine_round_comes_off_a_session_day_and_first_rounds_on_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """herd-vaccines-01-cadence re-baseline: August has no calendar vaccine
    round, and there is no anniversary PPR round: the 14th issues none; the
    15th (August is a worm-check month, so not the 1st) brings the farm's
    first PPR and Goat Pox rounds."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "C-002")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 8, 14))
    await run_ensure(farm_id)
    assert [t.title for t in await farm_tasks(farm_id, "VACCINE")] == []
    freeze_business_date(monkeypatch, date(2026, 8, 15))
    await run_ensure(farm_id)
    assert sorted(t.title_key or "" for t in await farm_tasks(farm_id, "VACCINE")) == [
        "goat_pox_first_round",
        "ppr_first_round",
    ]


async def test_the_december_ppr_round_has_its_own_dedupe_and_round_snapshot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """herd-vaccines-01-cadence re-baseline: the PPR round is the 15 December
    series round, deduped by its occurrence (any status) and snapshotted with
    its one component; next December brings the next one."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "PPR-001")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 12, 15))

    await run_ensure(farm_id)
    ppr = [
        task
        for task in await farm_tasks(farm_id, "VACCINE")
        if task.title_key == "ppr_vaccination_round"
    ]
    assert len(ppr) == 1
    assert ppr[0].title == PPR_TITLE_TEMPLATE.format(month="December", year=2026)
    assert ppr[0].due_date == frozen
    async with get_sessionmaker()() as db:
        snapshot = await db.get(HealthRound, ppr[0].id)
        assert snapshot is not None
        assert snapshot.required_components == ["PPR"]

    await run_ensure(farm_id)
    assert (
        len(
            [
                task
                for task in await farm_tasks(farm_id, "VACCINE")
                if task.title_key == "ppr_vaccination_round"
            ]
        )
        == 1
    )

    freeze_business_date(monkeypatch, date(2027, 12, 15))
    await run_ensure(farm_id)
    ppr = [
        task
        for task in await farm_tasks(farm_id, "VACCINE")
        if task.title_key == "ppr_vaccination_round"
    ]
    assert [(task.due_date, task.title) for task in ppr] == [
        (date(2026, 12, 15), PPR_TITLE_TEMPLATE.format(month="December", year=2026)),
        (date(2027, 12, 15), PPR_TITLE_TEMPLATE.format(month="December", year=2027)),
    ]


async def test_calendar_round_dedupe_is_scoped_to_month_and_year(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Last year's differently-titled round never blocks this year's copy."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "C-003")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    await seed_history_task(
        farm_id,
        category="VACCINE",
        title=FMD_TITLE_TEMPLATE.format(month="September", year=2025),
        due_date=date(2025, 9, 14),
    )
    await seed_history_task(
        farm_id,
        category="VACCINE",
        title=FMD_TITLE_TEMPLATE.format(month="September", year=2026),
        due_date=date(2026, 9, 1),
    )
    await run_ensure(farm_id)

    # The 2025 round is outside this month; the 2026 one is inside it, so the
    # September 2026 round is suppressed despite the fresh load being due on
    # a different day of the month.
    fmd_2026 = [
        t
        for t in await farm_tasks(farm_id, "VACCINE")
        if t.title == FMD_TITLE_TEMPLATE.format(month="September", year=2026)
    ]
    assert len(fmd_2026) == 1  # only the seeded history row
    assert fmd_2026[0].due_date == date(2026, 9, 1)
    assert frozen == date(2026, 9, 14)  # the frozen date drove the month/year decision


async def seed_purchase_batch(farm_id: int, batch_date: date) -> int:
    """A bare purchase batch row: only its id anchors batch-scoped duties."""
    async with get_sessionmaker()() as db:
        batch = PurchaseBatch(farm_id=farm_id, date=batch_date, count=1, sex="F")
        db.add(batch)
        await db.commit()
        return batch.id


async def herd_rounds(farm_id: int, title_key: str) -> list[Task]:
    """Herd-level engine rounds of one series (no animal, no batch)."""
    return [
        task
        for task in await farm_tasks(farm_id)
        if task.title_key == title_key and task.animal_id is None and task.purchase_batch_id is None
    ]


async def test_calendar_round_ignores_year_in_animal_and_batch_titles(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """health-01: a doe's tag or a batch id that carries the year never
    stands in for the whole herd's round.

    The pre-kidding ET+TT duty appends the doe's tag and quarantine duties are
    prefixed '[Batch #<id>]'. The old dedupe matched ANY same-category duty
    due that month whose title contained the year, so 'NZB-2026-014' removed
    the September 2026 FMD round and '[Batch #2026]' the June deworming round,
    silently and permanently (the late backfill re-ran the same probe).
    health-08-worm-checks re-baseline: a worm check is issued in its own month
    only, never late, so the batch duty masks October's check here, the month
    the sweep runs in."""
    headers = await owner_with_farm(client)
    doe = await make_animal(client, headers, "NZB-2026-014")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 9, 1))
    await age_farm_creation(farm_id, date(2025, 1, 1))
    await age_animal_introduction(farm_id, date(2026, 1, 1))
    batch_id = await seed_purchase_batch(farm_id, date(2026, 6, 1))
    await seed_history_task(
        farm_id,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine: NZB-2026-014",
        due_date=date(2026, 9, 20),
        status=TaskStatus.PENDING.value,
        animal_id=json_int(doe["id"]),
        title_key="pre_kidding_vaccine",
        title_args={"tag": "NZB-2026-014", "due_date": "2026-09-20"},
    )
    # A pre-title_key legacy copy (title_key NULL) of the doe's booster: the
    # legacy substring fallback is limited to herd-level rows, so it cannot
    # match either.
    await seed_history_task(
        farm_id,
        category="VACCINE",
        title="Pre-kidding ET+TT vaccine booster: NZB-2026-014",
        due_date=date(2026, 9, 28),
        status=TaskStatus.PENDING.value,
        animal_id=json_int(doe["id"]),
    )
    await seed_history_task(
        farm_id,
        category="DEWORMING",
        title="[Batch #2026] Day 4: deworm — Albendazole/Closantel oral + Ivermectin SC",
        due_date=date(2026, 10, 4),
        purchase_batch_id=batch_id,
        title_key="quarantine_deworm",
        title_args={"batch_id": 2026, "day": 4, "due_date": "2026-10-04"},
    )

    await run_ensure(farm_id)

    fmd = await herd_rounds(farm_id, "fmd_vaccination_round")
    september = [t for t in fmd if t.title_args.get("month") == "September"]
    assert [(t.due_date, t.title) for t in september] == [
        (date(2026, 9, 1), FMD_TITLE_TEMPLATE.format(month="September", year=2026))
    ]
    # No June check is issued late in September.
    assert await herd_rounds(farm_id, "deworming_round") == []
    freeze_business_date(monkeypatch, date(2026, 10, 1))
    await run_ensure(farm_id)
    deworm = await herd_rounds(farm_id, "deworming_round")
    october = [t for t in deworm if t.title_args.get("month") == "October"]
    assert [(t.due_date, t.title) for t in october] == [
        (date(2026, 10, 1), DEWORM_TITLE_TEMPLATE.format(month="October", year=2026))
    ]
    for task in (*september, *october):
        async with get_sessionmaker()() as db:
            assert await db.get(HealthRound, task.id) is not None

    # The rounds now exist under their own identity: a re-sweep adds nothing.
    before = len(await farm_tasks(farm_id))
    await run_ensure(farm_id)
    assert len(await farm_tasks(farm_id)) == before


async def test_ppr_round_in_same_month_never_masks_calendar_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The herd's own PPR rows carry the year in their title and are VACCINE
    duties, so under the old substring dedupe a PPR row due in March hid the
    March FMD round from the late backfill (and one in December the Goat
    Pox round). PPR has its own programme key; it is not an FMD round.
    herd-vaccines-01-cadence re-baseline: the Goat Pox round is December's;
    a month-less legacy PPR row (the anniversary rule's) stands for no
    December occurrence, so the 15 December PPR round comes too."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "PPR-MASK-1")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 12, 20))
    await age_farm_creation(farm_id, date(2025, 1, 1))
    await age_animal_introduction(farm_id, date(2025, 1, 1))
    for due in (date(2026, 3, 10), date(2026, 12, 16)):
        await seed_history_task(
            farm_id,
            category="VACCINE",
            title=LEGACY_PPR_TITLE.format(year=2026),
            due_date=due,
            title_key="ppr_vaccination_round",
            title_args={"year": 2026, "due_date": due.isoformat()},
        )

    await run_ensure(farm_id)

    march = [
        t
        for t in await herd_rounds(farm_id, "fmd_vaccination_round")
        if t.title_args.get("month") == "March"
    ]
    assert [(t.due_date, t.status) for t in march] == [(date(2026, 3, 31), "PENDING")]
    goat_pox = await herd_rounds(farm_id, "goat_pox_round")
    assert [(t.due_date, t.title) for t in goat_pox] == [
        (date(2026, 12, 20), GOAT_POX_TITLE_TEMPLATE.format(month="December", year=2026))
    ]
    december_ppr = [
        t
        for t in await herd_rounds(farm_id, "ppr_vaccination_round")
        if t.title_args.get("month") == "December"
    ]
    assert [t.due_date for t in december_ppr] == [date(2026, 12, 20)]


async def test_skipped_engine_round_still_dedupes_its_occurrence(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Identity, not title text, is the dedupe key, and any status counts: a
    round the owner skipped (or one whose English fallback title differs)
    still stands for its (series, month, year) occurrence, while the same
    series' identity for another year never does. health-08-worm-checks
    re-baseline: a worm check is issued in its own month only, so the sweep
    runs on 1 October (the September FMD round is then the late one)."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "SKIP-1")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 10, 1))
    await age_farm_creation(farm_id, date(2026, 6, 1))
    await age_animal_introduction(farm_id, date(2026, 6, 1))
    await seed_history_task(
        farm_id,
        category="VACCINE",
        # Title deliberately free of the year: only the identity can match.
        title="FMD round — skipped by owner (vaccine out of stock)",
        due_date=date(2026, 9, 2),
        status=TaskStatus.SKIPPED.value,
        title_key="fmd_vaccination_round",
        title_args={"month": "September", "year": 2026, "due_date": "2026-09-02"},
    )
    await seed_history_task(
        farm_id,
        category="DEWORMING",
        title="Worm check — done",
        due_date=date(2026, 10, 1),
        title_key="deworming_round",
        # Last year's October identity cannot stand for this year's check.
        title_args={"month": "October", "year": 2025, "due_date": "2026-10-01"},
    )

    await run_ensure(farm_id)

    fmd = await herd_rounds(farm_id, "fmd_vaccination_round")
    assert [(t.status, t.due_date) for t in fmd] == [("SKIPPED", date(2026, 9, 2))]
    deworm = await herd_rounds(farm_id, "deworming_round")
    assert sorted((t.title_args["year"], t.due_date) for t in deworm) == [
        (2025, date(2026, 10, 1)),
        (2026, date(2026, 10, 1)),
    ]


# ---------------------------------------------------------------------------
# Interval husbandry rounds
# ---------------------------------------------------------------------------
async def test_interval_rounds_fire_on_a_fresh_farm(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "I-001")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    await run_ensure(farm_id)
    for category, title in (
        ("HOOF_TRIMMING", HOOF_TITLE),
        ("DISINFECTION", DISINFECTION_TITLE),
        ("WEIGHING", WEIGHING_TITLE),
    ):
        rounds = list(await farm_tasks(farm_id, category))
        assert [t.title for t in rounds] == [title]
        assert rounds[0].due_date == frozen
    # health-08-worm-checks: no 182-day spray round any more (the
    # external-parasite check comes in February and October), and the
    # FAMACHA round is the wet season's.
    assert await farm_tasks(farm_id, "SPRAYING") == []
    (famacha,) = await farm_tasks(farm_id, "FAMACHA")
    assert (famacha.title_key, famacha.due_date) == ("famacha_wet_season_round", frozen)


async def test_interval_rounds_respect_lookback_history(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "I-002")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    # A weighing 30 days back sits inside the 45-day window: no new round.
    await seed_history_task(
        farm_id,
        category="WEIGHING",
        title="Monthly weighing round (crew A)",
        due_date=frozen - timedelta(days=30),
    )
    # A hoof round 183 days back is outside the 182-day window: regenerate.
    await seed_history_task(
        farm_id,
        category="HOOF_TRIMMING",
        title="Hoof trimming round (previous)",
        due_date=frozen - timedelta(days=183),
        status=TaskStatus.SKIPPED.value,
    )
    await run_ensure(farm_id)

    assert [t.title for t in await farm_tasks(farm_id, "WEIGHING")] == [
        "Monthly weighing round (crew A)"
    ]
    hoof_titles = [t.title for t in await farm_tasks(farm_id, "HOOF_TRIMMING")]
    assert HOOF_TITLE in hoof_titles


# ---------------------------------------------------------------------------
# Daily feed-room routine
# ---------------------------------------------------------------------------
async def test_daily_routine_dedupes_per_business_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "D-001")
    farm_id = int(headers["X-Farm-Id"])
    day_one = freeze_business_date(monkeypatch, date(2026, 9, 14))

    await run_ensure(farm_id)
    await run_ensure(farm_id)
    routine = [t for t in await farm_tasks(farm_id, "FEED") if t.title == ROUTINE_TITLE]
    assert len(routine) == 1
    assert routine[0].due_date == day_one

    # The next business day gets its own copy even while yesterday's is still
    # PENDING (the dedupe is the exact title due TODAY).
    freeze_business_date(monkeypatch, day_one + timedelta(days=1))
    await run_ensure(farm_id)
    routine = [t for t in await farm_tasks(farm_id, "FEED") if t.title == ROUTINE_TITLE]
    assert len(routine) == 2


async def test_manually_titled_lookalikes_never_suppress_auto_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2026-10-01 audit, 03-6: the daily routine, the water check and the
    feed reorder alert used to dedupe on the free-text title (a prefix match
    for reorders), so a manually titled lookalike — manual duties may use
    category FEED — suppressed the engine's own round for as long as it
    stayed PENDING. The dedupe key is now the server-owned title_key (plus
    the ingredient arg for reorders), which clients never supply."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "D-002")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    water_title = (
        "Water check: clean and fill all troughs morning and evening "
        "(lactating does need 10–15 L/day)"
    )
    # Manual lookalikes: exact copies of the engine titles, PENDING, but
    # title_key NULL (manual duties carry no localization key).
    await seed_history_task(
        farm_id,
        category="FEED",
        title=ROUTINE_TITLE,
        due_date=frozen,
        status=TaskStatus.PENDING.value,
    )
    await seed_history_task(
        farm_id,
        category="FEED",
        title="Reorder Salt: 0 kg on hand (reorder level 100 kg)",
        due_date=frozen,
        status=TaskStatus.PENDING.value,
    )
    await seed_history_task(
        farm_id,
        category="WATER",
        title=water_title,
        due_date=frozen,
        status=TaskStatus.PENDING.value,
    )
    # feeding-05: levels are opt-in; the manager set one for salt.
    await set_reorder_level(farm_id, "Salt", 100.0)
    await run_ensure(farm_id)

    routines = [t for t in await farm_tasks(farm_id, "FEED") if t.title == ROUTINE_TITLE]
    assert len(routines) == 2, "the auto routine must appear beside the manual copy"
    assert [t.title_key for t in routines] == [None, "morning_feed_routine"]

    water = [t for t in await farm_tasks(farm_id, "WATER") if t.title == water_title]
    assert len(water) == 2
    assert [t.title_key for t in water] == [None, "daily_water_check"]

    # The manual "Reorder Salt" lookalike stays a FEED note; the engine's own
    # grouped reorder duty (feeding-05) is issued beside it regardless.
    salt = [t for t in await farm_tasks(farm_id, "FEED") if "Salt" in t.title]
    assert [t.title_key for t in salt] == [None]
    grouped = await farm_tasks(farm_id, "FEED_REORDER")
    assert len(grouped) == 1, "the engine's own reorder alert must not be suppressed"
    assert (grouped[0].title_key, grouped[0].title_args) == ("feed_reorder_group", {"count": 1})

    # The engine's own copies DO suppress: no further minting on re-sweep.
    await run_ensure(farm_id)
    assert len([t for t in await farm_tasks(farm_id, "FEED") if t.title == ROUTINE_TITLE]) == 2
    assert len(await farm_tasks(farm_id, "WATER")) == 2
    assert len(await farm_tasks(farm_id, "FEED_REORDER")) == 1


# ---------------------------------------------------------------------------
# Feed reorder
# ---------------------------------------------------------------------------
async def test_reorder_counts_under_level_ingredients_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "R-001")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    # Seeded inventory starts every canonical ingredient at 0 kg with NO
    # alert level (feeding-05): none of those alerts. The manager sets 100 kg
    # on three; one of them is then refilled above it. A pending owner note
    # merely MENTIONS another ingredient.
    for ingredient in ("Salt", "Crushed maize", "Groundnut haulms"):
        await set_reorder_level(farm_id, ingredient, 100.0)
    await set_inventory(farm_id, "Crushed maize", 150.0)
    await seed_history_task(
        farm_id,
        category="FEED",
        title="Owner note: reorder Groundnut haulms this week",
        due_date=frozen,
        status=TaskStatus.PENDING.value,
    )
    await run_ensure(farm_id)

    # One grouped duty, counting salt and groundnut haulms; the refilled
    # maize and the nine ingredients without a level do not count. The title
    # names no ingredient and freezes no quantity.
    [grouped] = await farm_tasks(farm_id, "FEED_REORDER")
    assert (grouped.status, grouped.title_key, grouped.title_args, grouped.due_date) == (
        "PENDING",
        "feed_reorder_group",
        {"count": 2},
        frozen,
    )
    assert grouped.title == "Buy feed: 2 items below their alert level"
    # The owner's note is untouched and does not stand in for the engine's duty.
    feed_titles = [t.title for t in await farm_tasks(farm_id, "FEED")]
    assert "Owner note: reorder Groundnut haulms this week" in feed_titles
    assert not any(title.startswith("Reorder ") for title in feed_titles)


async def test_reorder_pending_duty_suppresses_a_second_and_history_does_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "R-002")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    # History: a retired per-ingredient reminder, done three days ago.
    await seed_history_task(
        farm_id,
        category="FEED",
        title="Reorder Salt: 5 kg on hand (reorder level 100 kg)",
        title_key="feed_reorder",
        due_date=frozen - timedelta(days=3),
        status=TaskStatus.DONE.value,
    )
    await set_reorder_level(farm_id, "Salt", 100.0)
    await run_ensure(farm_id)
    # The old completed reminder does not count: a fresh grouped duty appears.
    assert [t.status for t in await farm_tasks(farm_id, "FEED_REORDER")] == ["PENDING"]

    await run_ensure(farm_id)
    # The pending grouped duty now suppresses a second one.
    assert [t.status for t in await farm_tasks(farm_id, "FEED_REORDER")] == ["PENDING"]


# ---------------------------------------------------------------------------
# Buck rotation
# ---------------------------------------------------------------------------
async def test_buck_rotation_age_math_and_coalesced_dob(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    # dob 2023-08-20 → 36 whole months on 2026-09-14 (day 14 < 20 floors to 36).
    old_buck = await make_animal(client, headers, "B-OLD", sex="M", date_of_birth="2023-08-20")
    # estimated_dob only (no recorded birth date) must coalesce the same way.
    estimated_buck = await make_animal(
        client, headers, "B-EST", sex="M", estimated_dob="2023-05-01"
    )
    # 27 months: under the 36-month rotation age.
    young_buck = await make_animal(client, headers, "B-YNG", sex="M", date_of_birth="2024-06-01")
    # Age alone must never rotate a doe.
    old_doe = await make_animal(client, headers, "B-DOE", sex="F", date_of_birth="2020-01-01")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 9, 14))

    await run_ensure(farm_id)
    rotations = await farm_tasks(farm_id, "BUCK_ROTATION")
    assert all(task.animal_id is not None for task in rotations)
    assert sorted(task.animal_id for task in rotations if task.animal_id is not None) == [
        old_buck["id"],
        estimated_buck["id"],
    ]
    by_animal = {t.animal_id: t for t in rotations}
    assert by_animal[old_buck["id"]].title == (
        "Rotate/replace buck B-OLD — 36 months old (inbreeding management)"
    )
    # estimated_dob 2023-05-01 → 40 whole months on 2026-09-14 (day 14 >= 1).
    assert by_animal[estimated_buck["id"]].title == (
        "Rotate/replace buck B-EST — 40 months old (inbreeding management)"
    )
    assert old_doe["id"] not in by_animal  # age alone never rotates a doe
    assert young_buck["id"] not in by_animal  # 27 months is under the floor


async def test_buck_rotation_dedupes_within_a_year(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    recent = await make_animal(client, headers, "B-REC", sex="M", date_of_birth="2020-01-01")
    stale = await make_animal(client, headers, "B-STL", sex="M", date_of_birth="2020-01-01")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    # Rotated 75 days ago (inside the 365-day dedupe) — no fresh duty.
    await seed_history_task(
        farm_id,
        category="BUCK_ROTATION",
        title="Rotate/replace buck B-REC — 79 months old (inbreeding management)",
        due_date=frozen - timedelta(days=75),
        animal_id=recent["id"],
    )
    # Rotated 378 days ago (outside the dedupe) — regenerate.
    await seed_history_task(
        farm_id,
        category="BUCK_ROTATION",
        title="Rotate/replace buck B-STL — 76 months old (inbreeding management)",
        due_date=frozen - timedelta(days=378),
        animal_id=stale["id"],
    )
    await run_ensure(farm_id)
    rotations = await farm_tasks(farm_id, "BUCK_ROTATION")
    by_animal: dict[int | None, int] = {}
    for task in rotations:
        by_animal[task.animal_id] = by_animal.get(task.animal_id, 0) + 1
    assert by_animal[recent["id"]] == 1  # only the history row
    assert by_animal[stale["id"]] == 2  # history + regenerated reminder


# ---------------------------------------------------------------------------
# Empty farm
# ---------------------------------------------------------------------------
async def test_empty_farm_is_a_no_op(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 9, 14))

    # No animals — even though September's FMD round, the daily routine and a
    # fully under-level seeded inventory would otherwise all fire.
    await run_ensure(farm_id)
    assert await farm_tasks(farm_id) == []


# ---------------------------------------------------------------------------
# Board hook (removed: the GET is read-only; the sweep materializes)
# ---------------------------------------------------------------------------
async def test_task_board_load_is_read_only_and_the_sweep_materializes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/tasks never mutates the board; cadence arrives via the sweep.

    Before the split, the list endpoint took the farm advisory lock and
    committed generated duties inside a read request. Now a bare board load
    returns only what the background sweep (or any earlier write) committed.
    """
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "H-001")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    def frozen_board_today(timezone_name: str) -> date:
        assert timezone_name == "Asia/Kolkata"
        return frozen

    monkeypatch.setattr("app.api.tasks.today", frozen_board_today)

    first = await client.get("/api/tasks", headers=headers)
    assert first.status_code == 200, first.text
    fmd_title = FMD_TITLE_TEMPLATE.format(month="September", year=2026)
    assert fmd_title not in [t["title"] for t in first.json()["today"]]
    assert await farm_tasks(farm_id) == []

    await run_ensure(farm_id)
    second = await client.get("/api/tasks", headers=headers)
    assert second.status_code == 200, second.text
    today_titles = [t["title"] for t in second.json()["today"]]
    assert fmd_title in today_titles
    assert ROUTINE_TITLE in today_titles

    await run_ensure(farm_id)
    fmd_tasks = [t for t in await farm_tasks(farm_id, "VACCINE") if t.title == fmd_title]
    assert len(fmd_tasks) == 1
    routine = [t for t in await farm_tasks(farm_id, "FEED") if t.title == ROUTINE_TITLE]
    assert len(routine) == 1


async def test_daily_routine_completed_today_is_not_re_minted(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Completing the routine and reloading the board must not duplicate it.

    The dedupe is any-status on the exact (title, due date): yesterday's
    DONE row has a different due date, but today's completed copy still
    proves today's routine exists.
    """
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "D-003")
    farm_id = int(headers["X-Farm-Id"])
    day = freeze_business_date(monkeypatch, date(2026, 9, 14))

    await run_ensure(farm_id)
    async with get_sessionmaker()() as db:
        routine = (
            await db.execute(
                select(Task).where(
                    Task.farm_id == farm_id,
                    Task.title == ROUTINE_TITLE,
                    Task.due_date == day,
                )
            )
        ).scalar_one()
        routine.status = TaskStatus.DONE.value
        routine.completed_at = utcnow()
        await db.commit()

    await run_ensure(farm_id)
    await run_ensure(farm_id)
    routine_rows = [t for t in await farm_tasks(farm_id, "FEED") if t.title == ROUTINE_TITLE]
    assert len(routine_rows) == 1
    assert routine_rows[0].status == TaskStatus.DONE.value


async def test_weighing_cadence_is_monthly_and_disinfection_quarterly(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lookbacks match their titles: 30 days for the monthly weighing
    round, 91 for quarterly disinfection — not the drifted 45/122 that made
    "monthly" fire ~8×/yr and "quarterly" ~3×/yr."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "I-003")
    farm_id = int(headers["X-Farm-Id"])
    frozen = freeze_business_date(monkeypatch, date(2026, 9, 14))

    # 30 days back: inside the monthly window → suppressed; 31: regenerate.
    await seed_history_task(
        farm_id,
        category="WEIGHING",
        title="Monthly weighing round (crew A)",
        due_date=frozen - timedelta(days=30),
    )
    # 91 days back: inside the quarterly window → suppressed; 92: regenerate.
    await seed_history_task(
        farm_id,
        category="DISINFECTION",
        title="Shed disinfection round (previous quarter)",
        due_date=frozen - timedelta(days=91),
    )
    await run_ensure(farm_id)
    assert [t.title for t in await farm_tasks(farm_id, "WEIGHING")] == [
        "Monthly weighing round (crew A)"
    ]
    assert [t.title for t in await farm_tasks(farm_id, "DISINFECTION")] == [
        "Shed disinfection round (previous quarter)"
    ]

    # Nudge both one day past their windows: both rounds regenerate.
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Task)
            .where(
                Task.farm_id == farm_id,
                Task.title.in_(
                    (
                        "Monthly weighing round (crew A)",
                        "Shed disinfection round (previous quarter)",
                    )
                ),
            )
            .values(due_date=frozen - timedelta(days=92))
        )
        await db.commit()
    await run_ensure(farm_id)
    assert len(await farm_tasks(farm_id, "WEIGHING")) == 2
    assert len(await farm_tasks(farm_id, "DISINFECTION")) == 2


async def age_farm_creation(farm_id: int, created: date) -> None:
    """Backfill must not resurrect rounds from before the farm existed."""
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(created_at=created))
        await db.commit()


async def age_animal_introduction(farm_id: int, introduced: date) -> None:
    """Age the farm's animal rows to their "arrival" (created_at floor), so a
    backfill test can stand for a farm whose stock predates the test run."""
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.farm_id == farm_id)
            .values(created_at=datetime(introduced.year, introduced.month, introduced.day))
        )
        await db.commit()


async def test_missed_seasonal_round_is_backfilled_late(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A round whose month passed without a board load is not silently
    dropped: the series' latest occurrence materializes late, due at that
    month's end (overdue), once per series."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "C-010")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 9, 14))
    await age_farm_creation(farm_id, date(2025, 1, 1))
    # The animals stood since 2025 too — the backfill floor is the earliest
    # animal-introduction fact, not merely farm creation.
    await age_animal_introduction(farm_id, date(2025, 1, 1))

    await run_ensure(farm_id)
    rounds = sorted(
        (t.category, t.title, t.due_date)
        for t in await farm_tasks(farm_id)
        if t.category in ("VACCINE", "DEWORMING")
    )
    # cadence-jan27: no January CCPP or deworming round is backfilled.
    # health-08-worm-checks: no worm check either (June's, August's, last
    # October's or February's pre-kidding check): a worm check is issued in
    # its own month only.
    # herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox rounds are
    # December's (last December's, late), and no anniversary PPR round comes.
    assert rounds == [
        ("VACCINE", ET_TITLE_TEMPLATE.format(year=2026), date(2026, 5, 31)),
        (
            "VACCINE",
            FMD_TITLE_TEMPLATE.format(month="March", year=2026),
            date(2026, 3, 31),
        ),
        (
            "VACCINE",
            FMD_TITLE_TEMPLATE.format(month="September", year=2026),
            date(2026, 9, 14),
        ),
        (
            "VACCINE",
            GOAT_POX_TITLE_TEMPLATE.format(month="December", year=2025),
            date(2025, 12, 31),
        ),
        (
            "VACCINE",
            PPR_TITLE_TEMPLATE.format(month="December", year=2025),
            date(2025, 12, 31),
        ),
    ]

    # The late copies are the series' record now: no second mint on reload.
    await run_ensure(farm_id)
    again = [t for t in await farm_tasks(farm_id) if t.category in ("VACCINE", "DEWORMING")]
    assert len(again) == len(rounds)


async def test_backfill_never_precedes_farm_creation(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rounds older than the farm itself are history, not duties: the floor
    is the later of one cycle ago, the farm's creation date and the first
    animal's arrival."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "C-011")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 9, 14))
    await age_farm_creation(farm_id, date(2026, 6, 1))
    await age_animal_introduction(farm_id, date(2026, 6, 1))

    await run_ensure(farm_id)
    titles = [t.title for t in await farm_tasks(farm_id) if t.category in ("VACCINE", "DEWORMING")]
    # health-08-worm-checks: the June and August worm checks are not issued
    # late in September. herd-vaccines-01-cadence: no anniversary PPR round,
    # and last December is before the farm.
    assert sorted(titles) == [
        FMD_TITLE_TEMPLATE.format(month="September", year=2026),
    ]


async def test_backfill_never_precedes_the_first_animal(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A farm registered months before its first goat arrived must not wake
    up to a board of "overdue" rounds from the animal-less months: the
    backfill floor is the farm's earliest animal-introduction fact (first
    animal row or purchase batch), not merely farm creation."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "C-012")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 9, 14))
    await age_farm_creation(farm_id, date(2026, 1, 1))
    await age_animal_introduction(farm_id, date(2026, 8, 20))

    await run_ensure(farm_id)
    rounds = [t for t in await farm_tasks(farm_id) if t.category in ("VACCINE", "DEWORMING")]
    # Only the current-month September FMD round survives: every January-June
    # series occurrence (and last December's) ended before the first animal
    # stood on the farm, and no duty from those months is materialized as
    # overdue (herd-vaccines-01-cadence: no anniversary PPR round either).
    assert [(t.category, t.due_date) for t in rounds] == [
        ("VACCINE", date(2026, 9, 14)),
    ]
    assert {t.title for t in rounds} == {
        FMD_TITLE_TEMPLATE.format(month="September", year=2026),
    }


async def test_backfill_floor_uses_farm_local_dates(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """health-11: created_at is naive UTC, but the floor is a farm-calendar
    fact. A farm and its first goat registered at 01:30 IST on 1 April
    (2026-03-31 20:00 UTC) arrived in April: the first sweep must not hand
    the new herd March's FMD round as an overdue duty."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "IST-001")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 4, 1))
    registered = datetime(2026, 3, 31, 20, 0)
    async with get_sessionmaker()() as db:
        await db.execute(update(Farm).where(Farm.id == farm_id).values(created_at=registered))
        await db.execute(
            update(Animal).where(Animal.farm_id == farm_id).values(created_at=registered)
        )
        await db.commit()

    await run_ensure(farm_id)

    rounds = [t for t in await farm_tasks(farm_id) if t.category in ("VACCINE", "DEWORMING")]
    # herd-vaccines-01-cadence: 1 April is a session day, so the farm's first
    # PPR and Goat Pox rounds come (no anniversary PPR round); no March FMD.
    assert sorted((t.title_key or "", t.due_date) for t in rounds) == [
        ("goat_pox_first_round", date(2026, 4, 1)),
        ("ppr_first_round", date(2026, 4, 1)),
    ]


async def test_interval_round_forward_window_suppresses_operator_scheduled_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An operator-created same-category duty due NEXT week counts too.

    The dedupe probe used to cover only [today - lookback, today]: a hoof
    trimming round already scheduled for next week did not suppress today's
    auto round, and the board grew a duplicate pair. The window now extends
    _INTERVAL_FORWARD_DEDUPE_DAYS ahead.
    """
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "F-001")
    farm_id = int(headers["X-Farm-Id"])
    day = freeze_business_date(monkeypatch, date(2026, 9, 14))
    await seed_history_task(
        farm_id,
        category="HOOF_TRIMMING",
        title="Hoof trimming round (operator-scheduled)",
        due_date=day + timedelta(days=7),
        status=TaskStatus.PENDING.value,
    )

    await run_ensure(farm_id)
    hoof = list(await farm_tasks(farm_id, "HOOF_TRIMMING"))
    assert len(hoof) == 1
    assert hoof[0].title == "Hoof trimming round (operator-scheduled)"

    # Beyond the forward window the auto round fires again (health-08-worm-
    # checks: the spray round left the interval rounds; disinfection stands in).
    await seed_history_task(
        farm_id,
        category="DISINFECTION",
        title="Disinfection round scheduled far ahead",
        due_date=day + timedelta(days=31),
        status=TaskStatus.PENDING.value,
    )
    await run_ensure(farm_id)
    disinfection_titles = sorted(t.title for t in await farm_tasks(farm_id, "DISINFECTION"))
    assert disinfection_titles == [
        "Disinfection round scheduled far ahead",
        DISINFECTION_TITLE,
    ]


async def test_daily_water_check_fires_once_per_business_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The trough round is its own daily WATER duty, deduped any-status."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "W-001")
    farm_id = int(headers["X-Farm-Id"])
    day = freeze_business_date(monkeypatch, date(2026, 9, 14))

    await run_ensure(farm_id)
    water = await farm_tasks(farm_id, "WATER")
    assert len(water) == 1
    assert water[0].due_date == day
    assert water[0].title_key == "daily_water_check"
    assert water[0].title_args["due_date"] == day.isoformat()
    # The trough duty routes to the feed crew like the feed routine.
    assert water[0].assigned_role_id is not None

    # Completed today still proves today's round exists; nothing re-mints.
    async with get_sessionmaker()() as db:
        row = await db.get(Task, water[0].id)
        assert row is not None
        row.status = TaskStatus.DONE.value
        row.completed_at = utcnow()
        await db.commit()
    await run_ensure(farm_id)
    assert len(await farm_tasks(farm_id, "WATER")) == 1

    # The next business day gets its own copy.
    freeze_business_date(monkeypatch, date(2026, 9, 15))
    await run_ensure(farm_id)
    assert len(await farm_tasks(farm_id, "WATER")) == 2


async def test_generated_duties_carry_title_keys_and_english_fallbacks(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every sweep-generated duty publishes title_key + structured args."""
    headers = await owner_with_farm(client)
    await make_animal(client, headers, "K-001")
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 9, 14))

    await run_ensure(farm_id)
    tasks = await farm_tasks(farm_id)
    assert tasks
    for task in tasks:
        assert task.title_key is not None, task.title
        assert task.title  # English fallback always populated
        assert task.title_args["due_date"] == task.due_date.isoformat()
    by_category = {task.category: task.title_key for task in tasks}
    assert by_category["WATER"] == "daily_water_check"
    assert by_category["WEIGHING"] == "monthly_weighing_round"
    assert by_category["HOOF_TRIMMING"] == "hoof_trimming_round"


async def test_farm_batch_isolates_per_farm_failures(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BIZ-2 (2026-09-16): one failing farm must not abort the whole keyset
    page — the next farm still materializes and the cursor advances past
    the failure so subsequent intervals make progress."""
    from app.services import cadence as cadence_module

    headers_a = await owner_with_farm(client, email="cad-fail-a@farm.in", farm_name="A")
    headers_b = await owner_with_farm(client, email="cad-fail-b@farm.in", farm_name="B")
    farm_a = int(headers_a["X-Farm-Id"])
    farm_b = int(headers_b["X-Farm-Id"])
    assert farm_b > farm_a

    calls: list[int] = []
    real = cadence_module.ensure_cadence_tasks

    from sqlalchemy import inspect

    def farm_id_of(farm: Farm) -> int:
        # farm.id attribute access lazy-loads once the session rolls a
        # poisoned farm back; the identity key survives expiration.
        identity = inspect(farm).identity
        assert identity is not None
        return json_int(identity[0])

    async def flaky(db: AsyncSession, farm: Farm) -> None:
        fid = farm_id_of(farm)
        calls.append(fid)
        if fid == farm_a:
            raise RuntimeError("persistent per-farm poison")
        await real(db, farm)

    monkeypatch.setattr(cadence_module, "ensure_cadence_tasks", flaky)
    async with get_sessionmaker()() as db:
        fetched, cursor = await cadence_module.ensure_cadence_farm_batch(
            db, batch_size=10, after_farm_id=0
        )
        await db.rollback()  # nothing should have been mutated by this probe

    assert farm_a in calls and farm_b in calls
    assert cursor >= farm_b  # the cursor advanced PAST the failing farm
    assert fetched >= 2


# ---------------------------------------------------------------------------
# health-02: herd rounds leave purchase-batch quarantine to its own protocol
# ---------------------------------------------------------------------------
async def purchase_batch(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_date: date,
    *,
    count: int = 3,
    sex: str = "F",
) -> int:
    """A real purchase batch: stub animals in QUARANTINE plus the 45-day protocol.

    ``sex``: the stubs' sex. herd-round-deferrals-and-spacing: a bought doe
    10 months old may be in kid for 213 days after her purchase, so the one
    deferral rule leaves her off the day-30 goat pox; a test about something
    else that doses the whole batch buys males."""
    resp = await client.post(
        "/api/purchases/new",
        json={
            "date": batch_date.isoformat(),
            "supplier": "Nizamabad weekly market",
            "count": count,
            "avg_age_months": 10,
            "create_animals": True,
            "sex": sex,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return json_int(json_object(resp.json())["id"])


async def herd_health_rounds(farm_id: int) -> list[Task]:
    """Herd-level VACCINE/DEWORMING rounds (no animal, no purchase batch)."""
    return [
        task
        for task in await farm_tasks(farm_id)
        if task.category in ("VACCINE", "DEWORMING")
        and task.animal_id is None
        and task.purchase_batch_id is None
    ]


async def work_quarantine_protocol(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, batch_id: int
) -> dict[str, list[int]]:
    """Do every protocol duty the way the farm does, then release the batch.

    Plain duties are completed; each vaccine/deworming duty is closed by a
    batch-scoped health event linked to it and dated on its due day. Returns
    the protocol health-event ids by duty title_key.
    """
    duties = sorted(
        (task for task in await farm_tasks(farm_id) if task.purchase_batch_id == batch_id),
        key=lambda task: (task.due_date, task.id),
    )
    events: dict[str, list[int]] = {}
    for duty in duties:
        if duty.category == "QUARANTINE":
            done = await client.post(f"/api/tasks/{duty.id}/complete", headers=headers)
            assert done.status_code == 200, done.text
        elif duty.category in ("VACCINE", "DEWORMING"):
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
            assert duty.title_key is not None
            events[duty.title_key] = [json_int(row["id"]) for row in json_objects(recorded.json())]
    release = next(duty for duty in duties if duty.category == "BUCKET_MOVE")
    released = await client.post(f"/api/tasks/{release.id}/complete", headers=headers)
    assert released.status_code == 200, released.text
    return events


async def round_coverage(task_id: int) -> list[HealthRoundCoverage]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(HealthRoundCoverage)
                    .where(HealthRoundCoverage.task_id == task_id)
                    .order_by(HealthRoundCoverage.animal_id, HealthRoundCoverage.component)
                )
            ).scalars()
        )


async def round_target_ids(task_id: int) -> list[int]:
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


async def round_event_dates(event_ids: list[int]) -> set[date]:
    async with get_sessionmaker()() as db:
        return set(
            (
                await db.execute(select(HealthEvent.date).where(HealthEvent.id.in_(event_ids)))
            ).scalars()
        )


async def round_counts_for(task_id: int) -> tuple[int, int, int, int]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return await round_counts(db, round_)


async def test_first_purchase_batch_defers_herd_rounds_until_animals_leave_quarantine(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """be-health-cadence-1: a new farm stocked by its first purchase batch.

    The protocol gives day-4 deworming, day-10 PPR, day-20 ET+TT, day-30
    Goat Pox and day-40 FMD. No herd round may claim the batch while it is in
    quarantine (the old sweep put a PPR and the November Goat Pox round 'due
    today' on arrival day). After release the deferred rounds appear. A
    programme the protocol completes (PPR) is credited from those very doses,
    so nobody is asked for a second live PPR dose (cadence-jan27: January has
    no CCPP or deworming round any more, so the 5 January sweep issues
    neither). FMD and ET carry a 4-week booster interval (28 days since
    health-07; live Goat Pox has none, so its protocol dose is the whole
    course and its round closes): the protocol's lone dose is credited only
    until its booster date. Every round here is declared after
    that date, so it gives the released animals the booster that their
    per-animal schedule already marks OVERDUE (reviewer round 1); a round
    declared before it would credit the dose (verification round 2).

    herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox rounds are
    the 15 December series rounds (no anniversary PPR round, no November
    Goat Pox round): the batch was in quarantine on 15 December, so the
    5 January sweep issues December 2025's rounds late (due 31 December),
    each closed from the protocol doses; the May round asks ET only.

    quarantine-v2 round A, repair 1 re-baseline (S1, S9): protocol v2 gives
    the drench and ET + TT dose 1 on day 4 (13 Nov), PPR, Goat Pox and FMD
    dose 1 on day 11 (20 Nov), the ET + TT booster on day 25 (4 Dec) and the
    FMD booster on day 39 (18 Dec), so the ET and FMD courses are complete in
    quarantine: no young-stock booster round asks the released animals for a
    booster. The March FMD round lists them (the 18 Dec booster reaches 18
    Jun, short of the September round), but the March ET round asks the meat
    males their first dated ET repeat (3 months after the day-25 booster,
    stamped as before: RA-42) the same day, so the one deferral rule leaves
    them out of the FMD round (FMD_CLOSTRIDIAL_SPACING, owed 7 days after the
    ET ask) and it closes at once. Given on 4 March, that ET repeat is
    credited by the May round, which closes from it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 10, 1))
    # herd-round-deferrals-and-spacing re-baseline: bucks, so the day-30 goat
    # pox is given (a bought doe may be in kid and the one deferral rule leaves
    # her out of the live vaccine).
    batch_id = await purchase_batch(client, headers, date(2025, 11, 10), sex="M")

    for sweep_day in (date(2025, 11, 10), date(2025, 11, 24), date(2025, 12, 15)):
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)
        assert await herd_health_rounds(farm_id) == []
    # The rest of the farm's calendar still runs while the batch is isolated.
    assert await farm_tasks(farm_id, "WATER")

    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    assert {key: await round_event_dates(ids) for key, ids in protocol.items()} == {
        "quarantine_deworm": {date(2025, 11, 13)},
        "quarantine_et_dose1": {date(2025, 11, 13)},
        "quarantine_ppr_vaccine": {date(2025, 11, 20)},
        "quarantine_goat_pox_vaccine": {date(2025, 11, 20)},
        "quarantine_fmd_vaccine": {date(2025, 11, 20)},
        "quarantine_et_booster": {date(2025, 12, 4)},
        "quarantine_fmd_booster": {date(2025, 12, 18)},
    }

    freeze_business_date(monkeypatch, date(2026, 1, 5))
    await run_ensure(farm_id)
    rounds = {task.title_key: task for task in await herd_health_rounds(farm_id)}
    assert set(rounds) == {"ppr_vaccination_round", "goat_pox_round"}
    ppr = rounds["ppr_vaccination_round"]
    assert (ppr.due_date, ppr.status, ppr.completed_by_id) == (date(2025, 12, 31), "DONE", None)
    assert (ppr.title_args["month"], ppr.title_args["year"]) == ("December", 2025)
    assert ppr.completed_at is not None
    assert {row.health_event_id for row in await round_coverage(ppr.id)} == set(
        protocol["quarantine_ppr_vaccine"]
    )
    # The day-11 Goat Pox dose (20 Nov) is the whole course since health-07
    # (live Goat Pox has no booster): the late December round credits it
    # and closes from that evidence.
    goat_pox = rounds["goat_pox_round"]
    assert (goat_pox.title, goat_pox.due_date, goat_pox.status) == (
        GOAT_POX_TITLE_TEMPLATE.format(month="December", year=2025),
        date(2025, 12, 31),
        "DONE",
    )
    assert {row.health_event_id for row in await round_coverage(goat_pox.id)} == set(
        protocol["quarantine_goat_pox_vaccine"]
    )
    assert await round_counts_for(goat_pox.id) == (3, 0, 3, 0)

    freeze_business_date(monkeypatch, date(2026, 3, 2))
    await run_ensure(farm_id)
    march = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "March"
    ]
    assert [(task.status, task.completed_by_id) for task in march] == [("DONE", None)]
    assert await round_coverage(march[0].id) == []
    assert await round_counts_for(march[0].id) == (3, 0, 0, 0)
    async with get_sessionmaker()() as db:
        spaced = list(
            (
                await db.execute(
                    select(VaccineDeferral).where(VaccineDeferral.task_id == march[0].id)
                )
            ).scalars()
        )
    assert {(row.programme, row.reason, row.give_from) for row in spaced} == {
        ("FMD", "FMD_CLOSTRIDIAL_SPACING", date(2026, 3, 9))
    }
    assert len(spaced) == 3
    (et_repeat,) = [
        task
        for task in await herd_rounds(farm_id, "young_stock_booster_round")
        if task.title_args.get("month") == "March"
    ]
    assert et_repeat.title_args["components"] == ["Enterotoxaemia (ET)"]
    assert et_repeat.status == "PENDING"
    assert await round_counts_for(et_repeat.id) == (3, 0, 0, 3)

    # The farm gives that ET repeat on 4 March; the May round (ET only since
    # herd-vaccines-01-cadence) credits it by its reach rule (the meat males'
    # repeat every 4 months, dated-repeats-and-young-stock-guards) and closes
    # from that evidence, so the batch is on the herd's cycle.
    # Reviewed for the dose day (the routes' clock is the real one, and the
    # release moved the bucks today: no vaccine on a release day).
    reviewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            # The released bucks' pen (FOUNDATION takes no male).
            "bucket": "MALE_KIDS",
            "task_id": et_repeat.id,
            "round_component": "Enterotoxaemia (ET)",
            "event_date": "2026-03-04",
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    boosted = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "expected_animal_ids": reviewed.json()["target_animal_ids"],
            "type": "VACCINE",
            "disease_target": "Enterotoxaemia (ET)",
            "schedule_template_name": "Enterotoxaemia (ET)",
            "task_id": et_repeat.id,
            "date": "2026-03-04",
        },
        headers=headers,
    )
    assert boosted.status_code == 201, boosted.text
    repeat_events = {json_int(row["id"]) for row in json_objects(boosted.json())}
    freeze_business_date(monkeypatch, date(2026, 5, 4))
    await run_ensure(farm_id)
    (et_hs,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert (et_hs.status, et_hs.completed_by_id) == ("DONE", None)
    assert len(repeat_events) == 3
    assert {row.health_event_id for row in await round_coverage(et_hs.id)} == repeat_events
    assert await round_counts_for(et_hs.id) == (3, 0, 3, 0)


async def test_owner_timeline_deferred_goat_pox_round_closes_from_the_unboosted_protocol_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """be-health-cadence-1 on the owner's own timeline, a year back so every
    dose is in the past: the first batch arrives on 24 Nov and is the farm's
    only stock, so November's Goat Pox round and the PPR round are deferred.
    On release day (7 Jan) the sweep issues both. The day-11 PPR completes
    PPR; the day-11 live Goat Pox dose (4 Dec) is the whole course since
    health-07 (no booster, register Q3), so it covers the round as well.
    Both rounds close DONE from the protocol doses, attributed to nobody,
    instead of asking for a second live Goat Pox dose (verification round
    2). The schedule shows the dose DONE, with no booster and the next dose 3
    years on. quarantine-v2 round A, repair 1 re-baseline (S1): v1's Goat Pox
    dose fell on day 30 (23 Dec).
    herd-vaccines-01-cadence re-baseline: the rounds are December 2025's
    PPR and Goat Pox rounds (the batch was in quarantine on 15 December),
    issued late on 7 January, due 31 December."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 11, 20))
    # herd-round-deferrals-and-spacing re-baseline: bucks, so the day-30 goat
    # pox is given (a bought doe may be in kid and the one deferral rule leaves
    # her out of the live vaccine).
    batch_id = await purchase_batch(client, headers, date(2025, 11, 24), sex="M")
    freeze_business_date(monkeypatch, date(2025, 11, 24))
    await run_ensure(farm_id)
    assert await herd_health_rounds(farm_id) == []

    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    assert await round_event_dates(protocol["quarantine_goat_pox_vaccine"]) == {date(2025, 12, 4)}
    freeze_business_date(monkeypatch, date(2026, 1, 7))
    await run_ensure(farm_id)
    await run_ensure(farm_id)

    (goat_pox,) = await herd_rounds(farm_id, "goat_pox_round")
    assert (goat_pox.due_date, goat_pox.status, goat_pox.completed_by_id) == (
        date(2025, 12, 31),
        "DONE",
        None,
    )
    assert {row.health_event_id for row in await round_coverage(goat_pox.id)} == set(
        protocol["quarantine_goat_pox_vaccine"]
    )
    (ppr,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert (ppr.status, ppr.completed_by_id) == ("DONE", None)

    arrival = (await round_target_ids(goat_pox.id))[0]
    for schedule_day in (date(2026, 1, 7), date(2026, 1, 18)):
        monkeypatch.setattr(
            "app.services.health.today", lambda *_args, _day=schedule_day, **_kwargs: _day
        )
        schedule = await client.get(f"/api/health/schedule/{arrival}", headers=headers)
        assert schedule.status_code == 200, schedule.text
        (row,) = [row for row in schedule.json()["rows"] if row["template_name"] == "Goat Pox"]
        assert (row["last_done"], row["booster_due"], row["next_due"], row["status"]) == (
            "2025-12-04",
            None,
            "2028-12-04",
            "DONE",
        )


async def test_round_snapshot_excludes_quarantine_and_credits_recent_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A round month while a batch is still in quarantine: the round targets
    only the established herd, credits a recent off-round dose that completes
    a primed course (a lone first FMD dose would only prime it), and reports
    the batch animals it left to their protocol."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    # The farm and its herd stood from 1 September: only September's rounds
    # are current, nothing earlier is backfilled.
    await age_farm_creation(farm_id, date(2026, 9, 1))
    herd = [await make_animal(client, headers, f"HERD-{index}") for index in range(3)]
    await age_animal_introduction(farm_id, date(2026, 9, 1))
    await purchase_batch(client, headers, date(2026, 9, 10), count=2)
    # herd[0] was primed in the March round; herd[1] has only a lone first
    # FMD dose at the same camp, which primes it and is not credited.
    for animal, dose_day in ((herd[0], "2026-03-10"), (herd[1], "2026-08-15")):
        primed = await client.post(
            "/api/health/events",
            json={
                "scope": "animal",
                "animal_id": animal["id"],
                "type": "VACCINE",
                "disease_target": "FMD",
                "schedule_template_name": "FMD",
                "product_name": "Raksha-Ovac",
                "date": dose_day,
            },
            headers=headers,
        )
        assert primed.status_code == 201, primed.text
    camp_dose = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": herd[0]["id"],
            "type": "VACCINE",
            "disease_target": "FMD",
            "schedule_template_name": "FMD",
            "product_name": "Raksha-Ovac (department camp)",
            "date": "2026-08-15",
        },
        headers=headers,
    )
    assert camp_dose.status_code == 201, camp_dose.text

    # herd-vaccines-01-cadence re-baseline: a session day (the 15th), so the
    # farm's first PPR round comes beside the FMD round (no anniversary PPR
    # round any more).
    freeze_business_date(monkeypatch, date(2026, 9, 15))
    await run_ensure(farm_id)

    (fmd,) = await herd_rounds(farm_id, "fmd_vaccination_round")
    herd_ids = sorted(json_int(animal["id"]) for animal in herd)
    assert await round_target_ids(fmd.id) == herd_ids
    assert fmd.status == "PENDING"
    progress = await client.get(f"/api/health/rounds/{fmd.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    body = progress.json()
    assert (body["total_targets"], body["covered_targets"], body["remaining_units"]) == (3, 1, 2)
    assert body["available_additions"] == 0
    assert body["quarantine_animals"] == 2
    by_id = {target["animal_id"]: target for target in body["targets"]}
    assert by_id[herd[0]["id"]]["covered_components"] == ["FMD"]
    assert by_id[herd[0]["id"]]["earlier_dose_components"] == ["FMD"]
    assert by_id[herd[1]["id"]]["earlier_dose_components"] == []
    assert {target["current_bucket"] for target in body["targets"]} == {"FOUNDATION"}

    (ppr,) = await herd_rounds(farm_id, "ppr_first_round")
    assert await round_target_ids(ppr.id) == herd_ids
    assert await round_counts_for(ppr.id) == (3, 0, 0, 3)


async def test_mid_quarantine_import_without_a_batch_stays_in_herd_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a purchase batch has a quarantine protocol. A historical import
    entered straight into QUARANTINE owns no batch and no protocol duties, so
    leaving it out of the herd rounds would leave it with no vaccination
    schedule at all: it stays a round target exactly as before."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    imported = await client.post(
        "/api/animals",
        json={
            "tag_number": "IMPORT-MIDQ-1",
            "sex": "F",
            "source": "PURCHASED",
            "current_bucket": "QUARANTINE",
            "historical_import_reason": "Bought last month; batch never recorded",
        },
        headers=headers,
    )
    assert imported.status_code == 201, imported.text
    # herd-vaccines-01-cadence re-baseline: a session day, so the farm's first
    # PPR and Goat Pox rounds come (no anniversary PPR round any more).
    freeze_business_date(monkeypatch, date(2026, 9, 15))
    await run_ensure(farm_id)
    rounds = await herd_health_rounds(farm_id)
    assert {task.title_key for task in rounds} == {
        "fmd_vaccination_round",
        "ppr_first_round",
        "goat_pox_first_round",
    }
    for task in rounds:
        assert await round_target_ids(task.id) == [json_int(imported.json()["id"])]


async def test_buck_rotation_duties_are_inserted_in_animal_id_order(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """health-13: each rotation duty's FK check takes KEY SHARE on its buck.
    The scan is oldest-first (DOB), but the inserts follow the canonical
    ANIMAL(id) lock order the lifecycle writers use."""
    headers = await owner_with_farm(client)
    younger = await make_animal(client, headers, "B-ID-LOW", sex="M", date_of_birth="2022-01-01")
    older = await make_animal(client, headers, "B-ID-HIGH", sex="M", date_of_birth="2019-01-01")
    assert younger["id"] < older["id"]
    farm_id = int(headers["X-Farm-Id"])
    freeze_business_date(monkeypatch, date(2026, 9, 14))

    await run_ensure(farm_id)
    rotations = await farm_tasks(farm_id, "BUCK_ROTATION")  # ordered by task id
    assert [task.animal_id for task in rotations] == [younger["id"], older["id"]]
