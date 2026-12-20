"""hfu-08 verification round 1: the kids' rounds count an early course
exactly when the kid's schedule page does.

Register Q6 and H07-VALUES (2): a dose below a programme's valid window
counts as an early course's primary only for an inactivated programme with
a booster (FMD, ET), only with a dated booster 14 to 42 days after it, and
for ET only when the kid's dam did not protect it (no ET-containing dose 14
to 56 days before kidding that came at least 14 days after an earlier one)
or is not recorded. The schedule page reads the dam's protection through
health.et_dam_protection and the doses through load_dose_evidence and
record_programme_names (hfu-09's one evidence rule): an "ET + TT" vial
recorded under Tetanus, or an "ET + HS" under HS, is ET; an unlinked record
whose text names no programme ("Covexin 8", Telugu-only text, "PPR + Goat
Pox") is not.

The round-1 build decided the early course in SQL by an approximation of
that reading (young_stock._dam_et_protected): it missed the TT- or
HS-linked vial (the 2-month ET round then left out a protected dam's kid
whose schedule shows ET overdue) and read every unlinked dam record as
possible ET (the August booster round then left out an unprotected dam's
kid whose schedule shows the day-35 booster due). One boolean fed both the
first-dose cohort and the booster cohort, which need opposite errors, so no
approximation is safe: the course now loads the doses the schedule's own
counting counts (young_stock.with_early_courses over
health.counted_schedule_doses) for every animal with an early-course-shaped
record, and a programme with an early course refuses to build its
predicates without them.

Every business date is pinned (tests/business_day.pin_business_day for the
schedule reads and the sweeps) and every dose has a fixed date. Kids are
born 20 June 2026: the day-7 ET dose is 27 June with its booster due
25 July (day 35), the August booster round asks a booster due by
8 August, and the 2-month ET round is September's.
"""

from __future__ import annotations

import ast
import runpy
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import product
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select, update

from app.db import get_sessionmaker
from app.models import Animal, HealthEvent, HealthRoundCoverage, VaccineTemplate
from app.services.health import vaccination_schedule_for_animal
from app.services.young_stock import lacks_valid_dose, load_course

from .business_day import pin_business_day
from .test_cadence import herd_rounds, make_animal, run_ensure
from .test_health_event_void import vaccine
from .test_hfu_08_independent import (
    ADULT_DOB,
    BOOSTER_KEY,
    FIRST_DOSE_KEY,
    GAP_REPORT,
    MONTHS,
    month_round_targets,
    swept_farm,
)
from .test_young_stock_course import make_kid, seed_dose
from .type_helpers import Headers, json_int

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
HS = "Haemorrhagic Septicaemia (HS)"
PRE_KIDDING = "ET + TT pre-kidding"
BORN = date(2026, 6, 20)
DAY_7 = BORN + timedelta(days=7)
DAY_35 = BORN + timedelta(days=35)
AUGUST = date(2026, 8, 1)
SEPTEMBER = date(2026, 9, 1)
BACKEND = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Shape:
    """One VACCINE record: the template it is linked to (None: unlinked),
    its target and product, the template name typed for an unlinked one,
    and whether it was voided."""

    linked: str | None
    target: str | None
    product: str | None
    recorded: str | None = None
    voided: bool = False


async def record(
    farm_id: int,
    animal_id: int,
    on: date,
    shape: Shape,
    *,
    next_due: date | None = None,
    event_type: str = "VACCINE",
) -> int:
    """``shape`` as a stored record (as the record route stores one)."""
    async with get_sessionmaker()() as db:
        template = (
            (
                await db.execute(
                    select(VaccineTemplate).where(VaccineTemplate.name == shape.linked)
                )
            ).scalar_one()
            if shape.linked
            else None
        )
        event = HealthEvent(
            farm_id=farm_id,
            animal_id=animal_id,
            date=on,
            type=event_type,
            disease_target=shape.target,
            product_name=shape.product,
            schedule_template_name=template.name if template else shape.recorded,
            schedule_template_id=template.id if template else None,
            next_due_date=next_due,
            next_due_authority="Farm vet" if next_due is not None else None,
        )
        db.add(event)
        await db.commit()
        event_id = event.id
        if shape.voided:
            await db.execute(
                update(HealthEvent)
                .where(HealthEvent.id == event_id)
                .values(voided_at=datetime(2026, 7, 1), void_reason="Entered on the wrong goat")
            )
            await db.commit()
        return event_id


