"""health-07, independent tester: try to break the programme tiers, the
register's template values and the one valid-dose rule.

The owner's research register of 18 December 2026 (H07-TIERS, H07-VALUES,
Q1, Q2, Q3, Q5, Q6, Q17, CAL-FMD, CAL-GOAT-POX) is the authority:

* templates: FMD 4/4/6, PPR 4/-/36, Goat Pox 4/-/36 (live, no booster), ET
  2/4/12, HS 4/4/12 (CONDITIONAL), Deworming 2/-/- (TRIGGERED, no repeat, no
  herd credit), the anti-coccidial drench a TREATMENT for 1-6 months;
* tiers: only a CORE row is ever OVERDUE (or owed);
* counting: valid from the first-dose age less 14 days (7 for PPR and Goat
  Pox); doses under 14 days apart are one dose (the earliest); a dose 14 or
  more days after the earliest completes the course; below the window only an
  inactivated programme with a booster and a 14-42-day dated booster counts
  (for ET only when the dam did not protect the kid);
* the no-albendazole mark also goes on every female 6 months or older in
  BREEDING.

These tests aim at the boundaries and paths the implementer's own tests do
not pin: the exact 13/14-day and 7/14-day edges on the schedule page, the
kids' course rounds at those edges, the 28-day booster in the cohort window,
the drench's TREATMENT link by pen and its void, the breeding-pen mark
through the round and pen-review APIs, and migration a7c9e1b3d5f8 over rows
an owner changed. Every date is pinned or an exact offset from the farm's
date, so each test reads the same whatever day the suite runs.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from datetime import date, timedelta

import asyncpg
import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, Task, VaccineTemplate
from app.services.health import (
    SEEDED_PROGRAMMES,
    DoseRecord,
    ProgrammeEvidence,
    SeededProgramme,
    owes_on_schedule,
    schedule_standing,
)
from app.services.health_rounds import ensure_round_snapshot
from app.utils import add_months, today

from .conftest import ADMIN_URL, BACKEND_DIR, TEST_DB, database_direct_url, owner_with_farm
from .test_breeding_unrecorded_service import recorded
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    round_counts_for,
    round_coverage,
    round_target_ids,
    run_ensure,
)
from .test_health_extended import get_schedule, make_animal, post_event, record_event
from .test_young_stock_course import (
    BOOSTER,
    FOUR_MONTH,
    components_of,
    first_dose_rounds,
    make_kid,
    seed_dose,
    young_stock_rounds,
)
from .type_helpers import Headers, JsonObject, json_int, json_object, json_objects

ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
DRENCH = "Anti-coccidial drench"
SPEC = {programme.name: programme for programme in SEEDED_PROGRAMMES}
PREVIEW = "/api/health/events/preview"


def _evidence(*doses: tuple[date, date | None]) -> ProgrammeEvidence:
    """Dose records (date, vet next-due or None), newest first, as
    load_dose_evidence returns them, with the earliest as the primary."""
    records = [
        DoseRecord(index + 1, day, due, "Farm vet" if due is not None else None)
        for index, (day, due) in enumerate(doses)
    ]
    newest = sorted(records, key=lambda dose: (dose.event_date, dose.event_id), reverse=True)
    return ProgrammeEvidence(tuple(newest), newest[-1] if newest else None)


def _doses(*days: date) -> ProgrammeEvidence:
    return _evidence(*((day, None) for day in days))


ADULT_DOB = date(2022, 1, 10)


# ---------------------------------------------------------------------------
# be-animals-G2 / H07-VALUES: the 13/14-day edge of a completed course
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("programme", ["FMD", ET])
def test_doses_thirteen_days_apart_are_one_dose_fourteen_complete_the_course(
    programme: str,
) -> None:
    template = SPEC[programme]
    first = date(2026, 10, 1)
    day = date(2026, 12, 1)
    merged = schedule_standing(template, _doses(first, first + timedelta(days=13)), ADULT_DOB, day)
    # One dose: its booster is 28 days after the earliest and was missed.
    assert merged.booster_due == first + timedelta(days=28)
    assert merged.next_due == first + timedelta(days=28)
    assert merged.status == "OVERDUE"
    assert owes_on_schedule(merged, day)
    boosted = schedule_standing(template, _doses(first, first + timedelta(days=14)), ADULT_DOB, day)
    assert boosted.status == "DONE"
    assert template.repeat_months is not None
    assert boosted.next_due == add_months(first + timedelta(days=14), int(template.repeat_months))
    assert not owes_on_schedule(boosted, day)


def test_a_conditional_programmes_missed_booster_is_upcoming_never_overdue() -> None:
    """HS keeps its booster (4 weeks) but is CONDITIONAL: a lone dose past its
    booster date reads UPCOMING and is never owed (H07-TIERS)."""
    first = date(2026, 10, 1)
    day = date(2026, 12, 1)
    lone = schedule_standing(SPEC[HS], _doses(first, first + timedelta(days=13)), ADULT_DOB, day)
    assert lone.booster_due == first + timedelta(days=28)
    assert lone.status == "UPCOMING"
    assert lone.programme_tier == "CONDITIONAL"
    assert not owes_on_schedule(lone, day)


# ---------------------------------------------------------------------------
# be-animals-G3 / H07-VALUES: each programme's own valid window, to the day
# ---------------------------------------------------------------------------
KID_DOB = date(2026, 1, 15)


@pytest.mark.parametrize(
    ("programme", "age_months", "tolerance"),
    [("FMD", 4, 14), (ET, 2, 14), ("PPR", 4, 7), ("Goat Pox", 4, 7)],
)
def test_each_programme_counts_a_dose_from_its_own_tolerance_before_the_first_age(
    programme: str, age_months: int, tolerance: int
) -> None:
    template = SPEC[programme]
    first_due = add_months(KID_DOB, age_months)
    after = first_due + timedelta(days=40)
    edge = first_due - timedelta(days=tolerance)
    counted = schedule_standing(template, _doses(edge), KID_DOB, edge + timedelta(days=1))
    assert counted.below_min_age_dose is False
    assert counted.status == "DONE", counted
    assert counted.latest_dose_id == 1
    too_young = edge - timedelta(days=1)
    early = schedule_standing(template, _doses(too_young), KID_DOB, after)
    assert early.below_min_age_dose is True
    # It is no dose: the first dose is still owed from the first-dose age.
    assert early.status == "OVERDUE", early
    assert early.first_due == first_due
    assert early.latest_dose_id is None
    assert early.last_done == too_young
    assert owes_on_schedule(early, after)
    # Before the first-dose age the row is UPCOMING, still flagged.
    waiting = schedule_standing(template, _doses(too_young), KID_DOB, first_due - timedelta(days=1))
    assert waiting.status == "UPCOMING"
    assert waiting.below_min_age_dose is True


def test_live_vaccines_are_one_dose_repeated_after_three_years() -> None:
    for programme in ("PPR", "Goat Pox"):
        dose = add_months(KID_DOB, 4)
        standing = schedule_standing(SPEC[programme], _doses(dose), KID_DOB, date(2027, 1, 1))
        assert standing.booster_due is None, programme
        assert standing.next_due == add_months(dose, 36), programme
        assert standing.status == "DONE", programme
        lapsed = schedule_standing(
            SPEC[programme], _doses(dose), KID_DOB, add_months(dose, 36) + timedelta(days=1)
        )
        assert lapsed.status == "OVERDUE", programme


# ---------------------------------------------------------------------------
# The early-course exception (H07-VALUES (2))
# ---------------------------------------------------------------------------
def test_an_fmd_early_course_counts_whatever_the_dam_did() -> None:
    """The dam condition is ET's alone: an FMD dose at one month with a dated
    booster 28 days on is an early course's primary even when the dam was
    protected against ET."""
    dose = add_months(KID_DOB, 1)
    booster = dose + timedelta(days=28)
    evidence = _evidence((dose, booster))
    before = schedule_standing(
        SPEC["FMD"], evidence, KID_DOB, booster - timedelta(days=1), dam_et_protected=True
    )
    assert before.below_min_age_dose is False
    assert before.booster_due == booster
    assert before.status == "DONE"
    missed = schedule_standing(
        SPEC["FMD"], evidence, KID_DOB, booster + timedelta(days=1), dam_et_protected=True
    )
    assert missed.status == "OVERDUE"


@pytest.mark.parametrize(
    ("dam", "counts"),
    [(True, False), (False, True), (None, True)],
    ids=["protected", "not", "none"],
)
def test_an_et_week_one_dose_counts_only_without_the_dams_protection(
    dam: bool | None, counts: bool
) -> None:
    dose = KID_DOB + timedelta(days=7)
    booster = dose + timedelta(days=28)
    day = booster + timedelta(days=3)
    standing = schedule_standing(
        SPEC[ET], _evidence((dose, booster)), KID_DOB, day, dam_et_protected=dam
    )
    assert standing.below_min_age_dose is (not counts)
    if counts:
        # The dated booster was missed: the course is unboosted and owed.
        assert standing.booster_due == booster
        assert standing.status == "OVERDUE"
    else:
        # A dose given too young: the 2-month first dose is not due yet.
        assert standing.first_due == add_months(KID_DOB, 2)
        assert standing.status == "UPCOMING"


@pytest.mark.parametrize("gap", [13, 43])
def test_an_early_dose_with_a_booster_date_outside_14_to_42_days_never_counts(gap: int) -> None:
    dose = add_months(KID_DOB, 1)
    standing = schedule_standing(
        SPEC["FMD"],
        _evidence((dose, dose + timedelta(days=gap))),
        KID_DOB,
        add_months(KID_DOB, 5),
    )
    assert standing.below_min_age_dose is True
    assert standing.status == "OVERDUE"
    assert standing.first_due == add_months(KID_DOB, 4)


def test_a_live_vaccine_or_a_programme_with_no_booster_never_counts_early() -> None:
    dose = add_months(KID_DOB, 2)
    booster = dose + timedelta(days=28)
    for programme in ("PPR", "Goat Pox", "Anthrax"):
        standing = schedule_standing(
            SPEC[programme], _evidence((dose, booster)), KID_DOB, add_months(KID_DOB, 8)
        )
        assert standing.below_min_age_dose is True, programme
        assert standing.latest_dose_id is None, programme
    # Anthrax is CONDITIONAL: with no counted dose it is not needed.
    anthrax = schedule_standing(
        SPEC["Anthrax"], _evidence((dose, booster)), KID_DOB, add_months(KID_DOB, 8)
    )
    assert anthrax.status == "NOT_APPLICABLE"
    assert not owes_on_schedule(anthrax, add_months(KID_DOB, 8))


# ---------------------------------------------------------------------------
# Repeats after a completed course
# ---------------------------------------------------------------------------
def test_a_repeat_runs_from_the_earliest_dose_of_the_last_group() -> None:
    doses = _doses(date(2025, 1, 10), date(2025, 2, 7), date(2025, 8, 10), date(2025, 8, 20))
    due = add_months(date(2025, 8, 10), 6)
    before = schedule_standing(SPEC["FMD"], doses, ADULT_DOB, due)
    assert before.next_due == due
    assert before.status == "DONE"
    # The near-duplicate ten days later does not push the repeat back.
    after = schedule_standing(SPEC["FMD"], doses, ADULT_DOB, due + timedelta(days=1))
    assert after.status == "OVERDUE"
    assert owes_on_schedule(after, due + timedelta(days=1))


def test_a_vet_next_due_on_a_boosted_courses_latest_dose_wins() -> None:
    vet_date = date(2026, 5, 1)
    evidence = _evidence((date(2026, 1, 10), None), (date(2026, 2, 7), vet_date))
    standing = schedule_standing(SPEC["FMD"], evidence, ADULT_DOB, date(2026, 4, 1))
    assert standing.next_due == vet_date
    assert standing.status == "DONE"
    lapsed = schedule_standing(SPEC["FMD"], evidence, ADULT_DOB, vet_date + timedelta(days=1))
    assert lapsed.status == "OVERDUE"


# ---------------------------------------------------------------------------
# Tiers on every kind of row (H07-TIERS)
# ---------------------------------------------------------------------------
def test_triggered_and_advisory_rows_with_doses_read_done_or_upcoming() -> None:
    day = date(2026, 12, 1)
    tetanus = schedule_standing(SPEC["Tetanus (TT)"], _doses(date(2025, 1, 1)), ADULT_DOB, day)
    assert (tetanus.status, tetanus.programme_tier) == ("UPCOMING", "TRIGGERED")
    assert not owes_on_schedule(tetanus, day)
    black_quarter = schedule_standing(
        SPEC["Black Quarter"], _doses(date(2026, 6, 1)), ADULT_DOB, day
    )
    assert (black_quarter.status, black_quarter.programme_tier) == ("DONE", "ADVISORY")
    # Deworming and the drench have no repeat: a dose stays DONE.
    for name, dose in (("Deworming", date(2020, 6, 1)), (DRENCH, add_months(KID_DOB, 2))):
        standing = schedule_standing(SPEC[name], _doses(dose), KID_DOB, date(2031, 1, 1))
        assert standing.status == "DONE", name
        assert standing.next_due is None, name
        assert standing.below_min_age_dose is False, name
        assert not owes_on_schedule(standing, date(2031, 1, 1)), name


def test_an_animal_with_no_birth_date() -> None:
    day = date(2026, 12, 1)
    fmd = schedule_standing(SPEC["FMD"], None, None, day)
    assert fmd.status == "UNKNOWN"
    assert owes_on_schedule(fmd, day)
    for name in (HS, "Deworming", DRENCH, "Black Quarter"):
        standing = schedule_standing(SPEC[name], None, None, day)
        assert standing.status == "NOT_APPLICABLE", name
        assert not owes_on_schedule(standing, day), name
    # With no birth date there is no age window: every dose counts.
    ppr = schedule_standing(SPEC["PPR"], _doses(date(2026, 3, 1)), None, day)
    assert ppr.status == "DONE"
    assert ppr.below_min_age_dose is False
    assert ppr.next_due == date(2029, 3, 1)
    lone_fmd = schedule_standing(SPEC["FMD"], _doses(date(2026, 11, 1)), None, day)
    assert lone_fmd.booster_due == date(2026, 11, 29)
    assert lone_fmd.status == "OVERDUE"


def test_a_core_row_past_its_upper_age_with_no_dose_is_not_needed() -> None:
    """max_age_months: past it a row with no dose no longer applies, even
    for a CORE programme (no seeded CORE programme has one yet)."""
    kid_only = SeededProgramme(
        "Kid-only vaccine",
        1,
        None,
        None,
        programme_tier="CORE",
        max_age_months=6,
        event_type="VACCINE",
    )
    at_six_months = add_months(KID_DOB, 6)
    still = schedule_standing(kid_only, None, KID_DOB, at_six_months)
    assert still.status == "OVERDUE"
    assert owes_on_schedule(still, at_six_months)
    past = schedule_standing(kid_only, None, KID_DOB, at_six_months + timedelta(days=1))
    assert past.status == "NOT_APPLICABLE"
    assert not owes_on_schedule(past, at_six_months + timedelta(days=1))


# ---------------------------------------------------------------------------
# The schedule page over the API
# ---------------------------------------------------------------------------
async def _kid(client: httpx.AsyncClient, headers: Headers, tag: str, born: date) -> int:
    animal = await make_animal(
        client,
        headers,
        tag=tag,
        source="BORN",
        bucket="FEMALE_KIDS",
        date_of_birth=born.isoformat(),
        historical_import_reason="health-07 independent fixture",
    )
    return json_int(animal["id"])


async def _vaccine(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, programme: str, on: date
) -> list[JsonObject]:
    return await record_event(
        client,
        headers,
        animal_id=animal_id,
        type="VACCINE",
        disease_target=programme,
        schedule_template_name=programme,
        date=on.isoformat(),
    )


async def _rows(
    client: httpx.AsyncClient, headers: Headers, animal_id: int
) -> dict[str, JsonObject]:
    schedule = await get_schedule(client, headers, animal_id)
    return {str(row["template_name"]): json_object(row) for row in schedule["rows"]}


async def test_a_ten_week_old_kid_owes_et_while_the_four_month_vaccines_wait(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    born = today() - timedelta(days=70)
    goat = await _kid(client, headers, "TEN-WEEKS", born)
    rows = await _rows(client, headers, goat)
    assert rows[ET]["status"] == "OVERDUE"
    assert rows[ET]["first_due"] == add_months(born, 2).isoformat()
    assert rows[ET]["booster_due"] == (add_months(born, 2) + timedelta(days=28)).isoformat()
    for name in ("FMD", "PPR", "Goat Pox"):
        assert rows[name]["status"] == "UPCOMING", name
        assert rows[name]["first_due"] == add_months(born, 4).isoformat(), name
    assert rows["FMD"]["booster_due"] == (add_months(born, 4) + timedelta(days=28)).isoformat()
    assert rows["PPR"]["booster_due"] is None
    assert rows["Goat Pox"]["booster_due"] is None
    # Nothing outside the core is due by age, whatever its first age says.
    for name in (HS, "CCPP", "Anthrax", "Tetanus (TT)", "Deworming", DRENCH):
        assert rows[name]["status"] == "NOT_APPLICABLE", name
    # The pre-kidding course is dosed per pregnancy, never by the schedule.
    assert "ET + TT pre-kidding" not in rows
    assert all(row["below_min_age_dose"] is False for row in rows.values())


async def test_an_animal_of_unknown_age_reads_unknown_only_for_the_core_vaccines(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    animal = await make_animal(client, headers, tag="NO-AGE")
    rows = await _rows(client, headers, json_int(animal["id"]))
    statuses = {name: row["status"] for name, row in rows.items()}
    assert {name for name, status in statuses.items() if status == "UNKNOWN"} == {
        "FMD",
        "PPR",
        "Goat Pox",
        ET,
    }
    assert {name for name, status in statuses.items() if status == "NOT_APPLICABLE"} == (
        set(statuses) - {"FMD", "PPR", "Goat Pox", ET}
    )


async def test_a_dose_eight_days_early_counts_for_fmd_but_not_for_ppr(
    client: httpx.AsyncClient,
) -> None:
    """The same day's injections, eight days before 4 months: FMD
    (inactivated, 14-day tolerance) counts and its booster is owed; PPR and
    Goat Pox (live, 7 days) do not count and are still owed as first doses."""
    headers = await owner_with_farm(client)
    born = today() - timedelta(days=150)
    goat = await _kid(client, headers, "EIGHT-EARLY", born)
    dose = add_months(born, 4) - timedelta(days=8)
    for programme in ("FMD", "PPR", "Goat Pox"):
        await _vaccine(client, headers, goat, programme, dose)
    rows = await _rows(client, headers, goat)
    assert rows["FMD"]["below_min_age_dose"] is False
    assert rows["FMD"]["booster_due"] == (dose + timedelta(days=28)).isoformat()
    assert rows["FMD"]["last_done"] == dose.isoformat()
    for name in ("PPR", "Goat Pox"):
        assert rows[name]["below_min_age_dose"] is True, name
        assert rows[name]["status"] == "OVERDUE", name
        assert rows[name]["last_done"] == dose.isoformat(), name
        assert rows[name]["next_due"] is None, name


async def test_the_schedule_templates_give_each_programme_its_booster_floor(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    response = await client.get("/api/health/schedule-templates", headers=headers)
    assert response.status_code == 200, response.text
    templates = {str(item["name"]): item for item in json_objects(response.json()["templates"])}
    # A programme with a booster asks it from 28 - 7 = 21 days; without one
    # the hfu-16 floor of 14 days stands.
    assert {name: item["next_due_short_gap_days"] for name, item in templates.items()} == {
        "FMD": 21,
        ET: 21,
        HS: 21,
        "PPR": 14,
        "Goat Pox": 14,
        "Black Quarter": 14,
        "Johne's Disease": 14,
        "Anthrax": 14,
        "CCPP": 14,
        "Tetanus (TT)": 14,
        "ET + TT pre-kidding": 14,
        "Deworming": 14,
        DRENCH: 14,
    }
    # Only the kids' course programmes with a booster have a booster round:
    # HS is CONDITIONAL, so it is no course programme.
    assert {name for name, item in templates.items() if item["booster_round"]} == {"FMD", ET}
    assert templates[DRENCH]["event_type"] == "TREATMENT"
    assert templates["Deworming"]["event_type"] == "DEWORMING"


# ---------------------------------------------------------------------------
# The drench as a TREATMENT (be-health-cadence-5, domain-osmanabadi-telangana-8)
# ---------------------------------------------------------------------------
async def _linked_template(event_id: int) -> str | None:
    async with get_sessionmaker()() as db:
        return (
            await db.execute(
                select(VaccineTemplate.name)
                .join(HealthEvent, HealthEvent.schedule_template_id == VaccineTemplate.id)
                .where(HealthEvent.id == event_id)
            )
        ).scalar_one_or_none()


async def test_a_pen_drench_links_every_kid_and_counts_on_each_schedule(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    first = await _kid(client, headers, "PEN-KID-1", today() - timedelta(days=45))
    second = await _kid(client, headers, "PEN-KID-2", today() - timedelta(days=60))
    adult = json_int((await make_animal(client, headers, tag="PEN-ADULT"))["id"])
    events = await record_event(
        client,
        headers,
        scope="bucket",
        bucket="FEMALE_KIDS",
        type="TREATMENT",
        product_name="Toltrazuril",
        disease_target="Coccidiosis",
        schedule_template_name=DRENCH,
        date=(today() - timedelta(days=1)).isoformat(),
    )
    assert sorted(json_int(event["animal_id"]) for event in events) == sorted([first, second])
    for event in events:
        assert await _linked_template(json_int(event["id"])) == DRENCH
        assert event["schedule_template_name"] == DRENCH
    for goat in (first, second):
        drench = (await _rows(client, headers, goat))[DRENCH]
        assert drench["status"] == "DONE", drench
        assert drench["programme_tier"] == "TRIGGERED"
        # A treatment is no vaccine: nothing else on the kid's page moved.
        assert (await _rows(client, headers, goat))["Deworming"]["status"] == "NOT_APPLICABLE"
    assert (await _rows(client, headers, adult))[DRENCH]["status"] == "NOT_APPLICABLE"


@pytest.mark.parametrize("event_type", ["VACCINE", "DEWORMING"])
async def test_no_vaccine_or_deworming_record_can_name_the_drench(
    client: httpx.AsyncClient, event_type: str
) -> None:
    headers = await owner_with_farm(client)
    goat = await _kid(client, headers, f"WRONG-{event_type}", today() - timedelta(days=45))
    refused = await post_event(
        client,
        headers,
        animal_id=goat,
        type=event_type,
        product_name="Amprolium",
        schedule_template_name=DRENCH,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Treatment template requires a TREATMENT event"
    async with get_sessionmaker()() as db:
        stored = (
            await db.execute(select(HealthEvent.id).where(HealthEvent.animal_id == goat))
        ).all()
    assert stored == []


async def test_a_treatment_naming_deworming_or_a_vaccine_never_counts_for_it(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    doe = json_int(
        (
            await make_animal(
                client,
                headers,
                tag="TREAT-NAMES",
                estimated_dob=(today() - timedelta(days=3 * 365)).isoformat(),
            )
        )["id"]
    )
    for name in ("Deworming", "FMD"):
        events = await record_event(
            client,
            headers,
            animal_id=doe,
            type="TREATMENT",
            product_name="Oxytetracycline",
            disease_target=name,
            schedule_template_name=name,
            date=(today() - timedelta(days=2)).isoformat(),
            # medicine-fu-01 (pa-22): the antibiotic's prescription.
            vet_name="Dr Rao",
            prescription_ref="Rx 1",
        )
        assert await _linked_template(json_int(events[0]["id"])) is None, name
    rows = await _rows(client, headers, doe)
    assert rows["Deworming"]["status"] == "NOT_APPLICABLE"
    assert rows["Deworming"]["last_done"] is None
    assert rows["FMD"]["status"] == "OVERDUE"
    assert rows["FMD"]["last_done"] is None


async def test_voiding_the_drench_treatment_returns_the_row_to_not_needed(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    goat = await _kid(client, headers, "VOID-DRENCH", today() - timedelta(days=50))
    (event,) = await record_event(
        client,
        headers,
        animal_id=goat,
        type="TREATMENT",
        product_name="Amprolium",
        schedule_template_name=DRENCH,
        date=(today() - timedelta(days=3)).isoformat(),
    )
    assert (await _rows(client, headers, goat))[DRENCH]["status"] == "DONE"
    voided = await client.post(
        f"/api/health/events/{event['id']}/void",
        # Amprolium holds 28 days (CAL-BAKRID goat table, medicine-register):
        # the void confirms lifting the hold.
        json={"reason": "Recorded on the wrong kid", "lift_withdrawal_acknowledged": True},
        headers=headers,
    )
    assert voided.status_code == 200, voided.text
    body = json_object(voided.json())
    # A treatment is never asked again by a catch-up round.
    assert body["catch_up_task_id"] is None
    assert body["catch_ups"] == []
    drench = (await _rows(client, headers, goat))[DRENCH]
    assert drench["status"] == "NOT_APPLICABLE", drench
    assert drench["last_done"] is None


# ---------------------------------------------------------------------------
# The no-albendazole mark on the breeding pen's females (H07-VALUES), over
# the round and pen-review APIs
# ---------------------------------------------------------------------------
async def _move(animal_id: int, bucket: str) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == animal_id).values(current_bucket=bucket))
        await db.commit()


async def _herd_round(farm_id: int, title: str, category: str) -> int:
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            due_date=today(),
            status="PENDING",
            category=category,
            auto_generated=True,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task)
        await db.commit()
        return task.id


def _target_notes(body: JsonObject) -> dict[int, list[tuple[str, int | None]]]:
    return {
        json_int(target["animal_id"]): [
            (str(note["kind"]), note["gestation_day"]) for note in target["pregnancy_notes"]
        ]
        for target in json_objects(body["targets"])
    }


async def test_a_deworming_round_marks_breeding_females_from_six_months_with_no_day(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    on = today()
    grown = (on - timedelta(days=700)).isoformat()
    doe = json_int(
        (
            await make_animal(
                client, owner, tag="BR-DOE", bucket="BREEDING", estimated_dob=grown, weight_kg=30
            )
        )["id"]
    )
    buck = json_int(
        (
            await make_animal(
                client,
                owner,
                tag="BR-BUCK",
                sex="M",
                bucket="BREEDING",
                estimated_dob=grown,
                weight_kg=40,
            )
        )["id"]
    )
    unknown_age = json_int((await make_animal(client, owner, tag="BR-NO-AGE"))["id"])
    await _move(unknown_age, "BREEDING")
    six_months = await _kid(client, owner, "BR-SIX", add_months(on, -6))
    await _move(six_months, "BREEDING")
    under_six = await _kid(client, owner, "BR-UNDER-SIX", add_months(on, -6) + timedelta(days=1))
    await _move(under_six, "BREEDING")
    foundation = json_int((await make_animal(client, owner, tag="FOUNDATION-DOE"))["id"])
    early = json_int((await make_animal(client, owner, tag="EARLY-30"))["id"])
    await recorded(client, owner, early, on - timedelta(days=30), on)
    day_60_in_breeding = json_int((await make_animal(client, owner, tag="DAY-60-BR"))["id"])
    await recorded(client, owner, day_60_in_breeding, on - timedelta(days=60), on)
    await _move(day_60_in_breeding, "BREEDING")
    day_60_elsewhere = json_int((await make_animal(client, owner, tag="DAY-60-PE"))["id"])
    await recorded(client, owner, day_60_elsewhere, on - timedelta(days=60), on)

    round_id = await _herd_round(farm_id, "Deworming round (test)", "DEWORMING")
    read = await client.get(f"/api/health/rounds/{round_id}", headers=owner)
    assert read.status_code == 200, read.text
    notes = _target_notes(json_object(read.json()))
    assert notes == {
        doe: [("NO_BENZIMIDAZOLE", None)],
        unknown_age: [("NO_BENZIMIDAZOLE", None)],
        six_months: [("NO_BENZIMIDAZOLE", None)],
        under_six: [],
        buck: [],
        foundation: [],
        early: [("NO_BENZIMIDAZOLE", 30)],
        # In the breeding pen past day 45: marked once, with her day.
        day_60_in_breeding: [("NO_BENZIMIDAZOLE", 60)],
        day_60_elsewhere: [],
    }

    pen = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": "BREEDING",
            "task_id": round_id,
            "round_component": "Deworming",
            "allow_partial": True,
        },
        headers=owner,
    )
    assert pen.status_code == 200, pen.text
    reviewed = sorted(
        (json_int(note["animal_id"]), str(note["kind"]), note["gestation_day"])
        for note in json_objects(json_object(pen.json())["pregnancy_notes"])
    )
    assert reviewed == sorted(
        [
            (doe, "NO_BENZIMIDAZOLE", None),
            (unknown_age, "NO_BENZIMIDAZOLE", None),
            (six_months, "NO_BENZIMIDAZOLE", None),
            (day_60_in_breeding, "NO_BENZIMIDAZOLE", 60),
        ]
    )


async def test_a_vaccine_round_never_carries_the_breeding_pen_mark(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    grown = (today() - timedelta(days=700)).isoformat()
    doe = json_int(
        (
            await make_animal(
                client, owner, tag="BR-FMD", bucket="BREEDING", estimated_dob=grown, weight_kg=30
            )
        )["id"]
    )
    for title in ("FMD round (test)", "Goat Pox round (test)", "PPR round (test)"):
        round_id = await _herd_round(farm_id, title, "VACCINE")
        read = await client.get(f"/api/health/rounds/{round_id}", headers=owner)
        assert read.status_code == 200, read.text
        assert _target_notes(json_object(read.json()))[doe] == [], title


# ---------------------------------------------------------------------------
# The kids' course at the register's edges (H07-VALUES, Q3, Q6)
# ---------------------------------------------------------------------------
async def test_the_four_month_round_credits_fmd_ten_days_early_but_not_a_live_dose_eight(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kids born 26 Jul 2025 reach 4 months on 26 Nov. FMD given 16 Nov (10
    days early, inside the 14-day tolerance) is credited by December's
    4-month round; PPR and Goat Pox the same day (inside 14 but outside the
    live 7 days) are not; PPR and Goat Pox on 19 Nov (7 days early) are; an
    FMD dose on 11 Nov (15 days early) is not."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    born = date(2025, 7, 26)
    ten_early = json_int((await make_kid(client, headers, "TEN-EARLY", sex="M", born=born))["id"])
    seven_early = json_int(
        (await make_kid(client, headers, "SEVEN-EARLY", sex="F", born=born))["id"]
    )
    fifteen_early = json_int(
        (await make_kid(client, headers, "FIFTEEN-EARLY", sex="F", born=born))["id"]
    )
    for name in FOUR_MONTH:
        await seed_dose(farm_id, ten_early, name, date(2025, 11, 16))
    for name in ("PPR", "Goat Pox"):
        await seed_dose(farm_id, seven_early, name, date(2025, 11, 19))
    await seed_dose(farm_id, fifteen_early, "FMD", date(2025, 11, 11))
    # herd-round-deferrals-and-spacing re-baseline: their ET courses are on
    # record, so no kids' ET round asks their ET while the 4-month round asks
    # their FMD (the one deferral rule holds FMD 7 days after an ET ask).
    for kid in (ten_early, seven_early, fifteen_early):
        await seed_dose(farm_id, kid, ET, born + timedelta(days=60))
        await seed_dose(farm_id, kid, ET, born + timedelta(days=88))

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    (first,) = await first_dose_rounds(farm_id, FOUR_MONTH)
    assert await round_target_ids(first.id) == sorted([ten_early, seven_early, fifteen_early])
    credited = {(row.animal_id, row.component) for row in await round_coverage(first.id)}
    assert credited == {(ten_early, "FMD"), (seven_early, "PPR"), (seven_early, "Goat Pox")}
    # 3 kids x 3 vaccines, 3 credited: 6 doses still to give, nobody complete.
    assert await round_counts_for(first.id) == (3, 0, 0, 6)


async def test_the_fmd_booster_comes_28_days_on_and_no_round_ever_boosts_goat_pox(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """January's booster rounds take booster dates up to 8 January (the 1st
    plus the 7-day lead). An FMD dose on 11 Dec has its booster on 8 Jan (28
    days) and is in; one on 12 Dec (booster 9 Jan) waits for February: with
    the old 25 days both were in January. Neither kid is ever asked for a
    Goat Pox or PPR booster.

    dated-repeats-and-young-stock-guards re-baseline: February is a worm
    check month, so its FMD booster round is given from the 10th (H08-GAP:
    no FMD, PPR or Goat Pox until 9 days after the 1 February drench) and
    the February sweep runs on 10 February."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    born = date(2025, 8, 1)
    in_january = json_int((await make_kid(client, headers, "BOOST-JAN", sex="M", born=born))["id"])
    in_february = json_int((await make_kid(client, headers, "BOOST-FEB", sex="F", born=born))["id"])
    for kid, day in ((in_january, date(2025, 12, 11)), (in_february, date(2025, 12, 12))):
        for name in FOUR_MONTH:
            await seed_dose(farm_id, kid, name, day)

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    # A second sweep the same day (the sweep runs every few minutes) adds
    # nothing.
    await run_ensure(farm_id)
    january = await young_stock_rounds(farm_id, BOOSTER)
    assert [components_of(task) for task in january] == [["FMD"]]
    assert await round_target_ids(january[0].id) == [in_january]

    freeze_business_date(monkeypatch, date(2026, 2, 10))
    await run_ensure(farm_id)
    boosters = await young_stock_rounds(farm_id, BOOSTER)
    assert {component for task in boosters for component in components_of(task)} == {"FMD"}
    (february,) = [task for task in boosters if task.title_args.get("month") == "February"]
    assert in_february in await round_target_ids(february.id)


