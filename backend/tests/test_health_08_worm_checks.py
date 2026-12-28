"""health-08-worm-checks: worm checks, the drench-vaccine gap warning, FAMACHA
and the parasite rounds (the owner's research register of 18 December 2026:
Q8, CAL-DEWORMING, H08-GAP, CAL-FAMACHA, CAL-ECTOPARASITE, Q1, LITTER-CHECKS;
docs/clinical-decisions-2026-12.md).

* Worm checks, not calendar drenches. The June deworming round becomes a worm
  check, joined by one on 1 August and one on 1 October (every pen), and a
  pre-kidding worm check on 1 February for the late-pregnant, kidding,
  nursing and kid pens only. Each lists goats from 2 months (the Deworming
  template's age) and credits no earlier drench. A worm check is issued only
  in its own month: never for a month already past (the owner's update of
  18 December 2026), and a new farm gets the month's check when it records
  its first animals.
* A drench given while a worm check is open counts for it, wherever it is
  recorded: before, a goat listed by two open worm checks (a kid-pen count
  still open on 1 August, say) and drenched in one stayed owed in the other,
  so the crew drenched it twice or excluded it by hand.
* The 'fraction' credit rule and PRECREDIT_REPEAT_FRACTION are deleted (Q1);
  migration c8e0a2b4d6f9 narrows the template CHECK.
* A kid-pen count on the 15th before a month whose kids' round gives a kid in
  a kid pen its 4-month vaccines, when the kid pens were last counted more
  than 75 days before (LITTER-CHECKS, Q6).
* FAMACHA every 14 days: every goat from 1 month in June to October; the
  late-pregnant, kidding and nursing pens every 14 days and every pen every
  28 days from 2 months in November to May. A worm check counts as that
  fortnight's scoring.
* The external-parasite check comes on 1 February and 1 October in place of
  the 182-day spray round.
* H08-GAP: a soft warning, never a block, when a drench and a PPR, Goat Pox,
  FMD, HS or CCPP dose of the same goat are less than 7 days apart, in either
  order (a macrocyclic-lactone product counts as a drench whatever its type).
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import asyncpg
import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthEvent,
    HealthRoundCoverage,
    PrecreditRule,
    Task,
    TaskCategory,
    VaccineTemplate,
)
from app.models.enums import Bucket
from app.services import health_rounds
from app.services.cadence import (
    _CALENDAR_CHECKS,
    _CALENDAR_ROUNDS,
    _ECTOPARASITE_CHECK_TITLE,
    _INTERVAL_ROUNDS,
    _KID_PEN_WORM_COUNT_TITLE,
    _MONTH_NAMES,
    _PREKIDDING_WORM_CHECK_TITLE,
    _WORM_CHECK_TITLE,
    CADENCE_HERD_ROUND_KEYS,
    ECTOPARASITE_CHECK_ROUND_KEY,
    FAMACHA_ALL_PENS_DRY_SEASON_DAYS,
    FAMACHA_DOE_PENS_ROUND_KEY,
    FAMACHA_ROUND_DAYS,
    FAMACHA_ROUND_KEY,
    FAMACHA_WET_SEASON_MONTHS,
    FAMACHA_WET_SEASON_ROUND_KEY,
    KID_PEN_COUNT_DAY,
    KID_PEN_COUNT_MAX_AGE_DAYS,
    _famacha_title,
    _kid_pen_worm_count_title,
)
from app.services.health import SEEDED_PROGRAMMES, DoseRecord, ProgrammeEvidence
from app.services.health_rounds import (
    DEWORM_GAP_PROGRAMMES,
    DEWORM_TO_VACCINE_PLAN_DAYS,
    DEWORM_VACCINE_WARN_DAYS,
    KID_PEN_DRENCH_BY_DAY,
    KID_PEN_WORM_COUNT_KEY,
    PREKIDDING_WORM_CHECK_KEY,
    WORM_CHECK_DRENCH_BY_DAY,
    WORM_CHECK_PEN_EPG_LIMITS,
    WORM_CHECK_PENS,
    WORM_CHECK_REFUGIA_PENS,
    WORM_CHECK_ROUND_KEY,
    WORM_CHECK_ROUND_KEYS,
    herd_window_credit,
)
from app.services.herd_series import WHOLE_HERD_SERIES

from .conftest import ADMIN_URL, BACKEND_DIR, TEST_DB, database_direct_url, owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_target_ids,
    run_ensure,
)
from .test_hfu_13_release_catch_up import FarmCalendar
from .type_helpers import Headers, json_int, json_object, json_objects

FIVE_PENS = (
    Bucket.PREGNANCY_LATE.value,
    Bucket.DELIVERY.value,
    Bucket.RECOVERY.value,
    Bucket.MALE_KIDS.value,
    Bucket.FEMALE_KIDS.value,
)
KID_PENS = (Bucket.MALE_KIDS.value, Bucket.FEMALE_KIDS.value)
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(name="farm_day")
def pinned_farm_day(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> FarmCalendar:
    """Pin ``today`` in every loaded app module (``client`` builds the app),
    so doses can be recorded on the days the rounds are declared."""
    del client
    import app.utils as app_utils

    real_today = app_utils.today
    pinned = FarmCalendar(date(2027, 1, 1))
    for name, module in list(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        if getattr(module, "today", None) is real_today:
            monkeypatch.setattr(module, "today", pinned.today)
    return pinned


async def stocked_farm(
    client: httpx.AsyncClient, since: date, *, email: str = "owner@farm.in"
) -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email=email)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, since)
    return headers, farm_id


async def goat(
    client: httpx.AsyncClient,
    headers: Headers,
    tag: str,
    bucket: str,
    *,
    sex: str = "F",
    born: date | None = None,
) -> int:
    """An animal in ``bucket``, born on ``born`` (both set directly: some pens
    are workflow pens, and the scenarios' dates lie after the real today)."""
    animal_id = json_int((await make_animal(client, headers, tag, sex=sex))["id"])
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == animal_id)
            .values(current_bucket=bucket, date_of_birth=born)
        )
        await db.commit()
    return animal_id


async def one_round(farm_id: int, title_key: str, **args: object) -> Task:
    rounds = [
        task
        for task in await herd_rounds(farm_id, title_key)
        if all(task.title_args.get(key) == value for key, value in args.items())
    ]
    assert len(rounds) == 1, [(task.title, task.title_args) for task in rounds]
    return rounds[0]


