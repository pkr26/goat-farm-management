"""hfu-01: docs/clinical-signoff.md states the clinical defaults the code applies.

The farm vet and the owner sign the open clinical and ration decisions in that
document. The only list before it, the health-03 hand-off, described herd-round
age gates the code never had: it put the ET + HS round's gate at HS's seeded
first-dose age and gave the CCPP round CCPP's, while round_cohort_for_task gates
a whole-herd round only by its *course* programmes (ET + HS at ET's 4 months,
CCPP and deworming not at all). A vet signing that list would have accepted "no
CCPP for young kids" while the app doses newborns.

These tests keep every value the document states equal to the code: the credit
and course-window constants, the seeded template ages and intervals, each
whole-herd round's age gate, computed by round_cohort_for_task itself on unsaved
Task rows carrying the cadence's own titles, and the pre-kidding duties a
confirmed pregnancy schedules (with the dose count Q4's example rests on). A
change to any of them now fails here until the document (and so the sign-off)
is updated with it.

hfu-11: Q6 named the course-window constants but not what they do to dose
timing, so the vet deciding the timing never saw that a month's booster
round asks for a booster as early as 18 days after the first dose (the
25-day interval less COHORT_LEAD_DAYS) while the schedule page shows the
25-day date, that a first dose comes up to 7 days before its age, or that a
dose due on the 9th waits 23 days for the next month's round. The Q6 tests
compute those worked dates from the code and run them through the sweep.

hfu-18: Q4 was dated from 1 May 2027 although the monthly ET booster round
(young_stock._booster_due, over every round-eligible animal, pregnant does
included) asks a doe whose only ET dose is recent for a booster from the
first sweep after deployment, after her pre-kidding doses; and the page
claimed to hold every open ration decision while the MAINTENANCE_75_25
limestone, the 61-90-day male ration's Ca:P and the intake percentages and
reference weights behind every automatic ration were missing. The Q4,
Q11-Q13, Ca:P and intake tests compare those statements with the code, and
the rider tests the smaller statements the verifiers found wrong.
"""

import importlib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import (
    Animal,
    BucketDefinition,
    HealthEvent,
    Task,
    TaskCategory,
    VaccineTemplate,
)
from app.models.enums import Bucket
from app.models.feed_rules import (
    AMOUNT_CLASS_DELIVERY_GESTATION_DAY,
    BUCK_BREEDING_SUPPLEMENT_KG,
    BUCKET_DMI_PCT_BW,
    BUCKET_PRIMARY_RECIPE,
    BUCKET_REFERENCE_WEIGHT_KG,
    DRY_ROUGHAGE,
    GOAT_BUCKET_KG_PER_HEAD,
    INGREDIENT_BOOK_VALUES,
    LIMESTONE_INGREDIENT,
    MALE_KIDS_STEP_UP_DAYS,
    MIN_CA_P_MALE_RATION,
    MIN_CA_P_RATION,
    MINERAL_MIX_INGREDIENT,
    RECIPE_MIN_CA_P,
    SEEDED_RECIPE_DM_FRACTION,
    IngredientBookValues,
    amount_class_for,
    as_fed_at_equal_dm,
    dm_scaled_as_fed_kg,
    recipe_for_context,
    recipe_minerals,
    seeded_flat_kg,
)
from app.models.helpers import _QUARANTINE_PROTOCOL
from app.models.species import GOAT_PROFILE
from app.seed import FEED_RECIPES, VACCINE_TEMPLATES
from app.services.cadence import (
    _CALENDAR_ROUNDS,
    _PPR_TITLE_KEY,
    _PPR_TITLE_TEMPLATE,
    CADENCE_HERD_ROUND_KEYS,
)
from app.services.health import (
    QUARANTINE_CATCH_UP_ROUND_KEY,
    YOUNG_STOCK_ROUND_KEYS,
    _booster_interval,
    template_names_for_task,
    vaccination_schedule_for_animal,
)
from app.services.health_rounds import PRECREDIT_REPEAT_FRACTION, round_cohort_for_task
from app.services.young_stock import (
    COHORT_LEAD_DAYS,
    MONTH_NAMES,
    YOUNG_STOCK_COURSE_PROGRAMMES,
    cohort_window,
)
from app.utils import add_months

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_target_ids,
    run_ensure,
)
from .test_kidding_husbandry import breeding_tasks, confirmed_pregnancy
from .test_young_stock_course import (
    BOOSTER,
    FIRST_DOSE,
    components_of,
    fmd_booster_round,
    kid_with_lone_fmd_dose,
    make_kid,
    seed_dose,
)
from .type_helpers import json_int

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"
SIGNOFF = DOCS / "clinical-signoff.md"

# The programmes whose seeded first-dose age and booster interval the
# sign-off must state (the course, plus HS, whose round they gate or not).
REQUIRED_TEMPLATES = frozenset(
    {
        "FMD",
        "PPR",
        "Goat Pox",
        "Enterotoxaemia (ET)",
        "Haemorrhagic Septicaemia (HS)",
        "CCPP",
        "Deworming",
    }
)
REQUIRED_CONSTANTS = frozenset(
    {
        "PRECREDIT_REPEAT_FRACTION",
        "COHORT_LEAD_DAYS",
        "COHORT_CATCH_UP_DAYS",
        "VALID_DOSE_EARLY_DAYS",
        "YOUNG_STOCK_COURSE_PROGRAMMES",
        "PREGNANT_OR_LACTATING_DOE_BUCKETS",
        # hfu-18: the two Ca:P floors Q11 and Q12 weigh the rations against.
        "MIN_CA_P_MALE_RATION",
        "MIN_CA_P_RATION",
        # breeding-04: Q15's recheck interval and its gestation-day cap.
        "RECHECK_DEFAULT_DAYS",
        "RECHECK_LATEST_GESTATION_DAY",
        # decision-7-extras: Q16's step-up of a male moved into MALE_KIDS.
        "MALE_KIDS_STEP_UP_DAYS",
    }
)
# hfu-18 added Q11 (MAINTENANCE_75_25 limestone), Q12 (the 61-90-day male
# ration's Ca:P) and Q13 (intake percentages and reference weights).
# breeding-01 added Q14 (does bought in kid: pre-kidding dates, the quarantine
# protocol's doses and ration). breeding-04 added Q15 (the pregnancy recheck
# after a scan that could not tell). decision-7-extras added Q16 (the bought
# males' step-up into Male kids).
DECISIONS = (*(f"Q{number}" for number in range(1, 17)), "Known gap")
DECISION_FIELDS = ("Current behaviour", "Options", "Deadline", "Who decides", "Answer")

# The sign-off item that replaces items 5 and 6 of the health-03 hand-off.
REPLACEMENT = (
    "Herd-round age gates: FMD, PPR and Goat Pox rounds leave out kids under 3 months, "
    "and the ET + HS round leaves out kids under 4 months (ET's age). CCPP and deworming "
    "rounds keep every age, so they still dose newborns. A kid under 4 months on 1 May "
    "gets ET from the kids' rounds but no HS until the next May. Decide whether health-07 "
    "adds HS, and CCPP with a minimum age, to the course."
)
# What the stale hand-off claimed, in its own words and in the triage's.
STALE_CLAIMS = (
    r"gated at 6 months",
    r"CCPP at 3\b",
    r"6 months for ET\s*\+\s*HS",
    r"3 months for FMD, PPR, Goat Pox and CCPP",
    r"left out of ET\s*\+\s*HS to avoid a double ET dose",
)


def signoff_text() -> str:
    assert SIGNOFF.is_file(), f"{SIGNOFF.relative_to(REPO_ROOT)} is missing"
    return SIGNOFF.read_text(encoding="utf-8")


def squash(text: str) -> str:
    """Whitespace-normalized text without blockquote markers: Markdown may
    wrap a sentence anywhere, including inside a quotation."""
    lines = (re.sub(r"^\s*>\s?", "", line) for line in text.splitlines())
    return " ".join(" ".join(lines).split())


def checked_rows(name: str) -> list[list[str]]:
    """Body rows of the table inside ``<!-- checked:name -->`` markers.

    Cells are stripped of surrounding spaces and backticks; the header row
    and the separator row are dropped.
    """
    text = signoff_text()
    match = re.search(
        rf"<!-- checked:{re.escape(name)} -->(.*?)<!-- /checked:{re.escape(name)} -->",
        text,
        re.DOTALL,
    )
    assert match is not None, f"the {name!r} table is missing its <!-- checked --> markers"
    table = [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("|")]
    assert len(table) > 2, f"the {name!r} table has no rows"
    rows: list[list[str]] = []
    for line in table[2:]:
        assert not re.fullmatch(r"\|[\s:|-]+\|", line), line
        rows.append([cell.strip().strip("`").strip() for cell in line.strip("|").split("|")])
    return rows


def optional_number(cell: str) -> float | None:
    return None if cell.casefold() == "none" else float(cell)


def module_for(path: str) -> str:
    """``backend/app/services/x.py`` -> ``app.services.x``."""
    assert path.startswith("backend/app/") and path.endswith(".py"), path
    return path.removeprefix("backend/").removesuffix(".py").replace("/", ".")


def test_signoff_is_linked_from_the_docs_index_and_the_domain_model() -> None:
    for page in ("README.md", "domain.md"):
        text = (DOCS / page).read_text(encoding="utf-8")
        assert "](clinical-signoff.md" in text, f"docs/{page} does not link the sign-off"


