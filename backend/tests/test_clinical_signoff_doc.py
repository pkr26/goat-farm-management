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
"""

import importlib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, Task, TaskCategory, VaccineTemplate
from app.seed import VACCINE_TEMPLATES
from app.services.cadence import (
    _CALENDAR_ROUNDS,
    _PPR_TITLE_KEY,
    _PPR_TITLE_TEMPLATE,
    CADENCE_HERD_ROUND_KEYS,
)
from app.services.health import (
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
    }
)
DECISIONS = (*(f"Q{number}" for number in range(1, 11)), "Known gap")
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
    # Every seasonal and annual series the cadence issues (other herd-round
    # keys, such as the young-stock course's, are not age-gated this way).
    assert set(tasks) <= CADENCE_HERD_ROUND_KEYS - YOUNG_STOCK_ROUND_KEYS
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
    """The page's deadline note, and the Q2, Q3 and Q6 deadlines built on it.

    The cadence sweep runs every cadence_materialization_interval_seconds,
    and its first visit after a deployment issues the current month's kids'
    rounds at once, due that day, with the cohort window counted from the
    month's 1st (cadence._ensure_young_stock_rounds); on a farm with no PPR
    round yet it issues the annual PPR round too. A release landing on
    15 December 2026 therefore puts December's Goat Pox booster round, and
    the PPR round, on the board on 15 December, not on the next 1st: the
    vet answers Q2, Q3 and Q6 before the release goes out. Before
    verification round 2 the page moved those deadlines to "the 1st of the
    month after it is deployed".
    """
    text = signoff_text()
    intro = squash(text.split("\n## ", 1)[0])
    interval = Settings.model_fields["cadence_materialization_interval_seconds"].default
    assert f"runs every {interval} seconds by default" in intro
    assert "the `cadence_materialization_interval_seconds` setting" in intro
    assert "on the deployment day itself" in intro
    assert "the 1st of the month after it is deployed" not in intro
    for decision in ("Q2", "Q3", "Q6"):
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