async def record(
    farm_id: int,
    animal_id: int,
    on: date,
    *,
    event_type: str = "DEWORMING",
    template: str | None = "Deworming",
    product: str | None = "Fenbendazole",
) -> int:
    """A stored health record (an off-round dose, a drench or a treatment)."""
    async with get_sessionmaker()() as db:
        template_id = None
        if template is not None:
            template_id = (
                await db.execute(select(VaccineTemplate.id).where(VaccineTemplate.name == template))
            ).scalar_one()
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type=event_type,
            product_name=product,
            disease_target=template,
            schedule_template_name=template,
            schedule_template_id=template_id,
        )
        db.add(event)
        await db.commit()
        return event.id


async def covered(task_id: int) -> set[int]:
    async with get_sessionmaker()() as db:
        return set(
            (
                await db.execute(
                    select(HealthRoundCoverage.animal_id).where(
                        HealthRoundCoverage.task_id == task_id
                    )
                )
            ).scalars()
        )


async def declare_round(
    client: httpx.AsyncClient,
    headers: Headers,
    farm_id: int,
    *,
    title: str,
    category: str,
    due: date,
    title_key: str | None = None,
) -> int:
    """A PENDING herd round started through POST /rounds/{id}/start."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            title_key=title_key,
            title_args={"month": _MONTH_NAMES[due.month - 1], "year": due.year}
            if title_key
            else {},
            due_date=due,
            category=category,
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        task_id = task.id
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 200, started.text
    return task_id


async def review(
    client: httpx.AsyncClient,
    headers: Headers,
    *,
    task_id: int,
    bucket: str,
    component: str,
    on: date | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "scope": "bucket",
        "bucket": bucket,
        "task_id": task_id,
        "round_component": component,
    }
    if on is not None:
        payload["event_date"] = on.isoformat()
    resp = await client.post("/api/health/events/preview", json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    return json_object(resp.json())


def gaps_of(preview: dict[str, object]) -> dict[int, tuple[str, str, str | None]]:
    return {
        json_int(row["animal_id"]): (str(row["date"]), str(row["kind"]), row.get("name"))
        for row in json_objects(preview.get("drench_vaccine_gaps", []))
    }


# ---------------------------------------------------------------------------
# The worm-check calendar (Q8, CAL-DEWORMING)
# ---------------------------------------------------------------------------
def test_the_worm_checks_come_in_february_june_august_and_october() -> None:
    months: dict[str, set[int]] = defaultdict(set)
    for month, category, key, _title in _CALENDAR_ROUNDS:
        months[key].add(month)
        if key in WORM_CHECK_ROUND_KEYS:
            assert category is TaskCategory.DEWORMING, key
    assert months[WORM_CHECK_ROUND_KEY] == {6, 8, 10}
    assert months[PREKIDDING_WORM_CHECK_KEY] == {2}
    assert (
        frozenset({WORM_CHECK_ROUND_KEY, PREKIDDING_WORM_CHECK_KEY, KID_PEN_WORM_COUNT_KEY})
        == WORM_CHECK_ROUND_KEYS
    )
    # Every worm-check series is a herd series retention keeps.
    assert WORM_CHECK_ROUND_KEYS <= CADENCE_HERD_ROUND_KEYS
    # No calendar drench in January (cadence-jan27), none in April either.
    assert not {1, 4} & set().union(*(months[key] for key in WORM_CHECK_ROUND_KEYS))


def test_the_pre_kidding_check_and_the_kid_pen_count_list_their_pens_only() -> None:
    assert WORM_CHECK_PENS == {
        PREKIDDING_WORM_CHECK_KEY: FIVE_PENS,
        KID_PEN_WORM_COUNT_KEY: KID_PENS,
    }
    assert WORM_CHECK_ROUND_KEY not in WORM_CHECK_PENS  # every pen


def test_the_pen_egg_limits_and_the_refugia_pens_are_the_registers() -> None:
    assert dict(WORM_CHECK_PEN_EPG_LIMITS) == {
        "PREGNANCY_LATE": 200,
        "DELIVERY": 200,
        "RECOVERY": 200,
        "MALE_KIDS": 400,
        "FEMALE_KIDS": 400,
        "FOUNDATION": 400,
        "BREEDING": 400,
        "PREGNANCY_EARLY": 500,
        "RESTING": 500,
    }
    assert WORM_CHECK_REFUGIA_PENS == ("FOUNDATION", "BREEDING", "PREGNANCY_EARLY", "RESTING")
    assert (WORM_CHECK_DRENCH_BY_DAY, KID_PEN_DRENCH_BY_DAY) == (5, 3)


REPO = Path(__file__).resolve().parents[2]
WORM_CHECK_GUIDE = REPO / "frontend" / "src" / "components" / "worm-check-guide.tsx"
EN_TS = REPO / "frontend" / "src" / "lib" / "i18n" / "en.ts"


def _frontend_source(path: Path) -> str:
    if not path.exists():  # backend-only checkout
        pytest.skip(f"{path.relative_to(REPO)} not present")
    return path.read_text(encoding="utf-8")


def _guide_table(name: str, opener: str, closer: str) -> str:
    source = _frontend_source(WORM_CHECK_GUIDE)
    found = re.search(
        rf"export const {name}\b[^=]*= {re.escape(opener)}(.*?){re.escape(closer)}",
        source,
        re.DOTALL,
    )
    assert found is not None, f"{name} not found in the worm-check guide"
    return found.group(1)


def test_the_worm_check_guide_shows_the_servers_pen_limits_spared_pens_and_rounds() -> None:
    """The herd-round panel's worm-check guide (frontend worm-check-guide.tsx)
    names the pens at each egg limit and the pens a pen drench spares from its
    own copy of the server's tables, and shows itself on the worm-check rounds
    only: the copies must hold what the server holds."""
    limits = {
        pen: int(value)
        for pen, value in re.findall(
            r"(\w+): (\d+)", _guide_table("WORM_CHECK_PEN_EPG_LIMITS", "{", "};")
        )
    }
    assert limits == dict(WORM_CHECK_PEN_EPG_LIMITS)
    spared = re.findall(r'"(\w+)"', _guide_table("WORM_CHECK_REFUGIA_PENS", "[", "];"))
    assert tuple(spared) == WORM_CHECK_REFUGIA_PENS
    keys = re.findall(r'"(\w+)"', _guide_table("WORM_CHECK_ROUND_KEYS", "new Set([", "]);"))
    assert frozenset(keys) == WORM_CHECK_ROUND_KEYS and len(keys) == len(WORM_CHECK_ROUND_KEYS)


def _english_catalog(key: str) -> str:
    source = _frontend_source(EN_TS)
    found = re.search(rf'^\s*"taskGen\.{re.escape(key)}":\s*"((?:[^"\\]|\\.)*)",', source, re.M)
    assert found is not None, key
    return found.group(1)


def test_the_english_catalog_titles_the_new_rounds_as_the_server_does() -> None:
    """The duty board renders a duty from its title key: the English catalog
    must say what the server's own title says, or the English board and the
    stored title disagree."""
    server = {
        WORM_CHECK_ROUND_KEY: _WORM_CHECK_TITLE,
        PREKIDDING_WORM_CHECK_KEY: _PREKIDDING_WORM_CHECK_TITLE,
        KID_PEN_WORM_COUNT_KEY: _KID_PEN_WORM_COUNT_TITLE,
        ECTOPARASITE_CHECK_ROUND_KEY: _ECTOPARASITE_CHECK_TITLE,
        FAMACHA_ROUND_KEY: _famacha_title(FAMACHA_ROUND_KEY),
        FAMACHA_WET_SEASON_ROUND_KEY: _famacha_title(FAMACHA_WET_SEASON_ROUND_KEY),
        FAMACHA_DOE_PENS_ROUND_KEY: _famacha_title(FAMACHA_DOE_PENS_ROUND_KEY),
    }
    for key, title in server.items():
        assert _english_catalog(key) == title, key


def test_every_worm_check_title_fits_the_title_column_and_states_its_rules() -> None:
    titles = {key: title for _month, _category, key, title in _CALENDAR_ROUNDS}
    for month, _category, key, title in _CALENDAR_ROUNDS:
        if key in WORM_CHECK_ROUND_KEYS:
            assert len(title.format(month=_MONTH_NAMES[month - 1], year=2027)) <= 200, key
    for key in (WORM_CHECK_ROUND_KEY, PREKIDDING_WORM_CHECK_KEY):
        assert "FAMACHA" in titles[key]
        assert "one pooled dung sample per pen" in titles[key]
        assert "kid pens by the 3rd, all by the 5th" in titles[key]
    assert titles[WORM_CHECK_ROUND_KEY].startswith("Worm check ({month} {year})")
    prekidding = titles[PREKIDDING_WORM_CHECK_KEY]
    assert prekidding.startswith("Pre-kidding worm check ({month} {year})")
    assert "late-pregnant, kidding, nursing and kid pens" in prekidding
    assert "200 eggs/g (kid pens 400)" in prekidding
    for month_name in _MONTH_NAMES:
        assert len(_kid_pen_worm_count_title(month_name, 2027)) <= 200
    assert "400 eggs/g" in _kid_pen_worm_count_title("April", 2027)
    for key in (FAMACHA_ROUND_KEY, FAMACHA_WET_SEASON_ROUND_KEY, FAMACHA_DOE_PENS_ROUND_KEY):
        assert len(_famacha_title(key)) <= 200, key
    for month, _category, _key, title in _CALENDAR_CHECKS:
        assert len(title.format(month=_MONTH_NAMES[month - 1], year=2027)) <= 200


async def test_1_august_and_1_october_check_every_pen_from_2_months(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    adult = await goat(client, headers, "WC-ADULT", "FOUNDATION")
    buck = await goat(client, headers, "WC-BUCK", "BREEDING", sex="M")
    resting = await goat(client, headers, "WC-REST", "RESTING")
    kid = await goat(client, headers, "WC-KID", "MALE_KIDS", sex="M", born=date(2027, 5, 20))
    newborn = await goat(client, headers, "WC-NEW", "RECOVERY", born=date(2027, 7, 10))
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    for day, month in ((date(2027, 8, 1), "August"), (date(2027, 10, 1), "October")):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
        check = await one_round(farm_id, WORM_CHECK_ROUND_KEY, month=month, year=2027)
        assert check.category == "DEWORMING" and check.due_date == day
        assert check.title.startswith(f"Worm check ({month} 2027)")
        listed = set(await round_target_ids(check.id))
        assert {adult, buck, resting, kid} <= listed
        if day.month == 8:
            # Three weeks old on 1 August: too young for a worm check.
            assert newborn not in listed
        else:
            assert newborn in listed  # 2.7 months on 1 October
        # A check lists every goat with no earlier drench credited.
        assert await covered(check.id) == set()


async def test_1_february_checks_the_five_pre_kidding_pens_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    in_pens = {
        pen: await goat(client, headers, f"PK-{pen}", pen, sex="M" if pen == "MALE_KIDS" else "F")
        for pen in FIVE_PENS
    }
    outside = {
        pen: await goat(client, headers, f"PK-{pen}", pen)
        for pen in ("FOUNDATION", "BREEDING", "PREGNANCY_EARLY", "RESTING")
    }
    young = await goat(client, headers, "PK-YOUNG", "FEMALE_KIDS", born=date(2026, 12, 15))
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    freeze_business_date(monkeypatch, date(2027, 2, 1))
    await run_ensure(farm_id)
    check = await one_round(farm_id, PREKIDDING_WORM_CHECK_KEY, month="February", year=2027)
    assert check.category == "DEWORMING" and check.due_date == date(2027, 2, 1)
    listed = set(await round_target_ids(check.id))
    assert listed == set(in_pens.values())
    assert not listed & set(outside.values())
    assert young not in listed  # 7 weeks old
    # No whole-herd worm check in February.
    assert await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY) == []

    # The round panel counts only the pens' kid too young for it, never
    # the goats of the other pens, as "left to the kids' rounds".
    read = await client.get(f"/api/health/rounds/{check.id}", headers=headers)
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["young_stock_animals"] == 1
    assert body["available_additions"] == 0


async def test_a_worm_check_is_never_issued_for_a_month_already_past(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A farm stocked since January whose first sweep after the release runs
    on 15 September gets no June or August check, and no February one: a
    worm check is only issued in its own month. The vaccination rounds keep
    their late backfill."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "PAST-1", "PREGNANCY_LATE")
    await goat(client, headers, "PAST-2", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    freeze_business_date(monkeypatch, date(2027, 9, 15))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY) == []
    assert await herd_rounds(farm_id, PREKIDDING_WORM_CHECK_KEY) == []
    # The May ET + HS round is still backfilled late, due at the month's end.
    (may,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert may.due_date == date(2027, 5, 31)
    freeze_business_date(monkeypatch, date(2027, 10, 3))
    await run_ensure(farm_id)
    october = await one_round(farm_id, WORM_CHECK_ROUND_KEY, month="October", year=2027)
    assert october.due_date == date(2027, 10, 3)
    freeze_business_date(monkeypatch, date(2027, 11, 1))
    await run_ensure(farm_id)
    assert len(await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY)) == 1


async def test_a_new_farm_gets_the_months_check_the_day_it_records_its_first_goats(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 8, 10))
    first = await goat(client, headers, "NEW-1", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 8, 10))
    freeze_business_date(monkeypatch, date(2027, 8, 10))
    await run_ensure(farm_id)
    august = await one_round(farm_id, WORM_CHECK_ROUND_KEY, month="August", year=2027)
    assert august.due_date == date(2027, 8, 10)
    assert await round_target_ids(august.id) == [first]
    # Nothing from before the first goat: no June check.
    assert [
        task.title_args["month"] for task in await herd_rounds(farm_id, WORM_CHECK_ROUND_KEY)
    ] == ["August"]


# ---------------------------------------------------------------------------
# No pre-credit; a drench given while a check is open counts for it (Q1)
# ---------------------------------------------------------------------------
def test_precredit_repeat_fraction_and_the_fraction_rule_are_gone() -> None:
    assert not hasattr(health_rounds, "PRECREDIT_REPEAT_FRACTION")
    assert not hasattr(health_rounds, "herd_window_start")
    assert "FRACTION" not in PrecreditRule.__members__
    assert {rule.value for rule in PrecreditRule} == {"reach", "none"}


def test_the_none_rule_counts_only_a_drench_dated_on_the_day_it_judges() -> None:
    deworming = next(item for item in SEEDED_PROGRAMMES if item.name == "Deworming")
    assert deworming.precredit_rule == PrecreditRule.NONE.value
    day = date(2027, 8, 1)

    def evidence(*days: date) -> ProgrammeEvidence:
        records = tuple(
            sorted(
                (DoseRecord(index + 1, on, None, None) for index, on in enumerate(days)),
                key=lambda dose: (dose.event_date, dose.event_id),
                reverse=True,
            )
        )
        return ProgrammeEvidence(records, records[-1] if records else None)

    assert herd_window_credit(deworming, evidence(day - timedelta(days=1)), day) is None
    assert herd_window_credit(deworming, evidence(day - timedelta(days=1), day), day) == 2
    assert herd_window_credit(deworming, evidence(day + timedelta(days=1)), day) is None


async def test_a_drench_counts_for_every_open_worm_check_that_asks_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, farm_day: FarmCalendar
) -> None:
    """The June check is still open on 1 August, so both checks list the doe.
    A drench recorded through the August check's review on 2 August covers
    her in the June check too; before, the June check went on asking for a
    second drench. A drench dated 31 July (before the August check) counts
    for the June check only: no worm check credits an earlier drench."""
    headers, farm_id = await stocked_farm(client, date(2027, 5, 1))
    doe = await goat(client, headers, "OVERLAP-DOE", "FOUNDATION")
    other = await goat(client, headers, "OVERLAP-OTHER", "BREEDING")
    await age_animal_introduction(farm_id, date(2027, 5, 1))
    for day in (date(2027, 6, 1), date(2027, 8, 1)):
        farm_day.day = day
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    june = await one_round(farm_id, WORM_CHECK_ROUND_KEY, month="June", year=2027)
    august = await one_round(farm_id, WORM_CHECK_ROUND_KEY, month="August", year=2027)
    assert {doe, other} <= set(await round_target_ids(june.id))
    assert {doe, other} <= set(await round_target_ids(august.id))

    farm_day.day = date(2027, 8, 2)
    reviewed = await review(
        client, headers, task_id=august.id, bucket="FOUNDATION", component="Deworming"
    )
    assert json_int(reviewed["target_count"]) == 1
    drenched = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": reviewed["target_animal_ids"],
            "type": "DEWORMING",
            "product_name": "Fenbendazole",
            "disease_target": "Deworming",
            "schedule_template_name": "Deworming",
            "task_id": august.id,
            "date": "2027-08-02",
        },
        headers=headers,
    )
    assert drenched.status_code == 201, drenched.text
    assert doe in await covered(august.id)
    assert doe in await covered(june.id)

    # A drench recorded today but dated before the August check.
    late = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": other,
            "type": "DEWORMING",
            "product_name": "Fenbendazole",
            "schedule_template_name": "Deworming",
            "date": "2027-07-31",
        },
        headers=headers,
    )
    assert late.status_code == 201, late.text
    assert other in await covered(june.id)
    assert other not in await covered(august.id)


async def test_the_database_refuses_the_fraction_rule() -> None:
    async with get_sessionmaker()() as db:
        rule = (
            await db.execute(
                select(VaccineTemplate.precredit_rule).where(VaccineTemplate.name == "Deworming")
            )
        ).scalar_one()
        assert rule == "none"
    connection = await asyncpg.connect(database_direct_url(TEST_DB))
    try:
        with pytest.raises(asyncpg.CheckViolationError):
            await connection.execute(
                "UPDATE vaccine_templates SET precredit_rule = 'fraction' WHERE name = 'Deworming'"
            )
    finally:
        await connection.close()


# ---------------------------------------------------------------------------
# Migration c8e0a2b4d6f9: the template CHECK without 'fraction'
# ---------------------------------------------------------------------------
REVISION = "c8e0a2b4d6f9"
PARENT = "a7c9e1b3d5f8"


def _throwaway() -> str:
    database = f"{TEST_DB}_h08wc_mig"
    assert re.fullmatch(r"[A-Za-z0-9_]+", database)
    assert "_test" in database
    return database


async def _admin(sql: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


async def _alembic(database: str, *args: str) -> None:
    env = os.environ.copy()
    url = database_direct_url(database).replace("postgresql://", "postgresql+asyncpg://", 1)
    env["GOATFARM_DATABASE_URL"] = url
    env["GOATFARM_MIGRATION_DATABASE_URL"] = url
    env["GOATFARM_MIGRATION_WRITES_QUIESCED"] = "true"
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr


async def test_the_migration_maps_a_fraction_row_to_none_and_round_trips() -> None:
    database = _throwaway()
    await _admin(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    await _admin(f'CREATE DATABASE "{database}"')
    url = database_direct_url(database)
    try:
        await _alembic(database, "upgrade", PARENT)
        connection = await asyncpg.connect(url)
        try:
            for name, rule in (("Deworming", "fraction"), ("FMD", "reach"), ("Wormer B", None)):
                await connection.execute(
                    "INSERT INTO vaccine_templates (name, precredit_rule) VALUES ($1, $2)",
                    name,
                    rule,
                )
        finally:
            await connection.close()

        await _alembic(database, "upgrade", REVISION)
        connection = await asyncpg.connect(url)
        try:
            rules = {
                row["name"]: row["precredit_rule"]
                for row in await connection.fetch(
                    "SELECT name, precredit_rule FROM vaccine_templates"
                )
            }
            assert rules == {"Deworming": "none", "FMD": "reach", "Wormer B": None}
            with pytest.raises(asyncpg.CheckViolationError):
                await connection.execute(
                    "UPDATE vaccine_templates SET precredit_rule = 'fraction' WHERE name = 'FMD'"
                )
            check = await connection.fetchrow(
                "SELECT convalidated, pg_get_constraintdef(oid) AS sql FROM pg_constraint "
                "WHERE conname = 'ck_vaccine_templates_precredit_rule'"
            )
            assert check is not None and check["convalidated"] is True
            assert "fraction" not in check["sql"]
        finally:
            await connection.close()

        await _alembic(database, "downgrade", PARENT)
        connection = await asyncpg.connect(url)
        try:
            # The older release accepts 'fraction' again; no row is rewritten.
            await connection.execute(
                "UPDATE vaccine_templates SET precredit_rule = 'fraction' WHERE name = 'Wormer B'"
            )
            check = await connection.fetchrow(
                "SELECT pg_get_constraintdef(oid) AS sql FROM pg_constraint "
                "WHERE conname = 'ck_vaccine_templates_precredit_rule'"
            )
            assert check is not None and "fraction" in check["sql"]
        finally:
            await connection.close()

        await _alembic(database, "upgrade", "head")
        connection = await asyncpg.connect(url)
        try:
            again = await connection.fetchval(
                "SELECT precredit_rule FROM vaccine_templates WHERE name = 'Wormer B'"
            )
            assert again == "none"
        finally:
            await connection.close()
    finally:
        await _admin(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


def test_the_migration_is_on_the_restore_floor() -> None:
    floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert f'"{REVISION}"' in floor
    assert floor.index(f'"{PARENT}"') < floor.index(f'"{REVISION}"')


# ---------------------------------------------------------------------------
# The kid-pen count (LITTER-CHECKS, Q6)
# ---------------------------------------------------------------------------
def test_the_kid_pen_count_constants_are_the_registers() -> None:
    assert (KID_PEN_COUNT_DAY, KID_PEN_COUNT_MAX_AGE_DAYS) == (15, 75)


async def test_a_kid_pen_count_comes_on_the_15th_before_a_kids_4_month_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A farm stocked on 1 March 2027 (no February check): the kid born on
    20 December 2026 turns 4 months on 20 April and the doeling born on
    1 January on 1 May, so May's kids' round gives them their first live
    vaccines. On 15 April no kid pen has been counted, so a
    kid-pen count comes, due that day, listing the kid pens' goats 2 months
    and older and nobody else; it is not issued again that month."""
    headers, farm_id = await stocked_farm(client, date(2027, 3, 1))
    kid = await goat(client, headers, "KPC-KID", "MALE_KIDS", sex="M", born=date(2026, 12, 20))
    doeling = await goat(client, headers, "KPC-DOELING", "FEMALE_KIDS", born=date(2027, 1, 1))
    baby = await goat(client, headers, "KPC-BABY", "FEMALE_KIDS", born=date(2027, 3, 10))
    adult = await goat(client, headers, "KPC-ADULT", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 3, 1))
    for day in (date(2027, 3, 15), date(2027, 4, 14)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
        assert await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY) == [], day
    freeze_business_date(monkeypatch, date(2027, 4, 15))
    await run_ensure(farm_id)
    count = await one_round(farm_id, KID_PEN_WORM_COUNT_KEY, month="April", year=2027)
    assert count.category == "DEWORMING" and count.due_date == date(2027, 4, 15)
    assert count.title == _kid_pen_worm_count_title("April", 2027)
    listed = set(await round_target_ids(count.id))
    assert listed == {kid, doeling}
    assert baby not in listed and adult not in listed
    freeze_business_date(monkeypatch, date(2027, 4, 20))
    await run_ensure(farm_id)
    assert len(await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY)) == 1


