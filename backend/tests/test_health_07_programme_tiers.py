"""health-07: programme tiers, the register's template values and one dose rule.

The owner's research register of 18 December 2026 (docs/clinical-decisions-
2026-12.md: H07-TIERS, H07-VALUES, Q1, Q2, Q3, Q5, Q6, Q8, Q17, CAL-FMD,
CAL-GOAT-POX) decides:

* the template values (first-dose age / booster weeks / repeat months): FMD
  4/4/6, PPR 4/-/36, Goat Pox 4/-/36 (live, no booster), ET 2/4/12, HS 4/4/12,
  Deworming 2/-/- (no calendar repeat), the coccidiosis drench a TREATMENT for
  1-6 months; seeded by app/seed.py and rewritten on an installed database by
  migration a7c9e1b3d5f8 only where a row still holds the earlier seeded values;
* the tiers: CORE (FMD, PPR, ET, Goat Pox, pre-kidding ET + TT), CONDITIONAL
  (HS, CCPP, Anthrax), TRIGGERED (Tetanus, Deworming, the drench), ADVISORY
  (Black Quarter, Johne's); only CORE programmes form the kids' course;
* one counting rule (services/vaccine_course): valid from the first-dose age
  less 14 days (7 for the live PPR and Goat Pox), an early course's primary
  below that, near-duplicates under 14 days merged, a course boosted by a dose
  14 or more days after the earliest;
* every herd round is gated by each of its programmes' first-dose ages (the
  deworming round from 2 months);
* the no-albendazole mark also goes on every female of 6 months or older in
  BREEDING, where the bucks run with the does.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from types import ModuleType

import asyncpg
import httpx
import pytest
from sqlalchemy import select, text, update

from app.db import get_sessionmaker
from app.models import TIMING_NOTE_MAX_LENGTH, Animal, Task, TaskCategory, VaccineTemplate
from app.seed import VACCINE_TEMPLATE_METADATA, VACCINE_TEMPLATES
from app.services.cadence import _CALENDAR_ROUNDS
from app.services.health import (
    SEEDED_PROGRAMMES,
    DoseRecord,
    ProgrammeEvidence,
    owes_on_schedule,
    schedule_standing,
)
from app.services.health_rounds import (
    NO_ALBENDAZOLE_BEFORE_GESTATION_DAY,
    herd_window_credit,
    pregnancy_notes,
    round_cohort_for_task,
)
from app.services.vaccine_course import (
    BOOSTER_COUNT_MIN_DAYS,
    BOOSTER_DATE_MAX_DAYS,
    LIVE_VACCINE_PROGRAMMES,
    VALID_DOSE_EARLY_DAYS,
    VALID_DOSE_EARLY_DAYS_LIVE,
    counted_course_doses,
    course_boosted,
    dam_et_protected,
    early_course_dose_counts,
    merge_near_duplicates,
    valid_dose_from,
)
from app.services.young_stock import (
    YOUNG_STOCK_COURSE_PROGRAMMES,
    course_steps,
    lacks_valid_dose,
    load_course,
)
from app.utils import add_months, today

from .conftest import ADMIN_URL, BACKEND_DIR, TEST_DB, database_direct_url, owner_with_farm
from .test_health_extended import make_animal

ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
DRENCH = "Anti-coccidial drench"
SPEC = {programme.name: programme for programme in SEEDED_PROGRAMMES}
MIGRATION_FILE = "a7c9e1b3d5f8_programme_tiers_and_template_values.py"
REVISION = "a7c9e1b3d5f8"
PARENT = "e3a5c7e9b1d4"

# The register's values (first-dose age, booster weeks, repeat months).
REGISTER_VALUES: dict[str, tuple[float | None, float | None, float | None]] = {
    "FMD": (4, 4, 6),
    "PPR": (4, None, 36),
    "Goat Pox": (4, None, 36),
    ET: (2, 4, 12),
    HS: (4, 4, 12),
    "Deworming": (2, None, None),
    DRENCH: (1, None, None),
}
REGISTER_TIERS = {
    "FMD": "CORE",
    "PPR": "CORE",
    ET: "CORE",
    "Goat Pox": "CORE",
    "ET + TT pre-kidding": "CORE",
    HS: "CONDITIONAL",
    "CCPP": "CONDITIONAL",
    "Anthrax": "CONDITIONAL",
    "Tetanus (TT)": "TRIGGERED",
    "Deworming": "TRIGGERED",
    DRENCH: "TRIGGERED",
    "Black Quarter": "ADVISORY",
    "Johne's Disease": "ADVISORY",
}


# ---------------------------------------------------------------------------
# The one counting rule (services/vaccine_course)
# ---------------------------------------------------------------------------
def test_the_register_constants() -> None:
    assert VALID_DOSE_EARLY_DAYS == 14
    assert VALID_DOSE_EARLY_DAYS_LIVE == 7
    assert BOOSTER_COUNT_MIN_DAYS == 14
    assert BOOSTER_DATE_MAX_DAYS == 42
    assert frozenset({"PPR", "Goat Pox"}) == LIVE_VACCINE_PROGRAMMES
    assert NO_ALBENDAZOLE_BEFORE_GESTATION_DAY == 45


def test_a_live_vaccine_counts_from_seven_days_an_inactivated_one_from_fourteen() -> None:
    born = date(2026, 1, 10)
    assert valid_dose_from("PPR", 4, born) == date(2026, 5, 10) - timedelta(days=7)
    assert valid_dose_from("Goat Pox", 4, born) == date(2026, 5, 10) - timedelta(days=7)
    assert valid_dose_from("FMD", 4, born) == date(2026, 5, 10) - timedelta(days=14)
    assert valid_dose_from(ET, 2, born) == date(2026, 3, 10) - timedelta(days=14)
    assert valid_dose_from("FMD", 4, None) is None
    assert valid_dose_from("ET + TT pre-kidding", None, born) is None


def test_an_early_course_needs_an_inactivated_programme_and_a_dated_booster() -> None:
    week = date(2026, 3, 8)

    def counts(
        programme: str,
        booster: float | None,
        due: date | None,
        *,
        et: bool = False,
        dam: bool | None = None,
    ) -> bool:
        return early_course_dose_counts(
            programme,
            booster_weeks=booster,
            dose_date=week,
            next_due_date=due,
            next_due_authority="Farm protocol: dam not protected" if due else None,
            et_programme=et,
            dam_et_protected=dam,
        )

    assert counts("FMD", 4, week + timedelta(days=28))
    assert counts("FMD", 4, week + timedelta(days=14))
    assert counts("FMD", 4, week + timedelta(days=42))
    assert not counts("FMD", 4, week + timedelta(days=13))
    assert not counts("FMD", 4, week + timedelta(days=43))
    assert not counts("FMD", 4, None)
    # A live vaccine and a programme without a booster never count early.
    assert not counts("PPR", None, week + timedelta(days=28))
    assert not counts("Goat Pox", 4, week + timedelta(days=28))
    assert not counts("CCPP", None, week + timedelta(days=28))
    # ET: only for a kid whose dam was not protected (or is not recorded).
    assert counts(ET, 4, week + timedelta(days=28), et=True, dam=False)
    assert counts(ET, 4, week + timedelta(days=28), et=True, dam=None)
    assert not counts(ET, 4, week + timedelta(days=28), et=True, dam=True)
    # A date with no authority is no dated booster.
    assert not early_course_dose_counts(
        "FMD",
        booster_weeks=4,
        dose_date=week,
        next_due_date=week + timedelta(days=28),
        next_due_authority="  ",
        et_programme=False,
        dam_et_protected=None,
    )


def test_an_early_course_counts_its_later_doses_too() -> None:
    doses = [date(2026, 3, 8), date(2026, 4, 5), date(2026, 5, 20)]
    valid_from = date(2026, 4, 25)
    counted = counted_course_doses(
        doses,
        dose_date=lambda day: day,
        valid_from=valid_from,
        early_primary=lambda day: day == date(2026, 3, 8),
    )
    assert counted == doses
    # Without an early primary only the valid dose counts.
    assert counted_course_doses(
        doses, dose_date=lambda day: day, valid_from=valid_from, early_primary=lambda _day: False
    ) == [date(2026, 5, 20)]
    assert (
        counted_course_doses(
            doses, dose_date=lambda day: day, valid_from=None, early_primary=lambda _day: False
        )
        == doses
    )


def test_near_duplicates_merge_into_the_earliest_and_fourteen_days_boost() -> None:
    first = date(2026, 1, 1)
    days = [first, first, first + timedelta(days=5), first + timedelta(days=13)]
    groups = merge_near_duplicates(days, lambda day: day)
    assert groups == [days]
    assert not course_boosted(days)
    later = [*days, first + timedelta(days=14)]
    assert merge_near_duplicates(later, lambda day: day) == [days, [first + timedelta(days=14)]]
    assert course_boosted(later)
    assert not course_boosted([])
    # Groups run from each group's first dose.
    chain = [first, first + timedelta(days=10), first + timedelta(days=20)]
    assert merge_near_duplicates(chain, lambda day: day) == [chain[:2], chain[2:]]


def test_a_dam_protects_her_kids_with_a_boosting_dose_14_to_56_days_before_kidding() -> None:
    kidding = date(2026, 3, 1)
    # A pre-kidding pair, and a primed doe's single dose.
    assert dam_et_protected([kidding - timedelta(days=50), kidding - timedelta(days=30)], kidding)
    assert dam_et_protected([date(2025, 5, 1), kidding - timedelta(days=20)], kidding)
    # A lone dose, a dose too close to kidding or too long before it.
    assert not dam_et_protected([kidding - timedelta(days=30)], kidding)
    assert not dam_et_protected([date(2025, 5, 1), kidding - timedelta(days=13)], kidding)
    assert not dam_et_protected([date(2025, 5, 1), kidding - timedelta(days=57)], kidding)
    assert dam_et_protected([date(2025, 5, 1), kidding - timedelta(days=56)], kidding)
    assert dam_et_protected([date(2025, 5, 1), kidding - timedelta(days=14)], kidding)
    # The earlier dose must come 14 days before the boosting one.
    assert not dam_et_protected(
        [kidding - timedelta(days=40), kidding - timedelta(days=30)], kidding
    )
    assert not dam_et_protected([], kidding)


# ---------------------------------------------------------------------------
# The schedule standing (pure)
# ---------------------------------------------------------------------------
def _evidence(*dates: date, due: dict[date, date] | None = None) -> ProgrammeEvidence:
    records = sorted(
        (
            DoseRecord(
                index + 1,
                day,
                (due or {}).get(day),
                "Farm vet" if day in (due or {}) else None,
            )
            for index, day in enumerate(dates)
        ),
        key=lambda dose: (dose.event_date, dose.event_id),
        reverse=True,
    )
    return ProgrammeEvidence(tuple(records), records[-1] if records else None)


def test_a_non_core_row_never_owes_and_a_core_row_owes_when_overdue() -> None:
    day = date(2026, 12, 10)
    adult = date(2022, 1, 1)
    for name, tier in REGISTER_TIERS.items():
        if name == "ET + TT pre-kidding":
            continue
        standing = schedule_standing(SPEC[name], None, adult, day)
        assert standing.programme_tier == tier
        if tier == "CORE":
            assert standing.status == "OVERDUE", name
            assert owes_on_schedule(standing, day), name
        else:
            assert standing.status == "NOT_APPLICABLE", name
            assert not owes_on_schedule(standing, day), name
    # A non-CORE dose due today is not owed either (the page shows DONE).
    hs = schedule_standing(
        SPEC[HS],
        _evidence(date(2025, 11, 10), date(2025, 12, 10)),
        adult,
        day,
    )
    assert hs.status == "DONE"
    assert hs.next_due == day
    assert not owes_on_schedule(hs, day)


def test_a_vet_date_on_a_near_duplicate_is_the_courses_booster_date() -> None:
    """hfu-16 kept: an unboosted course's vet-set date is its booster date,
    also when it sits on a near-duplicate of the first dose."""
    day = date(2026, 12, 10)
    first = date(2026, 11, 20)
    standing = schedule_standing(
        SPEC["FMD"],
        _evidence(
            first, first + timedelta(days=2), due={first + timedelta(days=2): date(2026, 12, 20)}
        ),
        date(2022, 1, 1),
        day,
    )
    assert standing.booster_due == date(2026, 12, 20)
    assert standing.next_due == date(2026, 12, 20)
    assert standing.status == "DONE"


def test_the_deworming_herd_round_credits_no_earlier_drench() -> None:
    """Register Q1: Deworming has no repeat, so a herd deworming round, worked
    as a check, credits nobody (every goat 2 months or older is listed)."""
    day = date(2027, 6, 1)
    assert SPEC["Deworming"].repeat_months is None
    assert herd_window_credit(SPEC["Deworming"], _evidence(day - timedelta(days=5)), day) is None


# ---------------------------------------------------------------------------
# Seeded values and tiers
# ---------------------------------------------------------------------------
def test_the_seed_holds_the_registers_values_and_metadata() -> None:
    seeded = {name: (age, weeks, repeat) for name, age, weeks, repeat, _note in VACCINE_TEMPLATES}
    assert set(VACCINE_TEMPLATE_METADATA) == set(seeded)
    for name, values in REGISTER_VALUES.items():
        assert seeded[name] == values, name
    assert {name: meta.programme_tier for name, meta in VACCINE_TEMPLATE_METADATA.items()} == (
        REGISTER_TIERS
    )
    assert VACCINE_TEMPLATE_METADATA[DRENCH].event_type == "TREATMENT"
    assert VACCINE_TEMPLATE_METADATA[DRENCH].max_age_months == 6
    assert VACCINE_TEMPLATE_METADATA["Deworming"].event_type == "DEWORMING"
    assert VACCINE_TEMPLATE_METADATA["Deworming"].precredit_rule == "none"
    assert {
        name for name, meta in VACCINE_TEMPLATE_METADATA.items() if meta.juvenile_revaccination
    } == {"PPR", "Goat Pox"}
    assert {
        name for name, meta in VACCINE_TEMPLATE_METADATA.items() if meta.precredit_rule == "reach"
    } == {"FMD", "PPR", ET, HS, "Goat Pox", "CCPP", "Anthrax"}
    # Every note fits its column (herd-vaccines-01-cadence: 500 characters).
    assert all(len(note) <= TIMING_NOTE_MAX_LENGTH for *_values, note in VACCINE_TEMPLATES)


async def test_the_database_holds_the_seeded_templates() -> None:
    async with get_sessionmaker()() as db:
        rows = {row.name: row for row in (await db.execute(select(VaccineTemplate))).scalars()}
    for name, first, weeks, repeat, note in VACCINE_TEMPLATES:
        meta = VACCINE_TEMPLATE_METADATA[name]
        stored = rows[name]
        assert (stored.first_dose_age_months, stored.booster_weeks, stored.repeat_months) == (
            first,
            weeks,
            repeat,
        ), name
        assert stored.timing_note == note
        assert stored.programme_tier == meta.programme_tier
        assert stored.max_age_months == meta.max_age_months
        assert stored.event_type == meta.event_type
        assert stored.precredit_rule == meta.precredit_rule
        assert stored.juvenile_revaccination is meta.juvenile_revaccination


async def test_the_course_is_the_core_programmes_with_the_registers_ages() -> None:
    async with get_sessionmaker()() as db:
        course = await load_course(db)
    assert [programme.name for programme in course] == list(YOUNG_STOCK_COURSE_PROGRAMMES)
    assert {programme.name: programme.first_dose_age_months for programme in course} == {
        "FMD": 4,
        "PPR": 4,
        "Goat Pox": 4,
        ET: 2,
    }
    assert {programme.name: programme.booster_days for programme in course} == {
        "FMD": 28,
        "PPR": None,
        "Goat Pox": None,
        ET: 28,
    }
    steps = course_steps(course)
    # dated-repeats-and-young-stock-guards re-baseline: the course now ends
    # with the kids' second PPR and Goat Pox dose at 7 months (register Q17:
    # a first dose under 6 months is given again; the step is a fifth round
    # after the four health-07 pinned, so the first four are unchanged).
    assert [(step.kind, step.age_months, step.components) for step in steps] == [
        ("first_dose", 2, (ET,)),
        ("first_dose", 4, ("FMD", "PPR", "Goat Pox")),
        ("booster", 4, ("FMD",)),
        ("booster", 2, (ET,)),
        ("second_dose", 7, ("PPR", "Goat Pox")),
    ]


async def test_a_programme_that_is_not_core_never_joins_the_course() -> None:
    async with get_sessionmaker()() as db:
        await db.execute(
            update(VaccineTemplate)
            .where(VaccineTemplate.name == ET)
            .values(programme_tier="CONDITIONAL")
        )
        course = await load_course(db)
        await db.rollback()
    assert ET not in {programme.name for programme in course}


# ---------------------------------------------------------------------------
# Herd-round age gates (register Q5, Q8)
# ---------------------------------------------------------------------------
def _round(title_key: str, category: TaskCategory, title: str) -> Task:
    return Task(
        farm_id=1,
        title=title,
        category=category.value,
        title_key=title_key,
        title_args={"month": "June", "year": 2027},
        due_date=date(2027, 6, 1),
    )


async def test_every_herd_round_is_gated_by_each_of_its_programmes_ages() -> None:
    gates: dict[str, int | None] = {}
    async with get_sessionmaker()() as db:
        for _month, category, title_key, title in _CALENDAR_ROUNDS:
            task = _round(title_key, category, title.format(month="June", year=2027))
            gates[title_key] = (await round_cohort_for_task(db, task)).min_age_months
        ccpp = _round("ccpp_round", TaskCategory.VACCINE, "CCPP round (2027)")
        ccpp_gate = (await round_cohort_for_task(db, ccpp)).min_age_months
    # herd-vaccines-01-cadence re-baseline: the May round asks ET only (gated
    # at ET's 2 months), and the PPR round is a calendar round (15 December).
    assert gates == {
        "fmd_vaccination_round": 4,
        "et_hs_premonsoon_round": 2,
        "ppr_vaccination_round": 4,
        "goat_pox_round": 4,
        "deworming_round": 2,
        # health-08-worm-checks: the pre-kidding worm check, of its pens.
        "prekidding_worm_check": 2,
    }
    # A CCPP round the farm declares itself is gated at the placeholder age.
    assert ccpp_gate == 3


async def test_the_deworming_round_lists_goats_from_two_months(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    adult = await make_animal(client, headers, tag="DW-ADULT")
    newborn = await make_animal(
        client,
        headers,
        tag="DW-NEWBORN",
        source="BORN",
        bucket="FEMALE_KIDS",
        date_of_birth=(today() - timedelta(days=20)).isoformat(),
        historical_import_reason="health-07 fixture",
    )
    weaned = await make_animal(
        client,
        headers,
        tag="DW-WEANED",
        source="BORN",
        bucket="FEMALE_KIDS",
        date_of_birth=add_months(today(), -3).isoformat(),
        historical_import_reason="health-07 fixture",
    )
    task = _round("deworming_round", TaskCategory.DEWORMING, "Deworming round (June 2027)")
    task.farm_id = farm_id
    async with get_sessionmaker()() as db:
        cohort = await round_cohort_for_task(db, task)
        members = set(
            (await db.execute(select(Animal.id).where(cohort.member_clause(today(), task_id=None))))
            .scalars()
            .all()
        )
        left_out = cohort.left_to_course_clause(today(), task_id=None)
        assert left_out is not None
        too_young = set((await db.execute(select(Animal.id).where(left_out))).scalars().all())
    assert members == {adult["id"], weaned["id"]}
    assert too_young == {newborn["id"]}
    assert cohort.young_stock_gap == ("Deworming",)
    assert cohort.course_programmes == ()


# ---------------------------------------------------------------------------
# The live tolerance in the kids' course
# ---------------------------------------------------------------------------
async def test_the_kids_course_counts_a_live_dose_from_seven_days_before_four_months(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = today() - timedelta(days=150)
    four_months = add_months(born, 4)
    kids: dict[int, int] = {}
    for early in (10, 7):
        animal = await make_animal(
            client,
            headers,
            tag=f"PPR-{early}",
            source="BORN",
            bucket="FEMALE_KIDS",
            date_of_birth=born.isoformat(),
            historical_import_reason="health-07 fixture",
        )
        kids[early] = int(animal["id"])
    async with get_sessionmaker()() as db:
        ppr = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == "PPR"))
        ).scalar_one()
        for early, animal_id in kids.items():
            await db.execute(
                text(
                    "INSERT INTO health_events (farm_id, animal_id, date, type, disease_target, "
                    "schedule_template_name, schedule_template_id, suspected_scheduled_disease) "
                    "VALUES (:farm, :animal, :on, 'VACCINE', 'PPR', 'PPR', :template, false)"
                ),
                {
                    "farm": farm_id,
                    "animal": animal_id,
                    "on": four_months - timedelta(days=early),
                    "template": ppr.id,
                },
            )
        await db.commit()
        course = {programme.name: programme for programme in await load_course(db)}
        lacking = set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm_id,
                        lacks_valid_dose(course["PPR"], today()),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert kids[10] in lacking
    assert kids[7] not in lacking


# ---------------------------------------------------------------------------
# The no-albendazole mark on the breeding pen's females
# ---------------------------------------------------------------------------
async def test_a_female_in_breeding_is_marked_with_no_gestation_day(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = await make_animal(
        client,
        headers,
        tag="BR-DOE",
        bucket="BREEDING",
        estimated_dob=(today() - timedelta(days=700)).isoformat(),
        weight_kg=30,
    )
    buck = await make_animal(
        client,
        headers,
        tag="BR-BUCK",
        sex="M",
        bucket="BREEDING",
        estimated_dob=(today() - timedelta(days=700)).isoformat(),
        weight_kg=40,
    )
    # A doeling under 6 months moved in by hand (the API's entry rule keeps
    # her out of BREEDING; a move may not).
    doeling = await make_animal(
        client,
        headers,
        tag="BR-YOUNG",
        source="BORN",
        bucket="FEMALE_KIDS",
        date_of_birth=(today() - timedelta(days=120)).isoformat(),
        historical_import_reason="health-07 fixture",
    )
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal).where(Animal.id == doeling["id"]).values(current_bucket="BREEDING")
        )
        await db.commit()
    elsewhere = await make_animal(client, headers, tag="FOUNDATION-DOE")
    animals = [
        (int(item["id"]), str(item["tag_number"])) for item in (doe, buck, doeling, elsewhere)
    ]
    async with get_sessionmaker()() as db:
        notes = await pregnancy_notes(
            db, farm_id=farm_id, animals=animals, kinds=frozenset({"NO_BENZIMIDAZOLE"}), on=today()
        )
        live = await pregnancy_notes(
            db,
            farm_id=farm_id,
            animals=animals,
            kinds=frozenset({"LIVE_VACCINE", "PRE_KIDDING_ET"}),
            on=today(),
        )
    assert [(note.animal_id, note.kind, note.gestation_day) for note in notes] == [
        (doe["id"], "NO_BENZIMIDAZOLE", None)
    ]
    # The breeding-pen mark is the albendazole one only.
    assert live == []


# ---------------------------------------------------------------------------
# Migration a7c9e1b3d5f8
# ---------------------------------------------------------------------------
def _load_migration() -> ModuleType:
    spec = spec_from_file_location(
        "health_07_migration", BACKEND_DIR / "alembic" / "versions" / MIGRATION_FILE
    )
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


DATED_REPEATS_MIGRATION_FILE = "b9d1f3a5c7e2_dated_repeats_template_notes_and_season.py"


def _load_dated_repeats_migration() -> ModuleType:
    spec = spec_from_file_location(
        "dated_repeats_notes_migration",
        BACKEND_DIR / "alembic" / "versions" / DATED_REPEATS_MIGRATION_FILE,
    )
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


NEEDLE_RULE_MIGRATION_FILE = "c9e1a3b5d7f0_vaccine_note_needle_rule.py"


def _load_needle_rule_migration() -> ModuleType:
    spec = spec_from_file_location(
        "needle_rule_notes_migration",
        BACKEND_DIR / "alembic" / "versions" / NEEDLE_RULE_MIGRATION_FILE,
    )
    assert spec is not None and spec.loader is not None
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


def test_the_migrations_frozen_values_are_the_seeded_ones() -> None:
    migration = _load_migration()
    assert migration.revision == REVISION
    assert migration.down_revision == PARENT
    seeded = {name: (first, weeks, repeat) for name, first, weeks, repeat, _ in VACCINE_TEMPLATES}
    notes = {name: note for name, *_values, note in VACCINE_TEMPLATES}
    for name, (_old, new) in migration.VALUES.items():
        assert seeded[name] == new, name
    # dated-repeats-and-young-stock-guards re-baseline: b9d1f3a5c7e2 rewrites
    # the ET, PPR and Goat Pox notes again (the dated repeats and the second
    # dose). health-07's new note is that migration's earlier note, and the
    # seed holds that migration's new note; every other note is still
    # health-07's.
    # herd-vaccines-01-cadence re-baseline: c9e1a3b5d7f0 rewrites the notes
    # again (the needle rule): a later revision's earlier note is health-07's
    # new one, and the seed holds the latest (the whole chain:
    # tests/test_herd_vaccines_01_migration.py).
    later = _load_dated_repeats_migration().NOTES
    latest = _load_needle_rule_migration().NOTES
    for name, (_old, new) in migration.NOTES.items():
        if name in later:
            assert later[name][0] == new, name
        elif name in latest:
            assert latest[name][0] == new, name
        else:
            assert notes[name] == new, name
    for name, meta in migration.METADATA.items():
        assert meta == tuple(VACCINE_TEMPLATE_METADATA[name]), name
    assert set(migration.METADATA) == set(VACCINE_TEMPLATE_METADATA)
    restore_floor = (BACKEND_DIR / "scripts" / "restore_floor.sh").read_text(encoding="utf-8")
    assert f'"{REVISION}"' in restore_floor


def _throwaway() -> str:
    database = f"{TEST_DB}_health07_mig"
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


OLD_ROWS = (
    ("FMD", 3, 3.5, 6, "Every 6 months — September & March"),
    ("PPR", 3, None, 12, "Core vaccine; annual revaccination (department camp schedule)"),
    ("Goat Pox", 3, 3.5, 12, "First dose 3–5 months; annual, Nov/Dec"),
    (ET, 4, 3.5, 12, "Annual, May–June (pre-monsoon); first week if dam unvaccinated"),
    # An owner's own values and note are never rewritten.
    (HS, 5, 3.5, 12, "Our vet's HS plan"),
    (
        "Deworming",
        None,
        None,
        6,
        "All animals every 6 months — June & January (kids: every 3 months)",
    ),
    (
        DRENCH,
        1,
        None,
        None,
        "Treatment round, not a vaccine (Amprolium 5 days, 1–3 months); "
        "coccidiosis peaks 1–6 months",
    ),
)


async def _templates(connection: asyncpg.Connection) -> dict[str, tuple[object, ...]]:
    rows = await connection.fetch(
        "SELECT name, first_dose_age_months::float8 AS first, booster_weeks::float8 AS weeks, "
        "repeat_months::float8 AS repeat, timing_note FROM vaccine_templates"
    )
    return {
        row["name"]: (row["first"], row["weeks"], row["repeat"], row["timing_note"]) for row in rows
    }


async def test_the_migration_rewrites_only_old_seeded_rows_and_round_trips() -> None:
    database = _throwaway()
    await _admin(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    await _admin(f'CREATE DATABASE "{database}"')
    url = database_direct_url(database)
    migration = _load_migration()
    try:
        await _alembic(database, "upgrade", PARENT)
        connection = await asyncpg.connect(url)
        try:
            for name, first, weeks, repeat, note in OLD_ROWS:
                await connection.execute(
                    "INSERT INTO vaccine_templates (name, first_dose_age_months, booster_weeks, "
                    "repeat_months, timing_note) VALUES ($1, $2, $3, $4, $5)",
                    name,
                    first,
                    weeks,
                    repeat,
                    note,
                )
            before = await _templates(connection)
        finally:
            await connection.close()

        await _alembic(database, "upgrade", REVISION)
        connection = await asyncpg.connect(url)
        try:
            after = await _templates(connection)
            for name, (_old, new) in migration.VALUES.items():
                if name == HS:
                    continue
                assert after[name][:3] == tuple(
                    None if value is None else float(value) for value in new
                ), name
                assert after[name][3] == migration.NOTES[name][1], name
            assert after[HS] == before[HS]
            assert after[DRENCH][:3] == before[DRENCH][:3]
            meta = await connection.fetch(
                "SELECT name, programme_tier, max_age_months::float8 AS max_age, event_type, "
                "precredit_rule, juvenile_revaccination FROM vaccine_templates"
            )
            by_name = {row["name"]: row for row in meta}
            assert by_name[DRENCH]["event_type"] == "TREATMENT"
            assert by_name[DRENCH]["max_age"] == 6.0
            assert by_name[HS]["programme_tier"] == "CONDITIONAL"
            assert by_name["PPR"]["juvenile_revaccination"] is True
            assert by_name["Deworming"]["precredit_rule"] == "none"
            check = await connection.fetchrow(
                "SELECT convalidated, pg_get_constraintdef(oid) AS sql FROM pg_constraint "
                "WHERE conname = 'ck_health_events_schedule_template_type'"
            )
            assert check is not None and check["convalidated"] is True
            assert "TREATMENT" in check["sql"]
            # A treatment linked to the drench is now storable.
            user_id = await connection.fetchval(
                "INSERT INTO users (email, password_hash, created_at) VALUES "
                "('health07-migration@example.test', 'not-used', timezone('UTC', now())) "
                "RETURNING id"
            )
            farm_id = await connection.fetchval(
                "INSERT INTO farms (name, owner_id, created_at) VALUES "
                "('health-07 migration', $1, timezone('UTC', now())) RETURNING id",
                user_id,
            )
            animal_id = await connection.fetchval(
                "INSERT INTO animals (farm_id, tag_number, breed, sex, source, current_bucket, "
                "status, cull_candidate, created_at, movement_restricted, "
                "suspected_scheduled_disease) VALUES ($1, 'H07-KID', 'Osmanabadi', 'F', 'BORN', "
                "'FEMALE_KIDS', 'ACTIVE', false, timezone('UTC', now()), false, false) "
                "RETURNING id",
                farm_id,
            )
            drench_id = await connection.fetchval(
                "SELECT id FROM vaccine_templates WHERE name = $1", DRENCH
            )
            event_id = await connection.fetchval(
                "INSERT INTO health_events (farm_id, animal_id, date, type, product_name, "
                "schedule_template_name, schedule_template_id, suspected_scheduled_disease) "
                "VALUES ($1, $2, CURRENT_DATE, 'TREATMENT', 'Amprolium', $3, $4, false) "
                "RETURNING id",
                farm_id,
                animal_id,
                DRENCH,
                drench_id,
            )
        finally:
            await connection.close()

        await _alembic(database, "downgrade", PARENT)
        connection = await asyncpg.connect(url)
        try:
            assert await _templates(connection) == before
            event = await connection.fetchrow(
                "SELECT schedule_template_id, schedule_template_name FROM health_events "
                "WHERE id = $1",
                event_id,
            )
            assert event is not None
            assert event["schedule_template_id"] is None
            assert event["schedule_template_name"] == DRENCH
            check = await connection.fetchrow(
                "SELECT convalidated, pg_get_constraintdef(oid) AS sql FROM pg_constraint "
                "WHERE conname = 'ck_health_events_schedule_template_type'"
            )
            assert check is not None and check["convalidated"] is True
            assert "TREATMENT" not in check["sql"]
            columns = {
                row["column_name"]
                for row in await connection.fetch(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'vaccine_templates'"
                )
            }
            assert columns.isdisjoint(
                {
                    "programme_tier",
                    "max_age_months",
                    "event_type",
                    "precredit_rule",
                    "juvenile_revaccination",
                }
            )
            # The link guard is back.
            trigger = await connection.fetchval(
                "SELECT count(*) FROM pg_trigger WHERE tgname = "
                "'trg_health_event_schedule_template_id_immutable'"
            )
            assert trigger == 1
        finally:
            await connection.close()

        # And up again.
        await _alembic(database, "upgrade", "head")
        connection = await asyncpg.connect(url)
        try:
            again = await _templates(connection)
            for name, (_old, new) in migration.VALUES.items():
                if name != HS:
                    assert again[name][:3] == tuple(
                        None if value is None else float(value) for value in new
                    ), name
        finally:
            await connection.close()
    finally:
        await _admin(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


@pytest.mark.parametrize("name", sorted(REGISTER_VALUES))
def test_the_seeded_programmes_carry_tier_age_and_event_type(name: str) -> None:
    programme = SPEC[name]
    assert programme.programme_tier == REGISTER_TIERS[name]
    assert programme.event_type == VACCINE_TEMPLATE_METADATA[name].event_type
    assert programme.max_age_months == VACCINE_TEMPLATE_METADATA[name].max_age_months
