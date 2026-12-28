"""hfu-01 independent verification: docs/clinical-signoff.md against the running code.

Written by the independent tester (round 1) from the hfu-01 spec, not from the
implementer's doc test. That test compares the page's three checked tables
with the code's constants, seeded templates and round_cohort_for_task. These
cases aim at what it does not reach: whether each decision's *Current
behaviour* and its worked examples are what the duty board really does when
the cadence sweep runs, because a vet signs those sentences.

* The page itself: every in-page and cross-page anchor resolves, the summary
  table matches the decision sections, every cited symbol is defined where
  the page says, and the old items 5 and 6 are gone in any wording.
* Q5 / Q8 / the replacement item: the January CCPP and deworming rounds list
  newborns; the May ET + HS round is gated at exactly 4 months, takes 4-6
  month kids (below HS's 6) and keeps a kid an open kids' ET round also asks;
  a kid under 4 months gets ET from the kids' round, no HS from any round,
  and HS's seeded booster never reaches the board.
* Q1: the ET, FMD, CCPP and deworming examples, the exclusive window start,
  a lone first dose against a completed course, and the vet's date.
* Q2: the 1 December 2026 booster window (9 July to 13 November) for adults
  with one recorded dose, and the April/May split after the March FMD round.
* Q3 / Q6: the course steps; the schedule page's booster due then OVERDUE.
* Q4: pre-kidding ET + TT is not an ET dose for the May round or the June
  booster, and the number of ET-containing doses the page states.
* Q7: a batch released from quarantine joins the open CCPP round (hfu-02
  re-baseline: before hfu-02 it was not added).
* Q9 / Q10: the acidifier caution set; one fixed kg across a bucket's recipes.
* Known gap: a vet date on a primed animal's dose puts nothing on the board.

Round 2 (independent tester, after the Q4 fix) adds, at the end of the file:

* Q4 end to end: a real pregnancy due 20 May (and one due 27 May) through
  the breeding, health and kidding APIs, both pre-kidding duties recorded
  as the farm records them, the May round and the June ET booster round:
  four ET-containing doses, and three for a doe already primed.
* The deadline rule for a release landing after 1 December: the first
  sweep after deployment issues that month's kids' and booster rounds on
  the deployment day itself.
* Q3 and Q1's deworming example through a real purchase batch worked
  through its protocol and released.

Round 3 (independent tester, after the deadline fix) adds, at the end:

* Q2 for a late-November release: the booster rounds issued that day take
  lone doses from 9 June to 14 October 2026 exactly, repeat sweeps add no
  second round, and December's (on 1 December) takes the next edge.
* Q6 for a mid-month declaration: a kids' round declared on 15 December
  takes kids due up to the 8th only; a kid due on the 9th waits for
  January's round on the 1st, which takes kids due up to 8 January.
* Q5: kids under 4 months on 1 May get their first HS at the next May
  round, 12 to 16 months old, and ET from a kids' round in between.
* Q8: a deworming round that lists a newborn closes only once the newborn
  is drenched or excluded with a reason.
* The intro's "each month's rounds come on its 1st": a booster round with
  nobody due on the 1st is issued later that month once somebody is.

hfu-18 adds Q4 from the deployment day (reviewer r3's scenario): a pregnant
doe whose only ET dose is a recent camp dose is listed by December 2026's ET
booster round after both pre-kidding doses. The decision ids run to Q13.

The cadence sweep runs on frozen business dates (``freeze_business_date``)
and the schedule page on frozen days; doses are seeded as recorded facts or
recorded through the API on past dates. The farm's creation and its animals'
introduction are pinned so no late backfill joins the rounds under test.
"""

from __future__ import annotations

import ast
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundTarget,
    Task,
    VaccineTemplate,
)
from app.models.feed_rules import (
    BUCKET_PRIMARY_RECIPE,
    PREGNANT_OR_LACTATING_DOE_BUCKETS,
    acidifier_acknowledgement_required,
    recipe_has_urinary_acidifier,
)
from app.models.helpers import (
    _QUARANTINE_PROTOCOL,
    HS_STEP_SWITCH,
    QUARANTINE_STEPS,
    QuarantineStepKind,
)
from app.seed import FEED_RECIPES
from app.services.health import template_names_for_task, vaccination_schedule_for_animal
from app.services.young_stock import course_steps, load_course
from app.utils import utcnow

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_target_ids,
    run_ensure,
    work_quarantine_protocol,
)
from .test_feeding_extended import _orm_animal, get_plan
from .test_hfu_02_independent import declare_round
from .test_kidding_husbandry import (
    breed,
    breeding_tasks,
    confirm_pregnancy,
    confirmed_pregnancy,
    post_kidding,
)
from .test_kidding_husbandry import make_animal as make_breeding_animal
from .test_young_stock_course import (
    BOOSTER,
    FIRST_DOSE,
    components_of,
    make_kid,
)
from .type_helpers import Headers, JsonObject, json_int, json_objects

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"
SIGNOFF = DOCS / "clinical-signoff.md"

ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
PRE_KIDDING = "ET + TT pre-kidding"
# hfu-18 added the ration decisions Q11-Q13 after Q10.
# breeding-01 added Q14 (does bought in kid: pre-kidding dates, the
# quarantine protocol's doses and ration).
# breeding-04 added Q15 (the pregnancy recheck after a scan that could not tell).
# decision-7-extras added Q16 (the bought males' step-up into Male kids).
# signoff-fu-01 added Q17 (the PPR repeat interval) and Q18 (the quarantine
# protocol's duties after a dose given since arrival).
DECISION_IDS = (*(f"Q{number}" for number in range(1, 19)), "Known gap")


# ---------------------------------------------------------------------------
# Page helpers
# ---------------------------------------------------------------------------
def _page(path: Path = SIGNOFF) -> str:
    assert path.is_file(), f"{path.relative_to(REPO_ROOT)} is missing"
    return path.read_text(encoding="utf-8")


def _squash(text: str) -> str:
    """One line, blockquote markers dropped: Markdown wraps sentences anywhere."""
    lines = (re.sub(r"^\s*>\s?", "", line) for line in text.splitlines())
    return " ".join(" ".join(lines).split())


def _slug(heading: str) -> str:
    """GitHub's heading anchor: lower case, punctuation dropped, spaces to hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def _heading_slugs(text: str) -> list[str]:
    slugs: list[str] = []
    seen: dict[str, int] = {}
    for match in re.finditer(r"^#{1,6}\s+(.+?)\s*$", text, re.MULTILINE):
        base = _slug(match.group(1))
        count = seen.get(base, 0)
        seen[base] = count + 1
        slugs.append(base if count == 0 else f"{base}-{count}")
    return slugs


def _decision_sections(text: str) -> dict[str, str]:
    """``### <id>. <title>`` sections under "## Decisions", keyed by id."""
    decisions = text.split("\n## Decisions\n", 1)[1].split("\n## ", 1)[0]
    sections: dict[str, str] = {}
    for chunk in re.split(r"^### ", decisions, flags=re.MULTILINE)[1:]:
        heading = chunk.split("\n", 1)[0]
        sections[heading.split(".", 1)[0].strip()] = chunk
    return sections


def _field(section: str, name: str) -> str:
    """The squashed text of one ``**Name.**`` paragraph group of a decision."""
    match = re.search(
        rf"\*\*{re.escape(name)}\.\*\*(.*?)(?=\n\*\*[A-Z][^*]*\.\*\*|\Z)", section, re.S
    )
    assert match is not None, f"no **{name}.** field"
    return _squash(match.group(1))


def _module_level_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
async def _farm(client: httpx.AsyncClient, *, created: date) -> tuple[Headers, int]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, created)
    return headers, farm_id


async def _adult(client: httpx.AsyncClient, headers: Headers, tag: str, **fields: str) -> int:
    """A purchased adult (historical entry), no batch: a doe in FOUNDATION,
    a male in MALE_KIDS (the doelings' pen takes no new male)."""
    return json_int((await make_animal(client, headers, tag, **fields))["id"])


async def _event(
    farm_id: int,
    animal_id: int,
    template_name: str,
    on: date,
    *,
    event_type: str = "VACCINE",
    next_due: date | None = None,
) -> int:
    """A recorded, template-linked dose or drench (camp, off-round or protocol)."""
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == template_name))
        ).scalar_one()
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type=event_type,
            disease_target=template_name,
            schedule_template_name=template.name,
            schedule_template_id=template.id,
            next_due_date=next_due,
            next_due_authority="Farm vet" if next_due is not None else None,
        )
        db.add(event)
        await db.commit()
        return event.id


async def _round(farm_id: int, title_key: str, **args: object) -> Task:
    """The one herd round of ``title_key`` whose title_args match ``args``."""
    rounds = [
        task
        for task in await herd_rounds(farm_id, title_key)
        if all(task.title_args.get(key) == value for key, value in args.items())
    ]
    assert len(rounds) == 1, [(task.title, task.title_args) for task in rounds]
    return rounds[0]


async def _task(task_id: int) -> Task:
    async with get_sessionmaker()() as db:
        task = await db.get(Task, task_id)
        assert task is not None
        return task


async def _young_stock_round(
    farm_id: int, title_key: str, component: str, month: str, year: int
) -> Task | None:
    rounds = [
        task
        for task in await herd_rounds(farm_id, title_key)
        if component in components_of(task)
        and task.title_args.get("month") == month
        and task.title_args.get("year") == year
    ]
    assert len(rounds) <= 1, [task.title for task in rounds]
    return rounds[0] if rounds else None


async def _covered(task_id: int, component: str) -> set[int]:
    async with get_sessionmaker()() as db:
        return set(
            (
                await db.execute(
                    select(HealthRoundCoverage.animal_id).where(
                        HealthRoundCoverage.task_id == task_id,
                        HealthRoundCoverage.component == component,
                    )
                )
            ).scalars()
        )