def test_stated_constants_equal_the_code() -> None:
    rows = checked_rows("constants")
    stated = {row[0] for row in rows}
    assert stated >= REQUIRED_CONSTANTS, REQUIRED_CONSTANTS - stated
    for name, value, path, *_rest in rows:
        source = (REPO_ROOT / path).read_text(encoding="utf-8")
        assert re.search(rf"^{re.escape(name)}\b[^=\n]*=", source, re.MULTILINE), (
            f"{name} is not defined in {path}"
        )
        actual = getattr(importlib.import_module(module_for(path)), name)
        if isinstance(actual, tuple):
            assert tuple(item.strip() for item in value.split(",")) == actual, name
        elif isinstance(actual, frozenset):
            assert frozenset(item.strip() for item in value.split(",")) == actual, name
        elif isinstance(actual, Decimal):
            assert Decimal(value) == actual, f"{name}: doc {value}, code {actual}"
        else:
            assert isinstance(actual, int | float), name
            assert float(value) == float(actual), f"{name}: doc {value}, code {actual}"


async def test_stated_template_values_equal_the_seeded_templates() -> None:
    rows = checked_rows("templates")
    stated = {row[0]: row[1:] for row in rows}
    assert stated.keys() >= REQUIRED_TEMPLATES, REQUIRED_TEMPLATES - stated.keys()
    seeded = {
        name: (age, booster, repeat) for name, age, booster, repeat, _note in VACCINE_TEMPLATES
    }
    async with get_sessionmaker()() as db:
        stored = {
            row.name: (row.first_dose_age_months, row.booster_weeks, row.repeat_months)
            for row in (
                await db.execute(
                    select(
                        VaccineTemplate.name,
                        VaccineTemplate.first_dose_age_months,
                        VaccineTemplate.booster_weeks,
                        VaccineTemplate.repeat_months,
                    )
                )
            ).all()
        }
    for name, (age_cell, weeks_cell, days_cell, repeat_cell, window_cell) in stated.items():
        age, weeks, repeat = seeded[name]
        assert stored[name] == (age, weeks, repeat), f"{name}: the database differs from seed.py"
        assert optional_number(age_cell) == age, f"{name} first-dose age"
        assert optional_number(weeks_cell) == weeks, f"{name} booster weeks"
        booster_days = _booster_interval(float(weeks)).days if weeks else None
        assert optional_number(days_cell) == booster_days, f"{name} booster days"
        assert optional_number(repeat_cell) == repeat, f"{name} repeat months"
        # precredit_recent_coverage: add_months(day, -(repeat * fraction)),
        # whose month arithmetic truncates a fraction of a month.
        window = int(float(repeat) * PRECREDIT_REPEAT_FRACTION) if repeat else None
        assert optional_number(window_cell) == window, f"{name} credit window"


def herd_round_tasks() -> dict[str, Task]:
    """One unsaved whole-herd round per series, titled exactly as the cadence titles it."""
    tasks: dict[str, Task] = {}
    for month, category, title_key, template in _CALENDAR_ROUNDS:
        tasks.setdefault(
            title_key,
            Task(
                farm_id=1,
                title=template.format(month="January", year=2027),
                category=category.value,
                title_key=title_key,
                title_args={"month": "January", "year": 2027},
                due_date=date(2027, month, 1),
            ),
        )
    tasks[_PPR_TITLE_KEY] = Task(
        farm_id=1,
        title=_PPR_TITLE_TEMPLATE.format(year=2027),
        category=TaskCategory.VACCINE.value,
        title_key=_PPR_TITLE_KEY,
        title_args={"year": 2027},
        due_date=date(2027, 1, 1),
    )
    return tasks


async def test_stated_herd_round_gates_equal_round_cohort_for_task() -> None:
    rows = {row[1]: row for row in checked_rows("gates")}
    tasks = herd_round_tasks()
    # Every seasonal and annual series the cadence issues has a row (the
    # young-stock course's rounds and a released batch's catch-up round are
    # not age-gated this way). hfu-18: the check used to be
    # set(tasks) <= CADENCE_HERD_ROUND_KEYS - YOUNG_STOCK_ROUND_KEYS, true by
    # construction, so a new whole-herd series could join the cadence
    # without a row on the page.
    whole_herd_series = (
        CADENCE_HERD_ROUND_KEYS - YOUNG_STOCK_ROUND_KEYS - {QUARANTINE_CATCH_UP_ROUND_KEY}
    )
    assert whole_herd_series <= rows.keys(), whole_herd_series - rows.keys()
    assert rows.keys() == tasks.keys(), rows.keys() ^ tasks.keys()
    # The two gates the stale hand-off misstated must stay on the page.
    assert {"et_hs_premonsoon_round", "ccpp_round"} <= rows.keys()
    async with get_sessionmaker()() as db:
        for title_key, task in tasks.items():
            _round, _key, programmes, gate, leaves_to_course = rows[title_key]
            cohort = await round_cohort_for_task(db, task)
            assert cohort.young_stock is None, title_key
            assert tuple(item.strip() for item in programmes.split(",")) == cohort.components, (
                title_key
            )
            assert optional_number(gate) == cohort.min_age_months, (
                f"{title_key}: doc gate {gate}, code {cohort.min_age_months}"
            )
            assert leaves_to_course in ("yes", "no"), title_key
            assert (leaves_to_course == "yes") == bool(cohort.course_programmes), title_key


COUNT_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def decision_section(text: str, decision: str) -> str:
    """The squashed body of ``### <decision>. ...`` up to the next heading."""
    match = re.search(rf"^### {re.escape(decision)}\.(.*?)(?=^#{{2,3}} |\Z)", text, re.M | re.S)
    assert match is not None, f"no '### {decision}' section"
    return squash(match.group(1))


async def test_stated_pre_kidding_duties_equal_a_confirmed_pregnancy(
    client: httpx.AsyncClient,
) -> None:
    """Q4 weighs the ET-containing doses given around kidding, so the page
    must state every pre-kidding duty a confirmed pregnancy really schedules:
    its title, its offset from the expected kidding date and the template it
    is recorded against (never the ET template the rounds credit)."""
    rows = checked_rows("pre-kidding")
    stated = {key: (duty, int(days), template) for duty, key, days, template in rows}
    assert len(stated) == len(rows), "a pre-kidding title key is listed twice"

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe, _buck, detail = await confirmed_pregnancy(client, headers, tag="SIGNOFF", bred_days_ago=40)
    tag = str(doe["tag_number"])
    kidding = date.fromisoformat(str(detail["expected_kidding_date"]))
    actual: dict[str, tuple[str, int, str]] = {}
    for task in await breeding_tasks(farm_id, json_int(detail["id"])):
        if task.category != TaskCategory.VACCINE.value:
            continue
        assert task.title_key is not None, task.title
        templates = template_names_for_task(task.title, task.category)
        assert len(templates) == 1, (task.title, templates)
        actual[task.title_key] = (
            task.title.removesuffix(f": {tag}"),
            (kidding - task.due_date).days,
            templates[0],
        )
    assert stated == actual

    # Q4's prose names each duty's offset, and its worked example counts the
    # pre-kidding doses, the May round's ET and the June ET booster.
    q4 = decision_section(signoff_text(), "Q4")
    for _duty, days, _template in actual.values():
        assert re.search(rf"\b{days} days before\b", q4), f"Q4 does not state the {days}-day duty"
    duties = re.findall(r"\b(\w+) pre-kidding duties\b", q4)
    assert duties, "Q4 does not say how many pre-kidding duties a pregnancy gets"
    for word in duties:
        assert COUNT_WORDS.get(word.lower()) == len(actual), f"Q4: {word} pre-kidding duties"
    counts = re.findall(r"\b(\w+) ET-containing doses\b", q4)
    assert counts, "Q4 does not count the ET-containing doses"
    for word in counts:
        assert COUNT_WORDS.get(word.lower()) == len(actual) + 2, f"Q4: {word} ET-containing doses"


def test_the_stale_hand_off_items_are_replaced() -> None:
    text = signoff_text()
    assert REPLACEMENT in squash(text)
    for claim in STALE_CLAIMS:
        assert re.search(claim, squash(text), re.IGNORECASE) is None, claim


def test_every_decision_states_its_behaviour_options_deadline_and_owner() -> None:
    text = signoff_text()
    sections = re.split(r"^### ", text, flags=re.MULTILINE)[1:]
    by_id = {section.split(".", 1)[0].split("\n", 1)[0].strip(): section for section in sections}
    for decision in DECISIONS:
        assert decision in by_id, f"no '### {decision}' section"
        for field in DECISION_FIELDS:
            assert re.search(rf"\*\*{field}\.?\*\*", by_id[decision]), f"{decision}: no {field}"


def test_code_references_resolve() -> None:
    """Every "`symbol` in `backend/…py`" the document cites exists in that file."""
    text = squash(signoff_text())
    references = re.findall(r"`(\w+)` in `(backend/[\w/]+\.py)`", text)
    assert len(references) >= 10, references
    for symbol, path in references:
        source = (REPO_ROOT / path).read_text(encoding="utf-8")
        assert re.search(rf"^\s*(?:async def |def |class )?{re.escape(symbol)}\b", source, re.M), (
            f"{symbol} not found in {path}"
        )
    for path in set(re.findall(r"`(backend/[\w/]+\.py)`", text)):
        assert (REPO_ROOT / path).is_file(), path


def summary_cells(text: str, decision: str) -> list[str]:
    """The summary table's cells for ``decision``: name, first round, who, answer."""
    rows = [line for line in text.splitlines() if line.startswith(f"| [{decision}](#")]
    assert len(rows) == 1, f"{len(rows)} summary rows for {decision}"
    return [cell.strip() for cell in rows[0].strip().strip("|").split("|")]


DEPLOYMENT_DAY = "The day the release is deployed"