async def test_no_kid_pen_count_while_a_worm_check_counted_the_kid_pens_75_days_back(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 1 February pre-kidding check listed the kid pens' doeling, so on
    15 April (73 days later) the kid pens were counted recently enough."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "KPS-KID", "MALE_KIDS", sex="M", born=date(2026, 12, 20))
    await goat(client, headers, "KPS-DOELING", "FEMALE_KIDS", born=date(2026, 10, 1))
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    for day in (date(2027, 2, 1), date(2027, 4, 15)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    assert len(await herd_rounds(farm_id, PREKIDDING_WORM_CHECK_KEY)) == 1
    assert await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY) == []
    # The count's age is measured on the 15th: a later sweep that month does
    # not issue it once the count passes 75 days (76 on 18 April).
    freeze_business_date(monkeypatch, date(2027, 4, 18))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY) == []
    # 15 May: 103 days since 1 February, and June's kids' round still gives
    # the unvaccinated kid its 4-month vaccines (a catch-up): the count comes.
    freeze_business_date(monkeypatch, date(2027, 5, 15))
    await run_ensure(farm_id)
    (may,) = await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY)
    assert may.due_date == date(2027, 5, 15)


async def test_a_check_that_listed_no_kid_pen_goat_did_not_count_the_kid_pens(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 1 February the only kid was 6 weeks old, so the pre-kidding check
    listed the late-pregnant doe alone: the kid pens were never counted, and
    the kid-pen count comes on 15 April before May's 4-month round."""
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "KPN-DOE", "PREGNANCY_LATE")
    kid = await goat(client, headers, "KPN-KID", "MALE_KIDS", sex="M", born=date(2026, 12, 20))
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    for day in (date(2027, 2, 1), date(2027, 4, 15)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    february = await one_round(farm_id, PREKIDDING_WORM_CHECK_KEY, month="February", year=2027)
    assert kid not in await round_target_ids(february.id)
    count = await one_round(farm_id, KID_PEN_WORM_COUNT_KEY, month="April", year=2027)
    assert await round_target_ids(count.id) == [kid]


async def test_no_kid_pen_count_without_a_kid_due_its_4_month_vaccines_next_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 3, 1))
    vaccinated = await goat(
        client, headers, "KPV-KID", "MALE_KIDS", sex="M", born=date(2026, 12, 20)
    )
    await goat(client, headers, "KPV-YOUNG", "FEMALE_KIDS", born=date(2027, 2, 1))
    await age_animal_introduction(farm_id, date(2027, 3, 1))
    # The older kid already had its 4-month vaccines (a seller's or camp
    # dose at 4 months less a week), the younger one is due in June.
    for template in ("FMD", "PPR", "Goat Pox"):
        await record(
            farm_id,
            vaccinated,
            date(2027, 4, 14),
            event_type="VACCINE",
            template=template,
            product=None,
        )
    freeze_business_date(monkeypatch, date(2027, 4, 15))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, KID_PEN_WORM_COUNT_KEY) == []