async def _rounds_listing(farm_id: int, animal_id: int, component: str) -> list[Task]:
    """Every herd round, in any status, that lists ``animal_id`` and asks ``component``."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Task, HealthRound)
                .join(HealthRound, HealthRound.task_id == Task.id)
                .join(HealthRoundTarget, HealthRoundTarget.task_id == Task.id)
                .where(Task.farm_id == farm_id, HealthRoundTarget.animal_id == animal_id)
                .order_by(Task.id)
            )
        ).all()
    return [task for task, round_ in rows if component in round_.required_components]


async def _schedule_status(
    monkeypatch: pytest.MonkeyPatch, animal_id: int, template: str, day: date
) -> tuple[date | None, str]:
    """(next_due, status) of one programme on the animal's schedule page on ``day``."""
    monkeypatch.setattr("app.services.health.today", lambda *_args, **_kwargs: day)
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        rows = await vaccination_schedule_for_animal(db, animal)
    (row,) = [row for row in rows if row["template"].name == template]
    next_due: date | None = row["next_due"]
    status: str = row["status"]
    return next_due, status


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------
def test_every_link_on_the_signoff_page_and_to_it_resolves() -> None:
    """An anchor that does not resolve lands the vet on the top of the page,
    not on the decision the summary row names."""
    text = _page()
    links = re.findall(r"\]\(([^)\s]+)\)", text)
    assert len(links) >= len(DECISION_IDS), links
    for link in links:
        assert "://" not in link, f"external link on a sign-off page: {link}"
        target, _hash, anchor = link.partition("#")
        page = SIGNOFF if target == "" else (DOCS / target).resolve()
        assert page.is_file(), f"{link}: no such page"
        if anchor:
            assert anchor in _heading_slugs(_page(page)), f"{link}: no such heading"
    for index in ("README.md", "domain.md"):
        for link in re.findall(r"\]\((clinical-signoff\.md[^)\s]*)\)", _page(DOCS / index)):
            _target, _hash, anchor = link.partition("#")
            assert not anchor or anchor in _heading_slugs(text), f"docs/{index}: {link}"


def test_the_summary_table_names_each_decision_in_order_with_its_owner_and_status() -> None:
    text = _page()
    sections = _decision_sections(text)
    assert tuple(sections) == DECISION_IDS
    section_slugs = [_slug(heading) for heading in re.findall(r"^### (.+)$", text, re.M)]
    rows = [line for line in text.splitlines() if re.match(r"^\| \[(Q\d+|Known gap)\]\(#", line)]
    assert len(rows) == len(DECISION_IDS), rows
    for decision, row in zip(DECISION_IDS, rows, strict=True):
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        link = re.match(r"\[(.+?)\]\(#([^)]+)\)", cells[0])
        assert link is not None, row
        assert link.group(1) == decision, row
        assert link.group(2) in section_slugs, row
        assert link.group(2).startswith(_slug(decision) + "-"), row
        section = sections[decision]
        who = _field(section, "Who decides").lower()
        roles = {
            "vet": "vet",
            "owner": "owner",
            "nutritionist": "nutritionist",
            "dvo": "district veterinary officer",
        }
        for word, wording in roles.items():
            if re.search(rf"\b{word}\b", cells[2].lower()):
                assert wording in who, f"{decision}: summary says {cells[2]!r}, section {who!r}"
        # Open in the summary exactly while the section's Answer is open.
        assert (cells[3] == "Open") == _field(section, "Answer").startswith("Open"), row


def test_every_cited_symbol_is_defined_at_module_level_in_the_cited_file() -> None:
    """The implementer's check accepts any line that starts with the name (a
    call or a continuation line would do); a vet's engineer follows these
    references to the definition, so each must be a real top-level name."""
    text = _squash(_page())
    references = set(re.findall(r"`(\w+)` in `(backend/[\w/]+\.py)`", text))
    assert len(references) >= 15, references
    missing = sorted(
        (symbol, path)
        for symbol, path in references
        if symbol not in _module_level_names(REPO_ROOT / path)
    )
    assert missing == [], missing


def test_the_old_items_five_and_six_are_gone_in_any_wording() -> None:
    """Beyond the implementer's phrases: no sentence may still say the ET + HS
    round is gated at HS's age, that the CCPP round has a gate or leaves young
    kids out, or that an animal owed ET loses (or is left out of) its HS."""
    text = _squash(_page())
    stale = (
        r"\bloses? (?:its |their |the )?HS\b",
        r"ET\s*\+\s*HS (?:round )?(?:is )?gated at (?:6|six)\b",
        r"\bCCPP (?:round )?(?:is )?gated\b",
        r"\bno CCPP (?:for kids )?under (?:3|three) months\b",
        r"\bCCPP (?:round )?(?:leaves|left) out\b",
        r"\bleft out of (?:the )?ET\s*\+\s*HS(?: round)? (?:because|for|to avoid)\b",
    )
    for claim in stale:
        assert re.search(claim, text, re.IGNORECASE) is None, claim
    # ...and the true statements the vet needs are on the page.
    assert "CCPP and deworming rounds keep every age, so they still dose newborns" in text


# ---------------------------------------------------------------------------
# Q5, Q8 and the replacement item: the herd-round age gates on the board
# ---------------------------------------------------------------------------
async def test_q5_q8_january_ccpp_and_deworming_rounds_list_a_four_day_old_kid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replacement item: "CCPP and deworming rounds keep every age, so they
    still dose newborns". cadence-jan27 re-baseline: there is no January CCPP
    or deworming round now (register CAL-CCPP, Q5 and Q8), so the 1 Jan 2026
    sweep issues neither. health-07 re-baseline (register Q8): the June
    deworming round is gated at the Deworming template's 2 months, so on
    1 Jun 2026 a 2-month kid is on its list with the adult and a kid born on
    28 May is left out (too young; no kids' round gives it a drench)."""
    headers, farm_id = await _farm(client, created=date(2026, 1, 1))
    adult = await _adult(client, headers, "Q5-ADULT")
    await age_animal_introduction(farm_id, date(2026, 1, 1))
    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, "ccpp_round") == []
    assert await herd_rounds(farm_id, "deworming_round") == []

    newborn = json_int(
        (await make_kid(client, headers, "Q5-NEWBORN", sex="F", born=date(2026, 5, 28)))["id"]
    )
    two_month = json_int(
        (await make_kid(client, headers, "Q5-2M", sex="M", born=date(2026, 4, 1)))["id"]
    )
    await age_animal_introduction(farm_id, date(2026, 1, 1))
    freeze_business_date(monkeypatch, date(2026, 6, 1))
    await run_ensure(farm_id)
    deworming = await _round(farm_id, "deworming_round", month="June", year=2026)
    assert deworming.category == "DEWORMING"
    assert await round_target_ids(deworming.id) == sorted([adult, two_month])
    assert newborn not in await round_target_ids(deworming.id)
    # health-08-worm-checks re-baseline: the round is the worm check, of
    # goats 2 months and older (its old title promised kids a 3-monthly dose
    # no duty gave), and August brings the next check, in August only.
    assert "every goat from 1 month (list: 2 months+)" in deworming.title
    assert "kids 1–6 months every 3 months" not in deworming.title
    for month in (7, 8, 9):
        freeze_business_date(monkeypatch, date(2026, month, 1))
        await run_ensure(farm_id)
    deworming_rows = [
        task
        for task in await herd_rounds(farm_id, "deworming_round")
        if task.category == "DEWORMING"
    ]
    assert deworming_rows[0].id == deworming.id
    assert [(task.title_args["month"], task.due_date) for task in deworming_rows] == [
        ("June", date(2026, 6, 1)),
        ("August", date(2026, 8, 1)),
    ]
    assert await herd_rounds(farm_id, "ccpp_round") == []