# ---------------------------------------------------------------------------
# The go-live gap report reads the course as the page does (orchestrator note)
# ---------------------------------------------------------------------------
async def test_the_gap_report_lists_only_core_course_boosters(
    client: httpx.AsyncClient,
) -> None:
    """An adult with one old dose each of FMD, ET, HS and Goat Pox: only the
    CORE boosters (FMD, ET) are reported past their booster date. HS is
    CONDITIONAL (its row says Not needed / Upcoming, never Overdue) and Goat
    Pox has no booster (register Q3). (hfu-08 re-baseline, register Q2: the
    doses are of 2026-01-15, so their booster date is before November's
    240-day window, which opens on 2026-03-06; 2026-03-01 before.)"""
    import runpy
    from collections.abc import Callable
    from typing import Any

    script: dict[str, Any] = runpy.run_path(
        str(BACKEND_DIR / "scripts" / "report_vaccination_gaps.py"),
        run_name="report_vaccination_gaps_h07_independent",
    )
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    adult = json_int(
        (await make_animal(client, headers, tag="GAP-ADULT", estimated_dob="2023-01-01"))["id"]
    )
    for name in ("FMD", ET, HS, "Goat Pox"):
        await seed_dose(farm_id, adult, name, date(2026, 1, 15))
    printed: list[str] = []
    emit: Callable[[str], None] = printed.append
    (gaps,) = await script["report"](
        get_sessionmaker(), farm_ids=[farm_id], as_of=date(2026, 11, 25), emit=emit
    )
    assert sorted((item.animal_id, item.programme) for item in gaps.past_boosters) == sorted(
        [(adult, "FMD"), (adult, ET)]
    )
    for section in (gaps.missed, gaps.first_doses, gaps.boosters, gaps.past_boosters):
        assert {item.programme for item in section} <= {"FMD", "PPR", "Goat Pox", ET}
    assert not any(HS in line or "Deworming" in line for line in printed)


