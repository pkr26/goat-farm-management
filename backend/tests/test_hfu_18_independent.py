"""hfu-18 independent verification: the vet sign-off sheet's Q4 deadline,
the open ration decisions Q11-Q13 and the riders, against the running code.

The implementer's doc tests compare the page with the constants. These
tests go through the APIs and the sweep instead, and aim at what a
constants comparison misses:

* Q4 from the deployment day, the quarantine variant the deadline names
  ("her quarantine day-20 ET + TT, recorded as ET"): a purchased doe served
  on her purchase date, worked through the real 45-day protocol, released,
  confirmed pregnant and given both pre-kidding doses, was listed by the
  first December sweep's ET booster round; since hfu-08 (register Q4) her
  pre-kidding doses are ET doses and complete her course, so it does not.
* Q4's qualifier "whose only ET dose is recent": the neighbours that the
  round must NOT list (a completed course, a lone dose one day too old, and
  since hfu-08 a doe in her quiet period around kidding) and the one on the
  window's first day that it must.
* A deployment on 15 December: the first sweep issues December's ET
  booster round that day, and the sweeps after it (every few minutes)
  never issue a second one.
* The Ca:P table against the recipes API a new farm reads, and the recipe
  each bucket and age is fed, over every age and every day in the bucket.
* Q11's and Q13's ration figures against the live feeding plan: the bucks'
  2.00 kg, the 0.5-2x clamp, the intake percentage moving only weighed
  lines, and the reference weights not read when the plan is made.
* The Q11 and Q12 limestone figures, recomputed by plain arithmetic from
  the book values (not through recipe_minerals).
* Q1's schedule-page dates parsed from the page and run on the schedule.
* Every link in the three changed pages resolves to a heading.

The sweep runs on frozen business dates (freeze_business_date); doses are
recorded through the API or seeded as recorded facts on past dates.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy import text as sql_text

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, Task, WeightRecord
from app.models.enums import Bucket
from app.models.feed_rules import (
    BUCK_BREEDING_SUPPLEMENT_KG,
    BUCKET_DMI_PCT_BW,
    BUCKET_REFERENCE_WEIGHT_KG,
    GOAT_BUCKET_KG_PER_HEAD,
    INGREDIENT_BOOK_VALUES,
    LIMESTONE_INGREDIENT,
    MALE_KIDS_STEP_UP_DAYS,
    MIN_CA_P_MALE_RATION,
    MIN_CA_P_RATION,
    recipe_for_context,
)
from app.models.species import GOAT_PROFILE
from app.seed import FEED_RECIPES
from app.services.cadence import CADENCE_HERD_ROUND_KEYS, RETIRED_HERD_ROUND_KEYS
from app.services.health import (
    OWED_DOSE_SESSION_ROUND_KEY,
    QUARANTINE_CATCH_UP_ROUND_KEY,
    VOID_CATCH_UP_ROUND_KEY,
    YOUNG_STOCK_ROUND_KEYS,
)
from app.services.young_stock import MONTH_NAMES, cohort_window
from app.utils import add_months

from .quarantine_v2_b_helpers import negative_rbpt
from .test_cadence import (
    age_animal_introduction,
    freeze_business_date,
    herd_rounds,
    round_target_ids,
    run_ensure,
    work_quarantine_protocol,
)
from .test_feeding_extended import _orm_animal, get_plan
from .test_hfu_01_independent import (
    ET,
    PRE_KIDDING,
    _adult,
    _bucket_of,
    _decision_sections,
    _event,
    _farm,
    _field,
    _heading_slugs,
    _page,
    _pre_kidding_duties,
    _record_pre_kidding,
    _schedule_status,
    _squash,
    _young_stock_round,
)
from .test_kidding_husbandry import breed, confirm_pregnancy
from .test_young_stock_course import BOOSTER, components_of
from .type_helpers import Headers, json_int, json_object

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"
SIGNOFF = DOCS / "clinical-signoff.md"
CHANGED_PAGES = ("clinical-signoff.md", "domain.md", "README.md")
RECIPES: dict[str, list[tuple[str, float, str]]] = {
    code: lines for code, _name, _description, lines in FEED_RECIPES
}
BUCKET_CODES = frozenset(bucket.value for bucket in Bucket)


# ---------------------------------------------------------------------------
# Page helpers
# ---------------------------------------------------------------------------
def checked_table(name: str) -> list[list[str]]:
    """Body rows of a ``<!-- checked:name -->`` table, cells stripped of
    spaces and backticks."""
    match = re.search(
        rf"<!-- checked:{re.escape(name)} -->(.*?)<!-- /checked:{re.escape(name)} -->",
        _page(),
        re.S,
    )
    assert match is not None, name
    rows = [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("|")]
    return [[cell.strip().strip("`") for cell in row.strip("|").split("|")] for row in rows[2:]]


def summary_row(decision: str) -> list[str]:
    rows = [line for line in _page().splitlines() if line.startswith(f"| [{decision}](#")]
    assert len(rows) == 1, (decision, rows)
    return [cell.strip() for cell in rows[0].strip().strip("|").split("|")]


def section_field(decision: str, name: str) -> str:
    return _field(_decision_sections(_page())[decision], name)


def page_date(day: date) -> str:
    return f"{day.day} {MONTH_NAMES[day.month - 1]} {day.year}"


def parse_page_date(text: str) -> date:
    day, month, year = text.split()
    return date(int(year), MONTH_NAMES.index(month) + 1, int(day))


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
async def batch_doe(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, bought: date
) -> tuple[int, int]:
    """One purchased doe (24 months, 30 kg) through the real quarantine
    protocol and release: (purchase batch id, animal id)."""
    response = await client.post(
        "/api/purchases/new",
        json={
            "date": bought.isoformat(),
            "supplier": "Nizamabad weekly market",
            "count": 1,
            "sex": "F",
            "avg_age_months": 24,
            "avg_weight_kg": 30,
            "create_animals": True,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    batch_id = json_int(json_object(response.json())["id"])
    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    async with get_sessionmaker()() as db:
        (doe,) = (
            await db.execute(select(Animal.id).where(Animal.purchase_batch_id == batch_id))
        ).scalars()
    return batch_id, doe


async def breeding_animal(client: httpx.AsyncClient, headers: Headers, tag: str, sex: str) -> int:
    """An adult in FOUNDATION with a pinned birth date and weight (born
    1 Jun 2023, weighed 1 Jun 2025), so a 2026 service is valid whatever
    day the suite runs on."""
    response = await client.post(
        "/api/animals",
        json={
            "tag_number": tag,
            "sex": sex,
            "source": "PURCHASED",
            # A buck lives in the sire pen: FOUNDATION, the doelings' pen,
            # takes no new male (UI decision 7).
            "current_bucket": "BREEDING" if sex == "M" else "FOUNDATION",
            "date_of_birth": "2023-06-01",
            "historical_import_reason": "hfu-18 fixture",
            "weight_kg": 26.0 if sex == "F" else 32.0,
            "weight_date": "2025-06-01",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return json_int(json_object(response.json())["id"])


async def december_et_booster_round(farm_id: int) -> Task:
    december = await _young_stock_round(farm_id, BOOSTER, ET, "December", 2026)
    assert december is not None, "no December 2026 ET booster round"
    return december


async def pregnant_doe_with_pre_kidding_doses(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, tag: str, buck: int
) -> tuple[int, date]:
    """A doe served 23 Jul 2026 (due 20 Dec 2026) whose two pre-kidding
    ET + TT duties are closed on their due days (10 and 25 Nov)."""
    doe = await breeding_animal(client, headers, tag, "F")
    record = await breed(client, headers, doe, buck, date(2026, 7, 23))
    detail = await confirm_pregnancy(client, headers, json_int(record["id"]))
    kidding = date.fromisoformat(str(detail["expected_kidding_date"]))
    assert kidding == date(2026, 12, 20)
    duties = await _pre_kidding_duties(farm_id, json_int(detail["id"]))
    assert [duty.due_date for duty in duties] == [date(2026, 11, 10), date(2026, 11, 25)]
    for duty in duties:
        event = await _record_pre_kidding(client, headers, doe, duty, duty.due_date)
        assert event["schedule_template_name"] == PRE_KIDDING
    return doe, kidding


async def et_doses(animal_id: int) -> list[tuple[date, str]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthEvent.date, HealthEvent.schedule_template_name)
                .where(
                    HealthEvent.animal_id == animal_id,
                    HealthEvent.type == "VACCINE",
                    HealthEvent.schedule_template_name.in_([ET, PRE_KIDDING]),
                )
                .order_by(HealthEvent.date, HealthEvent.id)
            )
        ).all()
    return [(day, str(name)) for day, name in rows]


# ---------------------------------------------------------------------------
# Q4 (D1): from the deployment day
# ---------------------------------------------------------------------------
async def test_q4_a_released_purchase_whose_only_et_is_her_quarantine_day_20_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deadline's second case. A doe bought on 20 Jul 2026 (served that
    day, the earliest service the app records for a purchase) is worked
    through the real protocol: her day-20 ET + Tetanus duty on 8 Aug is
    recorded as ET. Released on day 45 and confirmed pregnant, due 17 Dec,
    she gets her pre-kidding doses on 7 and 22 Nov.

    hfu-08 re-baseline (register Q4: the pre-kidding dose counts as ET).
    Before, the first December sweep's ET booster round listed her: her
    quarantine dose was her only ET dose and its booster date (5 Sep, 28
    days) is in December's window, so a fourth ET-containing dose came 16
    days before kidding. Now her 7 Nov pre-kidding dose is her course's
    second ET dose, so the round does not list her (her vaccine quiet
    period, from 4 Dec, would leave her out too).

    quarantine-v2 round A, repair 1 re-baseline (S1, S9): protocol v2 gives
    ET + TT dose 1 on day 4 (23 Jul) and its booster on day 25 (13 Aug), both
    recorded as ET, so her ET course is complete in quarantine and the
    December booster round does not list her either way. The Q4 deadline
    cell is decided text and keeps its v1 words."""
    headers, farm_id = await _farm(client, created=date(2026, 6, 1))
    buck = await breeding_animal(client, headers, "H18Q-BUCK", "M")
    bought = date(2026, 7, 20)
    _batch, doe = await batch_doe(client, headers, farm_id, bought)
    assert await _bucket_of(doe) == Bucket.FOUNDATION.value
    # Protocol day N is the purchase date plus N - 1 days (day 1 is arrival).
    day_4, day_25 = bought + timedelta(days=3), bought + timedelta(days=24)
    assert (day_4, day_25) == (date(2026, 7, 23), date(2026, 8, 13))
    assert await et_doses(doe) == [(day_4, ET), (day_25, ET)]

    # quarantine-v2 round B, repair 5 (B3): she is bred only once her day-30
    # brucellosis test is negative.
    await negative_rbpt(farm_id, doe, bought + timedelta(days=29))
    record = await breed(client, headers, doe, buck, bought)
    detail = await confirm_pregnancy(client, headers, json_int(record["id"]))
    kidding = date.fromisoformat(str(detail["expected_kidding_date"]))
    assert kidding == bought + timedelta(days=GOAT_PROFILE.gestation_days)
    duties = await _pre_kidding_duties(farm_id, json_int(detail["id"]))
    assert [duty.due_date for duty in duties] == [date(2026, 11, 7), date(2026, 11, 22)]
    for duty in duties:
        await _record_pre_kidding(client, headers, doe, duty, duty.due_date)
    await age_animal_introduction(farm_id, date(2026, 6, 1))

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    december = await _young_stock_round(farm_id, BOOSTER, ET, "December", 2026)
    assert december is None or doe not in await round_target_ids(december.id)
    doses = await et_doses(doe)
    assert [name for _day, name in doses] == [ET, ET, PRE_KIDDING, PRE_KIDDING]
    assert (kidding - date(2026, 12, 1)).days == 16

    deadline = section_field("Q4", "Deadline")
    assert "her quarantine day-20 ET + TT, recorded as ET" in deadline
    assert deadline.startswith("The day the release is deployed (its first sweep)")