async def test_q5_et_hs_round_gates_at_exactly_four_months_and_asks_hs_of_kids_below_six(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1 May 2026. A kid 4 months old that day is listed; one a day younger is
    not (it gets ET from April's 2-month kids' round, and no round asks it
    for HS). A 5-month kid is listed for HS (health-07: HS's first-dose age
    is the register's 4 months, which now gates the round). A kid an open
    April kids' ET round still asks is listed as well: the round never
    leaves anyone out for the course's sake.

    herd-vaccines-01-cadence re-baseline: the cadence's 1 May round asks ET
    only (no cadence round asks HS), so the ET + HS round is one the farm
    declares on 1 May; its HS gate is the same 4 months."""
    headers, farm_id = await _farm(client, created=date(2026, 4, 1))
    adult = await _adult(client, headers, "Q5-ADULT")
    exactly_four = json_int(
        (await make_kid(client, headers, "Q5-4M", sex="F", born=date(2026, 1, 1)))["id"]
    )
    under_four = json_int(
        (await make_kid(client, headers, "Q5-UNDER", sex="M", born=date(2026, 1, 2)))["id"]
    )
    five_month = json_int(
        (await make_kid(client, headers, "Q5-5M", sex="F", born=date(2025, 12, 1)))["id"]
    )
    april_et = json_int(
        (await make_kid(client, headers, "Q5-APR", sex="M", born=date(2025, 12, 5)))["id"]
    )
    await age_animal_introduction(farm_id, date(2026, 4, 1))

    freeze_business_date(monkeypatch, date(2026, 4, 1))
    await run_ensure(farm_id)
    april = await _young_stock_round(farm_id, FIRST_DOSE, ET, "April", 2026)
    assert april is not None
    assert april_et in await round_target_ids(april.id)
    # health-07: ET at 2 months, so April's ET round (catch-up) takes the
    # under-4-month kid too.
    assert under_four in await round_target_ids(april.id)

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    may = await _round(farm_id, "et_hs_premonsoon_round", year=2026)
    assert HS not in components_of(may)
    et_hs = await _task(
        await declare_round(
            farm_id,
            title_key=None,
            title="ET + HS pre-monsoon round ({year})",
            snapshot_day=date(2026, 5, 1),
        )
    )
    targets = await round_target_ids(et_hs.id)
    assert targets == sorted([adult, exactly_four, five_month, april_et])
    assert under_four not in targets
    assert await _covered(et_hs.id, HS) == set()
    assert await _rounds_listing(farm_id, under_four, HS) == []

    # HS's 4-week booster never reaches the duty board ...
    await _event(farm_id, five_month, HS, date(2026, 5, 1))
    freeze_business_date(monkeypatch, date(2026, 6, 1))
    await run_ensure(farm_id)
    for key in (FIRST_DOSE, BOOSTER):
        for task in await herd_rounds(farm_id, key):
            assert HS not in components_of(task), task.title
    assert [task.id for task in await _rounds_listing(farm_id, five_month, HS)] == [et_hs.id]
    # ... and the schedule page shows it due on 29 May; HS is CONDITIONAL
    # (health-07), so a lapsed date reads UPCOMING, never OVERDUE.
    assert await _schedule_status(monkeypatch, five_month, HS, date(2026, 5, 29)) == (
        date(2026, 5, 29),
        "DONE",
    )
    assert (await _schedule_status(monkeypatch, five_month, HS, date(2026, 5, 30)))[1] == (
        "UPCOMING"
    )


# ---------------------------------------------------------------------------
# Q1: the pre-credit window's worked examples
# ---------------------------------------------------------------------------
async def test_q1_an_et_dose_of_2_november_2025_is_asked_by_the_may_2026_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-08 re-baseline (register Q1, the reach rule). Before hfu-08 the
    half-interval window opened after 1 Nov 2025, so a course completed on
    2 Nov was credited by the 1 May 2026 round and next asked in May 2027,
    18 months on. Now the round credits a dose only while its repeat date
    reaches the next May round less 28 days (3 Apr 2027): a course completed
    on 3 Apr 2026 is credited, one on 2 Apr or 2 Nov 2025 is asked, and a
    lone first dose of 2 Nov is asked too (its booster date has passed). HS
    is never credited by an ET dose. The 2 Nov animal's schedule still shows
    the repeat due on 2 Nov 2026 and OVERDUE after; the round dosing it in
    May keeps it inside 12 months and 28 days.

    dated-repeats-and-young-stock-guards re-baseline (register KNOWN-GAP,
    plan B6): the animals are does in FOUNDATION with no service, the farm
    protocol's young females (every 4 months until they move to BREEDING),
    so the 2 Nov 2025 doe's schedule shows the protocol's date derived from
    her live doses, the 1st of the month 4 months on (1 Mar 2026), DUE that
    day and OVERDUE after (the herd round's reach rule is unchanged)."""
    headers, farm_id = await _farm(client, created=date(2026, 5, 1))
    november = await _adult(client, headers, "Q1-ET-2NOV")
    reaching = await _adult(client, headers, "Q1-ET-3APR")
    short = await _adult(client, headers, "Q1-ET-2APR")
    lone = await _adult(client, headers, "Q1-ET-LONE")
    await _event(farm_id, november, ET, date(2025, 10, 8))
    await _event(farm_id, november, ET, date(2025, 11, 2))
    await _event(farm_id, reaching, ET, date(2026, 3, 9))
    await _event(farm_id, reaching, ET, date(2026, 4, 3))
    await _event(farm_id, short, ET, date(2026, 3, 8))
    await _event(farm_id, short, ET, date(2026, 4, 2))
    await _event(farm_id, lone, ET, date(2025, 11, 2))
    await age_animal_introduction(farm_id, date(2026, 5, 1))

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    may_2026 = await _round(farm_id, "et_hs_premonsoon_round", year=2026)
    assert await round_target_ids(may_2026.id) == sorted([november, reaching, short, lone])
    assert await _covered(may_2026.id, ET) == {reaching}
    assert await _covered(may_2026.id, HS) == set()

    # The schedule's protocol date is 1 Mar 2026: DUE that day, OVERDUE after.
    assert await _schedule_status(monkeypatch, november, ET, date(2026, 3, 1)) == (
        date(2026, 3, 1),
        "DONE",
    )
    assert (await _schedule_status(monkeypatch, november, ET, date(2026, 3, 2)))[1] == "OVERDUE"


async def test_q1_an_fmd_course_completed_in_december_is_asked_by_the_march_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-08 re-baseline (register Q1, the reach rule). Before hfu-08 the
    1 Mar 2027 round's window opened after 1 Dec 2026, so a course completed
    on 29 Dec or 2 Dec was credited and next asked in September. Now the
    round credits a dose only while its repeat date reaches 1 Sep 2027 less
    28 days (4 Aug): a course completed on 4 Feb 2027 is credited, one on
    3 Feb, 29 Dec or 1 Dec is asked, and a lone first dose of 29 Dec is
    asked as its booster. The September 2027 round credits none of them."""
    headers, farm_id = await _farm(client, created=date(2027, 3, 1))
    late_dec = await _adult(client, headers, "Q1-FMD-29DEC")
    feb_4 = await _adult(client, headers, "Q1-FMD-4FEB")
    feb_3 = await _adult(client, headers, "Q1-FMD-3FEB")
    edge = await _adult(client, headers, "Q1-FMD-1DEC")
    lone = await _adult(client, headers, "Q1-FMD-LONE")
    for animal, first, second in (
        (late_dec, date(2026, 12, 4), date(2026, 12, 29)),
        (feb_4, date(2027, 1, 7), date(2027, 2, 4)),
        (feb_3, date(2027, 1, 6), date(2027, 2, 3)),
        (edge, date(2026, 11, 6), date(2026, 12, 1)),
    ):
        await _event(farm_id, animal, "FMD", first)
        await _event(farm_id, animal, "FMD", second)
    await _event(farm_id, lone, "FMD", date(2026, 12, 29))
    await age_animal_introduction(farm_id, date(2027, 3, 1))

    freeze_business_date(monkeypatch, date(2027, 3, 1))
    await run_ensure(farm_id)
    march = await _round(farm_id, "fmd_vaccination_round", month="March", year=2027)
    assert await round_target_ids(march.id) == sorted([late_dec, feb_4, feb_3, edge, lone])
    assert await _covered(march.id, "FMD") == {feb_4}

    freeze_business_date(monkeypatch, date(2027, 9, 1))
    await run_ensure(farm_id)
    september = await _round(farm_id, "fmd_vaccination_round", month="September", year=2027)
    assert {late_dec, feb_4} <= set(await round_target_ids(september.id))
    assert await _covered(september.id, "FMD") == set()
    assert await _schedule_status(monkeypatch, late_dec, "FMD", date(2027, 6, 29)) == (
        date(2027, 6, 29),
        "DONE",
    )
    assert (await _schedule_status(monkeypatch, late_dec, "FMD", date(2027, 6, 30)))[1] == (
        "OVERDUE"
    )


async def test_q1_ccpp_and_deworming_examples_and_the_vets_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """cadence-jan27 re-baseline: no round asks for CCPP (the January round
    is gone, register CAL-CCPP), so Q1's CCPP example went with it, and the
    deworming example moved to the June round, now the only one. health-07
    re-baseline (register Q1): Deworming has no repeat interval, so the 1 Jun
    2027 round, worked as a check, credits no earlier drench (2 Mar, 1 Mar,
    or 1 Apr with the vet's date of 1 or 2 Jun) and lists every animal; the
    June 2028 round credits nothing either."""
    headers, farm_id = await _farm(client, created=date(2027, 1, 1))
    drench = await _adult(client, headers, "Q1-DW-2MAR")
    drench_edge = await _adult(client, headers, "Q1-DW-1MAR")
    vet_today = await _adult(client, headers, "Q1-DW-VET-1JUN")
    vet_tomorrow = await _adult(client, headers, "Q1-DW-VET-2JUN")
    await _event(farm_id, drench, "Deworming", date(2027, 3, 2), event_type="DEWORMING")
    await _event(farm_id, drench_edge, "Deworming", date(2027, 3, 1), event_type="DEWORMING")
    for animal, vet_date in ((vet_today, date(2027, 6, 1)), (vet_tomorrow, date(2027, 6, 2))):
        await _event(
            farm_id,
            animal,
            "Deworming",
            date(2027, 4, 1),
            event_type="DEWORMING",
            next_due=vet_date,
        )
    await age_animal_introduction(farm_id, date(2027, 1, 1))

    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, "ccpp_round") == []
    assert await herd_rounds(farm_id, "deworming_round") == []

    freeze_business_date(monkeypatch, date(2027, 6, 1))
    await run_ensure(farm_id)
    june = await _round(farm_id, "deworming_round", month="June", year=2027)
    assert await _covered(june.id, "Deworming") == set()
    assert await round_target_ids(june.id) == sorted([drench, drench_edge, vet_today, vet_tomorrow])

    freeze_business_date(monkeypatch, date(2028, 6, 1))
    await run_ensure(farm_id)
    next_june = await _round(farm_id, "deworming_round", month="June", year=2028)
    assert drench in await round_target_ids(next_june.id)
    assert await _covered(next_june.id, "Deworming") == set()
    q1 = _squash(_decision_sections(_page())["Q1"])
    assert "CCPP: no round asks for it." in q1
    assert "so no earlier drench is credited" in q1


# ---------------------------------------------------------------------------
# Q2: booster rounds for animals whose one recorded dose is their first
# ---------------------------------------------------------------------------
async def test_q2_first_sweep_lists_adults_with_one_dose_from_8_march_to_10_november(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1 Dec 2026, for each of FMD and ET (health-07: 28-day boosters; Goat
    Pox has none): an adult with no birth date and one dose on 8 Mar or
    10 Nov is listed, 7 Mar or 11 Nov is not; a 7-year-old with one dose is
    listed (no upper age); a primed adult is not. On 1 Jan 2027 the 11 Nov
    animal joins January's round; the 7 Mar one (more than 268 days back)
    never joins a booster round. A lone Goat Pox dose gets no booster round.
    hfu-08 re-baseline (register Q2, Q6): the catch-up is 240 days, so the
    window opens on 8 Mar (6 Jul with 120 days)."""
    headers, farm_id = await _farm(client, created=date(2026, 12, 1))
    doses = {
        "7MAR": date(2026, 3, 7),
        "8MAR": date(2026, 3, 8),
        "10NOV": date(2026, 11, 10),
        "11NOV": date(2026, 11, 11),
    }
    programmes = ("FMD", ET)
    # herd-round-deferrals-and-spacing re-baseline: one set of animals per
    # programme (it was one set for both). An animal whose ET booster round
    # asks it in the same week as its FMD booster round has its FMD deferred
    # (the one deferral rule: FMD waits 7 days after an ET ask, CAL-FMD), and
    # the next month's FMD round would list it again.
    sets: dict[str, dict[str, int]] = {}
    for programme, short in (("FMD", "FMD"), (ET, "ET")):
        animals = {label: await _adult(client, headers, f"Q2-{short}-{label}") for label in doses}
        animals["OLD"] = await _adult(
            client, headers, f"Q2-{short}-OLD", date_of_birth="2019-01-01"
        )
        animals["PRIMED"] = await _adult(client, headers, f"Q2-{short}-PRIMED")
        await _event(farm_id, animals["8MAR"], "Goat Pox", date(2026, 11, 1))
        for label, on in doses.items():
            await _event(farm_id, animals[label], programme, on)
        await _event(farm_id, animals["OLD"], programme, date(2026, 10, 1))
        await _event(farm_id, animals["PRIMED"], programme, date(2026, 10, 1))
        await _event(farm_id, animals["PRIMED"], programme, date(2026, 10, 26))
        sets[programme] = animals
    await age_animal_introduction(farm_id, date(2026, 12, 1))

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    for programme in programmes:
        animals = sets[programme]
        december = await _young_stock_round(farm_id, BOOSTER, programme, "December", 2026)
        assert december is not None, programme
        assert await round_target_ids(december.id) == sorted(
            [animals["8MAR"], animals["10NOV"], animals["OLD"]]
        ), programme
    assert await _young_stock_round(farm_id, BOOSTER, "Goat Pox", "December", 2026) is None

    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    for programme in programmes:
        animals = sets[programme]
        january = await _young_stock_round(farm_id, BOOSTER, programme, "January", 2027)
        assert january is not None, programme
        assert await round_target_ids(january.id) == [animals["11NOV"]], programme
        for task in await herd_rounds(farm_id, BOOSTER):
            assert animals["7MAR"] not in await round_target_ids(task.id)


async def test_q2_march_fmd_first_doses_split_between_the_april_and_may_booster_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Doses given 1 to 11 Mar 2027 are boosted in April's round; 12 Mar to
    10 Apr in May's; 11 Apr waits for June (health-07: a 28-day booster)."""
    headers, farm_id = await _farm(client, created=date(2027, 4, 1))
    doses = {
        "1MAR": date(2027, 3, 1),
        "11MAR": date(2027, 3, 11),
        "12MAR": date(2027, 3, 12),
        "10APR": date(2027, 4, 10),
        "11APR": date(2027, 4, 11),
    }
    animals: dict[str, int] = {}
    for label, on in doses.items():
        animals[label] = await _adult(client, headers, f"Q2-FMD-{label}")
        await _event(farm_id, animals[label], "FMD", on)
    await age_animal_introduction(farm_id, date(2027, 4, 1))

    freeze_business_date(monkeypatch, date(2027, 4, 1))
    await run_ensure(farm_id)
    april = await _young_stock_round(farm_id, BOOSTER, "FMD", "April", 2027)
    assert april is not None
    assert await round_target_ids(april.id) == sorted([animals["1MAR"], animals["11MAR"]])

    freeze_business_date(monkeypatch, date(2027, 5, 1))
    await run_ensure(farm_id)
    may = await _young_stock_round(farm_id, BOOSTER, "FMD", "May", 2027)
    assert may is not None
    assert await round_target_ids(may.id) == sorted([animals["12MAR"], animals["10APR"]])


# ---------------------------------------------------------------------------
# Q3 / Q6: the course as the sweep builds it
# ---------------------------------------------------------------------------
async def test_q3_q6_course_steps_and_a_lone_goat_pox_dose_on_the_schedule_page(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """health-07 re-baseline (register Q3, Q6): ET has the 2-month round,
    FMD, PPR and Goat Pox share the 4-month round; FMD and ET get a 28-day
    booster round each, PPR and Goat Pox none. A lone Goat Pox dose is the
    whole course: DONE, no booster, next due 36 months on.

    dated-repeats-and-young-stock-guards re-baseline (register Q6, Q17;
    plan step 14 'Course steps'): the course gains the juvenile second-dose
    step, PPR and Goat Pox at 7 months for a kid first dosed under 6 months
    (still no booster for either)."""
    async with get_sessionmaker()() as db:
        steps = course_steps(await load_course(db))
    assert [(step.kind, step.age_months, step.components) for step in steps] == [
        ("first_dose", 2, (ET,)),
        ("first_dose", 4, ("FMD", "PPR", "Goat Pox")),
        ("booster", 4, ("FMD",)),
        ("booster", 2, (ET,)),
        ("second_dose", 7, ("PPR", "Goat Pox")),
    ]
    assert {step.programmes[0].booster_days for step in steps if step.kind == "booster"} == {28}

    headers, farm_id = await _farm(client, created=date(2026, 1, 1))
    animal = await _adult(client, headers, "Q3-GP")
    await _event(farm_id, animal, "Goat Pox", date(2026, 11, 2))
    assert await _schedule_status(monkeypatch, animal, "Goat Pox", date(2026, 11, 28)) == (
        date(2029, 11, 2),
        "DONE",
    )


# ---------------------------------------------------------------------------
# Q4: pre-kidding ET + TT
# ---------------------------------------------------------------------------
async def test_q4_a_pre_kidding_et_tt_dose_is_an_et_dose_for_the_may_round_and_the_boosters(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hfu-08 re-baseline (register Q4: the pre-kidding dose counts as ET and
    TT everywhere). Before, a doe given pre-kidding ET + TT on 10 Apr 2026
    was still asked for ET by the 1 May round, and once that round's ET was
    recorded the June ET booster round listed her. Now the May round
    credits her ET from the pre-kidding dose (its booster date, 8 May, is
    still ahead, and its repeat date reaches the next May round) and asks
    her for HS only; as her only ET-containing dose it is an unboosted
    course, so May's ET booster round asks for its booster (the register's
    two-dose course for a doe of unknown history)."""
    headers, farm_id = await _farm(client, created=date(2026, 1, 1))
    doe = await _adult(client, headers, "Q4-DOE")
    pre_kidding = await _event(farm_id, doe, PRE_KIDDING, date(2026, 4, 10))

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    et_hs = await _round(farm_id, "et_hs_premonsoon_round", year=2026)
    assert await round_target_ids(et_hs.id) == [doe]
    assert await _covered(et_hs.id, ET) == {doe}
    assert await _covered(et_hs.id, HS) == set()
    async with get_sessionmaker()() as db:
        cited = (
            await db.execute(
                select(HealthRoundCoverage.health_event_id).where(
                    HealthRoundCoverage.task_id == et_hs.id, HealthRoundCoverage.component == ET
                )
            )
        ).scalar_one()
    assert cited == pre_kidding
    may_booster = await _young_stock_round(farm_id, BOOSTER, ET, "May", 2026)
    assert may_booster is not None
    assert await round_target_ids(may_booster.id) == [doe]


async def test_q4_states_as_many_et_containing_doses_as_the_code_gives(
    client: httpx.AsyncClient,
) -> None:
    """Q4's example counts the ET-containing doses a doe gets around the May
    round. A confirmed pregnancy schedules TWO pre-kidding ET + TT duties
    (40 and 25 days before the expected kidding date, the seeded "two doses
    15 days apart"), both recorded against the pre-kidding template. Since
    hfu-08 those are ET doses, so the May round credits her and no June ET
    booster follows: two, the number the page states for the code; before,
    the May round's ET and the June booster made four, the number the page
    states for before hfu-08 (test_q4_a_real_pregnancy_due_20_may_...)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    _doe, _buck, detail = await confirmed_pregnancy(client, headers, tag="Q4", bred_days_ago=40)
    breeding_id = json_int(detail["id"])
    pre_kidding = [
        task
        for task in await breeding_tasks(farm_id, breeding_id)
        if task.category == "VACCINE"
        and template_names_for_task(task.title, task.category) == (PRE_KIDDING,)
    ]
    ekd = date.fromisoformat(str(detail["expected_kidding_date"]))
    assert sorted((ekd - task.due_date).days for task in pre_kidding) == [25, 40]
    code_count = len(pre_kidding)
    before_count = len(pre_kidding) + 1 + 1

    q4 = _squash(_decision_sections(_page())["Q4"])
    # The current behaviour must describe both pre-kidding duties, not one.
    assert re.search(r"\b(?:two|both) pre-kidding\b|\bpre-kidding (?:duties|doses)\b", q4), (
        "Q4 describes a single pre-kidding duty; the code schedules two "
        "(40 and 25 days before the expected kidding date)"
    )
    assert f"and no ET booster round lists her afterwards: {COUNT_WORD[code_count]} " in q4
    assert f"booster: {COUNT_WORD[before_count]} ET-containing doses in about seven weeks" in q4


# ---------------------------------------------------------------------------
# Q7: released purchase batches
# ---------------------------------------------------------------------------
def test_q7_the_quarantine_protocol_gives_no_ccpp_or_hs() -> None:
    """quarantine-v2 round A, repair 1 (S1): the protocol's scheduled doses
    with no switch are the day-4 drench and ET + TT dose 1, the day-11 PPR,
    Goat Pox and FMD dose 1, the day-25 ET + TT booster and the day-39 FMD
    booster. HS comes only with the farm's HS switch (its two steps are
    enabled_by HS); no step gives CCPP."""
    doses = [
        (offset, template_names_for_task(title, category.value))
        for offset, category, _key, title in _QUARANTINE_PROTOCOL
        if category.value in ("VACCINE", "DEWORMING")
    ]
    assert doses == [
        (4, ("Deworming",)),
        (4, (ET,)),
        (11, ("PPR",)),
        (11, ("Goat Pox",)),
        (11, ("FMD",)),
        (25, (ET,)),
        (39, ("FMD",)),
    ]
    switched = {
        step.title_key: (step.day, step.enabled_by)
        for step in QUARANTINE_STEPS
        if step.kind == QuarantineStepKind.SCHEDULED and step.enabled_by is not None
    }
    assert switched == {
        "quarantine_hs_vaccine": (18, HS_STEP_SWITCH),
        "quarantine_hs_booster": (39, HS_STEP_SWITCH),
    }
    assert not any(
        "CCPP" in template_names_for_task(step.title, step.category.value)
        for step in QUARANTINE_STEPS
    )
    release = [
        offset
        for offset, category, _key, _t in _QUARANTINE_PROTOCOL
        if category.value == "BUCKET_MOVE"
    ]
    assert release == [45]


async def test_q7_a_batch_bought_on_20_december_joins_the_open_ccpp_round_on_release(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The established herd's whole-herd round leaves the batch to its
    protocol while it is in quarantine. hfu-02 re-baseline (Q7's default
    option, now implemented): the release lists the animals in the
    still-open round, so that round asks them for what the protocol does
    not give, and no second round asks it that year.

    cadence-jan27 re-baseline: the cadence issues no CCPP round any more
    (register CAL-CCPP), so the page's example is the 1 May ET + HS round
    and a batch bought on 20 April: the release lists the batch in the open
    round, which asks it for HS, and no round ever asks it for CCPP.

    herd-vaccines-01-cadence re-baseline: the 1 May round asks ET only, so
    the page's example is an HS round the farm declares on 1 May."""
    headers, farm_id = await _farm(client, created=date(2026, 4, 1))
    adult = await _adult(client, headers, "Q7-ADULT")
    batch_id = await purchase_batch(client, headers, date(2026, 4, 20), count=2)

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    et_hs = await _task(
        await declare_round(
            farm_id, title_key=None, title="HS round ({year})", snapshot_day=date(2026, 5, 1)
        )
    )
    assert await round_target_ids(et_hs.id) == [adult]

    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    async with get_sessionmaker()() as db:
        released = list(
            (
                await db.execute(
                    select(Animal.id, Animal.current_bucket).where(
                        Animal.purchase_batch_id == batch_id
                    )
                )
            ).all()
        )
        status = await db.get(Task, et_hs.id)
    assert len(released) == 2 and {bucket for _id, bucket in released} == {"FOUNDATION"}
    assert status is not None and status.status == "PENDING"
    assert await round_target_ids(et_hs.id) == sorted([adult, *(i for i, _b in released)])

    for day in (date(2026, 6, 1), date(2026, 12, 1), date(2027, 1, 1), date(2027, 1, 15)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    for animal_id, _bucket in released:
        assert [task.id for task in await _rounds_listing(farm_id, animal_id, HS)] == [et_hs.id]
        assert await _rounds_listing(farm_id, animal_id, "CCPP") == []
    assert await herd_rounds(farm_id, "ccpp_round") == []
    q7 = _squash(_decision_sections(_page())["Q7"])
    assert "the farm declares an HS round on 1 May; a batch bought on 20 April sits it out" in q7


# ---------------------------------------------------------------------------
# Q9 / Q10: rations
# ---------------------------------------------------------------------------
async def test_q9_female_kids_needs_no_tick_and_its_own_ration_has_no_acidifier(
    client: httpx.AsyncClient,
) -> None:
    lines = {
        code: [line[0] for line in recipe_lines] for code, _n, _d, recipe_lines in FEED_RECIPES
    }
    assert BUCKET_PRIMARY_RECIPE["FEMALE_KIDS"] == "LACTATING_60_40"
    assert not recipe_has_urinary_acidifier(lines["LACTATING_60_40"])
    assert recipe_has_urinary_acidifier(lines["FATTENING_50_50"])
    acidifier_recipes = sorted(
        code for code, names in lines.items() if recipe_has_urinary_acidifier(names)
    )
    assert acidifier_recipes == ["FATTENING_50_50"]
    assert "FEMALE_KIDS" not in PREGNANT_OR_LACTATING_DOE_BUCKETS
    assert not acidifier_acknowledgement_required("FEMALE_KIDS", lines["FATTENING_50_50"])
    headers = await owner_with_farm(client)
    catalog = await client.get("/api/feeding/recipes", headers=headers)
    assert catalog.status_code == 200, catalog.text
    assert set(catalog.json()["acidifier_caution_buckets"]) == PREGNANT_OR_LACTATING_DOE_BUCKETS


async def test_q10_a_fixed_ration_gives_every_recipe_line_the_same_kg_as_fed(
    client: httpx.AsyncClient,
) -> None:
    """The page's three examples, through the plan API: QUARANTINE fixed at
    1.25 kg (stover days 1.10 kg DM against 0.75 on MAINTENANCE_75_25, about
    46% more; automatic stover 0.85 kg), RESTING at 1.50 (0.90 and 0.93 kg
    DM; automatic flush 1.45 kg) and MALE_KIDS at 0.85 (0.60 and 0.56 kg DM;
    automatic 60:40 0.90 kg)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    async with get_sessionmaker()() as db:
        fixtures: list[tuple[str, str, str, int | None, int]] = [
            ("Q10-QN", "F", "QUARANTINE", None, 0),
            ("Q10-QO", "F", "QUARANTINE", None, 10),
            ("Q10-RN", "F", "RESTING", None, 0),
            ("Q10-RO", "F", "RESTING", None, 15),
            ("Q10-MY", "M", "MALE_KIDS", 70, 0),
            ("Q10-MO", "M", "MALE_KIDS", 120, 0),
        ]
        for tag, sex, bucket, dob_days, in_bucket_days in fixtures:
            animal = _orm_animal(farm_id, tag, sex=sex, bucket=bucket, dob_days=dob_days)
            animal.created_at = utcnow() - timedelta(days=in_bucket_days)
            db.add(animal)
        await db.commit()
    for bucket, kg in (("QUARANTINE", 1.25), ("RESTING", 1.5), ("MALE_KIDS", 0.85)):
        saved = await client.post(
            "/api/feeding/settings",
            json={"bucket": bucket, "daily_kg_per_head": kg},
            headers=headers,
        )
        assert saved.status_code == 204, saved.text

    plan = await get_plan(client, headers)
    by_line: dict[tuple[str, str], JsonObject] = {
        (str(line["bucket"]), str(line["recipe_code"])): line
        for line in json_objects(plan["lines"])
    }
    expected: dict[tuple[str, str], tuple[float, float, float]] = {
        # (fixed kg as fed, dry matter per head as the page rounds it, automatic kg)
        ("QUARANTINE", "DRY_ROUGHAGE_ONLY"): (1.25, 1.10, 0.85),
        ("QUARANTINE", "MAINTENANCE_75_25"): (1.25, 0.75, 1.25),
        ("RESTING", "MAINTENANCE_75_25"): (1.5, 0.90, 1.5),
        ("RESTING", "FLUSH_70_30"): (1.5, 0.93, 1.45),
        ("MALE_KIDS", "FATTENING_50_50"): (0.85, 0.60, 0.85),
        ("MALE_KIDS", "LACTATING_60_40"): (0.85, 0.56, 0.90),
    }
    assert set(by_line) == set(expected), sorted(by_line)
    for key, (fixed, dry_matter, automatic) in expected.items():
        line: dict[str, Any] = by_line[key]
        assert line["kg_per_head"] == pytest.approx(fixed), key
        assert line["setting_source"] == "override", key
        assert round(float(line["dm_kg_per_head"]), 2) == pytest.approx(dry_matter), key
        assert line["automatic_kg_per_head"] == pytest.approx(automatic, abs=0.005), key
    stover = float(by_line[("QUARANTINE", "DRY_ROUGHAGE_ONLY")]["dm_kg_per_head"])
    tmr = float(by_line[("QUARANTINE", "MAINTENANCE_75_25")]["dm_kg_per_head"])
    assert round((stover / tmr - 1) * 100) == 46


# ---------------------------------------------------------------------------
# Known gap
# ---------------------------------------------------------------------------
async def test_known_gap_a_vet_date_on_a_primed_males_et_dose_puts_no_duty_on_the_board(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A male held for Bakrid, primed in 2025, gets ET on 1 May 2026 with the
    vet's next-due date of 1 Nov 2026. No round asks him for ET in November
    or December; the schedule shows it OVERDUE; the 1 May 2027 round asks.

    dated-repeats-and-young-stock-guards re-baseline (register KNOWN-GAP,
    the gap this test pinned is closed; plan REQ-01): the young-stock ET
    round is the booster and repeat round, and it lists a boosted course's
    dated repeat in the month of the vet's date (1 Nov 2026, by the 8th:
    November's round), at least 15 days after the latest dose. The schedule
    still shows it OVERDUE until he is dosed, and with no dose recorded the
    1 May 2027 herd round asks him."""
    headers, farm_id = await _farm(client, created=date(2026, 11, 1))
    male = await _adult(client, headers, "KG-BAKRID", sex="M")
    await _event(farm_id, male, ET, date(2025, 4, 1))
    await _event(farm_id, male, ET, date(2025, 4, 26))
    await _event(farm_id, male, ET, date(2026, 5, 1), next_due=date(2026, 11, 1))
    await age_animal_introduction(farm_id, date(2026, 11, 1))

    for day in (date(2026, 11, 1), date(2026, 12, 1)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    listing = await _rounds_listing(farm_id, male, ET)
    assert listing, "the booster and repeat round asks the vet's dated repeat"
    first = listing[0]
    assert (first.title_key, first.title_args.get("month"), first.title_args.get("year")) == (
        "young_stock_booster_round",
        "November",
        2026,
    )
    assert all(task.title_key == "young_stock_booster_round" for task in listing)
    assert (await _schedule_status(monkeypatch, male, ET, date(2026, 11, 2)))[1] == "OVERDUE"

    freeze_business_date(monkeypatch, date(2027, 5, 1))
    await run_ensure(farm_id)
    may = await _round(farm_id, "et_hs_premonsoon_round", year=2027)
    assert male in await round_target_ids(may.id)
    assert male not in await _covered(may.id, ET)


# ---------------------------------------------------------------------------
# Round 2: Q4 end to end through a real pregnancy
# ---------------------------------------------------------------------------
COUNT_WORD = {2: "two", 3: "three", 4: "four", 5: "five"}


async def _pregnancy(
    client: httpx.AsyncClient, headers: Headers, tag: str, bred: date, buck_id: int
) -> tuple[int, int, date]:
    """A doe served on ``bred`` and confirmed pregnant through the API:
    (doe id, breeding record id, expected kidding date)."""
    doe = json_int((await make_breeding_animal(client, headers, tag, sex="F"))["id"])
    record = await breed(client, headers, doe, buck_id, bred)
    detail = await confirm_pregnancy(client, headers, json_int(record["id"]))
    kidding = date.fromisoformat(str(detail["expected_kidding_date"]))
    return doe, json_int(detail["id"]), kidding


async def _pre_kidding_duties(farm_id: int, breeding_id: int) -> list[Task]:
    """The doe's VACCINE duties of one pregnancy, by due date."""
    return sorted(
        (task for task in await breeding_tasks(farm_id, breeding_id) if task.category == "VACCINE"),
        key=lambda task: (task.due_date, task.id),
    )


async def _record_pre_kidding(
    client: httpx.AsyncClient,
    headers: Headers,
    doe: int,
    duty: Task,
    on: date,
    **extra: object,
) -> JsonObject:
    """Close a pre-kidding duty the way the health form does: one animal,
    ET + TT, linked to the duty. ``extra`` joins the record (health-fu-03:
    et_repeat_acknowledged)."""
    response = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": doe,
            "type": "VACCINE",
            "disease_target": "ET + TT",
            "task_id": duty.id,
            "date": on.isoformat(),
            **extra,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    (event,) = json_objects(response.json())
    return event


async def _et_containing_doses(farm_id: int, animal_id: int) -> list[tuple[date, str]]:
    """Every recorded ET or pre-kidding ET + TT dose of the animal, in date order."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthEvent.date, HealthEvent.schedule_template_name)
                .where(
                    HealthEvent.farm_id == farm_id,
                    HealthEvent.animal_id == animal_id,
                    HealthEvent.type == "VACCINE",
                    HealthEvent.schedule_template_name.in_([ET, PRE_KIDDING]),
                )
                .order_by(HealthEvent.date, HealthEvent.id)
            )
        ).all()
    return [(day, str(name)) for day, name in rows]


async def _bucket_of(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        animal = await db.get(Animal, animal_id)
        assert animal is not None
        return animal.current_bucket


async def test_q4_a_real_pregnancy_due_20_may_gets_two_et_containing_doses_not_four(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q4's worked example through the APIs, a year earlier (a service cannot
    be recorded in the future): served 21 Dec 2025, due 20 May 2026. Both
    pre-kidding duties are closed as the farm closes them (10 and 25 April).

    hfu-08 re-baseline (register Q4: the pre-kidding dose counts as ET and
    TT everywhere). Before, neither pre-kidding dose credited the 1 May
    ET + HS round, its ET was recorded for her pen on 1 May (on the vet's
    order, six days after the 25 April dose) and the 1 June ET booster
    round listed her: four ET-containing doses from 10 April to 1 June.
    Now the May round credits her ET from the 25 April dose (a course
    completed 15 days after the first, whose repeat reaches the next May
    round) and asks her for HS only, and no June ET booster round lists
    her: two. A doe already primed for ET gets the same two (both
    pre-kidding duties come with every pregnancy until the planner of
    pregnancy-et-planner is built)."""
    headers, farm_id = await _farm(client, created=date(2025, 12, 1))
    buck = json_int((await make_breeding_animal(client, headers, "Q4E-BUCK", sex="M"))["id"])
    doe, breeding, kidding = await _pregnancy(client, headers, "Q4E-DOE", date(2025, 12, 21), buck)
    primed, primed_breeding, primed_kidding = await _pregnancy(
        client, headers, "Q4E-PRIMED", date(2025, 12, 21), buck
    )
    assert kidding == primed_kidding == date(2026, 5, 20)
    await _event(farm_id, primed, ET, date(2025, 4, 1))
    await _event(farm_id, primed, ET, date(2025, 4, 26))
    second_doses: dict[int, int] = {}
    for animal, record in ((doe, breeding), (primed, primed_breeding)):
        duties = await _pre_kidding_duties(farm_id, record)
        assert [duty.title_key for duty in duties] == [
            "pre_kidding_vaccine",
            "pre_kidding_vaccine_booster",
        ]
        assert [duty.due_date for duty in duties] == [date(2026, 4, 10), date(2026, 4, 25)]
        for duty in duties:
            event = await _record_pre_kidding(client, headers, animal, duty, duty.due_date)
            assert event["schedule_template_name"] == PRE_KIDDING
        second_doses[animal] = json_int(event["id"])
    await age_animal_introduction(farm_id, date(2025, 12, 1))

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    et_hs = await _round(farm_id, "et_hs_premonsoon_round", year=2026)
    assert {doe, primed} <= set(await round_target_ids(et_hs.id))
    assert {doe, primed} <= await _covered(et_hs.id, ET)
    assert not {doe, primed} & await _covered(et_hs.id, HS)
    async with get_sessionmaker()() as db:
        cited = dict(
            (
                await db.execute(
                    select(
                        HealthRoundCoverage.animal_id, HealthRoundCoverage.health_event_id
                    ).where(
                        HealthRoundCoverage.task_id == et_hs.id,
                        HealthRoundCoverage.component == ET,
                        HealthRoundCoverage.animal_id.in_([doe, primed]),
                    )
                )
            )
            .tuples()
            .all()
        )
    assert cited == second_doses

    for record in (breeding, primed_breeding):
        kidded = await post_kidding(client, headers, record, kidding.isoformat())
        assert kidded.status_code == 201, kidded.text

    freeze_business_date(monkeypatch, date(2026, 6, 1))
    await run_ensure(farm_id)
    june = await _young_stock_round(farm_id, BOOSTER, ET, "June", 2026)
    assert june is None or not {doe, primed} & set(await round_target_ids(june.id))

    doses = await _et_containing_doses(farm_id, doe)
    assert doses == [(date(2026, 4, 10), PRE_KIDDING), (date(2026, 4, 25), PRE_KIDDING)]
    assert all(kidding - timedelta(weeks=6) <= day < kidding for day, _name in doses)
    primed_this_year = [
        name for day, name in await _et_containing_doses(farm_id, primed) if day.year == 2026
    ]
    assert primed_this_year == [PRE_KIDDING, PRE_KIDDING]

    q4 = _squash(_decision_sections(_page())["Q4"])
    assert (
        f"and no ET booster round lists her afterwards: {COUNT_WORD[len(doses)]} "
        "ET-containing doses"
    ) in q4
    # Before hfu-08: the round's ET and the June booster on top of the two.
    assert f"{COUNT_WORD[len(doses) + 2]} ET-containing doses in about seven weeks" in q4
    assert "three in the last six weeks of pregnancy and one about two weeks after kidding" in q4
    assert "if that May dose was her only recorded ET dose" in q4


async def test_q4_a_second_pre_kidding_dose_just_after_1_may_leaves_her_two_doses_too(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Served 28 Dec 2025, due 27 May 2026: pre-kidding doses on 17 April and
    2 May.

    hfu-08 re-baseline (register Q4). Before, the second, recorded while
    the May ET + HS round was open and before its ET, credited nothing, so
    the round's ET followed on 3 May (on the vet's order) and the June ET
    booster round asked again: four ET-containing doses over about six
    weeks. Now the round credits her ET from the 17 April dose when it is
    declared (a lone first dose whose booster date, 15 May, is still ahead
    and whose repeat reaches the next May round), the 2 May dose completes
    her course, and no June ET booster round lists her: two, as the page
    says."""
    headers, farm_id = await _farm(client, created=date(2025, 12, 1))
    buck = json_int((await make_breeding_animal(client, headers, "Q4L-BUCK", sex="M"))["id"])
    doe, breeding, kidding = await _pregnancy(client, headers, "Q4L-DOE", date(2025, 12, 28), buck)
    assert kidding == date(2026, 5, 27)
    first, second = await _pre_kidding_duties(farm_id, breeding)
    assert (first.due_date, second.due_date) == (date(2026, 4, 17), date(2026, 5, 2))
    first_dose = await _record_pre_kidding(client, headers, doe, first, first.due_date)
    await age_animal_introduction(farm_id, date(2025, 12, 1))

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    et_hs = await _round(farm_id, "et_hs_premonsoon_round", year=2026)
    assert doe in await round_target_ids(et_hs.id)
    assert doe in await _covered(et_hs.id, ET)
    assert doe not in await _covered(et_hs.id, HS)
    async with get_sessionmaker()() as db:
        cited = (
            await db.execute(
                select(HealthRoundCoverage.health_event_id).where(
                    HealthRoundCoverage.task_id == et_hs.id,
                    HealthRoundCoverage.component == ET,
                    HealthRoundCoverage.animal_id == doe,
                )
            )
        ).scalar_one()
    assert cited == json_int(first_dose["id"])
    await _record_pre_kidding(client, headers, doe, second, second.due_date)
    assert doe in await _covered(et_hs.id, ET)

    freeze_business_date(monkeypatch, date(2026, 6, 1))
    await run_ensure(farm_id)
    june = await _young_stock_round(farm_id, BOOSTER, ET, "June", 2026)
    assert june is None or doe not in await round_target_ids(june.id)

    doses = await _et_containing_doses(farm_id, doe)
    assert doses == [(date(2026, 4, 17), PRE_KIDDING), (date(2026, 5, 2), PRE_KIDDING)]
    q4 = _squash(_decision_sections(_page())["Q4"])
    assert (
        "is credited by the round from the first, whose booster date is still ahead, so she "
        "too gets her two pre-kidding doses only"
    ) in q4
    assert (
        f"the doe whose second dose fell just after 1 May also got "
        f"{COUNT_WORD[len(doses) + 2]}, over about six weeks"
    ) in q4


# ---------------------------------------------------------------------------
# Round 2: when "the first monthly sweep" really comes
# ---------------------------------------------------------------------------
async def test_a_release_landing_after_1_december_issues_that_months_booster_rounds_that_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The page's deadline rule: "If it lands later, a deadline given as 'the
    first monthly sweep' moves to the 1st of the month after it is deployed."

    The sweep runs within minutes of a deployment and issues the CURRENT
    month's kids' and booster rounds at once (cadence._ensure_young_stock_rounds:
    the anchor is the month's 1st, due date and snapshot the sweep's day).
    A release landing on 15 December 2026 puts December's ET and FMD booster
    rounds on the board on 15 December, listing the adults of Q2 whose only
    recorded dose came from a November 2026 dose: not on 1 January 2027, the
    date the page's rule gives the vet (health-07: Goat Pox, the old Q3
    example, has no booster round). One landing on 27 November (before the
    page's "1 Dec 2026") puts November's booster rounds on the board that
    day. The Q2, Q3 and Q6 deadline is the day the release is deployed."""
    headers, farm_id = await _farm(client, created=date(2026, 12, 1))
    adult = await _adult(client, headers, "DEPLOY-15DEC")
    await _event(farm_id, adult, ET, date(2026, 11, 5))
    await _event(farm_id, adult, "FMD", date(2026, 11, 5))
    await _event(farm_id, adult, "Goat Pox", date(2026, 11, 5))
    await age_animal_introduction(farm_id, date(2026, 12, 1))
    freeze_business_date(monkeypatch, date(2026, 12, 15))
    await run_ensure(farm_id)
    assert await _young_stock_round(farm_id, BOOSTER, "Goat Pox", "December", 2026) is None
    for programme in (ET, "FMD"):
        december = await _young_stock_round(farm_id, BOOSTER, programme, "December", 2026)
        assert december is not None, programme
        assert december.due_date == date(2026, 12, 15), programme
        assert await round_target_ids(december.id) == [adult], programme

    early = await owner_with_farm(client, email="early-release@farm.in", farm_name="Beta Farm")
    early_farm = int(early["X-Farm-Id"])
    await age_farm_creation(early_farm, date(2026, 11, 1))
    early_adult = await _adult(client, early, "DEPLOY-27NOV")
    await _event(early_farm, early_adult, "FMD", date(2026, 10, 10))
    await age_animal_introduction(early_farm, date(2026, 11, 1))
    freeze_business_date(monkeypatch, date(2026, 11, 27))
    await run_ensure(early_farm)
    november = await _young_stock_round(early_farm, BOOSTER, "FMD", "November", 2026)
    assert november is not None
    assert november.due_date == date(2026, 11, 27)
    assert await round_target_ids(november.id) == [early_adult]

    intro = _squash(_page().split("\n## ", 1)[0])
    assert "moves to the 1st of the month after it is deployed" not in intro, (
        "The page tells the vet that a release landing after 1 December moves the "
        "'first monthly sweep' deadline (Q2, Q3, Q6) to the 1st of the following month, "
        "but the first sweep after deployment issues that month's kids' and booster "
        "rounds on the deployment day itself (15 Dec 2026 here, not 1 Jan 2027)."
    )


# ---------------------------------------------------------------------------
# Round 2: Q3 and Q1 through a real purchase batch
# ---------------------------------------------------------------------------
async def _batch_animals(batch_id: int) -> list[int]:
    async with get_sessionmaker()() as db:
        return sorted(
            (
                await db.execute(select(Animal.id).where(Animal.purchase_batch_id == batch_id))
            ).scalars()
        )


async def test_q3_a_released_batchs_lone_quarantine_goat_pox_dose_gets_the_booster_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q3. Before health-07 a Goat Pox booster round listed released
    purchases after their day-30 quarantine dose. health-07 re-baseline
    (register Q3): live Goat Pox has no booster, so a batch bought on 1 Jan
    2026 (Goat Pox on 31 Jan, day 30; FMD on 10 Feb, day 40; released on
    day 45) is in no Goat Pox booster round: its day-30 dose is the whole
    course. The lone day-40 FMD dose is credited by the 1 March FMD round
    until its booster date (10 March, 28 days on)."""
    headers, farm_id = await _farm(client, created=date(2025, 12, 1))
    batch_id = await purchase_batch(client, headers, date(2026, 1, 1), count=2)
    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    animals = await _batch_animals(batch_id)
    assert len(animals) == 2
    await age_animal_introduction(farm_id, date(2026, 1, 1))

    freeze_business_date(monkeypatch, date(2026, 3, 1))
    await run_ensure(farm_id)
    assert await _young_stock_round(farm_id, BOOSTER, "Goat Pox", "March", 2026) is None
    march_fmd = await _round(farm_id, "fmd_vaccination_round", month="March", year=2026)
    assert await _covered(march_fmd.id, "FMD") == set(animals)


async def test_q1_a_quarantine_day_4_drench_is_credited_by_january_and_asked_again_in_june(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q1's deworming example through a real batch, a year earlier.
    cadence-jan27 re-baseline: the January round is gone, so the example is
    the June round, now the only herd deworming round. health-07 re-baseline
    (register Q1): Deworming has no repeat interval, so the 1 Jun 2026 round
    lists a batch bought on 1 Apr 2026, drenched on day 4 and released on
    day 45, and credits no drench: it is worked as a check."""
    headers, farm_id = await _farm(client, created=date(2026, 4, 1))
    batch_id = await purchase_batch(client, headers, date(2026, 4, 1), count=2)
    await work_quarantine_protocol(client, headers, farm_id, batch_id)
    animals = await _batch_animals(batch_id)
    await age_animal_introduction(farm_id, date(2026, 4, 1))

    freeze_business_date(monkeypatch, date(2026, 6, 1))
    await run_ensure(farm_id)
    june = await _round(farm_id, "deworming_round", month="June", year=2026)
    assert await round_target_ids(june.id) == animals
    assert await _covered(june.id, "Deworming") == set()

    freeze_business_date(monkeypatch, date(2027, 6, 1))
    await run_ensure(farm_id)
    next_june = await _round(farm_id, "deworming_round", month="June", year=2027)
    assert await round_target_ids(next_june.id) == animals
    assert await _covered(next_june.id, "Deworming") == set()
    assert [task.id for task in await herd_rounds(farm_id, "deworming_round")] == [
        june.id,
        next_june.id,
    ]
    q1 = _squash(_decision_sections(_page())["Q1"])
    assert "Since health-07 the Deworming template has no repeat interval" in q1


# ---------------------------------------------------------------------------
# Round 3: the deployment-day windows, HS for young kids, deworming closure
# ---------------------------------------------------------------------------
async def test_q2_a_late_november_release_lists_lone_doses_from_6_february_to_11_october(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q2: "A release deployed in late November issues November's booster
    rounds that day, for lone doses given 6 February to 11 October 2026"
    (health-07: the boosters are 28 days on; hfu-08: the 240-day catch-up,
    6 June with 120 days).

    Released on 27 Nov 2026: November's FMD and ET booster rounds are due
    that day and list the lone doses of 6 Feb and 11 Oct, not 5 Feb or
    12 Oct. A second sweep that day and one the next day add no second
    round. December's rounds, on 1 Dec, take the 12 Oct dose; the 5 Feb
    dose (more than 268 days before November's 1st) is never listed."""
    headers, farm_id = await _farm(client, created=date(2026, 11, 1))
    doses = {
        "5FEB": date(2026, 2, 5),
        "6FEB": date(2026, 2, 6),
        "11OCT": date(2026, 10, 11),
        "12OCT": date(2026, 10, 12),
    }
    animals: dict[tuple[str, str], int] = {}
    for programme in ("FMD", ET):
        for label, on in doses.items():
            animal = await _adult(client, headers, f"Q2-LATE-{programme[:3]}-{label}")
            await _event(farm_id, animal, programme, on)
            animals[(programme, label)] = animal
    await age_animal_introduction(farm_id, date(2026, 11, 1))

    deployed = freeze_business_date(monkeypatch, date(2026, 11, 27))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    freeze_business_date(monkeypatch, date(2026, 11, 28))
    await run_ensure(farm_id)
    for programme in ("FMD", ET):
        november = await _young_stock_round(farm_id, BOOSTER, programme, "November", 2026)
        assert november is not None, programme
        assert november.due_date == deployed, programme
        assert set(await round_target_ids(november.id)) == {
            animals[(programme, "6FEB")],
            animals[(programme, "11OCT")],
        }, programme

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    for programme in ("FMD", ET):
        december = await _young_stock_round(farm_id, BOOSTER, programme, "December", 2026)
        assert december is not None, programme
        assert december.due_date == date(2026, 12, 1), programme
        listed = set(await round_target_ids(december.id))
        assert animals[(programme, "12OCT")] in listed, programme
        assert animals[(programme, "5FEB")] not in listed, programme
        assert await _rounds_listing(farm_id, animals[(programme, "5FEB")], programme) == []


async def test_q6_a_kids_round_declared_on_15_december_takes_only_kids_due_by_the_8th(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q6, COHORT_LEAD_DAYS: "a month's round takes animals due up to the
    8th, also when it is declared later in the month (on the deployment
    day) ... An animal due after the 8th waits for next month's round, up to
    about 3 weeks late."

    Released on 15 Dec 2026 (health-07 ages: FMD, PPR and Goat Pox at 4
    months, ET at 2): December's 4-month round takes the kid 4 months old on
    8 Dec but not the one 4 months old on 9 Dec, already six days past due;
    the 2-month ET round likewise takes 8 Dec and not 9 Dec. January's
    rounds, due 1 Jan 2027, take the 9 Dec kids (23 days late) and a kid
    whose date is 8 Jan (7 days before its age), not one due on 9 Jan."""
    headers, farm_id = await _farm(client, created=date(2026, 12, 1))
    await _adult(client, headers, "Q6-ADULT")
    born = {
        "4M-8DEC": date(2026, 8, 8),
        "4M-9DEC": date(2026, 8, 9),
        "4M-8JAN": date(2026, 9, 8),
        "4M-9JAN": date(2026, 9, 9),
        "2M-8DEC": date(2026, 10, 8),
        "2M-9DEC": date(2026, 10, 9),
    }
    kids = {
        label: json_int((await make_kid(client, headers, f"Q6-{label}", sex="F", born=on))["id"])
        for label, on in born.items()
    }
    await age_animal_introduction(farm_id, date(2026, 12, 1))

    deployed = freeze_business_date(monkeypatch, date(2026, 12, 15))
    await run_ensure(farm_id)
    four = await _young_stock_round(farm_id, FIRST_DOSE, "FMD", "December", 2026)
    assert four is not None and four.due_date == deployed
    assert components_of(four) == ["FMD", "PPR", "Goat Pox"]
    december_four = set(await round_target_ids(four.id))
    assert kids["4M-8DEC"] in december_four
    assert kids["4M-9DEC"] not in december_four
    et = await _young_stock_round(farm_id, FIRST_DOSE, ET, "December", 2026)
    assert et is not None and et.due_date == deployed
    december_et = set(await round_target_ids(et.id))
    assert kids["2M-8DEC"] in december_et
    assert kids["2M-9DEC"] not in december_et

    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    january = await _young_stock_round(farm_id, FIRST_DOSE, "FMD", "January", 2027)
    assert january is not None and january.due_date == date(2027, 1, 1)
    january_four = set(await round_target_ids(january.id))
    assert {kids["4M-9DEC"], kids["4M-8JAN"]} <= january_four
    assert kids["4M-9JAN"] not in january_four
    january_et = await _young_stock_round(farm_id, FIRST_DOSE, ET, "January", 2027)
    assert january_et is not None
    assert kids["2M-9DEC"] in await round_target_ids(january_et.id)


async def test_q5_kids_under_four_months_on_1_may_get_their_first_hs_next_may(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q5: "They get ET from the 2-month kids' round and its booster, but HS
    only at the next May round, when they are 12 to 16 months old."

    On 1 May 2026 a kid born 2 Jan 2026 (a day short of 4 months) and one
    born 30 Apr are left out of the ET + HS round. Each is listed by a
    kids' ET round (May's and September's catch-ups: health-07 gives ET at 2
    months). No round asks either for HS until the 1 May 2027 ET + HS round,
    which lists both, at 16 and 12 months.

    herd-vaccines-01-cadence re-baseline (register Q5: HS conditional, off by
    default): the 1 May rounds ask ET only, so no round ever asks either kid
    for HS; the 1 May 2027 round lists both for ET."""
    headers, farm_id = await _farm(client, created=date(2026, 4, 1))
    adult = await _adult(client, headers, "Q5-HS-ADULT")
    older = json_int(
        (await make_kid(client, headers, "Q5-HS-2JAN", sex="F", born=date(2026, 1, 2)))["id"]
    )
    newborn = json_int(
        (await make_kid(client, headers, "Q5-HS-30APR", sex="M", born=date(2026, 4, 30)))["id"]
    )
    await age_animal_introduction(farm_id, date(2026, 4, 1))

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    may_2026 = await _round(farm_id, "et_hs_premonsoon_round", year=2026)
    assert await round_target_ids(may_2026.id) == [adult]
    may_et = await _young_stock_round(farm_id, FIRST_DOSE, ET, "May", 2026)
    assert may_et is not None
    assert older in await round_target_ids(may_et.id)

    for day in (date(2026, 9, 1), date(2026, 11, 1), date(2027, 1, 1)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    september_et = await _young_stock_round(farm_id, FIRST_DOSE, ET, "September", 2026)
    assert september_et is not None
    assert newborn in await round_target_ids(september_et.id)
    for kid in (older, newborn):
        assert await _rounds_listing(farm_id, kid, HS) == []

    freeze_business_date(monkeypatch, date(2027, 5, 1))
    await run_ensure(farm_id)
    may_2027 = await _round(farm_id, "et_hs_premonsoon_round", year=2027)
    assert HS not in components_of(may_2027)
    for kid in (older, newborn):
        assert await _rounds_listing(farm_id, kid, HS) == []
        assert may_2027.id in [task.id for task in await _rounds_listing(farm_id, kid, ET)]


async def _record_round_drench(
    client: httpx.AsyncClient, headers: Headers, task_id: int, *, bucket: str, on: date
) -> httpx.Response:
    """Drench one pen against a herd deworming round, as the health form does."""
    reviewed = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": "Deworming",
        },
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    return await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": bucket,
            "expected_animal_ids": reviewed.json()["target_animal_ids"],
            "type": "DEWORMING",
            "disease_target": "Deworming",
            "schedule_template_name": "Deworming",
            "task_id": task_id,
            "date": on.isoformat(),
        },
        headers=headers,
    )


async def test_q8_a_deworming_round_listing_a_kid_closes_only_once_it_is_drenched_or_excluded(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q8: "A round closes only when each listed animal is drenched or
    excluded with a reason." cadence-jan27 re-baseline: the January round is
    gone, so the round is June's. health-07 re-baseline: it lists goats from 2
    months (the Deworming template's age), so the 1 Jun 2026 round lists a
    kid born on 1 Apr and leaves out one born on 28 May. Drenching the
    adults' pen leaves the round pending; an exclusion without a reason is
    refused; one with a reason closes it."""
    headers, farm_id = await _farm(client, created=date(2026, 5, 1))
    adult = await _adult(client, headers, "Q8-ADULT")
    newborn = json_int(
        (await make_kid(client, headers, "Q8-KID", sex="F", born=date(2026, 4, 1)))["id"]
    )
    too_young = json_int(
        (await make_kid(client, headers, "Q8-NEWBORN", sex="F", born=date(2026, 5, 28)))["id"]
    )
    await age_animal_introduction(farm_id, date(2026, 5, 1))
    freeze_business_date(monkeypatch, date(2026, 6, 1))
    await run_ensure(farm_id)
    june = await _round(farm_id, "deworming_round", month="June", year=2026)
    assert await round_target_ids(june.id) == sorted([adult, newborn])
    assert too_young not in await round_target_ids(june.id)

    drenched = await _record_round_drench(
        client, headers, june.id, bucket="FOUNDATION", on=date(2026, 6, 2)
    )
    assert drenched.status_code == 201, drenched.text
    assert await _covered(june.id, "Deworming") == {adult}
    async with get_sessionmaker()() as db:
        pending = await db.get(Task, june.id)
        assert pending is not None and pending.status == "PENDING"

    no_reason = await client.post(
        f"/api/health/rounds/{june.id}/exclusions",
        json={"animal_ids": [newborn], "reason": ""},
        headers=headers,
    )
    assert no_reason.status_code == 422, no_reason.text
    excluded = await client.post(
        f"/api/health/rounds/{june.id}/exclusions",
        json={"animal_ids": [newborn], "reason": "FAMACHA 2 and a clean dung count: no drench"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text
    async with get_sessionmaker()() as db:
        closed = await db.get(Task, june.id)
        assert closed is not None and closed.status == "DONE"


async def test_a_booster_round_with_nobody_due_on_the_1st_comes_later_that_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The intro: "From then on each month's rounds come on its 1st." A
    month's young-stock round is issued by the first sweep that finds
    somebody to dose (_ensure_young_stock_rounds): with no lone FMD dose on
    1 Jan 2027 there is no January FMD booster round; a camp dose of 1 Dec
    2026 recorded later (booster date 29 Dec) puts January's round on the
    board on the next sweep, due that day (10 Jan), and it is not issued
    again. health-07: the example was Goat Pox's booster round until Goat
    Pox lost its booster (register Q3)."""
    headers, farm_id = await _farm(client, created=date(2026, 12, 1))
    adult = await _adult(client, headers, "LATE-CAMP")
    await age_animal_introduction(farm_id, date(2026, 12, 1))
    freeze_business_date(monkeypatch, date(2027, 1, 1))
    await run_ensure(farm_id)
    assert await _young_stock_round(farm_id, BOOSTER, "FMD", "January", 2027) is None

    await _event(farm_id, adult, "FMD", date(2026, 12, 1))
    for day in (date(2027, 1, 10), date(2027, 1, 11)):
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    january = await _young_stock_round(farm_id, BOOSTER, "FMD", "January", 2027)
    assert january is not None
    assert january.due_date == date(2027, 1, 10)
    assert await round_target_ids(january.id) == [adult]
    # hfu-18 R6: the intro says so.
    intro = _squash(_page().split("\n## ", 1)[0])
    assert (
        "each month's rounds come on its 1st, or on the first later sweep that month that "
        "finds somebody due"
    ) in intro


# ---------------------------------------------------------------------------
# hfu-18: Q4 from the deployment day (review r3 #19)
# ---------------------------------------------------------------------------
async def test_q4_a_pregnant_does_december_booster_round_leaves_her_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reviewer r3's scenario through the APIs. A doe served on 23 Jul 2026
    is confirmed pregnant, due 20 Dec 2026; her only ET dose is a camp dose
    on 1 Nov. Both pre-kidding ET + TT duties are closed as the farm closes
    them (10 and 25 Nov).

    hfu-08 re-baseline (register Q4). Before, the first sweep of December
    put December's ET booster round on the board and it listed her
    (_booster_due counted only the ET template, and the round rule has no
    pregnancy exclusion): a fourth ET-containing dose in 30 days, 19 days
    before kidding. Now the 25 Nov pre-kidding dose completes her course
    (24 days after the camp dose), so the round does not list her; and her
    vaccine quiet period (in_vaccine_quiet_period) starts on 7 Dec, inside
    the round's first week, which would leave her out in any case."""
    headers, farm_id = await _farm(client, created=date(2026, 11, 1))
    buck = json_int((await make_breeding_animal(client, headers, "Q4D-BUCK", sex="M"))["id"])
    doe, breeding, kidding = await _pregnancy(client, headers, "Q4D-DOE", date(2026, 7, 23), buck)
    assert kidding == date(2026, 12, 20)
    await _event(farm_id, doe, ET, date(2026, 11, 1))
    duties = await _pre_kidding_duties(farm_id, breeding)
    assert [duty.due_date for duty in duties] == [date(2026, 11, 10), date(2026, 11, 25)]
    for duty in duties:
        # health-fu-03: 10 November is nine days after her 1 November camp
        # ET dose, so the farm records it on the vet's order
        # (et_repeat_acknowledged); 25 November is 15 days after that.
        event = await _record_pre_kidding(
            client, headers, doe, duty, duty.due_date, et_repeat_acknowledged=True
        )
        assert event["schedule_template_name"] == PRE_KIDDING
    await age_animal_introduction(farm_id, date(2026, 11, 1))
    assert await _bucket_of(doe) in ("PREGNANCY_EARLY", "PREGNANCY_LATE")

    freeze_business_date(monkeypatch, date(2026, 12, 1))
    await run_ensure(farm_id)
    december = await _young_stock_round(farm_id, BOOSTER, ET, "December", 2026)
    assert december is None or doe not in await round_target_ids(december.id)

    doses = await _et_containing_doses(farm_id, doe)
    assert doses == [
        (date(2026, 11, 1), ET),
        (date(2026, 11, 10), PRE_KIDDING),
        (date(2026, 11, 25), PRE_KIDDING),
    ]
    assert (date(2026, 12, 1) - doses[0][0]).days == 30
    assert (kidding - date(2026, 12, 1)).days == 19

    sections = _decision_sections(_page())
    q4 = sections["Q4"]
    deadline = _field(q4, "Deadline")
    assert deadline.startswith("The day the release is deployed (its first sweep)"), deadline
    assert "1 May 2027 (ET + HS), then 1 June 2027" in deadline
    current = _squash(_field(q4, "Current behaviour"))
    assert "`_booster_due` in `backend/app/services/young_stock.py`" in current
    assert "the 1 December 2026 ET booster round does not list her" in current
    # herd-round-deferrals-and-spacing re-baseline (R13): the round's first
    # week no longer decides; a deferral row leaves her out from the day her
    # quiet period starts.
    assert (
        "her quiet period starts on 7 December, and had the round listed her, a deferral row "
        "would leave her out from that day"
    ) in current
    assert "with a QUIET_PERIOD row from the day her quiet period starts" in current
    # Before hfu-08 the round listed her: a fourth dose.
    assert (
        f"{COUNT_WORD[len(doses) + 1]} ET-containing doses in 30 days, the last 19 days before "
        "kidding"
    ) in current