# ---------------------------------------------------------------------------
# Migration a7c9e1b3d5f8 over rows an owner changed
# ---------------------------------------------------------------------------
REVISION = "a7c9e1b3d5f8"
PARENT = "e3a5c7e9b1d4"


def _scratch_database() -> str:
    database = f"{TEST_DB}_h07ind_mig"
    assert re.fullmatch(r"[A-Za-z0-9_]+", database)
    assert "_test" in database
    return database


async def _admin_execute(sql: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


async def _run_alembic(database: str, *args: str) -> None:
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
        timeout=600,
    )
    assert result.returncode == 0, result.stdout + result.stderr


OWNER_NOTE = "Our vet: FMD every 4 months on this farm"
# (name, first age, booster weeks, repeat months, note) before the upgrade.
STARTING_ROWS: tuple[tuple[str, float | None, float | None, float | None, str], ...] = (
    # The old seeded values with the owner's own note: values move, note stays.
    ("FMD", 3, 3.5, 6, OWNER_NOTE),
    # Only part of the old seeded values: an owner's row, never rewritten.
    ("Goat Pox", 3, 3.5, 24, "First dose 3–5 months; annual, Nov/Dec"),
    # Old seeded values and note: both move (the downgrade returns them).
    (ET, 4, 3.5, 12, "Annual, May–June (pre-monsoon); first week if dam unvaccinated"),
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
    # A programme this release never seeded keeps the column defaults.
    ("ORF (contagious ecthyma)", 2, None, 12, "Farm's own entry"),
)