async def test_q4_lists_only_a_lone_recent_et_dose_of_a_doe_out_of_her_quiet_period(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deadline's qualifier, "a doe whose only ET dose is recent", at its
    neighbours. hfu-08 re-baseline (register Q2 and Q4): December 2026's
    window opens on 5 Apr (1 Dec less 240 days; 3 Aug, 120 days, before),
    the pre-kidding doses count as ET doses, and a doe in her vaccine quiet
    period over the round's first week is left out. Does not served:

    * camp dose 1 Nov: listed (the page's example, out of pregnancy);
    * lone dose 8 Mar (booster date 5 Apr, the window's first day; 28 days
      since health-07): listed;
    * lone dose 7 Mar (booster date 4 Apr): not listed, 269 days old;
    * a completed course (1 Oct, 26 Oct): not listed;
    * no ET dose at all: not listed by the booster round.

    Does due on 20 Dec 2026 with both pre-kidding doses recorded (10 and 25
    Nov) and the camp dose or the window-edge dose: not listed. Before
    hfu-08 the round listed them as well (it had no pregnancy rule, and it
    counted only the ET template)."""
    headers, farm_id = await _farm(client, created=date(2026, 6, 1))
    buck = await breeding_animal(client, headers, "H18N-BUCK", "M")
    pregnant = {
        tag: (
            await pregnant_doe_with_pre_kidding_doses(
                client, headers, farm_id, f"H18N-PREG-{tag}", buck
            )
        )[0]
        for tag in ("CAMP", "EDGE-IN")
    }
    open_does = {
        tag: await breeding_animal(client, headers, f"H18N-{tag}", "F")
        for tag in ("CAMP", "EDGE-IN", "EDGE-OUT", "COURSE", "NONE")
    }
    lone_doses = {
        "CAMP": date(2026, 11, 1),
        "EDGE-IN": date(2026, 3, 8),
        "EDGE-OUT": date(2026, 3, 7),
    }
    for tag, day in lone_doses.items():
        await _event(farm_id, open_does[tag], ET, day)
        if tag in pregnant:
            await _event(farm_id, pregnant[tag], ET, day)
    await _event(farm_id, open_does["COURSE"], ET, date(2026, 10, 1))
    await _event(farm_id, open_does["COURSE"], ET, date(2026, 10, 26))
    await age_animal_introduction(farm_id, date(2026, 6, 1))

    window_start, _end = cohort_window(date(2026, 12, 1))
    assert window_start == date(2026, 4, 5)
    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    december = await december_et_booster_round(farm_id)
    listed = set(await round_target_ids(december.id))
    assert {open_does["CAMP"], open_does["EDGE-IN"]} <= listed, listed
    left_out = {open_does[tag] for tag in ("EDGE-OUT", "COURSE", "NONE")}
    assert not (left_out | set(pregnant.values())) & listed, listed
    for doe in pregnant.values():
        assert await _bucket_of(doe) in ("PREGNANCY_EARLY", "PREGNANCY_LATE"), doe

    # Q2's statement of the same window: a lone dose more than 268 days
    # (240 plus the 28-day booster) before a round's 1st is never listed.
    assert (date(2026, 12, 1) - date(2026, 3, 7)).days == 269
    assert (date(2026, 12, 1) - date(2026, 3, 8)).days == 268
    assert "more than 268 days (240 plus 28" in section_field("Q2", "Options")


async def test_q4_a_release_on_15_december_lists_her_that_day_and_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ "From the deployment day": a release landing on 15 Dec 2026 issues
    December's ET booster round on 15 Dec, and it lists a doe whose only ET
    dose is a 1 Nov camp dose. The sweeps after it (every 300 seconds, and
    the next days) issue no second round.

    hfu-08 re-baseline (register Q4): before, the doe listed was a pregnant
    one, due 20 Dec, five days before her kidding. Her pre-kidding doses
    now complete her course and she is in her vaccine quiet period, so the
    round lists only a doe not served with the same camp dose."""
    headers, farm_id = await _farm(client, created=date(2026, 6, 1))
    buck = await breeding_animal(client, headers, "H18D-BUCK", "M")
    doe, kidding = await pregnant_doe_with_pre_kidding_doses(
        client, headers, farm_id, "H18D-DOE", buck
    )
    open_doe = await breeding_animal(client, headers, "H18D-OPEN", "F")
    for animal in (doe, open_doe):
        await _event(farm_id, animal, ET, date(2026, 11, 1))
    await age_animal_introduction(farm_id, date(2026, 6, 1))

    freeze_business_date(monkeypatch, date(2026, 12, 15))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    december = await december_et_booster_round(farm_id)
    assert december.due_date == date(2026, 12, 15)
    assert await round_target_ids(december.id) == [open_doe]
    assert (kidding - december.due_date).days == 5
    for later in (date(2026, 12, 16), date(2026, 12, 31)):
        freeze_business_date(monkeypatch, later)
        await run_ensure(farm_id)
    december_et = [
        task
        for task in await herd_rounds(farm_id, BOOSTER)
        if ET in components_of(task)
        and task.title_args.get("month") == "December"
        and task.title_args.get("year") == 2026
    ]
    assert [task.id for task in december_et] == [december.id]


def test_q4_summary_and_deadline_no_longer_start_in_may_2027() -> None:
    """The old deadline must be gone from both places, and the May and June
    rounds must still follow the deployment day in that order."""
    summary = summary_row("Q4")[1]
    deadline = section_field("Q4", "Deadline")
    for text in (summary, deadline):
        assert not text.startswith("1 May 2027"), text
        deployment = text.index("The day the release is deployed")
        may = text.index("1 May 2027 (ET + HS)")
        june = text.index("1 June 2027")
        assert deployment < may < june, text
    assert "1 May 2027, then 1 Jun 2027" not in _page()


# ---------------------------------------------------------------------------
# Q11-Q13 (D2): the ration decisions against the live code
# ---------------------------------------------------------------------------
async def test_the_ca_p_table_is_what_the_recipes_api_shows_a_new_farm(
    client: httpx.AsyncClient,
) -> None:
    """ "Ca:P is given as the recipes page shows it": the page's figure for
    each seeded recipe is the API's ca_p_ratio (truncated to 0.01), and its
    limestone column is the API's limestone line."""
    headers, _farm_id = await _farm(client, created=date(2026, 6, 1))
    response = await client.get("/api/feeding/recipes", headers=headers)
    assert response.status_code == 200, response.text
    recipes = {str(row["code"]): row for row in response.json()["recipes"]}
    rows = {row[0]: row for row in checked_table("ca-p")}
    assert set(rows) <= set(recipes), set(rows) - set(recipes)
    assert set(rows) == set(RECIPES), set(rows) ^ set(RECIPES)
    for code, (_code, ratio, _floor, limestone, _fed_to) in rows.items():
        api = recipes[code]
        assert f"{api['ca_p_ratio']:.2f}" == ratio, (code, api["ca_p_ratio"], ratio)
        lime = [
            float(line["kg_per_100kg"])
            for line in api["lines"]
            if line["ingredient"] == LIMESTONE_INGREDIENT
        ]
        assert (lime[0] if lime else None) == (None if limestone == "none" else float(limestone))
    # Q11 and Q12 quote the same figures.
    assert f"the recipes page shows {rows['MAINTENANCE_75_25'][1]}" in section_field(
        "Q11", "Current behaviour"
    )
    assert f"the recipes page shows {rows['LACTATING_60_40'][1]}" in section_field(
        "Q12", "Current behaviour"
    )


def fed_recipes() -> dict[str, dict[str, set[tuple[int | None, int, bool]]]]:
    """recipe -> bucket -> every (age, days in bucket, with dam) it is fed,
    over ages 0-800 days (and unknown) and 0-200 days in the bucket, to an
    animal whose placement is its own entry (decision-7-extras: a male over
    90 days moved into MALE_KIDS steps up on the 60:40 first; that case is
    checked on its own below)."""
    reference = date(2027, 1, 1)
    out: dict[str, dict[str, set[tuple[int | None, int, bool]]]] = {}
    ages: list[int | None] = [None, *range(0, 801)]
    for bucket in Bucket:
        for bucket_days in range(0, 201):
            for age in ages:
                born = None if age is None else reference - timedelta(days=age)
                for with_dam in (False, True):
                    # breeding-01: a doe late in pregnancy or nursing in
                    # quarantine is a context of its own.
                    for late_or_nursing in (False, True):
                        recipe = recipe_for_context(
                            bucket.value,
                            born,
                            reference,
                            bucket_days,
                            is_dependent_kid=with_dam,
                            late_pregnant_or_nursing=late_or_nursing,
                            moved_in=False,
                        )
                        out.setdefault(recipe, {}).setdefault(bucket.value, set()).add(
                            (age, bucket_days, with_dam)
                        )
    return out


def test_the_ca_p_tables_fed_to_column_names_every_bucket_and_its_day_bounds() -> None:
    """Every bucket and age the plan can feed a recipe to is named on its
    row, and the stated day bounds are the code's: MALE_KIDS on the 60:40 up
    to day 90 and on the finisher from day 91 (or of unknown age), RESTING
    on the flush from its 10th day in the bucket, QUARANTINE on the 75:25
    from day 3 in the bucket (the stover before)."""
    fed = fed_recipes()
    rows = {row[0]: row[4] for row in checked_table("ca-p")}
    for code, fed_to in rows.items():
        named = set(re.findall(r"\b[A-Z][A-Z_]*[A-Z]\b", fed_to)) & BUCKET_CODES
        assert named == set(fed.get(code, {})), (code, named, set(fed.get(code, {})))

    male_kids = Bucket.MALE_KIDS.value
    lactating_ages = {age for age, _d, _w in fed["LACTATING_60_40"][male_kids]}
    finisher_ages = {age for age, _d, _w in fed["FATTENING_50_50"][male_kids]}
    assert max(age for age in lactating_ages if age is not None) == 90
    assert min(age for age in finisher_ages if age is not None) == 91
    assert None in finisher_ages and None not in lactating_ages
    assert "MALE_KIDS from day 91 (or of unknown age)" in rows["FATTENING_50_50"]
    assert (
        "MALE_KIDS from weaning (day 60, or earlier for an early-weaned kid) to day 90"
        in rows["LACTATING_60_40"]
    )
    # decision-7-extras: a male over 90 days moved in eats the 60:40 for his
    # first MALE_KIDS_STEP_UP_DAYS days, the finisher from the next.
    reference = date(2027, 1, 1)
    for age in (None, 91, 240, 800):
        born = None if age is None else reference - timedelta(days=age)
        for days in range(MALE_KIDS_STEP_UP_DAYS):
            assert recipe_for_context(male_kids, born, reference, days) == "LACTATING_60_40"
        assert (
            recipe_for_context(male_kids, born, reference, MALE_KIDS_STEP_UP_DAYS)
            == "FATTENING_50_50"
        )
    assert (
        f"a male moved in over 90 days old for his first {MALE_KIDS_STEP_UP_DAYS} days there"
        in rows["LACTATING_60_40"]
    )
    assert (
        f"a male moved in over 90 days old from his {MALE_KIDS_STEP_UP_DAYS + 1}th day there"
        in rows["FATTENING_50_50"]
    )

    resting = Bucket.RESTING.value
    assert min(days for _a, days, _w in fed["FLUSH_70_30"][resting]) == 10
    assert max(days for _a, days, _w in fed["MAINTENANCE_75_25"][resting]) == 9
    assert "RESTING from day 10" in rows["FLUSH_70_30"]
    assert "RESTING until day 10" in rows["MAINTENANCE_75_25"]
    quarantine = Bucket.QUARANTINE.value
    assert min(days for _a, days, _w in fed["MAINTENANCE_75_25"][quarantine]) == 3
    # Only a kid with its dam in RECOVERY, or (breeding-01) a kid born in
    # quarantine, gets the creep feed.
    assert set(fed["CREEP"]) == {Bucket.RECOVERY.value, quarantine}
    assert all(with_dam for _a, _d, with_dam in fed["CREEP"][Bucket.RECOVERY.value])
    assert all(with_dam for _a, _d, with_dam in fed["CREEP"][quarantine])


def book_ca_p(lines: list[tuple[str, float]]) -> float:
    """Ca:P of a ration from the book values, by plain arithmetic: each
    line's calcium and phosphorus are its kg x DM% x Ca% (or P%)."""
    calcium = phosphorus = 0.0
    for ingredient, kg in lines:
        book = INGREDIENT_BOOK_VALUES[ingredient]
        dry = kg * float(book.dm_pct) / 100
        calcium += dry * float(book.ca_pct)
        phosphorus += dry * float(book.p_pct)
    return calcium / phosphorus


def swap_maize_for_limestone(code: str, limestone: float) -> list[tuple[str, float]]:
    lines = [(ingredient, kg) for ingredient, kg, _category in RECIPES[code]]
    current = sum(kg for ingredient, kg in lines if ingredient == LIMESTONE_INGREDIENT)
    change = limestone - current
    swapped = [
        (ingredient, kg - change if ingredient == "Crushed maize" else kg)
        for ingredient, kg in lines
        if ingredient != LIMESTONE_INGREDIENT
    ]
    assert any(ingredient == "Crushed maize" for ingredient, _kg in swapped), code
    return [*swapped, (LIMESTONE_INGREDIENT, limestone)]


def two_decimals(value: float) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def test_q11_and_q12_limestone_figures_by_plain_arithmetic() -> None:
    """The options' "X kg of limestone ... brings it to about Y:1", parsed
    from the page and recomputed without recipe_minerals; each X is the
    least 0.1 kg step that reaches its floor, the batch still totals 100 kg,
    and the current figures ("about 1.2:1", "about 1.8:1", the page's 1.21
    and 1.82) are this arithmetic's too."""
    q11 = section_field("Q11", "Options")
    match = re.search(
        r"On book values, (\d+\.\d) kg of limestone per 100 kg as fed, in place of the same "
        r"weight of crushed maize, brings it to about (\d+\.\d\d):1, and (\d+\.\d) kg to about "
        r"(\d+\.\d\d):1",
        q11,
    )
    assert match is not None, q11
    to_does, does_ratio, to_bucks, bucks_ratio = match.groups()
    q12 = section_field("Q12", "Options")
    match12 = re.search(
        r"raising its limestone from (\d+\.\d) to (\d+\.\d) kg per 100 kg as fed, in place of "
        r"crushed maize, brings it to about (\d+\.\d\d):1",
        q12,
    )
    assert match12 is not None, q12
    current, raised, raised_ratio = match12.groups()

    cases = (
        ("MAINTENANCE_75_25", float(to_does), does_ratio, float(MIN_CA_P_RATION)),
        ("MAINTENANCE_75_25", float(to_bucks), bucks_ratio, float(MIN_CA_P_MALE_RATION)),
        ("LACTATING_60_40", float(raised), raised_ratio, float(MIN_CA_P_MALE_RATION)),
    )
    for code, kg, stated, floor in cases:
        lines = swap_maize_for_limestone(code, kg)
        assert sum(quantity for _ingredient, quantity in lines) == pytest.approx(
            sum(quantity for _ingredient, quantity, _c in RECIPES[code])
        )
        ratio = book_ca_p(lines)
        assert two_decimals(ratio) == stated, (code, kg, ratio, stated)
        assert ratio >= floor, (code, kg, ratio)
        assert book_ca_p(swap_maize_for_limestone(code, round(kg - 0.1, 1))) < floor, (code, kg)
    seeded_lactating_lime = sum(
        kg
        for ingredient, kg, _c in RECIPES["LACTATING_60_40"]
        if ingredient == LIMESTONE_INGREDIENT
    )
    assert float(current) == seeded_lactating_lime

    maintenance = book_ca_p([(i, kg) for i, kg, _c in RECIPES["MAINTENANCE_75_25"]])
    lactating = book_ca_p([(i, kg) for i, kg, _c in RECIPES["LACTATING_60_40"]])
    q11_now = section_field("Q11", "Current behaviour")
    q12_now = section_field("Q12", "Current behaviour")
    assert f"about {maintenance:.1f}:1" in q11_now
    assert f"about {lactating:.1f}:1" in q12_now
    truncate = Decimal("0.01")
    for ratio, text in ((maintenance, q11_now), (lactating, q12_now)):
        shown = Decimal(str(ratio)).quantize(truncate, rounding=ROUND_DOWN)
        assert f"the recipes page shows {shown}" in text
    assert float(MIN_CA_P_RATION) <= lactating < float(MIN_CA_P_MALE_RATION)
    assert maintenance < float(MIN_CA_P_RATION)


def plan_line(lines: list[dict[str, Any]], bucket: str, segment: str) -> dict[str, Any]:
    (line,) = [row for row in lines if row["bucket"] == bucket and row["segment"] == segment]
    return line


async def test_q11_the_bucks_ration_is_what_the_live_plan_feeds_them(
    client: httpx.AsyncClient,
) -> None:
    """Q11: "1.50 kg a head unweighed plus the 0.5 kg breeding-season
    supplement of the same ration (2.00 kg)" - the plan's BREEDING buck line
    is the MAINTENANCE_75_25, at those amounts; the does' line is 1.50 kg of
    the same ration without the supplement."""
    headers, farm_id = await _farm(client, created=date(2026, 6, 1))
    async with get_sessionmaker()() as db:
        db.add_all(
            [
                _orm_animal(farm_id, "H18-BUCK", sex="M", bucket="BREEDING", dob_days=900),
                _orm_animal(farm_id, "H18-DOE", sex="F", bucket="BREEDING", dob_days=800),
            ]
        )
        await db.commit()
    lines: list[dict[str, Any]] = (await get_plan(client, headers))["lines"]
    bucks = plan_line(lines, "BREEDING", "MALE")
    does = plan_line(lines, "BREEDING", "FEMALE")
    assert bucks["recipe_code"] == does["recipe_code"] == "MAINTENANCE_75_25"
    match = re.search(
        r"eat it and nothing else: (\d+\.\d\d) kg a head unweighed plus the (\d+(?:\.\d+)?) kg "
        r"breeding-season supplement of the same ration \((\d+\.\d\d) kg\)",
        section_field("Q11", "Current behaviour"),
    )
    assert match is not None
    base, supplement, total = (float(value) for value in match.groups())
    assert (does["basis"], does["kg_per_head"]) == ("flat", pytest.approx(base))
    assert bucks["kg_per_head"] == pytest.approx(total) == base + supplement
    assert bucks["supplement_kg"] == pytest.approx(supplement) == BUCK_BREEDING_SUPPLEMENT_KG
    assert does["supplement_kg"] is None


async def add_weight(farm_id: int, animal_id: int, kg: float, on: date) -> None:
    async with get_sessionmaker()() as db:
        db.add(WeightRecord(farm_id=farm_id, animal_id=animal_id, date=on, weight_kg=kg))
        await db.commit()


async def test_q13_intake_moves_only_weighed_lines_and_reference_weights_are_not_read(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q13's claims on the live plan:

    * a weighed line is its mean weight x the intake as dry matter, clamped
      to 0.5-2x the seeded default (a 100 kg reading gives 3.00 kg of the
      75:25, not 4.99; a 10 kg one 0.75 kg, not 0.50);
    * "the intake percentage sets every weighed pen's ration": raising
      BREEDING's intake moves the weighed line and not the unweighed one;
    * BUCKET_REFERENCE_WEIGHT_KG "is not read when the plan is made": the
      plan is the same with every reference weight changed."""
    headers, farm_id = await _farm(client, created=date(2026, 6, 1))
    async with get_sessionmaker()() as db:
        heavy = _orm_animal(farm_id, "H18-HEAVY", sex="F", bucket="RESTING", dob_days=900)
        light = _orm_animal(farm_id, "H18-LIGHT", sex="F", bucket="PREGNANCY_EARLY", dob_days=900)
        weighed = _orm_animal(farm_id, "H18-W40", sex="M", bucket="BREEDING", dob_days=900)
        unweighed = _orm_animal(farm_id, "H18-UNW", sex="F", bucket="BREEDING", dob_days=800)
        db.add_all([heavy, light, weighed, unweighed])
        await db.commit()
        ids = (heavy.id, light.id, weighed.id)
    on = date(2026, 11, 1)
    await add_weight(farm_id, ids[0], 100.0, on)
    await add_weight(farm_id, ids[1], 10.0, on)
    await add_weight(farm_id, ids[2], 40.0, on)

    q13 = section_field("Q13", "Current behaviour")
    assert "clamped to 0.5–2× the seeded default only to catch an implausible weight" in q13
    before: list[dict[str, Any]] = (await get_plan(client, headers))["lines"]
    resting = next(row for row in before if row["bucket"] == "RESTING")
    early = next(row for row in before if row["bucket"] == "PREGNANCY_EARLY")
    assert resting["basis"] == early["basis"] == "weight"
    # A new RESTING entry is on the 75:25 (the flush starts on its 10th day):
    # 100 kg x 3.0% = 3.00 kg DM / 0.6015 = 4.99 kg, clamped to 2 x 1.50 kg.
    assert resting["recipe_code"] == "MAINTENANCE_75_25"
    assert resting["kg_per_head"] == pytest.approx(2 * GOAT_BUCKET_KG_PER_HEAD["RESTING"])
    assert early["kg_per_head"] == pytest.approx(GOAT_BUCKET_KG_PER_HEAD["PREGNANCY_EARLY"] / 2)
    buck_before = plan_line(before, "BREEDING", "MALE")["kg_per_head"]
    doe_before = plan_line(before, "BREEDING", "FEMALE")["kg_per_head"]
    assert buck_before == pytest.approx(2.0 + BUCK_BREEDING_SUPPLEMENT_KG)

    for bucket in list(BUCKET_REFERENCE_WEIGHT_KG):
        monkeypatch.setitem(BUCKET_REFERENCE_WEIGHT_KG, bucket, 99.0)
    unchanged: list[dict[str, Any]] = (await get_plan(client, headers))["lines"]
    assert [(row["line_id"], row["kg_per_head"]) for row in unchanged] == [
        (row["line_id"], row["kg_per_head"]) for row in before
    ]
    monkeypatch.undo()

    monkeypatch.setitem(BUCKET_DMI_PCT_BW, "BREEDING", 4.0)
    after: list[dict[str, Any]] = (await get_plan(client, headers))["lines"]
    # 40 kg x 4.0% = 1.60 kg DM / 0.6015 = 2.66 -> 2.65 kg, plus the supplement.
    assert plan_line(after, "BREEDING", "MALE")["kg_per_head"] == pytest.approx(
        2.65 + BUCK_BREEDING_SUPPLEMENT_KG
    )
    assert plan_line(after, "BREEDING", "FEMALE")["kg_per_head"] == pytest.approx(doe_before)


def test_q13_reference_weights_are_referenced_nowhere_in_the_app_but_their_definition() -> None:
    """The page says BUCKET_REFERENCE_WEIGHT_KG is not read when the plan is
    made, only the defaults sized from it are."""
    app_root = REPO_ROOT / "backend" / "app"
    uses = [
        f"{path.relative_to(app_root)}:{number}"
        for path in sorted(app_root.rglob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "BUCKET_REFERENCE_WEIGHT_KG" in line
    ]
    assert uses == [
        f"models/feed_rules.py:{number}"
        for number, line in enumerate(
            (app_root / "models" / "feed_rules.py").read_text(encoding="utf-8").splitlines(), 1
        )
        if line.startswith("BUCKET_REFERENCE_WEIGHT_KG")
    ], uses


def test_q13_intake_table_is_sized_as_the_page_says() -> None:
    """Each intake row's default is its reference weight x intake / the
    primary recipe's dry matter, rounded to the 0.05 kg grid; the bullet's
    groups (maintenance 3.0, growers and late pregnancy 3.5, lactation 4.0,
    DELIVERY as late pregnancy) are the code's."""
    rows = checked_table("intake")
    dm = {"MAINTENANCE_75_25": 0.6015, "LACTATING_60_40": 0.6612, "FATTENING_50_50": 0.7010}
    for bucket, intake, weight, recipe, dry_matter, default in rows:
        assert float(intake) == BUCKET_DMI_PCT_BW[bucket]
        assert float(weight) == BUCKET_REFERENCE_WEIGHT_KG[bucket]
        assert float(dry_matter) == pytest.approx(float(weight) * float(intake) / 100)
        sized = round(float(dry_matter) / dm[recipe] / 0.05) * 0.05
        assert float(default) == pytest.approx(sized, abs=1e-9), bucket
        assert float(default) == GOAT_BUCKET_KG_PER_HEAD[bucket]
    assert BUCKET_DMI_PCT_BW["DELIVERY"] == BUCKET_DMI_PCT_BW["PREGNANCY_LATE"] == 3.5
    assert BUCKET_DMI_PCT_BW["RECOVERY"] == 4.0
    assert {BUCKET_DMI_PCT_BW[b] for b in ("BREEDING", "PREGNANCY_EARLY", "RESTING")} == {3.0}
    assert (
        "maintenance 3.0, growers and late pregnancy 3.5, lactation 4.0; DELIVERY takes the "
        "late-pregnancy figure"
    ) in section_field("Q13", "Current behaviour")


def test_q11_to_q13_are_whole_decisions_in_summary_order() -> None:
    """Q11-Q13 come after Q10 and before the known gap in both the summary
    and the sections, each with all five fields, and the two floors' rows in
    the constants table say which decisions use them."""
    text = _page()
    sections = list(_decision_sections(text))
    # breeding-01's Q14, breeding-04's Q15, decision-7-extras' Q16 and
    # signoff-fu-01's Q17 and Q18 follow them, before the known gap.
    assert sections[sections.index("Q10") + 1 : sections.index("Known gap")] == [
        "Q11",
        "Q12",
        "Q13",
        "Q14",
        "Q15",
        "Q16",
        "Q17",
        "Q18",
    ]
    summary = re.findall(r"^\| \[(Q\d+|Known gap)\]\(#", text, re.M)
    assert summary == sections
    for decision in ("Q11", "Q12", "Q13"):
        section = _decision_sections(text)[decision]
        for name in ("Current behaviour", "Options", "Deadline", "Who decides", "Answer"):
            assert _field(section, name), (decision, name)
    constants = {row[0]: row for row in checked_table("constants")}
    assert constants["MIN_CA_P_MALE_RATION"][1:] == [
        str(MIN_CA_P_MALE_RATION),
        "backend/app/models/feed_rules.py",
        "Q11, Q12",
    ]
    assert constants["MIN_CA_P_RATION"][1:] == [
        str(MIN_CA_P_RATION),
        "backend/app/models/feed_rules.py",
        "Q11, Q12",
    ]


# ---------------------------------------------------------------------------
# Riders
# ---------------------------------------------------------------------------
async def test_r1_q1s_schedule_dates_read_from_the_page_are_the_schedules(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R1: each "shows <programme> due on <D> and OVERDUE from <D+1>" on the
    page, run on the schedule page for an animal whose course completed a
    repeat interval before D: DONE on D, OVERDUE on the next day.

    dated-repeats-and-young-stock-guards re-baseline: the page's ET example
    is an adult outside the farm protocol's ET groups (register KNOWN-GAP),
    so the adult is a doe in the resting pen: in FOUNDATION, the young
    females' pen, her next ET would be the protocol's 4-month date."""
    current = section_field("Q1", "Current behaviour")
    found = re.findall(
        r"shows (ET|FMD) due on (\d+ \w+ \d{4}) and OVERDUE from (\d+ \w+ \d{4})", current
    )
    assert {label for label, _due, _overdue in found} == {"ET", "FMD"}, found
    headers, farm_id = await _farm(client, created=date(2025, 6, 1))
    for label, due_text, overdue_text in found:
        due, overdue = parse_page_date(due_text), parse_page_date(overdue_text)
        assert overdue == due + timedelta(days=1)
        template = ET if label == "ET" else "FMD"
        last = add_months(due, -12 if label == "ET" else -6)
        animal = await _adult(client, headers, f"H18-R1-{label}")
        async with get_sessionmaker()() as db:
            await db.execute(
                sql_text("UPDATE animals SET current_bucket = 'RESTING' WHERE id = :id"),
                {"id": animal},
            )
            await db.commit()
        await _event(farm_id, animal, template, last - timedelta(days=25))
        await _event(farm_id, animal, template, last)
        assert await _schedule_status(monkeypatch, animal, template, due) == (due, "DONE")
        assert (await _schedule_status(monkeypatch, animal, template, overdue))[1] == "OVERDUE"


def test_r9_the_gates_table_is_exactly_the_whole_herd_series() -> None:
    """R9: the whole-herd series (the cadence's herd-round keys, less the
    young-stock and catch-up rounds) are the gates table's rows, no more and
    no fewer, and there are some. cadence-jan27 re-baseline: a series the
    cadence no longer issues (RETIRED_HERD_ROUND_KEYS: the January CCPP
    round, kept only for retention) has no row, so the series that do run
    are five."""
    # herd-round-deferrals-and-spacing re-baseline: the owed-dose rounds list
    # only the goats a session found owed (server-owned), like the catch-ups.
    series = (
        CADENCE_HERD_ROUND_KEYS
        - YOUNG_STOCK_ROUND_KEYS
        - {QUARANTINE_CATCH_UP_ROUND_KEY, VOID_CATCH_UP_ROUND_KEY, OWED_DOSE_SESSION_ROUND_KEY}
        - RETIRED_HERD_ROUND_KEYS
    )
    rows = {row[1] for row in checked_table("gates")}
    assert len(series) >= 5, series
    assert series == rows, series ^ rows
    assert not RETIRED_HERD_ROUND_KEYS & rows
    assert QUARANTINE_CATCH_UP_ROUND_KEY in CADENCE_HERD_ROUND_KEYS


def test_every_link_in_the_changed_pages_resolves_to_a_heading() -> None:
    """A link the vet follows from domain.md, the docs index or the sheet
    itself lands on the heading it names (the go-live checklist, Q5, Q11-Q13)."""
    checked = 0
    for name in CHANGED_PAGES:
        page = DOCS / name
        for link in re.findall(r"\]\(([^)\s]+)\)", _page(page)):
            if "://" in link or link.startswith("mailto:"):
                continue
            target, _hash, anchor = link.partition("#")
            resolved = page if target == "" else (page.parent / target).resolve()
            assert resolved.exists(), f"docs/{name}: {link}"
            if anchor and resolved.suffix == ".md":
                assert anchor in _heading_slugs(_page(resolved)), f"docs/{name}: {link}"
                checked += 1
    assert checked >= 20, checked
    readme_row = next(
        line for line in _page(DOCS / "README.md").splitlines() if "[Field workflows]" in line
    )
    assert "(field-workflows.md#going-live-with-health-records)" in readme_row
    q2 = section_field("Q2", "Answer")
    assert "(field-workflows.md#going-live-with-health-records)" in q2


def test_r6_r10_and_r7_wording_on_the_intro_carried_over_and_domain_model() -> None:
    """R6: the intro no longer says a month's rounds come only on its 1st.
    R10: the repair note says a later answer does not reopen what it
    settled. R7: domain.md's HS first-dose age is followed by the 4-month
    round gate. R8: the re-wrapped Goat Pox line is within the page width."""
    intro = _squash(_page().split("\n## ", 1)[0])
    assert "From then on each month's rounds come on its 1st." not in intro
    assert (
        "each month's rounds come on its 1st, or on the first later sweep that month that "
        "finds somebody due"
    ) in intro
    carried = _squash(_page().split("\n## Carried over from the earlier hand-offs\n", 1)[1])
    assert "repair_round_quarantine_targets.py --apply" in carried
    assert "A later answer does not reopen a round the repair settled." in carried
    domain = _page(DOCS / "domain.md")
    # herd-vaccines-01-cadence re-baseline: no round asks for HS (the May
    # round asks ET only); the HS clause says so after its first-dose age.
    assert "HS (first dose 4 months) only on a farm that enables it" in _squash(domain)
    goat_pox = [
        line for line in domain.splitlines() if "the Goat Pox template's booster interval" in line
    ]
    assert goat_pox, "the Goat Pox line is gone"
    assert all(len(line) <= 100 for line in goat_pox), goat_pox


def test_r2_r3_r4_r5_wording() -> None:
    """R2-R5 as the spec words them (the implementer's phrasing checks aside,
    the stale claims must be gone everywhere on the page)."""
    text = _squash(_page())
    assert "No round dose ever comes within half an interval" not in text
    assert "the seed's note" not in text
    assert "applied unchanged to every non-creep line of the bucket, whatever" not in text
    assert (
        "(the BREEDING bucks get it plus their 0.5 kg breeding-season supplement)"
        in section_field("Q10", "Current behaviour")
    )
    assert "the warning then needs its own doeling wording (en and te)" in section_field(
        "Q9", "Options"
    )
    assert "the comment on the seeded HS template" in section_field("Q5", "Current behaviour")
