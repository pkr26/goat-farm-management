"""health-07: an animal's vaccination schedule page can be trusted.

The audit findings, each reproduced through GET /api/health/schedule/{id} and
POST /api/health/events (register H07-TIERS, H07-VALUES, Q2, Q3, Q6, Q17;
docs/clinical-decisions-2026-12.md):

* be-animals-G2: booster completion was count-based. A same-day duplicate or a
  second dose days after the first silently cleared a missed booster. Doses
  less than 14 days apart are now one dose (the earliest); a dose 14 or more
  days after the earliest completes the course.
* be-animals-G3: doses given before the programme's first-dose age counted as
  the primary course. A dose now counts from the first-dose age less 14 days
  (7 for the live PPR and Goat Pox vaccines), or below that as an early
  course's primary: an inactivated programme with a booster, a dated booster
  14-42 days later, and for ET only for a kid whose dam was not protected.
* be-animals-G4: Deworming was OVERDUE from a newborn's first day. It is a
  TRIGGERED programme (by test, never by the calendar): NOT_APPLICABLE until
  a drench is recorded, DONE after, with no calendar repeat.
* be-animals-G5, be-health-cadence-5, domain-osmanabadi-telangana-8: advisory,
  conditional and kid-only items were OVERDUE on every adult for life, and the
  coccidiosis drench cleared only as a VACCINE. Only a CORE row is ever
  OVERDUE; the drench is recorded as a TREATMENT and stops applying at 6
  months.

Every test here runs over the API only.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
from sqlalchemy import text

from app.db import get_sessionmaker
from app.services.health import DATED_REPEAT_MIN_DAYS, first_day_on_or_after
from app.utils import add_months, today

from .conftest import owner_with_farm
from .test_health_extended import get_schedule, make_animal, post_event, record_event, row_by_name
from .type_helpers import Headers, JsonObject, json_object

ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
DRENCH = "Anti-coccidial drench"
CORE = {"FMD", "PPR", "Goat Pox", ET}
NOT_ROUTINE = {
    HS,
    "Black Quarter",
    "Johne's Disease",
    "Anthrax",
    "CCPP",
    "Tetanus (TT)",
    "Deworming",
    DRENCH,
}


def ago(days: int) -> date:
    return today() - timedelta(days=days)


async def adult(client: httpx.AsyncClient, headers: Headers, tag: str) -> int:
    """A three-year-old doe with no health record."""
    animal = await make_animal(client, headers, tag=tag, estimated_dob=ago(3 * 365).isoformat())
    return int(animal["id"])


async def kid(client: httpx.AsyncClient, headers: Headers, tag: str, born: date) -> int:
    response = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": "F",
            "source": "BORN",
            "current_bucket": "FEMALE_KIDS",
            "date_of_birth": born.isoformat(),
            "historical_import_reason": "health-07 schedule fixture",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return int(json_object(response.json())["id"])


async def vaccine(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    programme: str,
    on: date,
    **extra: Any,
) -> None:
    await record_event(
        client,
        headers,
        animal_id=animal_id,
        type="VACCINE",
        disease_target=programme,
        schedule_template_name=programme,
        date=on.isoformat(),
        **extra,
    )


async def row(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, programme: str
) -> JsonObject:
    return row_by_name(await get_schedule(client, headers, animal_id), programme)


# ---------------------------------------------------------------------------
# be-animals-G2: near-duplicates never stand in for the booster
# ---------------------------------------------------------------------------
async def test_a_same_day_duplicate_leaves_the_missed_booster_overdue(
    client: httpx.AsyncClient,
) -> None:
    """The audit's failure scenario: the FMD primary recorded twice on one day
    while the booster was never given. The second record is the same dose."""
    headers = await owner_with_farm(client)
    doe = await adult(client, headers, "G2-DUP")
    first = ago(40)
    await vaccine(client, headers, doe, "FMD", first)
    await vaccine(client, headers, doe, "FMD", first)
    fmd = await row(client, headers, doe, "FMD")
    assert fmd["status"] == "OVERDUE", fmd
    assert fmd["booster_due"] == (first + timedelta(days=28)).isoformat()
    assert fmd["next_due"] == fmd["booster_due"]


async def test_a_second_dose_five_days_after_the_first_is_not_its_booster(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    doe = await adult(client, headers, "G2-FIVE")
    first = ago(40)
    await vaccine(client, headers, doe, "FMD", first)
    await vaccine(client, headers, doe, "FMD", first + timedelta(days=5))
    fmd = await row(client, headers, doe, "FMD")
    assert fmd["status"] == "OVERDUE", fmd
    assert fmd["next_due"] == (first + timedelta(days=28)).isoformat()
    # The latest record is still what was last done.
    assert fmd["last_done"] == (first + timedelta(days=5)).isoformat()


async def test_a_dose_fourteen_days_or_more_after_the_first_completes_the_course(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    for gap in (14, 15, 25, 28):
        doe = await adult(client, headers, f"G2-{gap}")
        first = ago(100)
        await vaccine(client, headers, doe, "FMD", first)
        await vaccine(client, headers, doe, "FMD", first + timedelta(days=gap))
        fmd = await row(client, headers, doe, "FMD")
        assert fmd["status"] == "DONE", (gap, fmd)
        # The repeat runs from the booster, 6 months on.
        assert fmd["next_due"] == add_months(first + timedelta(days=gap), 6).isoformat()
    doe = await adult(client, headers, "G2-13")
    first = ago(100)
    await vaccine(client, headers, doe, "FMD", first)
    await vaccine(client, headers, doe, "FMD", first + timedelta(days=13))
    assert (await row(client, headers, doe, "FMD"))["status"] == "OVERDUE"


async def test_a_near_duplicate_of_the_repeat_runs_the_repeat_from_the_first_of_them(
    client: httpx.AsyncClient,
) -> None:
    """After the course, two records days apart are still one dose: the
    repeat runs from the earlier, never the later."""
    headers = await owner_with_farm(client)
    doe = await adult(client, headers, "G2-REPEAT")
    await vaccine(client, headers, doe, "FMD", ago(400))
    await vaccine(client, headers, doe, "FMD", ago(372))
    await vaccine(client, headers, doe, "FMD", ago(100))
    await vaccine(client, headers, doe, "FMD", ago(97))
    fmd = await row(client, headers, doe, "FMD")
    assert fmd["status"] == "DONE", fmd
    assert fmd["next_due"] == add_months(ago(100), 6).isoformat()


# ---------------------------------------------------------------------------
# be-animals-G3: a dose below the valid age window does not count
# ---------------------------------------------------------------------------
async def test_fmd_doses_at_twenty_and_fifty_days_of_age_leave_the_first_dose_due(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    born = ago(200)
    goat = await kid(client, headers, "G3-FMD", born)
    await vaccine(client, headers, goat, "FMD", born + timedelta(days=20))
    await vaccine(client, headers, goat, "FMD", born + timedelta(days=50))
    fmd = await row(client, headers, goat, "FMD")
    # First due at 4 months (register Q6), long past: the course never began.
    assert fmd["first_due"] == add_months(born, 4).isoformat()
    assert fmd["status"] == "OVERDUE", fmd
    assert fmd["next_due"] is None
    assert fmd["below_min_age_dose"] is True
    assert fmd["last_done"] == (born + timedelta(days=50)).isoformat()


async def test_the_audits_hs_doses_at_twenty_and_fifty_days_never_certify_hs(
    client: httpx.AsyncClient,
) -> None:
    """The finding's own scenario. HS is CONDITIONAL now (register Q5), so the
    row is not due by age at all; the early doses still do not count."""
    headers = await owner_with_farm(client)
    born = ago(200)
    goat = await kid(client, headers, "G3-HS", born)
    await vaccine(client, headers, goat, HS, born + timedelta(days=20))
    await vaccine(client, headers, goat, HS, born + timedelta(days=50))
    hs = await row(client, headers, goat, HS)
    assert hs["status"] == "NOT_APPLICABLE", hs
    assert hs["programme_tier"] == "CONDITIONAL"
    assert hs["below_min_age_dose"] is True
    assert hs["next_due"] is None


async def test_a_live_vaccine_counts_from_seven_days_before_four_months(
    client: httpx.AsyncClient,
) -> None:
    """PPR and Goat Pox keep a 7-day tolerance (maternal antibody): a dose 10
    days before 4 months does not count, one 7 days before does."""
    headers = await owner_with_farm(client)
    born = ago(160)
    four_months = add_months(born, 4)
    early = await kid(client, headers, "G3-PPR-10", born)
    on_time = await kid(client, headers, "G3-PPR-7", born)
    await vaccine(client, headers, early, "PPR", four_months - timedelta(days=10))
    await vaccine(client, headers, on_time, "PPR", four_months - timedelta(days=7))
    early_row = await row(client, headers, early, "PPR")
    assert early_row["status"] == "OVERDUE", early_row
    assert early_row["below_min_age_dose"] is True
    on_time_row = await row(client, headers, on_time, "PPR")
    assert on_time_row["status"] == "DONE", on_time_row
    assert on_time_row["below_min_age_dose"] is False
    # Adults every 3 years (register Q17).
    assert on_time_row["next_due"] == add_months(four_months - timedelta(days=7), 36).isoformat()


async def test_a_camp_ppr_dose_at_three_months_with_a_yearly_date_does_not_count(
    client: httpx.AsyncClient,
) -> None:
    """A live vaccine never counts below its window, whatever date the camp
    wrote on the slip: the kid stays due its 4-month dose."""
    headers = await owner_with_farm(client)
    born = ago(150)
    goat = await kid(client, headers, "G3-CAMP", born)
    camp = add_months(born, 3)
    await vaccine(
        client,
        headers,
        goat,
        "PPR",
        camp,
        next_due_date=add_months(camp, 12).isoformat(),
        next_due_authority="Camp slip",
    )
    ppr = await row(client, headers, goat, "PPR")
    assert ppr["status"] == "OVERDUE", ppr
    assert ppr["below_min_age_dose"] is True


async def test_goat_pox_is_one_dose_with_no_booster(client: httpx.AsyncClient) -> None:
    """Register Q3: the live Uttarkashi vaccine has no booster; one valid dose
    is the course, repeated every 3 years."""
    headers = await owner_with_farm(client)
    doe = await adult(client, headers, "Q3-POX")
    await vaccine(client, headers, doe, "Goat Pox", ago(60))
    pox = await row(client, headers, doe, "Goat Pox")
    assert pox["status"] == "DONE", pox
    assert pox["booster_due"] is None
    assert pox["next_due"] == add_months(ago(60), 36).isoformat()


async def test_a_one_week_et_dose_counts_only_for_a_kid_of_an_unprotected_dam(
    client: httpx.AsyncClient,
) -> None:
    """The early-course exception: an ET dose in the kid's first week with a
    booster dated 28 days later is the course's primary when the dam had no
    boosting ET dose 14-56 days before kidding; for a protected dam's kid it
    is a dose given too young.

    dated-repeats-and-young-stock-guards re-baseline: the kid is a young
    female in the kid pen, so the farm protocol dates her next ET (register
    KNOWN-GAP), and an early course does not start its clock (owner sign-off
    R30, ET_EARLY_COURSE_RESTARTS_PROTOCOL, register Q6): her next ET is due
    on the 1st of the month she turns 2 months, never before the first 1st
    at least DATED_REPEAT_MIN_DAYS after the day-35 dose, instead of 12
    months after the course. The dates are relative to today, so the status
    is the date's own (DONE while it is today or later)."""
    headers = await owner_with_farm(client)
    born = ago(75)
    protected_dam = await adult(client, headers, "DAM-PROTECTED")
    unprotected_dam = await adult(client, headers, "DAM-UNPROTECTED")
    # A primed doe's pre-kidding pair: 50 and 30 days before kidding.
    await vaccine(client, headers, protected_dam, ET, born - timedelta(days=50))
    await vaccine(client, headers, protected_dam, ET, born - timedelta(days=30))
    kids: dict[str, int] = {}
    for label, dam in (("protected", protected_dam), ("unprotected", unprotected_dam)):
        goat = await kid(client, headers, f"ET-{label}", born)
        async with get_sessionmaker()() as db:
            await db.execute(
                text("UPDATE animals SET dam_id = :dam WHERE id = :id"), {"dam": dam, "id": goat}
            )
            await db.commit()
        week = born + timedelta(days=7)
        await vaccine(
            client,
            headers,
            goat,
            ET,
            week,
            next_due_date=(week + timedelta(days=28)).isoformat(),
            next_due_authority="Farm protocol: dam not protected",
        )
        await vaccine(client, headers, goat, ET, week + timedelta(days=28))
        kids[label] = goat
    unprotected = await row(client, headers, kids["unprotected"], ET)
    protocol_date = max(
        add_months(born, 2).replace(day=1),
        first_day_on_or_after(born + timedelta(days=35 + DATED_REPEAT_MIN_DAYS)),
    )
    assert unprotected["status"] == ("DONE" if protocol_date >= today() else "OVERDUE"), unprotected
    assert unprotected["below_min_age_dose"] is False
    assert unprotected["next_due"] == protocol_date.isoformat()
    protected = await row(client, headers, kids["protected"], ET)
    # Both doses fell before 2 months less 14 days: neither counts.
    assert protected["status"] == "OVERDUE", protected
    assert protected["below_min_age_dose"] is True
    assert protected["first_due"] == add_months(born, 2).isoformat()