# ---------------------------------------------------------------------------
# FAMACHA every 14 days, by season and pen (CAL-FAMACHA)
# ---------------------------------------------------------------------------
def test_the_famacha_constants_are_the_registers() -> None:
    assert FAMACHA_ROUND_DAYS == 14
    assert FAMACHA_ALL_PENS_DRY_SEASON_DAYS == 28
    assert frozenset({6, 7, 8, 9, 10}) == FAMACHA_WET_SEASON_MONTHS
    # The 30-day FAMACHA and the 182-day spray rounds left the interval rounds.
    assert {category for category, *_rest in _INTERVAL_ROUNDS} == {
        TaskCategory.HOOF_TRIMMING,
        TaskCategory.DISINFECTION,
        TaskCategory.WEIGHING,
    }
    assert "from 1 month" in _famacha_title(FAMACHA_WET_SEASON_ROUND_KEY)
    assert "from 2 months" in _famacha_title(FAMACHA_ROUND_KEY)
    assert "late-pregnant, kidding and nursing pens" in _famacha_title(FAMACHA_DOE_PENS_ROUND_KEY)


async def famacha_rounds(farm_id: int) -> list[tuple[str | None, date]]:
    return [
        (task.title_key, task.due_date)
        for task in sorted(await farm_tasks(farm_id, "FAMACHA"), key=lambda task: task.due_date)
    ]