async def test_the_first_sweep_after_a_deployment_issues_the_months_rounds_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's deadline note, and the Q2, Q3, Q4 and Q6 deadlines built on it.

    The cadence sweep runs every cadence_materialization_interval_seconds,
    and its first visit after a deployment issues the current month's kids'
    rounds at once, due that day, with the cohort window counted from the
    month's 1st (cadence._ensure_young_stock_rounds); on a farm with no PPR
    round yet it issues the annual PPR round too. A release landing on
    15 December 2026 therefore puts December's Goat Pox booster round, and
    the PPR round, on the board on 15 December, not on the next 1st: the
    vet answers Q2, Q3, Q4 and Q6 before the release goes out. Before
    verification round 2 the page moved those deadlines to "the 1st of the
    month after it is deployed". hfu-18: Q4 was still dated 1 May 2027,
    although the same monthly ET booster round asks a pregnant doe with one
    recent ET dose for a booster after her pre-kidding doses.
    """
    text = signoff_text()
    intro = squash(text.split("\n## ", 1)[0])
    interval = Settings.model_fields["cadence_materialization_interval_seconds"].default
    assert f"runs every {interval} seconds by default" in intro
    assert "the `cadence_materialization_interval_seconds` setting" in intro
    assert "on the deployment day itself" in intro
    assert "the 1st of the month after it is deployed" not in intro
    assert '"the day the release is deployed" (Q2, Q3, Q4 and Q6)' in intro
    for decision in ("Q2", "Q3", "Q4", "Q6"):
        assert summary_cells(text, decision)[1].startswith(DEPLOYMENT_DAY), decision
        deadline = re.search(
            r"\*\*Deadline\.\*\* (.*?) \*\*Who decides\.\*\*", decision_section(text, decision)
        )
        assert deadline is not None, decision
        assert deadline.group(1).startswith(DEPLOYMENT_DAY), decision
    assert "annual PPR round" in summary_cells(text, "Q1")[1]

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2026, 12, 1))
    # Lone Goat Pox doses: booster dates 8 and 9 December, either side of
    # December's window end (the 1st plus COHORT_LEAD_DAYS).
    lone = {
        on: json_int((await make_animal(client, headers, f"DEPLOY-{on:%d%b}"))["id"])
        for on in (date(2026, 11, 13), date(2026, 11, 14))
    }
    async with get_sessionmaker()() as db:
        goat_pox = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == "Goat Pox"))
        ).scalar_one()
        for on, animal_id in lone.items():
            db.add(
                HealthEvent(
                    farm_id=farm_id,
                    animal_id=animal_id,
                    date=on,
                    type="VACCINE",
                    disease_target=goat_pox.name,
                    schedule_template_name=goat_pox.name,
                    schedule_template_id=goat_pox.id,
                )
            )
        await db.commit()
    await age_animal_introduction(farm_id, date(2026, 12, 1))
    deployed = freeze_business_date(monkeypatch, date(2026, 12, 15))
    await run_ensure(farm_id)

    boosters = [
        task for task in await herd_rounds(farm_id, BOOSTER) if components_of(task) == ["Goat Pox"]
    ]
    assert [(task.due_date, task.title_args["month"]) for task in boosters] == [
        (deployed, "December")
    ]
    assert await round_target_ids(boosters[0].id) == [lone[date(2026, 11, 13)]]
    ppr_rounds = await herd_rounds(farm_id, _PPR_TITLE_KEY)
    assert [task.due_date for task in ppr_rounds] == [deployed]
    assert await round_target_ids(ppr_rounds[0].id) == sorted(lone.values())


# ---------------------------------------------------------------------------
# hfu-11: Q6 states what the course windows do to dose timing
# ---------------------------------------------------------------------------
# December 2026's kids' rounds, the month Q6's worked dates are set in.
Q6_ANCHOR = date(2026, 12, 1)
Q6_OPTIONS = ("i", "ii", "iii", "iv")


def day_month(day: date) -> str:
    """``13 November``: the page's date style (month names in English)."""
    return f"{day.day} {MONTH_NAMES[day.month - 1]}"


ORDINAL_SUFFIXES = {1: "st", 2: "nd", 3: "rd"}


def ordinal(number: int) -> str:
    """``8th``, ``1st``: the page's day-of-month style."""
    if 10 <= number % 100 <= 20:
        return f"{number}th"
    return f"{number}{ORDINAL_SUFFIXES.get(number % 10, 'th')}"


@dataclass(frozen=True)
class CourseWindowCase:
    """Q6's worked dates, every one derived from the code and the seed."""

    booster_days: int  # the seeded 3.5 weeks through _booster_interval
    lead_days: int  # COHORT_LEAD_DAYS
    earliest_booster_days: int  # the 1st less a first dose whose booster ends the window
    first_dose: date  # that first dose
    booster_date: date  # its booster date: the window's last day, the schedule's booster due
    vet_dose: date  # a dose listed on the 1st by a vet's date on the window's last day
    first_dose_age_months: int
    born: date  # a kid reaching the first-dose age on the window's last day
    late_due: date  # the day after the window
    next_anchor: date  # the next month's 1st, when late_due is first asked
    late_days: int
    lead_zero_late_days: int  # option (ii): a booster date on the 2nd waits to the next 1st
    lead_zero_first_ask_days: int  # option (ii): first_dose to the round that then asks


def course_window_case() -> CourseWindowCase:
    seeded = {name: (age, weeks) for name, age, weeks, _repeat, _note in VACCINE_TEMPLATES}
    age, weeks = seeded["FMD"]
    assert age is not None and weeks is not None
    booster_days = _booster_interval(float(weeks)).days
    # Q6 states one booster interval for every boosted course programme.
    assert {
        _booster_interval(float(boosted)).days
        for name in YOUNG_STOCK_COURSE_PROGRAMMES
        if (boosted := seeded[name][1])
    } == {booster_days}
    _window_start, window_end = cohort_window(Q6_ANCHOR)
    assert window_end == Q6_ANCHOR + timedelta(days=COHORT_LEAD_DAYS)
    first_dose = window_end - timedelta(days=booster_days)
    next_anchor = add_months(Q6_ANCHOR, 1)
    late_due = window_end + timedelta(days=1)
    case = CourseWindowCase(
        booster_days=booster_days,
        lead_days=COHORT_LEAD_DAYS,
        earliest_booster_days=(Q6_ANCHOR - first_dose).days,
        first_dose=first_dose,
        booster_date=window_end,
        vet_dose=Q6_ANCHOR - timedelta(days=COHORT_LEAD_DAYS),
        first_dose_age_months=int(age),
        born=add_months(window_end, -int(age)),
        late_due=late_due,
        next_anchor=next_anchor,
        late_days=(next_anchor - late_due).days,
        lead_zero_late_days=(next_anchor - (Q6_ANCHOR + timedelta(days=1))).days,
        lead_zero_first_ask_days=(next_anchor - first_dose).days,
    )
    # The spec's arithmetic: the 25-day interval less the 7-day lead.
    assert case.earliest_booster_days == booster_days - COHORT_LEAD_DAYS
    assert add_months(case.born, case.first_dose_age_months) == window_end
    return case


def q6_fields() -> dict[str, str]:
    """Q6's five fields, squashed, keyed by field name."""
    q6 = decision_section(signoff_text(), "Q6")
    fields: dict[str, str] = {}
    for name, following in zip(DECISION_FIELDS, (*DECISION_FIELDS[1:], None), strict=True):
        end = rf"\*\*{following}\.\*\*" if following else r"\Z"
        match = re.search(rf"\*\*{name}\.\*\*(.*?){end}", q6)
        assert match is not None, f"Q6: no {name} field"
        fields[name] = match.group(1).strip()
    return fields


def q6_labelled_options() -> dict[str, str]:
    """Q6's options labelled (i) to (iv), each bullet squashed, in page order."""
    match = re.search(
        r"^### Q6\..*?\*\*Options\.\*\*(.*?)\*\*Deadline\.\*\*", signoff_text(), re.M | re.S
    )
    assert match is not None, "Q6: no Options field"
    options: dict[str, str] = {}
    for bullet in re.split(r"^- ", match.group(1), flags=re.M)[1:]:
        labelled = re.fullmatch(r"\((i|ii|iii|iv)\) (.*)", squash(bullet))
        if labelled is not None:
            assert labelled.group(1) not in options, f"Q6: option ({labelled.group(1)}) twice"
            options[labelled.group(1)] = labelled.group(2)
    return options