# ---------------------------------------------------------------------------
# be-animals-G4: deworming is by test, never due from birth
# ---------------------------------------------------------------------------
async def test_a_newborn_kid_has_nothing_overdue(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    goat = await kid(client, headers, "G4-NEWBORN", ago(2))
    rows = (await get_schedule(client, headers, goat))["rows"]
    statuses = {item["template_name"]: item["status"] for item in rows}
    assert statuses["Deworming"] == "NOT_APPLICABLE", statuses
    assert "OVERDUE" not in statuses.values(), statuses
    assert {name for name, status in statuses.items() if status == "UPCOMING"} == CORE


async def test_a_dewormed_kid_is_done_with_no_calendar_repeat(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    goat = await kid(client, headers, "G4-DRENCHED", ago(100))
    await record_event(
        client,
        headers,
        animal_id=goat,
        type="DEWORMING",
        product_name="Fenbendazole",
        schedule_template_name="Deworming",
        date=ago(10).isoformat(),
    )
    deworming = await row(client, headers, goat, "Deworming")
    assert deworming["status"] == "DONE", deworming
    assert deworming["next_due"] is None
    assert deworming["programme_tier"] == "TRIGGERED"


# ---------------------------------------------------------------------------
# be-animals-G5, be-health-cadence-5, domain-osmanabadi-telangana-8
# ---------------------------------------------------------------------------
async def test_an_adult_with_no_records_is_overdue_only_for_the_core_vaccines(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    doe = await adult(client, headers, "G5-ADULT")
    rows = (await get_schedule(client, headers, doe))["rows"]
    statuses = {item["template_name"]: item["status"] for item in rows}
    assert {name for name, status in statuses.items() if status == "OVERDUE"} == CORE
    assert {name for name, status in statuses.items() if status == "NOT_APPLICABLE"} == (
        NOT_ROUTINE
    )
    tiers = {item["template_name"]: item["programme_tier"] for item in rows}
    assert tiers == {
        "FMD": "CORE",
        "PPR": "CORE",
        "Goat Pox": "CORE",
        ET: "CORE",
        HS: "CONDITIONAL",
        "CCPP": "CONDITIONAL",
        "Anthrax": "CONDITIONAL",
        "Tetanus (TT)": "TRIGGERED",
        "Deworming": "TRIGGERED",
        DRENCH: "TRIGGERED",
        "Black Quarter": "ADVISORY",
        "Johne's Disease": "ADVISORY",
    }


async def test_the_coccidiosis_drench_is_recorded_as_a_treatment(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    goat = await kid(client, headers, "DRENCH-KID", ago(40))
    events = await record_event(
        client,
        headers,
        animal_id=goat,
        type="TREATMENT",
        product_name="Amprolium",
        schedule_template_name=DRENCH,
        date=ago(2).isoformat(),
    )
    async with get_sessionmaker()() as db:
        linked = (
            await db.execute(
                text(
                    "SELECT template.name FROM health_events event JOIN vaccine_templates "
                    "template ON template.id = event.schedule_template_id WHERE event.id = :id"
                ),
                {"id": events[0]["id"]},
            )
        ).scalar_one()
    assert linked == DRENCH
    drench = await row(client, headers, goat, DRENCH)
    assert drench["status"] == "DONE", drench
    # A drench is no vaccine.
    refused = await post_event(
        client,
        headers,
        animal_id=goat,
        type="VACCINE",
        product_name="Amprolium",
        schedule_template_name=DRENCH,
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "Treatment template requires a TREATMENT event"


async def test_a_treatment_with_another_schedule_name_stays_free_text(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    goat = await adult(client, headers, "FREE-TEXT")
    events = await record_event(
        client,
        headers,
        animal_id=goat,
        type="TREATMENT",
        product_name="Oxytetracycline",
        schedule_template_name="Clinic re-check",
        next_due_date=(today() + timedelta(days=5)).isoformat(),
        next_due_authority="Vet's note",
        # medicine-fu-01 (pa-22): the antibiotic's prescription.
        vet_name="Dr Rao",
        prescription_ref="Rx 1",
    )
    async with get_sessionmaker()() as db:
        template_id = (
            await db.execute(
                text("SELECT schedule_template_id FROM health_events WHERE id = :id"),
                {"id": events[0]["id"]},
            )
        ).scalar_one()
    assert template_id is None


async def test_the_drench_stops_applying_after_six_months(client: httpx.AsyncClient) -> None:
    headers = await owner_with_farm(client)
    young = await kid(client, headers, "DRENCH-3M", ago(90))
    grown = await kid(client, headers, "DRENCH-7M", ago(215))
    assert (await row(client, headers, young, DRENCH))["status"] == "NOT_APPLICABLE"
    assert (await row(client, headers, grown, DRENCH))["status"] == "NOT_APPLICABLE"
    for goat in (young, grown):
        assert (await row(client, headers, goat, DRENCH))["programme_tier"] == "TRIGGERED"


async def test_a_lapsed_dose_of_a_programme_not_given_by_age_is_never_overdue(
    client: httpx.AsyncClient,
) -> None:
    """A recorded dose of a conditional, triggered or advisory programme shows
    DONE while it covers the animal and UPCOMING once its date has passed."""
    headers = await owner_with_farm(client)
    doe = await adult(client, headers, "LAPSED")
    await vaccine(client, headers, doe, "Tetanus (TT)", ago(400))
    await vaccine(client, headers, doe, "Anthrax", ago(30))
    tetanus = await row(client, headers, doe, "Tetanus (TT)")
    assert tetanus["status"] == "UPCOMING", tetanus
    assert tetanus["next_due"] == add_months(ago(400), 12).isoformat()
    anthrax = await row(client, headers, doe, "Anthrax")
    assert anthrax["status"] == "DONE", anthrax


async def test_the_schedule_templates_name_each_programmes_event_type(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    response = await client.get("/api/health/schedule-templates", headers=headers)
    assert response.status_code == 200, response.text
    types = {item["name"]: item["event_type"] for item in response.json()["templates"]}
    assert types[DRENCH] == "TREATMENT"
    assert types["Deworming"] == "DEWORMING"
    assert {name for name, kind in types.items() if kind == "VACCINE"} == (
        set(types) - {DRENCH, "Deworming"}
    )
    boosters = {item["name"]: item["booster_round"] for item in response.json()["templates"]}
    # Goat Pox lost its booster (register Q3); FMD and ET keep theirs at 4 weeks.
    assert boosters["Goat Pox"] is False
    assert boosters["FMD"] is True
    assert boosters[ET] is True
    gaps = {item["name"]: item["next_due_short_gap_days"] for item in response.json()["templates"]}
    assert gaps["FMD"] == gaps[ET] == 21