async def test_famacha_comes_every_14_days_in_the_wet_season_and_a_worm_check_counts(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 5, 25))
    await goat(client, headers, "FAM-WET", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 5, 25))
    for day in (date(2027, 6, 1), date(2027, 6, 14)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    # The 1 June worm check is that fortnight's scoring.
    assert await famacha_rounds(farm_id) == []
    for day in (date(2027, 6, 15), date(2027, 6, 28), date(2027, 6, 29)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    assert await famacha_rounds(farm_id) == [
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 6, 15)),
        (FAMACHA_WET_SEASON_ROUND_KEY, date(2027, 6, 29)),
    ]
    (first, _second) = sorted(await farm_tasks(farm_id, "FAMACHA"), key=lambda task: task.id)
    assert first.title == _famacha_title(FAMACHA_WET_SEASON_ROUND_KEY)
    assert first.title_args == {"due_date": "2027-06-15"}


async def test_famacha_from_november_scores_the_doe_pens_every_14_days_and_every_pen_every_28(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 11, 1))
    await goat(client, headers, "FAM-DRY", "FOUNDATION")
    await goat(client, headers, "FAM-LATE", "PREGNANCY_LATE")
    await age_animal_introduction(farm_id, date(2027, 11, 1))
    for day in (
        date(2027, 11, 1),
        date(2027, 11, 2),
        date(2027, 11, 14),
        date(2027, 11, 15),
        date(2027, 11, 16),
        date(2027, 11, 28),
        date(2027, 11, 29),
        date(2027, 11, 30),
        date(2027, 12, 12),
        date(2027, 12, 13),
    ):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    assert await famacha_rounds(farm_id) == [
        (FAMACHA_ROUND_KEY, date(2027, 11, 1)),
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 11, 15)),
        (FAMACHA_ROUND_KEY, date(2027, 11, 29)),
        (FAMACHA_DOE_PENS_ROUND_KEY, date(2027, 12, 13)),
    ]