def test_q6_states_what_the_course_windows_do_to_dose_timing() -> None:
    """hfu-11. Q6 named COHORT_LEAD_DAYS, COHORT_CATCH_UP_DAYS and
    VALID_DOSE_EARLY_DAYS but not their consequences, so the vet deciding
    dose timing never saw them: (a) a first FMD dose on 13 Nov has its
    booster date on 8 Dec, inside December's window, so the 1 Dec booster
    round asks for it 18 days after the first dose while the schedule page
    shows 8 Dec; the lead also applies to a vet's date; (b) a kid reaching
    3 months on 8 Dec is in the 1 Dec first-dose round, 7 days early; (c) a
    dose due on the 9th waits 23 days for the next month's 1st. The summary
    row and Q6 state them with these dates, the options (i) to (iv) and a
    deadline at the first booster round after the page reaches the vet."""
    case = course_window_case()
    gap, lead = case.earliest_booster_days, case.lead_days
    weeks_late = round(case.late_days / 7)
    anchor = day_month(Q6_ANCHOR)
    month = MONTH_NAMES[Q6_ANCHOR.month - 1]

    summary = summary_cells(signoff_text(), "Q6")[0]
    for phrase in (
        f"a booster as early as {gap} days after the first dose",
        f"first doses up to {lead} days early",
        f"doses due after the {ordinal(case.booster_date.day)} up to about {weeks_late} weeks late",
    ):
        assert phrase in summary, f"Q6 summary row lacks {phrase!r}"

    fields = q6_fields()
    current = fields["Current behaviour"]
    for phrase in (
        f"`COHORT_LEAD_DAYS` in `backend/app/services/young_stock.py` ({lead})",
        f"animals due up to the {ordinal(case.booster_date.day)}",
        f"as early as {gap} days after the first dose: the {case.booster_days}-day booster "
        f"interval less the {lead}-day lead",
        f"A first FMD dose on {day_month(case.first_dose)} {case.first_dose.year} has its "
        f"booster date on {day_month(case.booster_date)}, the last day of {month}'s window",
        f"the {anchor} booster round asks for it on {anchor}, {gap} days after the first dose",
        f"shows the booster due on {day_month(case.booster_date)}",
        f"a dose on {day_month(case.vet_dose)} with the vet's date of "
        f"{day_month(case.booster_date)} is listed on {anchor}, "
        f"{(case.booster_date - Q6_ANCHOR).days} days before the vet's date and "
        f"{(Q6_ANCHOR - case.vet_dose).days} days after the dose",
        f"A first dose comes up to {lead} days before the first-dose age",
        f"A kid reaching {case.first_dose_age_months} months on "
        f"{day_month(case.booster_date)} (born {day_month(case.born)} {case.born.year}) "
        f"is in the {anchor} first-dose round",
        f"up to about {weeks_late} weeks late: one due on {day_month(case.late_due)} is first "
        f"asked on {day_month(case.next_anchor)} {case.next_anchor.year}, "
        f"{case.late_days} days late",
    ):
        assert phrase in current, f"Q6 Current behaviour lacks {phrase!r}"

    options = q6_labelled_options()
    assert tuple(options) == Q6_OPTIONS, tuple(options)
    assert options["i"].startswith(f"Keep the {lead}-day lead"), options["i"]
    lead_zero = options["ii"]
    assert lead_zero.startswith("Boosters use lead 0"), lead_zero
    for phrase in (
        f"at least {case.booster_days} days",
        f"up to about {case.lead_zero_late_days} days late: a booster date of "
        f"{day_month(Q6_ANCHOR + timedelta(days=1))} is asked on "
        f"{day_month(case.next_anchor)} {case.next_anchor.year}",
        f"the {day_month(case.first_dose)} dose is boosted from "
        f"{day_month(case.next_anchor)}, {case.lead_zero_first_ask_days} days after it",
    ):
        assert phrase in lead_zero, f"Q6 option (ii) lacks {phrase!r}"
    assert options["iii"].startswith("A second, mid-month booster round"), options["iii"]
    assert options["iv"].startswith("A minimum booster gap in days that the vet sets"), options[
        "iv"
    ]

    assert fields["Deadline"].startswith(DEPLOYMENT_DAY), fields["Deadline"]
    # The booster lead matters from the first booster round the vet can still change.
    assert (
        "the first monthly booster round after this page reaches the vet" in (fields["Deadline"])
    ), fields["Deadline"]
    assert fields["Who decides"] == "The farm vet.", fields["Who decides"]
    assert fields["Answer"].startswith("Open."), fields["Answer"]
    assert "hfu-08" in fields["Answer"], fields["Answer"]