async def _template_rows(connection: asyncpg.Connection) -> dict[str, tuple[object, ...]]:
    rows = await connection.fetch(
        "SELECT name, first_dose_age_months::float8 AS first, booster_weeks::float8 AS weeks, "
        "repeat_months::float8 AS repeat, timing_note FROM vaccine_templates"
    )
    return {
        str(row["name"]): (row["first"], row["weeks"], row["repeat"], row["timing_note"])
        for row in rows
    }


async def _event(
    connection: asyncpg.Connection,
    farm_id: int,
    animal_id: int,
    event_type: str,
    template: str,
    *,
    linked: bool,
) -> int:
    template_id = (
        await connection.fetchval("SELECT id FROM vaccine_templates WHERE name = $1", template)
        if linked
        else None
    )
    event_id = await connection.fetchval(
        "INSERT INTO health_events (farm_id, animal_id, date, type, product_name, "
        "schedule_template_name, schedule_template_id, suspected_scheduled_disease) "
        "VALUES ($1, $2, CURRENT_DATE, $3, 'Product', $4, $5, false) RETURNING id",
        farm_id,
        animal_id,
        event_type,
        template,
        template_id,
    )
    assert isinstance(event_id, int)
    return event_id


async def test_the_migration_keeps_owner_rows_and_downgrades_only_new_values() -> None:
    database = _scratch_database()
    await _admin_execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
    await _admin_execute(f'CREATE DATABASE "{database}"')
    url = database_direct_url(database)
    try:
        await _run_alembic(database, "upgrade", PARENT)
        connection = await asyncpg.connect(url)
        try:
            for name, first, weeks, repeat, note in STARTING_ROWS:
                await connection.execute(
                    "INSERT INTO vaccine_templates (name, first_dose_age_months, booster_weeks, "
                    "repeat_months, timing_note) VALUES ($1, $2, $3, $4, $5)",
                    name,
                    first,
                    weeks,
                    repeat,
                    note,
                )
            before = await _template_rows(connection)
        finally:
            await connection.close()

        await _run_alembic(database, "upgrade", REVISION)
        connection = await asyncpg.connect(url)
        try:
            after = await _template_rows(connection)
            assert after["FMD"] == (4.0, 4.0, 6.0, OWNER_NOTE)
            # The owner's values stay (the note is guarded on its own text:
            # reported separately, not pinned here).
            assert after["Goat Pox"][:3] == before["Goat Pox"][:3]
            assert after[ET][:3] == (2.0, 4.0, 12.0)
            assert after["Deworming"][:3] == (2.0, None, None)
            assert after["ORF (contagious ecthyma)"] == before["ORF (contagious ecthyma)"]
            meta = {
                str(row["name"]): row
                for row in await connection.fetch(
                    "SELECT name, programme_tier, max_age_months::float8 AS max_age, event_type, "
                    "precredit_rule, juvenile_revaccination FROM vaccine_templates"
                )
            }
            # Metadata is new: every seeded name gets its register values,
            # whatever its schedule values; an unknown name the defaults.
            assert (meta["Goat Pox"]["programme_tier"], meta["Goat Pox"]["precredit_rule"]) == (
                "CORE",
                "reach",
            )
            assert meta["Goat Pox"]["juvenile_revaccination"] is True
            orf = meta["ORF (contagious ecthyma)"]
            assert (
                orf["programme_tier"],
                orf["event_type"],
                orf["precredit_rule"],
                orf["max_age"],
                orf["juvenile_revaccination"],
            ) == ("CORE", "VACCINE", None, None, False)
            assert meta[DRENCH]["event_type"] == "TREATMENT"
            assert meta["Deworming"]["programme_tier"] == "TRIGGERED"
            # The new columns refuse values outside their vocabularies.
            for statement in (
                "UPDATE vaccine_templates SET programme_tier = 'SEASONAL' WHERE name = 'FMD'",
                "UPDATE vaccine_templates SET event_type = 'EXAM' WHERE name = 'FMD'",
                "UPDATE vaccine_templates SET precredit_rule = 'always' WHERE name = 'FMD'",
                f"UPDATE vaccine_templates SET max_age_months = 1 WHERE name = '{DRENCH}'",
                "UPDATE vaccine_templates SET max_age_months = 0 WHERE name = 'FMD'",
                "UPDATE vaccine_templates SET max_age_months = 241 WHERE name = 'FMD'",
                "UPDATE vaccine_templates SET max_age_months = 'NaN' WHERE name = 'FMD'",
            ):
                with pytest.raises(asyncpg.CheckViolationError):
                    await connection.execute(statement)
            # Records of every kind, then an owner's edit after the upgrade.
            user_id = await connection.fetchval(
                "INSERT INTO users (email, password_hash, created_at) VALUES "
                "('h07-independent@example.test', 'not-used', timezone('UTC', now())) "
                "RETURNING id"
            )
            farm_id = await connection.fetchval(
                "INSERT INTO farms (name, owner_id, created_at) VALUES "
                "('health-07 independent', $1, timezone('UTC', now())) RETURNING id",
                user_id,
            )
            animal_id = await connection.fetchval(
                "INSERT INTO animals (farm_id, tag_number, breed, sex, source, current_bucket, "
                "status, cull_candidate, created_at, movement_restricted, "
                "suspected_scheduled_disease) VALUES ($1, 'H07-IND', 'Osmanabadi', 'F', "
                "'BORN', 'FEMALE_KIDS', 'ACTIVE', false, timezone('UTC', now()), false, false) "
                "RETURNING id",
                farm_id,
            )
            treatment = await _event(
                connection, farm_id, animal_id, "TREATMENT", DRENCH, linked=True
            )
            legacy_vaccine = await _event(
                connection, farm_id, animal_id, "VACCINE", DRENCH, linked=True
            )
            free_text = await _event(
                connection, farm_id, animal_id, "TREATMENT", DRENCH, linked=False
            )
            deworming = await _event(
                connection, farm_id, animal_id, "DEWORMING", "Deworming", linked=True
            )
            await connection.execute(
                "UPDATE vaccine_templates SET repeat_months = 12 WHERE name = 'FMD'"
            )
        finally:
            await connection.close()

        await _run_alembic(database, "downgrade", PARENT)
        connection = await asyncpg.connect(url)
        try:
            down = await _template_rows(connection)
            # The owner's post-upgrade FMD (4/4/12) is not the new seeded row.
            assert down["FMD"] == (4.0, 4.0, 12.0, OWNER_NOTE)
            assert down["Goat Pox"] == before["Goat Pox"]
            assert down[ET] == before[ET]
            assert down["Deworming"] == before["Deworming"]
            assert down[DRENCH] == before[DRENCH]
            assert down["ORF (contagious ecthyma)"] == before["ORF (contagious ecthyma)"]
            links = {
                int(row["id"]): (row["schedule_template_id"], row["schedule_template_name"])
                for row in await connection.fetch(
                    "SELECT id, schedule_template_id, schedule_template_name FROM health_events"
                )
            }
            drench_id = await connection.fetchval(
                "SELECT id FROM vaccine_templates WHERE name = $1", DRENCH
            )
            deworming_id = await connection.fetchval(
                "SELECT id FROM vaccine_templates WHERE name = 'Deworming'"
            )
            # Only the linked TREATMENT loses its link; its name stays.
            assert links[treatment] == (None, DRENCH)
            assert links[legacy_vaccine] == (drench_id, DRENCH)
            assert links[free_text] == (None, DRENCH)
            assert links[deworming] == (deworming_id, "Deworming")
            # The narrow check holds again: no TREATMENT can be linked.
            with pytest.raises(asyncpg.CheckViolationError):
                await connection.execute(
                    "UPDATE health_events SET schedule_template_id = $1 WHERE id = $2",
                    drench_id,
                    free_text,
                )
        finally:
            await connection.close()

        await _run_alembic(database, "upgrade", "head")
        connection = await asyncpg.connect(url)
        try:
            again = await _template_rows(connection)
            assert again[ET][:3] == (2.0, 4.0, 12.0)
            assert again["FMD"] == (4.0, 4.0, 12.0, OWNER_NOTE)
            relinked = await connection.fetchval(
                "SELECT schedule_template_id FROM health_events WHERE id = $1", treatment
            )
            assert relinked is None
        finally:
            await connection.close()
    finally:
        await _admin_execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')