async def test_no_doe_pen_round_while_no_doe_is_late_pregnant_kidding_or_nursing(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 11, 1))
    await goat(client, headers, "FAM-EMPTY", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 11, 1))
    for day in (date(2027, 11, 1), date(2027, 11, 15), date(2027, 11, 29)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    assert await famacha_rounds(farm_id) == [
        (FAMACHA_ROUND_KEY, date(2027, 11, 1)),
        (FAMACHA_ROUND_KEY, date(2027, 11, 29)),
    ]


async def test_famacha_is_still_workflow_owned_and_goes_to_the_vet_preset(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 7, 1))
    await goat(client, headers, "FAM-VET", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 7, 1))
    freeze_business_date(monkeypatch, date(2027, 7, 2))
    await run_ensure(farm_id)
    (famacha,) = await farm_tasks(farm_id, "FAMACHA")
    assert famacha.assigned_role_id is not None
    assert famacha.title_key == FAMACHA_WET_SEASON_ROUND_KEY


# ---------------------------------------------------------------------------
# The external-parasite check (CAL-ECTOPARASITE)
# ---------------------------------------------------------------------------
async def test_the_external_parasite_check_comes_on_1_february_and_1_october_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "ECTO-1", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    for day in (date(2027, 1, 1), date(2027, 2, 1), date(2027, 2, 2), date(2027, 3, 1)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    spraying = await farm_tasks(farm_id, "SPRAYING")
    assert [(task.title_key, task.due_date) for task in spraying] == [
        (ECTOPARASITE_CHECK_ROUND_KEY, date(2027, 2, 1))
    ]
    (february,) = spraying
    assert february.title_args == {"month": "February", "year": 2027, "due_date": "2027-02-01"}
    assert february.title.startswith("External parasite check (February 2027)")
    assert february.animal_id is None and february.purchase_batch_id is None
    freeze_business_date(monkeypatch, date(2027, 10, 1))
    await run_ensure(farm_id)
    assert [task.title_args.get("month") for task in await farm_tasks(farm_id, "SPRAYING")] == [
        "February",
        "October",
    ]


async def test_the_external_parasite_check_is_never_issued_for_a_month_already_past(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await stocked_farm(client, date(2027, 1, 1))
    await goat(client, headers, "ECTO-PAST", "FOUNDATION")
    await age_animal_introduction(farm_id, date(2027, 1, 1))
    freeze_business_date(monkeypatch, date(2027, 3, 1))
    await run_ensure(farm_id)
    assert await farm_tasks(farm_id, "SPRAYING") == []


def test_the_calendar_checks_are_the_registers() -> None:
    assert [(month, category, key) for month, category, key, _title in _CALENDAR_CHECKS] == [
        (2, TaskCategory.SPRAYING, ECTOPARASITE_CHECK_ROUND_KEY),
        (10, TaskCategory.SPRAYING, ECTOPARASITE_CHECK_ROUND_KEY),
    ]
    (title,) = {title for _m, _c, _k, title in _CALENDAR_CHECKS}
    assert "ticks, lice and mange" in title
    assert "pyrethroid" in title
    assert "late-pregnant does: spot only" in title
    assert ECTOPARASITE_CHECK_ROUND_KEY not in CADENCE_HERD_ROUND_KEYS


# ---------------------------------------------------------------------------
# H08-GAP: the drench-vaccine gap warning, either order, never a block
# ---------------------------------------------------------------------------
def test_the_gap_constants_are_the_registers() -> None:
    assert DEWORM_VACCINE_WARN_DAYS == 7
    assert DEWORM_TO_VACCINE_PLAN_DAYS == 15
    assert DEWORM_GAP_PROGRAMMES == ("PPR", "Goat Pox", "FMD", HS, "CCPP")
    assert ET not in DEWORM_GAP_PROGRAMMES


def test_every_worm_check_drenches_15_days_before_the_next_whole_herd_vaccine_round() -> None:
    """DEWORM_TO_VACCINE_PLAN_DAYS for planning only: each worm check's
    drench-by day is at least 15 days before the next whole-herd round of a
    gap programme (FMD 1 March and 1 September, PPR and Goat Pox 15 December,
    HS and CCPP 1 May where enabled), and before the 1 November Goat Pox
    round the cadence still issues."""
    vaccine_days = sorted(
        {
            (month, day)
            for name, series in WHOLE_HERD_SERIES.items()
            if name in DEWORM_GAP_PROGRAMMES
            for month, day in series.dates
        }
        | {(11, 1)}
    )
    for month, _category, key, _title in _CALENDAR_ROUNDS:
        if key not in WORM_CHECK_ROUND_KEYS:
            continue
        drench_by = date(2027, month, WORM_CHECK_DRENCH_BY_DAY)
        following = min(
            date(year, m, d)
            for year in (2027, 2028)
            for m, d in vaccine_days
            if date(year, m, d) > drench_by
        )
        assert (following - drench_by).days >= DEWORM_TO_VACCINE_PLAN_DAYS, (key, month)


async def test_a_vaccine_review_marks_goats_drenched_less_than_7_days_either_side(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2026, 12, 1))
    dose_day = date(2027, 1, 10)
    three_before = await goat(client, headers, "GAP-3", "FOUNDATION")
    six_before = await goat(client, headers, "GAP-6", "FOUNDATION")
    seven_before = await goat(client, headers, "GAP-7", "FOUNDATION")
    two_after = await goat(client, headers, "GAP-A2", "FOUNDATION")
    same_day = await goat(client, headers, "GAP-0", "FOUNDATION")
    treated = await goat(client, headers, "GAP-TRT", "FOUNDATION")
    await record(farm_id, three_before, dose_day - timedelta(days=3))
    # An ivermectin injection for mange counts as a drench, whatever its type.
    await record(
        farm_id,
        six_before,
        dose_day - timedelta(days=6),
        event_type="TREATMENT",
        template=None,
        product="Ivermectin 1% injection",
    )
    await record(farm_id, seven_before, dose_day - timedelta(days=7))
    await record(farm_id, two_after, dose_day + timedelta(days=2))
    await record(farm_id, same_day, dose_day)
    await record(
        farm_id,
        treated,
        dose_day - timedelta(days=1),
        event_type="TREATMENT",
        template=None,
        product="Oxytetracycline LA",
    )
    farm_day.day = dose_day + timedelta(days=2)
    ppr_round = await declare_round(
        client,
        headers,
        farm_id,
        title="PPR vaccination round (test)",
        category="VACCINE",
        due=dose_day,
    )
    preview = await review(
        client, headers, task_id=ppr_round, bucket="FOUNDATION", component="PPR", on=dose_day
    )
    assert gaps_of(preview) == {
        three_before: (str(dose_day - timedelta(days=3)), "DRENCH", "Fenbendazole"),
        six_before: (str(dose_day - timedelta(days=6)), "DRENCH", "Ivermectin 1% injection"),
        two_after: (str(dose_day + timedelta(days=2)), "DRENCH", "Fenbendazole"),
        same_day: (str(dose_day), "DRENCH", "Fenbendazole"),
    }
    # A soft warning: the record goes through with the marked goats on it.
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "expected_animal_ids": preview["target_animal_ids"],
            "type": "VACCINE",
            "product_name": "Raksha PPR",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "task_id": ppr_round,
            "date": dose_day.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text


async def test_a_drench_review_marks_goats_given_a_live_or_fmd_vaccine_not_et(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2026, 12, 1))
    drench_day = date(2027, 1, 20)
    ppr = await goat(client, headers, "DGAP-PPR", "FOUNDATION")
    fmd = await goat(client, headers, "DGAP-FMD", "FOUNDATION")
    et = await goat(client, headers, "DGAP-ET", "FOUNDATION")
    hs = await goat(client, headers, "DGAP-HS", "FOUNDATION")
    await record(
        farm_id,
        ppr,
        drench_day - timedelta(days=5),
        event_type="VACCINE",
        template="PPR",
        product="Raksha PPR",
    )
    await record(
        farm_id,
        fmd,
        drench_day + timedelta(days=3),
        event_type="VACCINE",
        template="FMD",
        product=None,
    )
    await record(
        farm_id,
        et,
        drench_day - timedelta(days=2),
        event_type="VACCINE",
        template=ET,
        product=None,
    )
    await record(
        farm_id,
        hs,
        drench_day - timedelta(days=8),
        event_type="VACCINE",
        template=HS,
        product=None,
    )
    farm_day.day = drench_day + timedelta(days=3)
    worm_round = await declare_round(
        client,
        headers,
        farm_id,
        title="Worm check (January 2027)",
        category="DEWORMING",
        due=drench_day,
        title_key=WORM_CHECK_ROUND_KEY,
    )
    preview = await review(
        client,
        headers,
        task_id=worm_round,
        bucket="FOUNDATION",
        component="Deworming",
        on=drench_day,
    )
    assert gaps_of(preview) == {
        ppr: (str(drench_day - timedelta(days=5)), "VACCINE", "PPR"),
        fmd: (str(drench_day + timedelta(days=3)), "VACCINE", "FMD"),
    }