async def test_q6_worked_dates_are_what_the_sweep_and_the_schedule_page_do(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q6's worked dates through the real cadence sweep on 1 December 2026
    and 1 January 2027, and the schedule page.

    December's FMD booster round lists the kid first dosed on 13 Nov
    (booster date 8 Dec) on 1 Dec, 18 days after that dose, while its
    schedule page shows the booster due on 8 Dec; it also lists the dose of
    24 Nov carrying the vet's date of 8 Dec, 7 days after it. A dose a day
    later (booster 9 Dec) is first asked by January's round, 23 days late.
    December's 3-month round lists the kid reaching 3 months on 8 Dec, 7
    days early, and January's the one reaching it on 9 Dec. A second FMD dose
    given on 1 Dec completes the course: the schedule moves to the 6-month
    repeat."""
    case = course_window_case()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, Q6_ANCHOR)
    # Kids old enough that each recorded dose below is a valid course dose.
    primed_born = add_months(Q6_ANCHOR, -(case.first_dose_age_months + 1))
    early = await kid_with_lone_fmd_dose(
        client, headers, "Q6-EARLY", born=primed_born, dosed=case.first_dose, vet_next_due=None
    )
    next_day = case.first_dose + timedelta(days=1)
    assert next_day + timedelta(days=case.booster_days) == case.late_due
    late = await kid_with_lone_fmd_dose(
        client, headers, "Q6-LATE", born=primed_born, dosed=next_day, vet_next_due=None
    )
    vet = await kid_with_lone_fmd_dose(
        client,
        headers,
        "Q6-VET",
        born=primed_born,
        dosed=case.vet_dose,
        vet_next_due=case.booster_date,
    )
    at_age = json_int((await make_kid(client, headers, "Q6-AT-AGE", sex="M", born=case.born))["id"])
    day_after = case.born + timedelta(days=1)
    after = json_int((await make_kid(client, headers, "Q6-AFTER", sex="M", born=day_after))["id"])
    await age_animal_introduction(farm_id, Q6_ANCHOR)

    def first_dose_round(tasks: list[Task], month: str) -> Task:
        (round_,) = [
            task
            for task in tasks
            if components_of(task) == ["FMD", "PPR", "Goat Pox"]
            and task.title_args.get("month") == month
        ]
        return round_

    async def fmd_schedule(animal_id: int) -> tuple[date, date]:
        """(booster due, next due) of FMD on the animal's schedule page."""
        async with get_sessionmaker()() as db:
            animal = await db.get(Animal, animal_id)
            assert animal is not None
            (row,) = [
                row
                for row in await vaccination_schedule_for_animal(db, animal)
                if row["template"].name == "FMD"
            ]
        booster_due: date = row["booster_due"]
        next_due: date = row["next_due"]
        return booster_due, next_due

    freeze_business_date(monkeypatch, Q6_ANCHOR)
    await run_ensure(farm_id)
    december = await fmd_booster_round(farm_id, MONTH_NAMES[Q6_ANCHOR.month - 1], Q6_ANCHOR.year)
    assert december is not None and december.due_date == Q6_ANCHOR
    assert await round_target_ids(december.id) == sorted([early, vet])
    assert (december.due_date - case.first_dose).days == case.earliest_booster_days
    assert (december.due_date - case.vet_dose).days == case.lead_days
    assert await fmd_schedule(early) == (case.booster_date, case.booster_date)
    # Given on the round's day, 18 days after the first dose, that dose is the
    # booster: the course is complete and the schedule moves to the repeat.
    await seed_dose(farm_id, early, "FMD", Q6_ANCHOR)
    fmd_repeat_months = {name: repeat for name, _a, _b, repeat, _n in VACCINE_TEMPLATES}["FMD"]
    assert fmd_repeat_months is not None
    assert await fmd_schedule(early) == (
        case.booster_date,
        add_months(Q6_ANCHOR, fmd_repeat_months),
    )
    december_first = first_dose_round(
        await herd_rounds(farm_id, FIRST_DOSE), MONTH_NAMES[Q6_ANCHOR.month - 1]
    )
    assert december_first.due_date == Q6_ANCHOR
    assert await round_target_ids(december_first.id) == [at_age]
    reaches_age = add_months(case.born, case.first_dose_age_months)
    assert (reaches_age - december_first.due_date).days == case.lead_days

    freeze_business_date(monkeypatch, case.next_anchor)
    await run_ensure(farm_id)
    next_month = MONTH_NAMES[case.next_anchor.month - 1]
    january = await fmd_booster_round(farm_id, next_month, case.next_anchor.year)
    assert january is not None and january.due_date == case.next_anchor
    # The 13 Nov and 24 Nov kids stay with December's open round.
    assert await round_target_ids(january.id) == [late]
    assert (january.due_date - case.late_due).days == case.late_days
    january_first = first_dose_round(await herd_rounds(farm_id, FIRST_DOSE), next_month)
    assert await round_target_ids(january_first.id) == [after]
    assert (january_first.due_date - (reaches_age + timedelta(days=1))).days == case.late_days


# ---------------------------------------------------------------------------
# hfu-18: Q4's deadline, the ration decisions Q11-Q13 and the riders
# ---------------------------------------------------------------------------
ET = "Enterotoxaemia (ET)"
BUCKET_CODES = frozenset(bucket.value for bucket in Bucket)
RECIPE_LINES: dict[str, list[tuple[str, Decimal]]] = {
    code: [(ingredient, Decimal(str(kg))) for ingredient, kg, _category in lines]
    for code, _name, _description, lines in FEED_RECIPES
}
NUMBER_WORDS = {number: word for word, number in COUNT_WORDS.items()}
# Q4's booster example: a doe due to kid on 20 December 2026 whose only ET
# dose is a camp dose on 1 November, and December 2026's ET booster round.
Q4_KIDDING = date(2026, 12, 20)
Q4_ET_DOSE = date(2026, 11, 1)
Q4_ROUND = date(2026, 12, 1)
Q4_DEADLINE = (
    "The day the release is deployed (its first sweep): the monthly ET booster round lists a "
    "doe whose only ET dose is recent (a camp dose, or her quarantine day-20 ET + TT, "
    "recorded as ET) even after her pre-kidding doses; 1 May 2027 (ET + HS), then "
    "1 June 2027"
)
GO_LIVE_LINK = "(field-workflows.md#going-live-with-health-records)"


def decision_fields(decision: str) -> dict[str, str]:
    """A decision's five fields, squashed, keyed by field name."""
    section = decision_section(signoff_text(), decision)
    fields: dict[str, str] = {}
    for name, following in zip(DECISION_FIELDS, (*DECISION_FIELDS[1:], None), strict=True):
        end = rf"\*\*{following}\.\*\*" if following else r"\Z"
        match = re.search(rf"\*\*{name}\.\*\*(.*?){end}", section)
        assert match is not None, f"{decision}: no {name} field"
        fields[name] = match.group(1).strip()
    return fields


def test_q4_is_due_from_the_deployment_day_and_states_the_booster_rounds_example() -> None:
    """hfu-18 D1 (review r1 #4, r3 #19). Q4 was dated 1 May 2027 (the ET +
    HS round), then 1 June 2027. But _booster_due lists every round-eligible
    animal with exactly one valid ET-template dose whose booster date is in
    the month's window, pregnant does included (round_eligibility_clause has
    no pregnancy rule), and the pre-kidding doses are another template. So
    from the first sweep after deployment the monthly ET booster round asks
    a doe whose only ET dose is recent for a booster after her pre-kidding
    doses: ET on 1 Nov, pre-kidding on 10 and 25 Nov, the 1 Dec 2026 round
    lists her, four ET-containing doses in 30 days, 19 days before kidding.
    Every date below is derived from the code (the end-to-end run is in
    test_hfu_01_independent.py)."""
    text = signoff_text()
    assert summary_cells(text, "Q4")[1] == Q4_DEADLINE
    fields = decision_fields("Q4")
    assert fields["Deadline"].startswith(Q4_DEADLINE), fields["Deadline"]

    # "her quarantine day-20 ET + TT, recorded as ET"
    day_20 = [
        template_names_for_task(title, category.value)
        for offset, category, _key, title in _QUARANTINE_PROTOCOL
        if offset == 20 and category == TaskCategory.VACCINE
    ]
    assert day_20 == [(ET,)], day_20

    # The pre-kidding offsets are the checked table's (compared with a
    # confirmed pregnancy above); the booster date is ET's seeded interval.
    offsets = sorted((int(row[2]) for row in checked_rows("pre-kidding")), reverse=True)
    pre_kidding = [Q4_KIDDING - timedelta(days=days) for days in offsets]
    weeks = {name: weeks for name, _age, weeks, _repeat, _note in VACCINE_TEMPLATES}[ET]
    assert weeks is not None
    booster = Q4_ET_DOSE + _booster_interval(float(weeks))
    window_start, window_end = cohort_window(Q4_ROUND)
    assert window_start <= booster <= window_end, booster
    assert all(Q4_ET_DOSE < day < Q4_ROUND for day in pre_kidding), pre_kidding
    assert len({day.month for day in pre_kidding}) == 1
    doses = 1 + len(pre_kidding) + 1

    current = fields["Current behaviour"]
    for phrase in (
        "`_booster_due` in `backend/app/services/young_stock.py`",
        "`round_eligibility_clause` in `backend/app/services/health_rounds.py` has no "
        "pregnancy rule",
        f"a doe due to kid on {day_month(Q4_KIDDING)} {Q4_KIDDING.year} whose only ET dose "
        f"is a camp dose on {day_month(Q4_ET_DOSE)}",
        "gets her pre-kidding doses on "
        + " and ".join(str(day.day) for day in pre_kidding[:-1])
        + f" and {day_month(pre_kidding[-1])}",
        f"the {day_month(Q4_ROUND)} {Q4_ROUND.year} ET booster round lists her",
        f"{NUMBER_WORDS[doses]} ET-containing doses in {(Q4_ROUND - Q4_ET_DOSE).days} days",
        f"the last {(Q4_KIDDING - Q4_ROUND).days} days before kidding",
    ):
        assert phrase in current, f"Q4 Current behaviour lacks {phrase!r}"


def test_the_intro_counts_the_checked_tables() -> None:
    """hfu-18 added the Ca:P and intake tables; the intro's count follows."""
    text = signoff_text()
    names = re.findall(r"<!-- checked:([\w-]+) -->", text)
    assert len(names) == len(set(names)), names
    assert {"ca-p", "intake"} <= set(names)
    intro = squash(text.split("\n## ", 1)[0])
    match = re.search(r"The values in the (\w+) checked tables", intro)
    assert match is not None, intro
    assert COUNT_WORDS[match.group(1)] == len(names), (match.group(1), names)


def buckets_fed_each_recipe() -> dict[str, frozenset[str]]:
    """Every bucket recipe_for_context feeds each recipe to, over the days in
    the bucket, a male kid's age either side of day 90, an unknown age, a
    kid still with its dam and (breeding-01) a doe late in pregnancy or
    nursing in quarantine."""
    reference = date(2027, 1, 1)
    fed: dict[str, set[str]] = {}
    ages = (None, GOAT_PROFILE.weaning_days + 1, 90, 91, 400)
    for bucket in Bucket:
        for bucket_days in range(0, 40):
            for age_days in ages:
                born = None if age_days is None else reference - timedelta(days=age_days)
                for dependent in (False, True):
                    for late_or_nursing in (False, True):
                        recipe = recipe_for_context(
                            bucket.value,
                            born,
                            reference,
                            bucket_days,
                            is_dependent_kid=dependent,
                            late_pregnant_or_nursing=late_or_nursing,
                        )
                        fed.setdefault(recipe, set()).add(bucket.value)
    return {recipe: frozenset(buckets) for recipe, buckets in fed.items()}


def named_buckets(text: str) -> list[str]:
    """The bucket codes ``text`` names, in order."""
    return [word for word in re.findall(r"\b[A-Z][A-Z_]*[A-Z]\b", text) if word in BUCKET_CODES]


def ca_p(lines: list[tuple[str, Decimal]]) -> Decimal:
    minerals = recipe_minerals(lines)
    assert minerals is not None
    return minerals.ca_p_ratio


def page_ca_p(ratio: Decimal) -> str:
    """Ca:P as the recipes page shows it: two decimals, never rounded up."""
    return str(ratio.quantize(Decimal("0.01"), rounding=ROUND_DOWN))


def about_ca_p(ratio: Decimal) -> str:
    """Ca:P as the page's prose rounds it: two decimals, half up."""
    return str(ratio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def limestone_kg(code: str) -> Decimal:
    return sum(
        (kg for ingredient, kg in RECIPE_LINES[code] if ingredient == LIMESTONE_INGREDIENT),
        Decimal(0),
    )


def with_limestone(code: str, kg: Decimal) -> Decimal:
    """Book-value Ca:P of a seeded recipe carrying ``kg`` of limestone per
    100 kg as fed, the change taken from its crushed maize."""
    change = kg - limestone_kg(code)
    lines = [
        (ingredient, quantity - change if ingredient == "Crushed maize" else quantity)
        for ingredient, quantity in RECIPE_LINES[code]
        if ingredient != LIMESTONE_INGREDIENT
    ]
    return ca_p([*lines, (LIMESTONE_INGREDIENT, kg)])


def least_limestone(code: str, floor: Decimal) -> Decimal:
    """The least limestone, in 0.1 kg steps per 100 kg as fed, for ``floor``."""
    kg = Decimal(0)
    while with_limestone(code, kg) < floor:
        kg += Decimal("0.1")
        assert kg <= 5, code
    return kg


def test_stated_ca_p_values_equal_the_seeded_recipes() -> None:
    """hfu-18 (Q11, Q12). Every seeded recipe's book-value Ca:P as the
    recipes page shows it, its floor in RECIPE_MIN_CA_P, its limestone and
    the buckets the plan feeds it to."""
    rows = checked_rows("ca-p")
    stated = {row[0]: row[1:] for row in rows}
    assert len(stated) == len(rows), "a recipe is listed twice"
    assert stated.keys() == RECIPE_LINES.keys(), stated.keys() ^ RECIPE_LINES.keys()
    fed = buckets_fed_each_recipe()
    for code, (ratio, floor, limestone, fed_to) in stated.items():
        assert ratio == page_ca_p(ca_p(RECIPE_LINES[code])), code
        assert (None if floor == "none" else Decimal(floor)) == RECIPE_MIN_CA_P.get(code), code
        expected_limestone = limestone_kg(code) or None
        assert (None if limestone == "none" else Decimal(limestone)) == expected_limestone, code
        assert frozenset(named_buckets(fed_to)) == fed[code], (code, fed_to)


def test_q11_states_the_maintenance_rations_ca_p_and_who_eats_it_bucks_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """hfu-18 D2. MAINTENANCE_75_25 has no limestone and no floor (Ca:P
    about 1.2:1), and it is the BREEDING ration: the bucks, intact males,
    eat it every day with their supplement, and QUARANTINE (from day 3),
    PREGNANCY_EARLY and RESTING (before the flush) are fed it too."""
    code = "MAINTENANCE_75_25"
    assert code not in RECIPE_MIN_CA_P
    assert limestone_kg(code) == 0
    fields = decision_fields("Q11")
    current = fields["Current behaviour"]
    ratio = ca_p(RECIPE_LINES[code])
    assert f"about {ratio.quantize(Decimal('0.1'))}:1" in current, current
    assert f"the recipes page shows {page_ca_p(ratio)}" in current, current
    # "about 2.3:1 with a high-calcium Ca 32 / P 6 mix" (the feed_rules comment).
    mix = INGREDIENT_BOOK_VALUES[MINERAL_MIX_INGREDIENT]
    monkeypatch.setitem(
        INGREDIENT_BOOK_VALUES,
        MINERAL_MIX_INGREDIENT,
        IngredientBookValues(mix.dm_pct, Decimal("32"), Decimal("6"), mix.cp_pct),
    )
    high_calcium = ca_p(RECIPE_LINES[code]).quantize(Decimal("0.1"))
    monkeypatch.undo()
    assert f"about {high_calcium}:1 with a high-calcium Ca 32 / P 6 mix" in current, current
    assert "`RECIPE_MIN_CA_P` in `backend/app/models/feed_rules.py`" in current
    assert f"{MIN_CA_P_MALE_RATION}:1 for the male finisher" in current
    assert f"{MIN_CA_P_RATION}:1 for the rest" in current
    # The buckets, the bucks first.
    named = named_buckets(current)
    assert named[0] == Bucket.BREEDING.value, named
    assert set(named) >= buckets_fed_each_recipe()[code], named
    breeding_kg = Decimal(str(GOAT_BUCKET_KG_PER_HEAD[Bucket.BREEDING.value]))
    supplement = Decimal(str(BUCK_BREEDING_SUPPLEMENT_KG))
    assert (
        f"BREEDING: the bucks, intact males that live there for their whole working life, "
        f"eat it and nothing else: {breeding_kg:.2f} kg a head unweighed plus the "
        f"{BUCK_BREEDING_SUPPLEMENT_KG:g} kg breeding-season supplement of the same ration "
        f"({breeding_kg + supplement:.2f} kg)"
    ) in current, current

    options = fields["Options"]
    to_does = least_limestone(code, MIN_CA_P_RATION)
    to_bucks = least_limestone(code, MIN_CA_P_MALE_RATION)
    assert (
        f"{to_does} kg of limestone per 100 kg as fed, in place of the same weight of crushed "
        f"maize, brings it to about {about_ca_p(with_limestone(code, to_does))}:1, and "
        f"{to_bucks} kg to about {about_ca_p(with_limestone(code, to_bucks))}:1"
    ) in options, options
    for phrase in (
        f"at least {MIN_CA_P_RATION}:1",
        f"{MIN_CA_P_MALE_RATION}:1 because the bucks eat it",
        "Give the bucks their own ration",
        "Keep it",
    ):
        assert phrase in options, f"Q11 Options lack {phrase!r}"


def test_q12_states_the_male_grower_rations_ca_p_against_the_male_floor() -> None:
    """hfu-18 D2. Intact male kids eat LACTATING_60_40 from weaning to day
    90, about 1.8:1, above its 1.5 floor but below the 2.0:1 the code asks of
    a ration fed to intact males (only the finisher, at 2.2:1, is held to
    it). decision-7-extras: the scan starts at the weaning day itself (the
    rule is age <= 90, so an early-weaned kid too), and a male over 90 days
    moved into MALE_KIDS eats it for his first MALE_KIDS_STEP_UP_DAYS days."""
    code = "LACTATING_60_40"
    reference = date(2027, 1, 1)
    male_kids = Bucket.MALE_KIDS.value
    weaning = GOAT_PROFILE.weaning_days
    on_lactating = [
        age
        for age in range(weaning, 200)
        if recipe_for_context(male_kids, reference - timedelta(days=age), reference, 30) == code
    ]
    last = max(on_lactating)
    assert on_lactating == list(range(weaning, last + 1)), on_lactating
    finisher = recipe_for_context(male_kids, reference - timedelta(days=last + 1), reference, 30)
    assert RECIPE_MIN_CA_P[finisher] == MIN_CA_P_MALE_RATION
    ratio = ca_p(RECIPE_LINES[code])
    assert MIN_CA_P_RATION <= ratio < MIN_CA_P_MALE_RATION
    assert RECIPE_MIN_CA_P[code] == MIN_CA_P_RATION
    finisher_ratio = ca_p(RECIPE_LINES[finisher]).quantize(Decimal("0.1"))
    # A stepped-up male: 8 months old, moved in, on 60:40 for his first days.
    bought = add_months(reference, -8)
    for days_in_pen in range(MALE_KIDS_STEP_UP_DAYS):
        assert recipe_for_context(male_kids, bought, reference, days_in_pen) == code
    assert recipe_for_context(male_kids, bought, reference, MALE_KIDS_STEP_UP_DAYS) == finisher

    name = re.sub(r"^\[[^\]]+\]\([^)]*\)\s*", "", summary_cells(signoff_text(), "Q12")[0])
    from_weaning = f"from weaning (day {weaning}, or earlier for an early-weaned kid) to day {last}"
    assert name.startswith(f"Male kids {from_weaning}"), name
    assert f"a moved-in male's first {MALE_KIDS_STEP_UP_DAYS} days" in name, name
    fields = decision_fields("Q12")
    current = fields["Current behaviour"]
    for phrase in (
        from_weaning,
        f"{finisher} from day {last + 1}",
        f"also eats it for his first {MALE_KIDS_STEP_UP_DAYS} days there (Q16)",
        f"the finisher is {finisher_ratio}:1 (floor {MIN_CA_P_MALE_RATION}:1)",
        "FOUNDATION (released females)",
        f"about {ratio.quantize(Decimal('0.1'))}:1 (the recipes page shows {page_ca_p(ratio)})",
        f"its own floor of {MIN_CA_P_RATION}:1",
        f"the {MIN_CA_P_MALE_RATION}:1 the code asks of a ration fed to intact males",
        "`MIN_CA_P_MALE_RATION` in `backend/app/models/feed_rules.py`",
    ):
        assert phrase in current, f"Q12 Current behaviour lacks {phrase!r}"
    assert set(named_buckets(current)) >= buckets_fed_each_recipe()[code], current

    assert "males among them" not in current, current
    rows = {row[0]: row[4] for row in checked_rows("ca-p")}
    assert f"MALE_KIDS {from_weaning}" in rows[code], rows[code]

    options = fields["Options"]
    raised = least_limestone(code, MIN_CA_P_MALE_RATION)
    assert (
        f"raising its limestone from {limestone_kg(code)} to {raised} kg per 100 kg as fed, in "
        f"place of crushed maize, brings it to about {about_ca_p(with_limestone(code, raised))}:1"
    ) in options, options
    assert f"before the finisher's {finisher_ratio}:1 (floor {MIN_CA_P_MALE_RATION}:1)" in options


def _concentrate_share(code: str) -> Decimal:
    """kg of concentrate per kg of a seeded recipe as fed."""
    (lines,) = [lines for recipe, _name, _description, lines in FEED_RECIPES if recipe == code]
    total = sum((Decimal(str(kg)) for _ingredient, kg, _category in lines), Decimal(0))
    concentrate = sum(
        (Decimal(str(kg)) for _ingredient, kg, category in lines if category == "CONCENTRATE"),
        Decimal(0),
    )
    return concentrate / total


def _concentrate_kg(weight_kg: int, bucket: str, recipe: str) -> str:
    """kg of concentrate a head from the dry matter (weight x the bucket's
    intake / the recipe's dry matter, before the plan's 0.05 kg grid)."""
    dry_matter = Decimal(weight_kg) * Decimal(str(BUCKET_DMI_PCT_BW[bucket])) / 100
    as_fed = dry_matter / SEEDED_RECIPE_DM_FRACTION[recipe]
    return str((as_fed * _concentrate_share(recipe)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def test_q16_states_the_bought_males_step_up_and_its_questions() -> None:
    """decision-7-extras (UI decision 7). A male over 90 days old moved into
    MALE_KIDS eats LACTATING_60_40 for MALE_KIDS_STEP_UP_DAYS days, then the
    finisher. The page's concentrate figures for a 25 kg male are the code's
    intake and dry-matter tables over the seeded recipes."""
    reference = date(2027, 1, 1)
    bought = add_months(reference, -8)
    male_kids = Bucket.MALE_KIDS.value
    assert MALE_KIDS_STEP_UP_DAYS == 14
    assert recipe_for_context(male_kids, bought, reference, 13) == "LACTATING_60_40"
    assert recipe_for_context(male_kids, bought, reference, 14) == "FATTENING_50_50"
    assert recipe_for_context(male_kids, bought, reference, 0, moved_in=False) == (
        "FATTENING_50_50"
    )
    quarantine = _concentrate_kg(25, Bucket.QUARANTINE.value, "MAINTENANCE_75_25")
    step_up = _concentrate_kg(25, male_kids, "LACTATING_60_40")
    finisher = _concentrate_kg(25, male_kids, "FATTENING_50_50")
    foundation = _concentrate_kg(25, Bucket.FOUNDATION.value, "LACTATING_60_40")
    assert (quarantine, step_up, finisher, foundation) == ("0.31", "0.53", "0.62", "0.53")

    fields = decision_fields("Q16")
    current = fields["Current behaviour"]
    for phrase in (
        "`MALE_KIDS_STEP_UP_DAYS` and `male_kids_step_up` in `backend/app/models/feed_rules.py`",
        "`quarantine_release_bucket` in `backend/app/models/helpers.py`",
        f"eats LACTATING_60_40 for his first {MALE_KIDS_STEP_UP_DAYS} days there",
        f"about {quarantine} kg a head (the quarantine 75:25 at "
        f"{BUCKET_DMI_PCT_BW[Bucket.QUARANTINE.value]}% dry-matter intake)",
        f"about {step_up} kg (60:40 at {BUCKET_DMI_PCT_BW[male_kids]}%) on release day",
        f"about {finisher} kg (50:50 at {BUCKET_DMI_PCT_BW[male_kids]}%) on his "
        f"{MALE_KIDS_STEP_UP_DAYS + 1}th day",
        "segment STEP_UP",
        "is on the finisher from his first day",
        "Weigh each male at release",
    ):
        assert phrase in current, f"Q16 Current behaviour lacks {phrase!r}"
    options = fields["Options"]
    for phrase in (
        f"(a) Is {MALE_KIDS_STEP_UP_DAYS} days right",
        "Gradual ration step-ups, held until the ET course is complete",
        "(b) A male kept for breeding eats the finisher, with ammonium chloride",
        f"(c) A female released to Foundation goes from 75:25 at 3.0% to 60:40 at 3.5% "
        f"overnight, about {quarantine} to {foundation} kg of concentrate for a 25 kg doe",
    ):
        assert phrase in options, f"Q16 Options lack {phrase!r}"
    assert fields["Deadline"].startswith("The next male batch's release")
    assert "the next female batch's release" in fields["Deadline"]
    assert fields["Who decides"].startswith("The farm vet, with a nutritionist")
    assert fields["Answer"].startswith("Open")
    cells = summary_cells(signoff_text(), "Q16")
    assert cells[2:] == ["Vet, nutritionist", "Open"], cells


async def test_stated_intake_values_equal_the_code() -> None:
    """hfu-18 D2 (Q13). BUCKET_DMI_PCT_BW and BUCKET_REFERENCE_WEIGHT_KG
    ("Values await nutritionist sign-off") set every automatic feed amount:
    a weighed line's dry matter is its mean weight x the intake %, and an
    unweighed line's seeded default is the reference weight x the intake %
    as fed of the bucket's primary recipe. The table states both, and the
    default each gives (the seeded bucket definitions hold it)."""
    rows = checked_rows("intake")
    stated = {row[0]: row[1:] for row in rows}
    assert len(stated) == len(rows), "a bucket is listed twice"
    assert stated.keys() == BUCKET_DMI_PCT_BW.keys() == BUCKET_REFERENCE_WEIGHT_KG.keys()
    async with get_sessionmaker()() as db:
        defined: dict[str, float] = {
            row.code: row.daily_kg_per_head
            for row in (
                await db.execute(select(BucketDefinition.code, BucketDefinition.daily_kg_per_head))
            ).all()
        }
    for bucket, (dmi, weight, recipe, dry_matter, default) in stated.items():
        assert Decimal(dmi) == Decimal(str(BUCKET_DMI_PCT_BW[bucket])), bucket
        assert Decimal(weight) == Decimal(str(BUCKET_REFERENCE_WEIGHT_KG[bucket])), bucket
        assert recipe == BUCKET_PRIMARY_RECIPE[bucket], bucket
        assert Decimal(dry_matter) == Decimal(weight) * Decimal(dmi) / 100, bucket
        assert float(default) == GOAT_BUCKET_KG_PER_HEAD[bucket] == defined[bucket], bucket
        sized = dm_scaled_as_fed_kg(
            float(weight), float(dmi), SEEDED_RECIPE_DM_FRACTION[recipe], float(default)
        )
        assert sized == float(default), (bucket, sized)

    fields = decision_fields("Q13")
    for phrase in (
        "`BUCKET_DMI_PCT_BW` in `backend/app/models/feed_rules.py`",
        "`BUCKET_REFERENCE_WEIGHT_KG` in `backend/app/models/feed_rules.py`",
        "`dm_scaled_as_fed_kg` in `backend/app/models/feed_rules.py`",
        "clamped to 0.5–2× the seeded default",
    ):
        assert phrase in fields["Current behaviour"], f"Q13 lacks {phrase!r}"


def test_q11_to_q13_are_open_ration_decisions_on_the_summary_table() -> None:
    """hfu-18 D2: domain.md says the open clinical and ration decisions are
    all on this page; the three the code marks as awaiting sign-off now are."""
    text = signoff_text()
    expected = {
        "Q11": ("No date: the daily ration", "Vet", "The farm vet"),
        "Q12": ("No date: the daily ration", "Vet", "The farm vet"),
        "Q13": ("No date: every automatic ration", "Nutritionist", "A nutritionist"),
    }
    for decision, (first_affected, who, decides) in expected.items():
        cells = summary_cells(text, decision)
        assert len(cells) == 4, cells
        assert cells[1:] == [first_affected, who, "Open"], cells
        fields = decision_fields(decision)
        assert fields["Deadline"].startswith("None on the calendar"), fields["Deadline"]
        assert fields["Who decides"].startswith(decides), fields["Who decides"]
        assert fields["Answer"].startswith("Open."), fields["Answer"]
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    assert (
        "The open clinical and ration decisions, with the current defaults and their deadlines, "
        "are listed in [Clinical sign-off](clinical-signoff.md)."
    ) in domain


def test_q1_states_the_schedule_pages_overdue_day_and_what_keeping_the_window_means() -> None:
    """hfu-18 R1, R2. The schedule page shows DONE while next_due is today
    or later (vaccination_schedule_for_animal), so a repeat due on 2 Nov 2026
    is OVERDUE from 3 Nov, not 2 Nov. And keeping the half-interval window
    does not keep every round dose half an interval from the last one: a
    lone first dose is boosted on its booster date, and a vet's date ends
    the credit on that date."""
    fields = decision_fields("Q1")
    current = fields["Current behaviour"]
    repeats = {name: repeat for name, _age, _weeks, repeat, _note in VACCINE_TEMPLATES}
    for template, label, dose in (
        (ET, "ET", date(2025, 11, 2)),
        ("FMD", "FMD", date(2026, 12, 29)),
    ):
        repeat = repeats[template]
        assert repeat is not None
        due = add_months(dose, int(repeat))
        overdue = due + timedelta(days=1)
        phrase = (
            f"{label} due on {day_month(due)} {due.year} and OVERDUE from "
            f"{day_month(overdue)} {overdue.year}"
        )
        assert phrase in current, f"Q1 lacks {phrase!r}"
        assert f"OVERDUE from {day_month(due)} {due.year}" not in current
    assert "OVERDUE from 3 November 2026" in current
    keep = fields["Options"]
    assert (
        "No round repeats a completed course or a yearly or 6-monthly repeat within half an "
        "interval of it (a lone first dose is still boosted on its date, and a vet-set date "
        "still applies)"
    ) in keep, keep
    assert "No round dose ever comes within half an interval" not in keep


def test_riders_q5_q9_q10_state_what_the_code_does() -> None:
    """hfu-18 R3, R4, R5. Q10: a fixed ration reaches the BREEDING buck line
    with the supplement on top (feeding_plan_with_rations). Q9: adding
    FEMALE_KIDS to the caution set would show the doeling pen the shared
    warning about pregnant or nursing does. Q5: the maternal-antibody reason
    is a code comment on the seeded HS template, not its note."""
    q10 = decision_fields("Q10")["Current behaviour"]
    assert (
        f"(the BREEDING bucks get it plus their {BUCK_BREEDING_SUPPLEMENT_KG:g} kg "
        "breeding-season supplement)"
    ) in q10, q10

    en = (REPO_ROOT / "frontend" / "src" / "lib" / "i18n" / "en.ts").read_text(encoding="utf-8")
    assert "can hold pregnant or nursing does" in en
    q9 = decision_fields("Q9")["Options"]
    assert "the warning then needs its own doeling wording (en and te)" in q9, q9

    # The seed's comments, one line: a comment may wrap anywhere.
    seed = " ".join(
        (REPO_ROOT / "backend" / "app" / "seed.py")
        .read_text(encoding="utf-8")
        .replace("#", " ")
        .split()
    )
    hs_note = {name: note for name, _age, _weeks, _repeat, note in VACCINE_TEMPLATES}[
        "Haemorrhagic Septicaemia (HS)"
    ]
    assert "maternal antibody" not in hs_note.lower()
    assert "maternal antibody interference makes earlier priming unreliable" in seed
    q5 = decision_fields("Q5")["Current behaviour"]
    assert "the comment on the seeded HS template" in q5, q5
    assert "the seed's note" not in q5


def test_the_intro_and_carried_over_state_when_rounds_come_and_what_the_repair_settles() -> None:
    """hfu-18 R6, R10. A month's young-stock round can come on a later sweep
    that month (the first that finds somebody due). The hfu-05 repair
    settles each pre-fix round with the code's rules on the day it runs:
    Q1's credit window (precredit_round_coverage) and the Q5 / Q6 age gates.
    Its coverage, exclusions and completions are permanent, so a later answer
    does not reopen what it settled."""
    text = signoff_text()
    intro = squash(text.split("\n## ", 1)[0])
    assert (
        "From then on each month's rounds come on its 1st, or on the first later sweep that "
        "month that finds somebody due."
    ) in intro
    script = (REPO_ROOT / "backend" / "scripts" / "repair_round_quarantine_targets.py").read_text(
        encoding="utf-8"
    )
    assert "precredit_round_coverage" in script and "AGE_GATE_REASON" in script
    carried = squash(text.split("\n## Carried over from the earlier hand-offs\n", 1)[1])
    for phrase in (
        "`backend/scripts/repair_round_quarantine_targets.py --apply`",
        # health-fu-05: the note also names the since-due credit and the title pass.
        "The repair settles each pre-fix round with the rules the code holds on the day it "
        "runs: Q1's credit window, credit_open_rounds' rule for each dose given on or after a "
        "round's due date, and the Q5 and Q6 age gates; open rounds also get the fixed code's "
        "title.",
        "A later answer does not reopen a round the repair settled",
    ):
        assert phrase in carried, f"Carried over lacks {phrase!r}"


def test_the_go_live_checklist_is_linked_from_q2_and_the_docs_index() -> None:
    """hfu-18 R11. Q2's third option is go-live backdating, which the
    checklist in field-workflows.md walks through."""
    workflows = (DOCS / "field-workflows.md").read_text(encoding="utf-8")
    assert re.search(r"^## Going live with health records$", workflows, re.M)
    q2 = decision_fields("Q2")["Answer"]
    assert f"[go-live checklist]{GO_LIVE_LINK}" in q2, q2
    index = (DOCS / "README.md").read_text(encoding="utf-8")
    (row,) = [line for line in index.splitlines() if line.startswith("| [Field workflows](")]
    assert GO_LIVE_LINK in row, row


def test_the_domain_models_core_vaccines_state_the_et_hs_rounds_age_gate() -> None:
    """hfu-18 R7. domain.md's 'HS (first dose 6 months)' read as if no kid
    under 6 months got HS, while the May ET + HS round lists kids from ET's
    4 months (the checked gates table)."""
    gate = {row[1]: row[3] for row in checked_rows("gates")}["et_hs_premonsoon_round"]
    hs_age = {name: age for name, age, _weeks, _repeat, _note in VACCINE_TEMPLATES}[
        "Haemorrhagic Septicaemia (HS)"
    ]
    assert hs_age is not None and float(gate) < hs_age
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    assert (
        f"HS (first dose {hs_age:g} months) (the May ET + HS round lists kids from {gate} months; "
        "see [Clinical sign-off](clinical-signoff.md#q5-hs-and-ccpp-for-kids) Q5)"
    ) in domain


def test_q14_states_the_pregnant_arrival_rules_the_code_applies() -> None:
    """breeding-01. Q14's numbers are the constants the late-recorded
    pregnancy's duty dates use, and its one-dose threshold is what those
    constants give. feeding-fu-05: its quarantine ration amounts are the
    amount classes' seeded amounts and intakes, the stover days' amount is
    the seeded stover amount, and the options name what is still asked."""
    from app.services.breeding import (
        MIN_CONFIRMATION_GESTATION_DAYS,
        PRE_KIDDING_BOOSTER_GAP_DAYS,
        PRE_KIDDING_BOOSTER_LEAD_DAYS,
        PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS,
        PRE_KIDDING_VACCINE_LEAD_DAYS,
    )

    current = squash(decision_fields("Q14")["Current behaviour"])
    for phrase in (
        f"due {PRE_KIDDING_VACCINE_LEAD_DAYS} days before the expected kidding",
        f"due {PRE_KIDDING_BOOSTER_LEAD_DAYS} days before the expected kidding",
        f"no sooner than {PRE_KIDDING_BOOSTER_GAP_DAYS} days after the first dose",
        f"inside the last {PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS} days before the expected kidding",
        f"at least {MIN_CONFIRMATION_GESTATION_DAYS} days after the estimated service",
        "LACTATING_60_40 after the dry-stover days 1–3",
    ):
        assert phrase in current, f"Q14 lacks {phrase!r}"
    # The first gestation day at which the booster no longer fits.
    gestation = GOAT_PROFILE.gestation_days
    one_dose_from = next(
        day
        for day in range(gestation)
        if max(
            gestation - PRE_KIDDING_BOOSTER_LEAD_DAYS - day,
            max(gestation - PRE_KIDDING_VACCINE_LEAD_DAYS - day, 0) + PRE_KIDDING_BOOSTER_GAP_DAYS,
        )
        > gestation - PRE_KIDDING_BOOSTER_MIN_LEAD_DAYS - day
    )
    assert f"recorded at gestation day {one_dose_from} or later gets one dose" in current
    fed = buckets_fed_each_recipe()
    assert Bucket.QUARANTINE.value in fed["LACTATING_60_40"]
    assert Bucket.QUARANTINE.value in fed["CREEP"]

    # feeding-fu-05: the quarantine 60:40 lines are fed their amount class's
    # amount and intake, and the stover days are unchanged (the vet's call).
    quarantine = Bucket.QUARANTINE.value
    nursing = amount_class_for(quarantine, nursing=True, gestation_day=None)
    near = amount_class_for(
        quarantine, nursing=False, gestation_day=AMOUNT_CLASS_DELIVERY_GESTATION_DAY
    )
    late = amount_class_for(
        quarantine, nursing=False, gestation_day=GOAT_PROFILE.pregnancy_late_day
    )
    assert (nursing, near, late) == ("RECOVERY", "DELIVERY", "PREGNANCY_LATE")
    assert nursing is not None and near is not None and late is not None
    lactating = SEEDED_RECIPE_DM_FRACTION["LACTATING_60_40"]
    maintenance = SEEDED_RECIPE_DM_FRACTION[BUCKET_PRIMARY_RECIPE[quarantine]]
    old_amount = as_fed_at_equal_dm(GOAT_BUCKET_KG_PER_HEAD[quarantine], maintenance, lactating)
    stover = seeded_flat_kg(quarantine, DRY_ROUGHAGE)
    for phrase in (
        "The quarantine LACTATING_60_40 lines use the RECOVERY, PREGNANCY_LATE or DELIVERY amount",
        f"the RECOVERY amount, {GOAT_BUCKET_KG_PER_HEAD[nursing]:g} kg "
        f"({BUCKET_DMI_PCT_BW[nursing]:.1f}% of body weight when weighed)",
        f"a doe from gestation day {AMOUNT_CLASS_DELIVERY_GESTATION_DAY} of her open pregnancy: "
        f"the DELIVERY amount, {GOAT_BUCKET_KG_PER_HEAD[near]:g} kg "
        f"({BUCKET_DMI_PCT_BW[near]:.1f}%)",
        f"a doe from gestation day {GOAT_PROFILE.pregnancy_late_day}: the PREGNANCY_LATE "
        f"amount, {GOAT_BUCKET_KG_PER_HEAD[late]:g} kg ({BUCKET_DMI_PCT_BW[late]:.1f}%)",
        "Each line follows that pen's fixed farm ration, never the quarantine pen's.",
        f"{GOAT_BUCKET_KG_PER_HEAD[quarantine]:g} kg of MAINTENANCE_75_25 "
        f"({BUCKET_DMI_PCT_BW[quarantine]:.1f}%), about {old_amount:g} kg of LACTATING_60_40",
        f"dry stover only on days 1–3, at the quarantine pen's {stover:g} kg",
        "`note_late_pregnant_arrival` in `backend/app/services/breeding.py`",
    ):
        assert phrase in current, f"Q14 lacks {phrase!r}"
    options = squash(decision_fields("Q14")["Options"])
    for phrase in (
        "go back to the quarantine amount",
        f"A doe at gestation day {GOAT_PROFILE.pregnancy_late_day} or more on arrival gets dry "
        f"stover only on days 1-3, at QUARANTINE's {stover:g} kg: give her concentrate during "
        "the rest days?",
        "a quarantined dam whose kids were all stillborn or died is fed the quarantine "
        "maintenance ration (she is not nursing), while RECOVERY would keep her on 60:40: "
        "confirm",
    ):
        assert phrase in options, f"Q14 options lack {phrase!r}"
    # The option it replaced is now the current behaviour.
    assert "the PREGNANCY_LATE or RECOVERY amount rather than" not in options
    # The day-4 step from the zero-grain rest to the class amount.
    (tmr,) = [lines for code, _n, _d, lines in FEED_RECIPES if code == "LACTATING_60_40"]
    concentrate = sum((Decimal(str(kg)) for _i, kg, cat in tmr if cat == "CONCENTRATE"), Decimal(0))
    share = concentrate / sum((Decimal(str(kg)) for _i, kg, _cat in tmr), Decimal(0))
    classes = [GOAT_BUCKET_KG_PER_HEAD[c] for c in (nursing, near, late)]
    low = (Decimal(str(min(classes))) * share).quantize(Decimal("0.01"))
    high = (Decimal(str(max(classes))) * share).quantize(Decimal("0.01"))
    before = (Decimal(str(old_amount)) * share).quantize(Decimal("0.01"))
    assert (
        f"{low}–{high} kg of concentrate a day ({share * 100:.0f}% of the 60:40 as fed), where "
        f"the quarantine amount gave {before} kg, after three days without grain"
    ) in options
    assert stover == 0.85 and old_amount == 1.15


def test_q7_says_an_open_round_and_the_catch_up_both_ask_and_what_closed_means() -> None:
    """health-fu-01. hfu-13's D4 rule left a vaccine to an open whole-herd
    round that asked every released animal for it, with no catch-up round;
    when that round was last year's, still open for one straggler, a skip
    left the batch unasked until the next cycle. The release now issues the
    catch-up all the same, so Q7 and domain.md say both duties ask and one
    dose counts for both. The source rule reads the day the round closed in
    the app, so both say a round dosed before the arrival but recorded after
    it counts as open on the arrival day."""
    current = decision_fields("Q7")["Current behaviour"]
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    for page, text in (("Q7", current), ("domain.md", domain)):
        assert "is left to that round instead of a" not in text, page
        assert "already asks every released animal for" not in text, page
    assert (
        "If an open whole-herd round (for example last year's, still open) also lists the "
        "batch, both duties ask, and a dose recorded in either counts for both."
    ) in current
    closed_means = (
        "so a round dosed before the arrival but recorded after it counts as open on the "
        "arrival day: an early ask, never a missed one."
    )
    assert "Closed means the day the round's last dose was recorded in the app" in current
    assert closed_means in current
    assert "also lists the batch, both duties ask, and a dose recorded in either" in domain
    assert "the day the round's last dose was recorded in the app" in domain
    assert closed_means in domain