ET_LINKED = Shape(ET, ET, None)


async def adult_doe(client: httpx.AsyncClient, headers: Headers, tag: str) -> int:
    return json_int((await make_animal(client, headers, tag, estimated_dob=ADULT_DOB))["id"])


async def kid_of(
    client: httpx.AsyncClient,
    headers: Headers,
    farm_id: int,
    tag: str,
    dam: int | None,
    *,
    early: Shape | None = ET_LINKED,
) -> int:
    """A doeling born 20 June 2026 to ``dam`` (None: no dam recorded), with
    a day-7 dose of ``early`` carrying the vet's day-35 booster date."""
    kid = json_int((await make_kid(client, headers, tag, sex="F", born=BORN))["id"])
    if dam is not None:
        async with get_sessionmaker()() as db:
            await db.execute(update(Animal).where(Animal.id == kid).values(dam_id=dam))
            await db.commit()
    if early is not None:
        await record(farm_id, kid, DAY_7, early, next_due=DAY_35)
    return kid


async def et_rows(kids: dict[str, int], day: date) -> dict[str, tuple[object, ...]]:
    """Each kid's ET schedule row on ``day``: (status, next due, the latest
    counted dose, below_min_age_dose)."""
    rows: dict[str, tuple[object, ...]] = {}
    async with get_sessionmaker()() as db:
        for tag, kid in kids.items():
            animal = await db.get(Animal, kid)
            assert animal is not None
            (row,) = [
                row
                for row in await vaccination_schedule_for_animal(db, animal)
                if row["template"].name == ET
            ]
            rows[tag] = (
                row["status"],
                row["next_due"],
                row["latest_dose_id"],
                row["below_min_age_dose"],
            )
    return rows