async def test_a_pen_set_drench_review_and_a_one_goat_record_are_checked_too(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    headers, farm_id = await stocked_farm(client, date(2026, 12, 1))
    day = date(2027, 1, 15)
    farm_day.day = day
    vaccinated = await goat(client, headers, "PSET-FMD", "FOUNDATION")
    drenched = await goat(client, headers, "PSET-DRENCH", "BREEDING")
    await record(
        farm_id,
        vaccinated,
        day - timedelta(days=2),
        event_type="VACCINE",
        template="FMD",
        product=None,
    )
    await record(farm_id, drenched, day - timedelta(days=4))
    pen = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "allow_partial": True,
            "repeat_check": {
                "type": "DEWORMING",
                "date": day.isoformat(),
                "product_name": "Albendazole",
            },
        },
        headers=headers,
    )
    assert pen.status_code == 200, pen.text
    assert gaps_of(json_object(pen.json())) == {
        vaccinated: (str(day - timedelta(days=2)), "VACCINE", "FMD")
    }

    async def check(**params: str) -> dict[str, object]:
        resp = await client.get(
            "/api/health/events/drench-gap-check",
            params={"on": day.isoformat(), **params},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        return json_object(resp.json())

    ppr = await check(animal_id=str(drenched), type="VACCINE", schedule_template_name="PPR")
    assert ppr["applies"] is True
    assert gaps_of(ppr) == {drenched: (str(day - timedelta(days=4)), "DRENCH", "Fenbendazole")}
    # ET is a clostridial toxoid: no spacing.
    et = await check(animal_id=str(drenched), type="VACCINE", schedule_template_name=ET)
    assert et == {"applies": False, "drench_vaccine_gaps": []}
    # An ivermectin injection is a drench for the spacing.
    injection = await check(
        animal_id=str(vaccinated), type="TREATMENT", product_name="Ivermectin injection"
    )
    assert injection["applies"] is True
    assert gaps_of(injection) == {vaccinated: (str(day - timedelta(days=2)), "VACCINE", "FMD")}
    other = await check(animal_id=str(vaccinated), type="TREATMENT", product_name="Meloxicam")
    assert other == {"applies": False, "drench_vaccine_gaps": []}


async def test_the_quarantine_day_11_ppr_review_shows_no_drench_gap(
    client: httpx.AsyncClient, farm_day: FarmCalendar
) -> None:
    """quarantine-v2 round A, repair 1 re-baseline (S1, H08-GAP): protocol v2
    gives PPR on day 11, 7 days after the day-4 drench, so the step's review
    lists both goats and marks no drench gap (v1 gave it on day 10, 6 days
    after, and the review warned; this test was
    test_the_quarantine_day_10_ppr_review_marks_the_day_4_drench)."""
    headers, farm_id = await stocked_farm(client, date(2026, 12, 1))
    arrival = date(2027, 1, 1)
    farm_day.day = arrival
    bought = await client.post(
        "/api/purchases/new",
        json={
            "date": arrival.isoformat(),
            "supplier": "Nizamabad weekly market",
            "count": 2,
            "avg_age_months": 10,
            "create_animals": True,
        },
        headers=headers,
    )
    assert bought.status_code == 201, bought.text
    batch_id = json_int(json_object(bought.json())["id"])
    duties = {
        task.title_key: task
        for task in await farm_tasks(farm_id)
        if task.purchase_batch_id == batch_id
    }
    deworm, ppr = duties["quarantine_deworm"], duties["quarantine_ppr_vaccine"]
    farm_day.day = deworm.due_date
    reviewed = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": deworm.id},
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    assert gaps_of(json_object(reviewed.json())) == {}
    done = await client.post(
        "/api/health/events",
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": reviewed.json()["target_animal_ids"],
            "type": "DEWORMING",
            # medicine-register (CAL-DEWORMING): albendazole is cautioned for
            # these 10-month does, so the day-4 drench is fenbendazole.
            "product_name": "Fenbendazole + Ivermectin",
            "task_id": deworm.id,
            "date": deworm.due_date.isoformat(),
        },
        headers=headers,
    )
    assert done.status_code == 201, done.text
    farm_day.day = ppr.due_date
    vaccine_review = await client.post(
        "/api/health/events/preview",
        json={"scope": "batch", "purchase_batch_id": batch_id, "task_id": ppr.id},
        headers=headers,
    )
    assert vaccine_review.status_code == 200, vaccine_review.text
    body = json_object(vaccine_review.json())
    assert sorted(json_int(animal_id) for animal_id in json_objects_or_ids(body)) == sorted(
        json_int(animal_id) for animal_id in reviewed.json()["target_animal_ids"]
    )
    assert gaps_of(body) == {}
    assert (ppr.due_date - deworm.due_date).days == DEWORM_VACCINE_WARN_DAYS


def json_objects_or_ids(body: dict[str, object]) -> list[object]:
    ids = body["target_animal_ids"]
    assert isinstance(ids, list)
    return list(ids)