# ---------------------------------------------------------------------------
# A void reads the merged course (hfu-09 x health-07)
# ---------------------------------------------------------------------------
async def _adult(client: httpx.AsyncClient, headers: Headers, tag: str) -> int:
    animal = await make_animal(
        client, headers, tag=tag, estimated_dob=(today() - timedelta(days=3 * 365)).isoformat()
    )
    return json_int(animal["id"])


async def _void(
    client: httpx.AsyncClient, headers: Headers, event_id: int, *, lift: bool = False
) -> JsonObject:
    # lift: the record holds a current meat withdrawal (medicine-register fills
    # one for every medicine), so the void confirms lifting it.
    response = await client.post(
        f"/api/health/events/{event_id}/void",
        json={"reason": "Entered on the wrong goat", "lift_withdrawal_acknowledged": lift},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return json_object(response.json())


async def test_voiding_the_booster_after_a_near_duplicate_asks_the_booster_again(
    client: httpx.AsyncClient,
) -> None:
    """FMD on day -60, a near-duplicate on day -55 and the booster on day -20.
    Voiding the booster leaves one dose (the two under 14 days apart merge):
    the course is unboosted and its booster, due on day -32, is owed, so the
    void puts FMD on a catch-up round. Counting doses, the -60/-55 pair would
    have read as a completed course and the booster would be lost."""
    headers = await owner_with_farm(client)
    doe = await _adult(client, headers, "VOID-NEAR-DUP")
    await _vaccine(client, headers, doe, "FMD", today() - timedelta(days=60))
    await _vaccine(client, headers, doe, "FMD", today() - timedelta(days=55))
    (booster,) = await _vaccine(client, headers, doe, "FMD", today() - timedelta(days=20))
    before = (await _rows(client, headers, doe))["FMD"]
    assert before["status"] == "DONE", before
    assert before["next_due"] == add_months(today() - timedelta(days=20), 6).isoformat()

    body = await _void(client, headers, json_int(booster["id"]))
    asked = {
        (component, animal_id)
        for catch_up in json_objects(body["catch_ups"])
        for component in catch_up["components"]
        for animal_id in catch_up["animal_ids"]
    }
    assert ("FMD", doe) in asked, body
    after = (await _rows(client, headers, doe))["FMD"]
    assert after["status"] == "OVERDUE", after
    assert after["booster_due"] == (today() - timedelta(days=60) + timedelta(days=28)).isoformat()


async def test_voiding_a_deworming_dose_never_asks_for_another_drench(
    client: httpx.AsyncClient,
) -> None:
    """Deworming has no calendar repeat (TRIGGERED, register CAL-DEWORMING):
    a voided drench is reported, never put on a catch-up round."""
    headers = await owner_with_farm(client)
    doe = await _adult(client, headers, "VOID-DRENCH-DW")
    (drench,) = await record_event(
        client,
        headers,
        animal_id=doe,
        type="DEWORMING",
        product_name="Fenbendazole",
        schedule_template_name="Deworming",
        date=(today() - timedelta(days=5)).isoformat(),
    )
    # Fenbendazole by mouth holds 16 days (CAL-BAKRID goat table): the void
    # confirms lifting the hold.
    body = await _void(client, headers, json_int(drench["id"]), lift=True)
    assert body["catch_ups"] == []
    assert body["catch_up_task_id"] is None
    assert [
        (json_int(item["animal_id"]), item["component"], item["reason"])
        for item in json_objects(body["unasked"])
    ] == [(doe, "Deworming", "NOT_ASKED_AGAIN")]
    deworming = (await _rows(client, headers, doe))["Deworming"]
    assert deworming["status"] == "NOT_APPLICABLE", deworming


# ---------------------------------------------------------------------------
# Every herd round's age gate, as the round panel reports it (register Q5)
# ---------------------------------------------------------------------------
async def test_the_round_panel_reports_each_rounds_own_age_gate(
    client: httpx.AsyncClient,
) -> None:
    """A 5-week kid, a 13-week kid and an adult. The deworming round (worked
    as a check, gated at Deworming's 2 months) lists the 13-week kid and the
    adult and says one kid is too young; the FMD round (4 months) and the ET +
    HS round (HS's 4 months) list the adult only and leave both kids to the
    kids' rounds, the latter naming HS as the dose the kids' rounds do not
    give."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    adult = await _adult(client, owner, "GATE-ADULT")
    five_weeks = await _kid(client, owner, "GATE-5W", today() - timedelta(days=35))
    thirteen_weeks = await _kid(client, owner, "GATE-13W", today() - timedelta(days=91))
    expected = {
        ("Deworming round (test)", "DEWORMING"): ({adult, thirteen_weeks}, 1, ["Deworming"], 2),
        ("FMD round (test)", "VACCINE"): ({adult}, 2, [], 4),
        ("ET + HS pre-monsoon round (2027)", "VACCINE"): ({adult}, 2, [HS], 4),
    }
    for (title, category), (targets, left, gap, age) in expected.items():
        round_id = await _herd_round(farm_id, title, category)
        read = await client.get(f"/api/health/rounds/{round_id}", headers=owner)
        assert read.status_code == 200, read.text
        body = json_object(read.json())
        listed = {json_int(target["animal_id"]) for target in body["targets"]}
        assert listed == targets, title
        # The 5-week kid is on no list: too young for every one of them.
        assert five_weeks not in listed, title
        assert body["young_stock_animals"] == left, title
        assert body["young_stock_gap_components"] == gap, title
        assert body["young_stock_min_age_months"] == age, title