async def sweep_on(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> None:
    pin_business_day(monkeypatch, day)
    await run_ensure(farm_id)


async def august_and_september(
    monkeypatch: pytest.MonkeyPatch, farm_id: int
) -> tuple[set[int], set[int]]:
    """The August ET booster round's and the September 2-month ET round's
    targets (empty when nobody was due)."""
    await sweep_on(monkeypatch, farm_id, AUGUST)
    booster = await month_round_targets(farm_id, BOOSTER_KEY, [ET], AUGUST)
    await sweep_on(monkeypatch, farm_id, SEPTEMBER)
    first = await month_round_targets(farm_id, FIRST_DOSE_KEY, [ET], SEPTEMBER)
    return booster, first


# ---------------------------------------------------------------------------
# T14: the rounds follow the schedule for every dam and kid shape
# ---------------------------------------------------------------------------
EARLIER = {
    "et-linked": Shape(ET, ET, None),
    "fmd-linked": Shape("FMD", "FMD", "Raksha Ovac"),
    "tt-linked-et-tt": Shape(TT, "ET + TT", "ET + TT vial"),
    "hs-linked-et-hs": Shape(HS, "ET + HS", None),
    "pre-kidding": Shape(PRE_KIDDING, "ET + TT", None),
    "unlinked-ppr-pox": Shape(None, "PPR + Goat Pox", None),
    "unlinked-et-text": Shape(None, "ET + TT", None),
    "voided-et": Shape(ET, ET, None, voided=True),
}
WINDOW = {
    "et-linked": Shape(ET, ET, None),
    "tt-linked-et-tt": Shape(TT, "ET + TT", "ET + TT vial"),
    "hs-linked-et-hs": Shape(HS, "ET + HS", None),
    "fmd-linked-raksha": Shape("FMD", "FMD", "Raksha Ovac"),
    "unlinked-telugu": Shape(None, None, "గాలికుంటు టీకా"),
    "unlinked-covexin": Shape(None, None, "Covexin 8"),
    "unlinked-ppr-pox": Shape(None, "PPR + Goat Pox", None),
    "unlinked-recorded-fmd-et-text": Shape(None, "ET + TT", None, recorded="FMD"),
    "unlinked-recorded-et": Shape(None, None, None, recorded=ET),
    "pre-kidding": Shape(PRE_KIDDING, "ET + TT", None),
    "voided-et": Shape(ET, ET, None, voided=True),
    "glued-underscore-product": Shape("FMD", "FMD", "ET_TT"),
}
KIDS = {
    "et-linked": Shape(ET, ET, None),
    "tt-linked-et-tt": Shape(TT, "ET + TT", "ET + TT vial"),
}


async def test_the_rounds_follow_the_schedule_for_every_dam_and_kid_shape(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T14 (I7, I8, I9): each dam has one earlier record (50 days before
    kidding; 300 for the unlinked seller's 'PPR + Goat Pox' card) and one
    30 days before kidding; each kid a day-7 dose with the vet's day-35
    booster date. For all 192 kids: the August booster round lists the kid
    exactly when its schedule counts the early course with the booster due
    by 8 August, and the September 2-month round exactly when its schedule
    counts no ET dose."""
    headers, farm_id = await swept_farm(client)
    kids: dict[str, int] = {}
    for index, (earlier, window, kid_shape) in enumerate(product(EARLIER, WINDOW, KIDS)):
        dam = await adult_doe(client, headers, f"D{index:03d}")
        earlier_on = BORN - timedelta(days=300 if earlier == "unlinked-ppr-pox" else 50)
        await record(farm_id, dam, earlier_on, EARLIER[earlier])
        await record(farm_id, dam, BORN - timedelta(days=30), WINDOW[window])
        kids[f"{earlier}/{window}/{kid_shape}"] = await kid_of(
            client, headers, farm_id, f"K{index:03d}", dam, early=KIDS[kid_shape]
        )
    assert len(kids) == 192
    pin_business_day(monkeypatch, AUGUST)
    schedule = await et_rows(kids, AUGUST)
    booster, first = await august_and_september(monkeypatch, farm_id)
    wrong: list[str] = []
    counted = 0
    for shape, kid in kids.items():
        status, next_due, latest, below = schedule[shape]
        early_counts = latest is not None
        counted += early_counts
        expect_booster = (
            early_counts and isinstance(next_due, date) and next_due <= AUGUST + timedelta(days=7)
        )
        expect_first = not early_counts
        if (kid in booster, kid in first) != (expect_booster, expect_first):
            wrong.append(
                f"{shape}: schedule {status} next {next_due} latest {latest} below {below}; "
                f"August booster {kid in booster}, September 2-month {kid in first}"
            )
    assert not wrong, "\n".join(wrong)
    # Both outcomes occur: the corpus is no vacuous agreement.
    assert 0 < counted < len(kids)


# ---------------------------------------------------------------------------
# The dam's protection, as the schedule reads it
# ---------------------------------------------------------------------------
async def test_a_dam_protected_by_an_hs_linked_et_hs_vial_leaves_her_kid_its_2_month_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T16: the dam had ET 50 days before kidding and an 'ET + HS' vial 30
    days before it, recorded under Haemorrhagic Septicaemia (HS). Her kid's
    schedule reads her as protected (the day-7 dose was given too young),
    so the September 2-month ET round asks the kid."""
    headers, farm_id = await swept_farm(client)
    dam = await adult_doe(client, headers, "DAM-ET-HS")
    await seed_dose(farm_id, dam, ET, BORN - timedelta(days=50))
    await vaccine(client, headers, dam, BORN - timedelta(days=30), target="ET + HS", template=HS)
    kid = await kid_of(client, headers, farm_id, "KID-OF-HS-DAM", dam)
    pin_business_day(monkeypatch, SEPTEMBER)
    ((status, _next, latest, below),) = (await et_rows({"kid": kid}, SEPTEMBER)).values()
    assert (status, latest, below) == ("OVERDUE", None, True)
    _booster, first = await august_and_september(monkeypatch, farm_id)
    assert kid in first


async def test_a_dam_with_fmd_doses_only_leaves_her_kid_its_early_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T17: the dam's only records are FMD doses (Raksha Ovac) 50 and 30
    days before kidding: she gave no ET cover, so her kid's day-7 ET course
    counts, as on its schedule: the August booster round asks the booster
    and the September 2-month round does not ask the kid (no 'every
    vaccine' reading of the dam)."""
    headers, farm_id = await swept_farm(client)
    dam = await adult_doe(client, headers, "DAM-FMD-ONLY")
    for days in (50, 30):
        await record(farm_id, dam, BORN - timedelta(days=days), Shape("FMD", "FMD", "Raksha Ovac"))
    kid = await kid_of(client, headers, farm_id, "KID-OF-FMD-DAM", dam)
    pin_business_day(monkeypatch, AUGUST)
    ((status, next_due, latest, below),) = (await et_rows({"kid": kid}, AUGUST)).values()
    assert (status, next_due, below) == ("OVERDUE", DAY_35, False)
    assert latest is not None
    booster, first = await august_and_september(monkeypatch, farm_id)
    assert kid in booster and kid not in first


@pytest.mark.parametrize(
    ("label", "window"),
    [
        ("covexin", Shape(None, None, "Covexin 8")),
        ("telugu-only", Shape(None, None, "గాలికుంటు టీకా")),
    ],
)
async def test_an_unidentified_dam_vaccine_leaves_her_kid_its_early_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, label: str, window: Shape
) -> None:
    """T18 and T30 (the critic's (a)): the dam had ET 200 days before
    kidding and, 30 days before it, an unlinked vaccine whose text names no
    programme ('Covexin 8' with no target; a Telugu-only product name). Her
    kid's schedule reads her as unprotected, so its day-7 ET course counts:
    on 1 August the schedule shows ET OVERDUE from the day-35 booster (25
    July), not a dose given too young, and the August booster round asks the
    kid as it asks the control kid (a dam with the ET dose alone); the
    September 2-month round asks neither."""
    headers, farm_id = await swept_farm(client)
    dam = await adult_doe(client, headers, f"DAM-{label.upper()}")
    control_dam = await adult_doe(client, headers, f"DAM-PLAIN-{label.upper()}")
    for mother in (dam, control_dam):
        await seed_dose(farm_id, mother, ET, BORN - timedelta(days=200))
    await record(farm_id, dam, BORN - timedelta(days=30), window)
    kids = {
        "kid": await kid_of(client, headers, farm_id, f"KID-{label.upper()}", dam),
        "control": await kid_of(
            client, headers, farm_id, f"KID-PLAIN-{label.upper()}", control_dam
        ),
    }
    pin_business_day(monkeypatch, AUGUST)
    rows = await et_rows(kids, AUGUST)
    for tag in kids:
        status, next_due, latest, below = rows[tag]
        assert (status, next_due, below) == ("OVERDUE", DAY_35, False), tag
        assert latest is not None, tag
    booster, first = await august_and_september(monkeypatch, farm_id)
    assert set(kids.values()) <= booster
    assert first.isdisjoint(kids.values())


@pytest.mark.parametrize("case", ["voided-tt-linked-vial", "deworming-in-the-window"])
async def test_a_record_that_is_no_et_dose_leaves_the_dam_unprotected(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """T20 (I9): the dam had ET 50 days before kidding, and 30 days before
    it either an 'ET + TT' vial under Tetanus that was voided (a voided
    record is no evidence) or a DEWORMING record (no vaccine). She did not
    protect her kid, so its early course counts."""
    headers, farm_id = await swept_farm(client)
    dam = await adult_doe(client, headers, "DAM-NO-COVER")
    await seed_dose(farm_id, dam, ET, BORN - timedelta(days=50))
    if case == "voided-tt-linked-vial":
        await record(
            farm_id,
            dam,
            BORN - timedelta(days=30),
            Shape(TT, "ET + TT", "ET + TT vial", voided=True),
        )
    else:
        await record(
            farm_id,
            dam,
            BORN - timedelta(days=30),
            Shape("Deworming", "Worms", "Fenbendazole"),
            event_type="DEWORMING",
        )
    kid = await kid_of(client, headers, farm_id, "KID-NO-COVER", dam)
    booster, first = await august_and_september(monkeypatch, farm_id)
    assert kid in booster and kid not in first


async def test_an_unprimed_doe_with_an_old_seller_card_did_not_protect_her_kid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T31 (the critic's (b)): an unprimed doe whose only other record is a
    seller's 'PPR + Goat Pox' card entered unlinked 300 days before kidding,
    and her first-ever ET dose 40 days before it. One ET dose is no
    protection (no earlier ET dose 14 days before it), so her kid's day-7
    course counts and the August booster round asks its booster."""
    headers, farm_id = await swept_farm(client)
    dam = await adult_doe(client, headers, "DAM-UNPRIMED")
    await record(farm_id, dam, BORN - timedelta(days=300), Shape(None, "PPR + Goat Pox", None))
    await seed_dose(farm_id, dam, ET, BORN - timedelta(days=40))
    kid = await kid_of(client, headers, farm_id, "KID-UNPRIMED", dam)
    pin_business_day(monkeypatch, AUGUST)
    ((status, next_due, latest, below),) = (await et_rows({"kid": kid}, AUGUST)).values()
    assert (status, next_due, below) == ("OVERDUE", DAY_35, False)
    assert latest is not None
    booster, first = await august_and_september(monkeypatch, farm_id)
    assert kid in booster and kid not in first


async def test_a_kids_own_et_tt_vial_under_tetanus_is_its_early_et_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T32 (the critic's (c)): the kid's own day-7 'ET + TT' vial is
    recorded under Tetanus (TT) with the vet's day-35 date, and no dam is
    recorded. The schedule reads it as the kid's ET dose, so the August
    booster round asks its booster and the September 2-month round does
    not ask the kid."""
    headers, farm_id = await swept_farm(client)
    kid = await kid_of(
        client, headers, farm_id, "KID-TT-VIAL", None, early=Shape(TT, "ET + TT", "ET + TT vial")
    )
    pin_business_day(monkeypatch, AUGUST)
    ((status, next_due, latest, below),) = (await et_rows({"kid": kid}, AUGUST)).values()
    assert (status, next_due, below) == ("OVERDUE", DAY_35, False)
    assert latest is not None
    booster, first = await august_and_september(monkeypatch, farm_id)
    assert kid in booster and kid not in first


async def test_a_text_only_booster_recorded_off_round_closes_the_booster_rounds_ask(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T33 (I7, the credit path): an early-course kid (day-7 ET with the
    vet's day-35 date) is listed by the August booster round. Its booster,
    given on day 43 from an 'ET + TT' vial and recorded on its own under
    Tetanus (TT), is the booster the round asked for: credit_open_rounds
    makes that record the round's ET coverage."""
    headers, farm_id = await swept_farm(client)
    kid = await kid_of(client, headers, farm_id, "KID-EARLY", None)
    await sweep_on(monkeypatch, farm_id, AUGUST)
    assert kid in await month_round_targets(farm_id, BOOSTER_KEY, [ET], AUGUST)
    (task,) = [
        task
        for task in await herd_rounds(farm_id, BOOSTER_KEY)
        if isinstance(task.title_args, dict)
        and task.title_args.get("components") == [ET]
        and task.title_args.get("month") == MONTHS[AUGUST.month - 1]
    ]
    pin_business_day(monkeypatch, BORN + timedelta(days=43))
    booster = await vaccine(
        client,
        headers,
        kid,
        BORN + timedelta(days=43),
        target="ET + TT",
        template=TT,
        product="ET + TT vial",
    )
    async with get_sessionmaker()() as db:
        cited = (
            (
                await db.execute(
                    select(HealthRoundCoverage.health_event_id).where(
                        HealthRoundCoverage.task_id == task.id,
                        HealthRoundCoverage.animal_id == kid,
                        HealthRoundCoverage.component == ET,
                    )
                )
            )
            .scalars()
            .all()
        )
    assert list(cited) == [booster]


async def test_the_gap_report_reads_the_early_course_as_the_schedule_does(
    client: httpx.AsyncClient,
) -> None:
    """T34 (I7, the report path): the dam had ET 200 days before kidding and
    an unlinked 'PPR + Goat Pox' 30 days before it, so she did not protect
    her kid. As of 28 July 2026 the go-live gap report lists the kid's
    early course in its boosters (dose 27 June, booster 25 July) and not
    in its first doses."""
    script = runpy.run_path(GAP_REPORT, run_name="report_vaccination_gaps_hfu_08_early_course")
    headers, farm_id = await swept_farm(client)
    dam = await adult_doe(client, headers, "DAM-GAP")
    await seed_dose(farm_id, dam, ET, BORN - timedelta(days=200))
    await vaccine(client, headers, dam, BORN - timedelta(days=30), target="PPR + Goat Pox")
    kid = await kid_of(client, headers, farm_id, "KID-GAP", dam)
    (gaps,) = await script["report"](
        get_sessionmaker(), farm_ids=[farm_id], as_of=date(2026, 7, 28), emit=lambda _line: None
    )
    due = [(item.animal_id, item.dose_on, item.booster_on) for item in gaps.boosters]
    assert (kid, DAY_7, DAY_35) in due
    assert kid not in {item.animal_id for item in gaps.first_doses}


async def test_the_course_refuses_a_programme_whose_early_courses_were_not_loaded() -> None:
    """T35 (I11): FMD and ET have early courses, so their course predicates
    refuse to build from a bare load_course (with_early_courses not run): a
    production path that forgot to load them fails loudly instead of
    counting no early course. PPR, a live vaccine, has none."""
    async with get_sessionmaker()() as db:
        course = {programme.name: programme for programme in await load_course(db)}
    for name in (ET, "FMD"):
        with pytest.raises(ValueError, match="with_early_courses"):
            lacks_valid_dose(course[name], SEPTEMBER)
    lacks_valid_dose(course["PPR"], SEPTEMBER)


# ---------------------------------------------------------------------------
# T15: every production reader of the course loads the early courses
# ---------------------------------------------------------------------------
# Functions that call load_course() without with_early_courses(), and why
# that is safe. Each must still exist.
LOAD_COURSE_ALLOWED = {
    # The cadence issues the course steps by title (course_steps); the
    # cohort each round snapshots is round_cohort_for_task's, which loads.
    ("app/services/cadence.py", "_ensure_young_stock_rounds"),
    # The gap report hands its course to farm_gaps, which loads.
    ("scripts/report_vaccination_gaps.py", "report"),
    # The pre-fix repair script's own rule (_validly_dosed) reads only the
    # template ids and ages (its mirror of the course is out of scope).
    ("scripts/repair_round_quarantine_targets.py", "_credit_todays_window"),
    ("scripts/repair_round_quarantine_targets.py", "_credit_doses_since_due"),
}
# Functions that must call with_early_courses() themselves.
LOAD_COURSE_REQUIRED = {
    ("app/services/health_rounds.py", "round_cohort_for_task"),
    ("scripts/report_vaccination_gaps.py", "farm_gaps"),
}


def _calls(function: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            target = node.func
            if isinstance(target, ast.Name):
                names.add(target.id)
            elif isinstance(target, ast.Attribute):
                names.add(target.attr)
    return names


def test_every_production_reader_of_the_course_loads_its_early_courses() -> None:
    """T15 (I11): a function in app/ or scripts/ that calls load_course()
    also calls with_early_courses(), unless it is listed above with its
    reason."""
    found: set[tuple[str, str]] = set()
    loading: set[tuple[str, str]] = set()
    for root in ("app", "scripts"):
        for path in sorted((BACKEND / root).rglob("*.py")):
            relative = path.relative_to(BACKEND).as_posix()
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                calls = _calls(node)
                key = (relative, node.name)
                if "with_early_courses" in calls:
                    loading.add(key)
                if "load_course" in calls and "with_early_courses" not in calls:
                    found.add(key)
    assert found == LOAD_COURSE_ALLOWED, sorted(found ^ LOAD_COURSE_ALLOWED)
    assert loading >= LOAD_COURSE_REQUIRED, sorted(LOAD_COURSE_REQUIRED - loading)
