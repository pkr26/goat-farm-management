"""hfu-09: one evidence predicate, one standing, and order independence.

Seven verification rounds of the parked hfu-09 failed on one question asked
three ways: after a void, is goat A still current for programme P, and does
some duty already ask her? The schedule page, the void's ask-again and the
catch-up's credit each answered it with their own evidence and their own
day, so a right dose recorded after the void could leave a catch-up asking
for a dose the schedule showed given (the go-live correction doses twice).

Now:
* record_programme_names is the only definition of which programmes a
  VACCINE/DEWORMING record is a dose of (U02-U04);
* load_dose_evidence + schedule_standing ARE the schedule page (U06), and
  herd_window_credit / herd_anchor_credit are the pure twins of the herd
  round's own credit (U07);
* catch_up_pair_standing decides the void and credits its catch-up, so
  'void W, then record R' and 'record R, then void W' leave the same asks
  (U08 pure, V13 and V25 through the API), except when a vet-set next-due
  date sits on the latest dose (V26, documented).

Test ids are the approved plan's matrix.
"""

from __future__ import annotations

import itertools
import random
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import QUARANTINE_PROTOCOL, Animal, HealthEvent, HealthRound, Task, TaskCategory
from app.models import VaccineTemplate as VaccineTemplateModel
from app.seed import VACCINE_TEMPLATES
from app.services.health import (
    COMBINED_ROUND_TARGETS,
    SEEDED_PROGRAMMES,
    DoseRecord,
    ProgrammeEvidence,
    SeededProgramme,
    load_dose_evidence,
    owes_on_schedule,
    programme_components_for_task,
    programmes_given_by_task,
    record_programme_names,
    record_programmes,
    round_component_parts,
    schedule_standing,
)
from app.services.health_rounds import (
    QUARANTINE_PROTOCOL_PROGRAMMES,
    herd_anchor_credit,
    herd_window_credit,
    recorded_components,
    round_cohort_for_task,
    void_catch_up_of,
)

from . import test_health_event_void
from .business_day import pin_business_day
from .conftest import owner_with_farm
from .test_cadence import farm_tasks, purchase_batch
from .test_health_event_void import (
    ET,
    ET_TT,
    PRE_KIDDING,
    TT,
    adult,
    ago,
    catch_up_rounds,
    close_round,
    declared_round,
    farm_today,
    record,
    schedule_row,
    vaccine,
    voided_ok,
)
from .test_hfu_02_release_rounds import (
    ET_HS_TITLE,
    PPR_TITLE,
    batch_animals,
    coverage,
    dose,
    task_row,
)
from .test_young_stock_course import seed_dose
from .type_helpers import Headers, json_int

HS = "Haemorrhagic Septicaemia (HS)"
SPEC = {programme.name: programme for programme in SEEDED_PROGRAMMES}
FRONTEND = Path(__file__).resolve().parent.parent.parent / "frontend" / "src"


def names(
    *,
    linked: str | None = None,
    target: str | None = None,
    product: str | None = None,
    recorded: str | None = None,
    kind: str = "VACCINE",
) -> tuple[str, ...]:
    return record_programme_names(
        linked=linked,
        event_type=kind,
        schedule_template_name=recorded,
        product_name=product,
        disease_target=target,
        programmes=SEEDED_PROGRAMMES,
        seller_unverified=False,
    )


# ---------------------------------------------------------------------------
# U02-U04: one evidence predicate
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("record", "expected"),
    [
        ({"linked": ET, "target": ET_TT}, (ET, TT)),
        ({"linked": TT, "target": "ET + TT"}, (ET, TT)),
        ({"target": "ET + TT"}, (ET, TT)),
        ({"linked": "PPR", "target": "PPR + Goat Pox"}, ("Goat Pox", "PPR")),
        ({"target": "PPR + Goat Pox"}, ("Goat Pox", "PPR")),
        ({"linked": ET, "target": "ET + HS"}, (ET, HS)),
        # hfu-08 (register Q4): a pre-kidding dose counts as ET and TT too.
        ({"linked": PRE_KIDDING, "target": ET_TT}, tuple(sorted((PRE_KIDDING, ET, TT)))),
        ({"recorded": ET, "target": "ET + TT"}, (ET,)),
        ({"target": "Foot and mouth"}, ("FMD",)),
        ({"target": "Enterotoxemia"}, (ET,)),
        ({"target": "Rabies"}, ()),
        ({"target": "PPR", "kind": "TREATMENT"}, ()),
        ({"product": "Albendazole", "kind": "DEWORMING"}, ("Deworming",)),
        ({"target": "Deworming"}, ()),
        ({"target": "FMD + HS"}, ("FMD", HS)),
        ({"linked": "FMD", "target": "FMD", "product": "Raksha-Triovac"}, ("FMD",)),
    ],
    ids=[
        "et-linked-et-tt",
        "tt-linked-et-tt",
        "unlinked-et-tt",
        "ppr-linked-ppr-goat-pox",
        "unlinked-ppr-goat-pox",
        "et-linked-et-hs",
        "pre-kidding-its-course-et-and-tt",
        "unlinked-recorded-name-exact",
        "foot-and-mouth",
        "enterotoxemia",
        "rabies-none",
        "treatment-none",
        "deworming",
        "vaccine-never-deworming",
        "unlinked-fmd-hs",
        "linked-brand",
    ],
)
def test_u02_record_programme_names(record: dict[str, Any], expected: tuple[str, ...]) -> None:
    assert names(**record) == expected


ROUND_SETS: list[tuple[str, ...]] = [
    ("FMD",),
    ("PPR",),
    ("Goat Pox",),
    ("CCPP",),
    (ET, HS),
    ("FMD", "PPR", "Goat Pox"),
    (ET,),
    (ET, TT),
    ("Deworming",),
]
TARGETS = [
    "FMD",
    "PPR",
    "Goat Pox",
    ET,
    HS,
    TT,
    "CCPP",
    "ET + HS",
    ET_TT,
    "PPR + Goat Pox",
    "Enterotoxemia",
    "foot and mouth",
    "Deworming",
    "",
]


def test_u03_round_coverage_never_claims_more_than_the_predicate() -> None:
    """recorded_components(round, target, template) is a subset of
    record_programme_names(linked=template, target) for every round component
    set and target, the combined ET + TT included: a record that closes a
    round's component always closes a void catch-up's."""
    checked = 0
    for components, target in itertools.product(ROUND_SETS, TARGETS):
        kind = "DEWORMING" if components == ("Deworming",) else "VACCINE"
        round_ = HealthRound(required_components=list(components))
        for template in components:
            try:
                covered = recorded_components(round_, target, template)
            except ValueError:
                continue
            given = set(names(linked=template, target=target, kind=kind))
            assert set(covered) <= given, (components, target, template, covered, given)
            checked += 1
    assert checked > 50


def test_u04_quarantine_set_is_what_the_protocol_duties_give() -> None:
    given: set[str] = set()
    for _offset, category, title in QUARANTINE_PROTOCOL:
        if category in (TaskCategory.VACCINE, TaskCategory.DEWORMING):
            given.update(programmes_given_by_task(title, category.value))
    assert frozenset(given) == QUARANTINE_PROTOCOL_PROGRAMMES
    assert {"Deworming", "PPR", ET, TT, "Goat Pox", "FMD"} == QUARANTINE_PROTOCOL_PROGRAMMES
    assert programmes_given_by_task("Day 20: vaccinate ET + Tetanus (toxoid, SC)", "VACCINE") == (
        ET,
        TT,
    )
    # hfu-08 (register Q4): the pre-kidding dose is an ET and a TT dose too.
    assert programmes_given_by_task("Pre-kidding ET+TT vaccine: D-1", "VACCINE") == tuple(
        sorted((PRE_KIDDING, ET, TT))
    )


async def test_u04_seeded_programmes_match_the_database(client: httpx.AsyncClient) -> None:
    await owner_with_farm(client)
    async with get_sessionmaker()() as db:
        rows = list((await db.execute(select(VaccineTemplateModel))).scalars())
    stored = {
        row.name: (row.first_dose_age_months, row.booster_weeks, row.repeat_months) for row in rows
    }
    assert stored == {
        programme.name: (
            programme.first_dose_age_months,
            programme.booster_weeks,
            programme.repeat_months,
        )
        for programme in SEEDED_PROGRAMMES
    }
    assert {row[0] for row in VACCINE_TEMPLATES} == set(stored)


async def test_u04_a_dose_recorded_through_each_duty_gives_what_the_duty_gives(
    client: httpx.AsyncClient,
) -> None:
    """Each VACCINE/DEWORMING duty of the quarantine protocol and both
    pre-kidding duties, recorded with a blank target: the stored record is a
    dose of exactly programmes_given_by_task(its duty)."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    # herd-round-deferrals-and-spacing re-baseline: a buck, so every duty
    # doses him (a bought doe may be in kid: no day-30 goat pox).
    batch_id = await purchase_batch(client, owner, ago(44), count=1, sex="M")
    duties = sorted(
        (
            task
            for task in await farm_tasks(farm_id)
            if task.purchase_batch_id == batch_id and task.category in ("VACCINE", "DEWORMING")
        ),
        key=lambda task: task.due_date,
    )
    # quarantine-v2 round A, repair 1 re-baseline (S1, INV11): the dosing steps
    # of the batch's schedule (v2: the day-4 drench and ET + TT dose 1, the
    # day-11 PPR, Goat Pox and FMD dose 1, the day-25 and day-39 boosters).
    from app.models import PurchaseBatch, quarantine_schedule

    async with get_sessionmaker()() as db:
        bought = await db.get(PurchaseBatch, batch_id)
        assert bought is not None
        dosing = [
            item
            for item in quarantine_schedule(bought)
            if item["category"] in ("VACCINE", "DEWORMING")
        ]
    assert len(duties) == len(dosing) == 7
    recorded: list[tuple[int, str, str]] = []
    for duty in duties:
        previewed = await client.post(
            "/api/health/events/preview",
            json={
                "scope": "batch",
                "purchase_batch_id": batch_id,
                "task_id": duty.id,
                # herd-round-deferrals-and-spacing: reviewed on the day it is
                # recorded, as the writer judges the deferrals.
                "event_date": duty.due_date.isoformat(),
            },
            headers=owner,
        )
        (row,) = await record(
            client,
            owner,
            {
                "scope": "batch",
                "purchase_batch_id": batch_id,
                "expected_animal_ids": previewed.json()["target_animal_ids"],
                "type": duty.category,
                "product_name": "Protocol dose",
                "task_id": duty.id,
                "date": duty.due_date.isoformat(),
                "et_repeat_acknowledged": True,
            },
        )
        recorded.append((json_int(row["id"]), duty.title, duty.category))
    doe = await adult(client, owner, "PK-DUTY")
    for title, key, due in (
        ("Pre-kidding ET+TT vaccine: PK-DUTY", "pre_kidding_vaccine", ago(16)),
        ("Pre-kidding ET+TT vaccine booster: PK-DUTY", "pre_kidding_vaccine_booster", ago(1)),
    ):
        async with get_sessionmaker()() as db:
            task = Task(
                farm_id=farm_id,
                title=title,
                due_date=due,
                category="VACCINE",
                status="PENDING",
                animal_id=doe,
                title_key=key,
                title_args={"tag": "PK-DUTY"},
                auto_generated=True,
            )
            db.add(task)
            await db.commit()
            task_id = task.id
        (row,) = await record(
            client,
            owner,
            {
                "scope": "animal",
                "animal_id": doe,
                "type": "VACCINE",
                "product_name": "ET-TT",
                "task_id": task_id,
                "date": due.isoformat(),
                "et_repeat_acknowledged": True,
            },
        )
        recorded.append((json_int(row["id"]), title, "VACCINE"))
    async with get_sessionmaker()() as db:
        templates = list((await db.execute(select(VaccineTemplateModel))).scalars())
        for event_id, title, category in recorded:
            event = await db.get(HealthEvent, event_id)
            assert event is not None
            assert record_programmes(event, templates) == programmes_given_by_task(
                title, category
            ), title


# ---------------------------------------------------------------------------
# U06: the schedule page is schedule_standing over load_dose_evidence
# ---------------------------------------------------------------------------
async def test_u06_schedule_rows_are_the_shared_standing(client: httpx.AsyncClient) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goats: list[int] = []
    histories: list[list[tuple[str, int, int | None]]] = [
        [("FMD", 40, None)],  # lone dose, booster passed
        [("FMD", 10, None)],  # lone dose, booster ahead
        [("PPR", 100, 30)],  # vet next due ahead
        [("PPR", 100, -10)],  # vet next due behind
        [("FMD", 200, None), ("FMD", 175, None)],  # two doses
        [("Goat Pox", 500, None), ("Goat Pox", 475, None), ("Goat Pox", 100, None)],
    ]
    for index, history in enumerate(histories):
        goat = await adult(client, owner, f"U06-{index}")
        goats.append(goat)
        for name, days, due in history:
            await dose(client, owner, goat, name, ago(days))
            if due is not None:
                async with get_sessionmaker()() as db:
                    event = (
                        (
                            await db.execute(
                                select(HealthEvent)
                                .where(HealthEvent.animal_id == goat)
                                .order_by(HealthEvent.id.desc())
                            )
                        )
                        .scalars()
                        .first()
                    )
                    assert event is not None
                    # next_due is part of the vet's record; seed it directly.
                    event.next_due_date = farm_today() + timedelta(days=due)
                    event.next_due_authority = "Farm vet"
                    await db.commit()
    combined = await adult(client, owner, "U06-COMBO")
    goats.append(combined)
    await vaccine(client, owner, combined, ago(30), target="PPR + Goat Pox")
    et_tt = await adult(client, owner, "U06-ETTT")
    goats.append(et_tt)
    await vaccine(client, owner, et_tt, ago(30), target=ET_TT, template=ET)
    kid = json_int(
        (
            await client.post(
                "/api/animals",
                json={
                    "tag_number": "U06-KID",
                    "sex": "F",
                    "source": "BORN",
                    "current_bucket": "FEMALE_KIDS",
                    "date_of_birth": ago(40).isoformat(),
                    "historical_import_reason": "Schedule parity fixture",
                },
                headers=owner,
            )
        ).json()["id"]
    )
    goats.append(kid)
    voided_goat = await adult(client, owner, "U06-VOID")
    goats.append(voided_goat)
    wrong = await vaccine(client, owner, voided_goat, ago(5), target="PPR", template="PPR")
    await voided_ok(client, owner, wrong, ask_again=False)

    day = farm_today()
    async with get_sessionmaker()() as db:
        templates = [
            template
            for template in (
                await db.execute(select(VaccineTemplateModel).order_by(VaccineTemplateModel.id))
            ).scalars()
            if template.first_dose_age_months is not None or template.repeat_months
        ]
        evidence = await load_dose_evidence(db, farm_id, goats, templates, upto=day)
        animals = {
            animal.id: animal
            for animal in (await db.execute(select(Animal).where(Animal.id.in_(goats)))).scalars()
        }
    for goat in goats:
        read = await client.get(f"/api/health/schedule/{goat}", headers=owner)
        rows = {row["template_name"]: row for row in read.json()["rows"]}
        for template in templates:
            standing = schedule_standing(
                template, evidence.get(goat, {}).get(template.id), animals[goat].effective_dob, day
            )
            row = rows[template.name]
            assert row["status"] == standing.status, (goat, template.name)
            assert row["last_done"] == (
                standing.last_done.isoformat() if standing.last_done else None
            )
            assert row["next_due"] == (standing.next_due.isoformat() if standing.next_due else None)
    assert (await schedule_row(client, owner, et_tt, TT))["status"] == "DONE"
    assert (await schedule_row(client, owner, combined, "Goat Pox"))["last_done"] == (
        ago(30).isoformat()
    )
    assert (await schedule_row(client, owner, voided_goat, "PPR"))["last_done"] is None


def test_u06_a_dose_due_today_is_owed_though_the_page_shows_done() -> None:
    day = date(2026, 12, 10)
    # PPR repeats every 36 months since health-07.
    dose_record = DoseRecord(1, date(2023, 12, 10), None, None)
    standing = schedule_standing(
        SPEC["PPR"], ProgrammeEvidence((dose_record,), dose_record), date(2023, 1, 1), day
    )
    assert standing.status == "DONE" and standing.next_due == day
    assert owes_on_schedule(standing, day) is True
    assert owes_on_schedule(standing, day - timedelta(days=1)) is False


# ---------------------------------------------------------------------------
# U07: herd parity with the round's own pre-credit
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("programme", "history", "voided"),
    [
        ("PPR", [(100, None)], []),
        ("PPR", [(200, None)], []),
        ("FMD", [(10, None)], []),
        ("FMD", [(40, None)], []),
        ("PPR", [(100, 30)], []),
        ("PPR", [(100, -5)], []),
        ("FMD", [(60, None), (35, None)], []),
        ("PPR", [(60, None), (10, None)], [1]),
        ("FMD", [(60, None), (40, None)], [0]),
    ],
    ids=[
        "in-window",
        "out-of-window",
        "lone-booster-ahead",
        "lone-booster-passed",
        "vet-date-ahead",
        "vet-date-passed",
        "two-doses",
        "voided-later",
        "voided-prior",
    ],
)
async def test_u07_herd_window_credit_cites_what_a_fresh_round_credits(
    client: httpx.AsyncClient,
    programme: str,
    history: list[tuple[int, int | None]],
    voided: list[int],
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    goat = await adult(client, owner, "U07")
    ids: list[int] = []
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(
                select(VaccineTemplateModel).where(VaccineTemplateModel.name == programme)
            )
        ).scalar_one()
        for days, due in history:
            event = HealthEvent(
                farm_id=farm_id,
                animal_id=goat,
                date=ago(days),
                type="VACCINE",
                disease_target=programme,
                schedule_template_name=programme,
                schedule_template_id=template.id,
                next_due_date=farm_today() + timedelta(days=due) if due is not None else None,
                next_due_authority="Farm vet" if due is not None else None,
            )
            db.add(event)
            await db.flush()
            ids.append(event.id)
        await db.commit()
    for index in voided:
        await voided_ok(client, owner, ids[index], ask_again=False)
    title = PPR_TITLE if programme == "PPR" else "FMD vaccination round ({year})"
    task_id = await declared_round(
        farm_id,
        title=title,
        title_key=f"{programme.lower()}_vaccination_round",
        on=farm_today(),
        title_args={"year": 2026, "month": "December", "due_date": farm_today().isoformat()},
    )
    async with get_sessionmaker()() as db:
        evidence = await load_dose_evidence(db, farm_id, [goat], [template], upto=farm_today())
    found = evidence.get(goat, {}).get(template.id)
    assert (await coverage(task_id)).get((goat, programme)) == herd_window_credit(
        template, found, farm_today()
    )


def test_u07_herd_anchor_credit_is_the_window_or_the_newest_dose_after() -> None:
    day = date(2026, 12, 10)
    pox = SPEC["Goat Pox"]
    # hfu-08 (register Q1): Goat Pox repeats every 36 months and its herd
    # series is 15 December, so a round credits an adult dose while its
    # repeat date reaches the next 15 December less 28 days. Dose 2 (17
    # October 2023) is out of reach of a round on 13 February 2026 (the next
    # round is 15 December 2026: doses from 17 November 2023), within reach
    # of one on 6 December 2023 (doses from 17 November 2020).
    doses = (
        DoseRecord(3, day - timedelta(days=10), None, None),
        DoseRecord(2, date(2023, 10, 17), None, None),
        DoseRecord(1, date(2023, 9, 20), None, None),
    )
    evidence = ProgrammeEvidence(doses, doses[-1])
    anchor = date(2023, 12, 6)
    assert herd_window_credit(pox, evidence, anchor) == 2
    assert herd_anchor_credit(pox, evidence, anchor) == 2
    late_anchor = date(2026, 2, 13)
    assert herd_window_credit(pox, evidence, late_anchor) is None
    assert herd_anchor_credit(pox, evidence, late_anchor) == 3
    assert herd_anchor_credit(pox, ProgrammeEvidence(doses[1:], doses[-1]), late_anchor) is None


# ---------------------------------------------------------------------------
# U08: owed-after is order independent (pure)
# ---------------------------------------------------------------------------
V_DAY = date(2026, 12, 10)
ADULT_DOB = date(2022, 1, 1)


def owed(
    programme: SeededProgramme,
    dose_days: list[int],
    day: date,
    *,
    rule: str,
    anchor: date | None,
) -> bool:
    """catch_up_pair_standing's decision on a pure history (days before V)."""
    doses = tuple(
        sorted(
            (
                DoseRecord(index + 1, V_DAY - timedelta(days=ago_), None, None)
                for index, ago_ in enumerate(dose_days)
            ),
            key=lambda dose_: (dose_.event_date, dose_.event_id),
            reverse=True,
        )
    )
    upto = tuple(dose_ for dose_ in doses if dose_.event_date <= day)
    evidence = ProgrammeEvidence(upto, upto[-1] if upto else None)
    standing = schedule_standing(programme, evidence, ADULT_DOB, day)
    result = owes_on_schedule(standing, day)
    if not result and rule == "herd":
        result = anchor is None or herd_anchor_credit(programme, evidence, anchor) is None
    return result


def both_orders(
    programme: SeededProgramme,
    history: list[int],
    right: int,
    *,
    rule: str,
    anchor: date | None,
) -> tuple[bool, bool]:
    forward = owed(programme, [*history, right], V_DAY, rule=rule, anchor=anchor)
    credit_day = max(V_DAY - timedelta(days=right), V_DAY)
    reverse = owed(programme, history, V_DAY, rule=rule, anchor=anchor) and owed(
        programme, [*history, right], credit_day, rule=rule, anchor=anchor
    )
    return forward, reverse


def test_u08_owed_after_is_order_independent_over_generated_histories() -> None:
    generator = random.Random(9)
    checked = 0
    for _case in range(3000):
        programme = SPEC[generator.choice(["PPR", "FMD", "Goat Pox", ET, TT, HS, "CCPP"])]
        history = generator.sample(range(1, 800), generator.randint(0, 3))
        right = generator.randint(0, 800)
        rule = generator.choice(["schedule", "herd"])
        anchor = V_DAY - timedelta(days=generator.randint(0, 400)) if rule == "herd" else None
        forward, reverse = both_orders(programme, history, right, rule=rule, anchor=anchor)
        assert forward == reverse, (programme.name, history, right, rule, anchor)
        checked += 1
    assert checked == 3000


@pytest.mark.parametrize(
    ("programme", "history", "right", "rule", "anchor_ago", "expected"),
    [
        # The counterexamples that sank the counterfactual rule.
        ("FMD", [], 30, "schedule", None, True),
        # PPR repeats every 36 months since health-07.
        ("PPR", [], 1200, "schedule", None, True),
        # The critique's case: anchor -70, R -220: not owed in both orders.
        ("PPR", [], 220, "herd", 70, False),
    ],
    ids=["fmd-w60-r30", "ppr-r1200", "critique-anchor-70-r-220"],
)
def test_u08_named_cases(
    programme: str,
    history: list[int],
    right: int,
    rule: str,
    anchor_ago: int | None,
    expected: bool,
) -> None:
    anchor = V_DAY - timedelta(days=anchor_ago) if anchor_ago is not None else None
    forward, reverse = both_orders(SPEC[programme], history, right, rule=rule, anchor=anchor)
    assert forward == reverse == expected


# ---------------------------------------------------------------------------
# U09: the catch-up's server-owned identity
# ---------------------------------------------------------------------------
VALID_ARGS: dict[str, Any] = {
    "components": [ET, TT],
    "herd_components": [ET],
    "herd_anchors": {ET: "2026-10-01"},
    "animal_ids": [3, 7],
    "source_event_ids": [11],
    "due_date": "2026-12-10",
}


def test_u09_valid_args_parse() -> None:
    parsed = void_catch_up_of(VALID_ARGS)
    assert parsed is not None
    assert parsed.animal_ids == (3, 7)
    assert parsed.herd_components == (ET,)
    assert parsed.anchor_of(ET) == date(2026, 10, 1)
    assert parsed.anchor_of(TT) is None
    assert void_catch_up_of(VALID_ARGS | {"herd_components": [], "herd_anchors": {}}) is not None


@pytest.mark.parametrize(
    "change",
    [
        {"animal_ids": [3, 3]},
        {"animal_ids": [3, 2**31]},
        {"animal_ids": [3, "7"]},
        {"animal_ids": []},
        {"herd_components": ["PPR"], "herd_anchors": {"PPR": "2026-10-01"}},
        {"herd_anchors": {}},
        {"herd_anchors": {ET: "2026-10-01", TT: "2026-10-01"}},
        {"herd_anchors": {ET: "2026-12-11"}},
        {"herd_anchors": {ET: "October"}},
        {"source_event_ids": []},
        {"due_date": "soon"},
        {"components": [ET, ET]},
        {"animal_ids": list(range(1, 1002))},
    ],
    ids=[
        "duplicate-animal",
        "not-int4",
        "string-id",
        "no-animals",
        "herd-not-a-component",
        "anchor-missing",
        "anchor-extra",
        "anchor-after-due",
        "anchor-not-iso",
        "no-source",
        "bad-due",
        "duplicate-component",
        "over-max-batch",
    ],
)
def test_u09_malformed_args_give_no_identity(change: dict[str, Any]) -> None:
    assert void_catch_up_of(VALID_ARGS | change) is None


async def test_u09_the_cohort_is_the_listed_active_animals_with_no_age_gate(
    client: httpx.AsyncClient,
) -> None:
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    kid = json_int(
        (
            await client.post(
                "/api/animals",
                json={
                    "tag_number": "U09-KID",
                    "sex": "F",
                    "source": "BORN",
                    "current_bucket": "FEMALE_KIDS",
                    "date_of_birth": ago(20).isoformat(),
                    "historical_import_reason": "Cohort fixture",
                },
                headers=owner,
            )
        ).json()["id"]
    )
    batch_id = await purchase_batch(client, owner, ago(3), count=1)
    (arrival,) = await batch_animals(batch_id)
    other = await adult(client, owner, "U09-OTHER")
    task = Task(
        farm_id=farm_id,
        title="Catch-up after a voided record: PPR — listed animals only",
        due_date=farm_today(),
        category="VACCINE",
        title_key="health_record_void_catch_up_round",
        title_args=VALID_ARGS
        | {
            "components": ["PPR"],
            "herd_components": [],
            "herd_anchors": {},
            "animal_ids": [kid, arrival],
        },
    )
    assert programme_components_for_task(task) == ("PPR",)
    async with get_sessionmaker()() as db:
        cohort = await round_cohort_for_task(db, task)
        assert cohort.left_to_course_clause(farm_today(), task_id=None) is None
        members = set(
            (
                await db.execute(
                    select(Animal.id).where(cohort.member_clause(farm_today(), task_id=None))
                )
            ).scalars()
        )
    assert members == {kid, arrival}
    del other


# ---------------------------------------------------------------------------
# U12: the combined round target
# ---------------------------------------------------------------------------
def test_u12_round_component_parts() -> None:
    assert round_component_parts(["PPR"], "PPR") == ("PPR",)
    assert round_component_parts([ET, TT], ET_TT) == (ET, TT)
    assert round_component_parts([ET], ET_TT) is None
    assert round_component_parts([ET, HS], ET_TT) is None
    assert round_component_parts([ET, HS], f"{ET} + {HS}") is None
    assert round_component_parts([ET, TT], "Something else") is None
    assert round_component_parts([ET, TT], None) is None
    assert list(COMBINED_ROUND_TARGETS) == [ET_TT]


# ---------------------------------------------------------------------------
# V13, V25, V26: the two orders through the API
# ---------------------------------------------------------------------------
async def asks(goat: int, programme: str) -> bool:
    """A PENDING herd-level duty asks the goat for the programme."""
    from app.services.health_rounds import owed_by_another_round_clause

    async with get_sessionmaker()() as db:
        asked = (
            await db.execute(
                select(Animal.id).where(
                    Animal.id == goat,
                    owed_by_another_round_clause(
                        programme, exclude_task_id=None, young_stock_only=False, since=None
                    ),
                )
            )
        ).scalar_one_or_none()
    return asked is not None


SHAPES: dict[str, tuple[str | None, str, tuple[str, ...]]] = {
    # shape: (linked template, target, programmes it gives)
    "linked-ppr": ("PPR", "PPR", ("PPR",)),
    "unlinked-et-tt": (None, "ET + TT", (ET, TT)),
    "unlinked-ppr-goat-pox": (None, "PPR + Goat Pox", ("PPR", "Goat Pox")),
    "et-linked-et-tt": (ET, ET_TT, (ET, TT)),
    "tt-linked-et-tt": (TT, "ET + TT", (ET, TT)),
}


async def give(client: httpx.AsyncClient, owner: Headers, goat: int, shape: str, on: date) -> int:
    linked, target, _given = SHAPES[shape]
    return await vaccine(client, owner, goat, on, target=target, template=linked)


async def final_state(
    client: httpx.AsyncClient, owner: Headers, goat: int, given: tuple[str, ...]
) -> list[tuple[str, bool, Any, Any, Any]]:
    state = []
    for programme in given:
        row = await schedule_row(client, owner, goat, programme)
        state.append(
            (
                programme,
                await asks(goat, programme),
                row["status"],
                row["last_done"],
                row["next_due"],
            )
        )
    return state


@pytest.mark.parametrize("right_ago", [100, 430], ids=["right-current", "right-old"])
@pytest.mark.parametrize("context", ["no-round", "done-round", "open-round"])
@pytest.mark.parametrize("shape", list(SHAPES))
async def test_v13_void_then_record_equals_record_then_void(
    client: httpx.AsyncClient, shape: str, context: str, right_ago: int
) -> None:
    """V13 (H16, H17): the same asks and schedule row in both orders."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    _linked, _target, given = SHAPES[shape]
    forward = await adult(client, owner, "FWD")
    reverse = await adult(client, owner, "REV")
    await adult(client, owner, "KEEP-OPEN", bucket="BREEDING")
    snapshot = ago(70)
    task_id: int | None = None
    if context != "no-round":
        round_title = PPR_TITLE if "PPR" in given else ET_HS_TITLE
        key = "ppr_vaccination_round" if "PPR" in given else "et_hs_premonsoon_round"
        task_id = await declared_round(farm_id, title=round_title, title_key=key, on=snapshot)
    wrongs = {goat: await give(client, owner, goat, shape, ago(30)) for goat in (forward, reverse)}
    if task_id is not None and context == "done-round":
        await close_round(task_id)
    # Forward: the right dose first, then the void.
    await give(client, owner, forward, shape, ago(right_ago))
    await voided_ok(client, owner, wrongs[forward], reason="Wrong date")
    # Reverse: the void first, then the right dose.
    await voided_ok(client, owner, wrongs[reverse], reason="Wrong date")
    await give(client, owner, reverse, shape, ago(right_ago))
    assert await final_state(client, owner, forward, given) == await final_state(
        client, owner, reverse, given
    )


async def test_v13_round_7_go_live_correction_closes_the_catch_up(
    client: httpx.AsyncClient,
) -> None:
    """Round 7's tests: an unlinked 'ET + TT' wrong date voided first; the
    right date recorded unlinked, or ET-linked with the combined target,
    closes the catch-up (the schedule shows ET and TT DONE); the forward
    order asks nothing."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    for index, (linked, target) in enumerate(((None, "ET + TT"), (ET, ET_TT))):
        goat = await adult(client, owner, f"R7-{index}")
        # Her primary ET course (the go-live history the owner back-dates).
        await seed_dose(farm_id, goat, ET, ago(500))
        wrong = await vaccine(client, owner, goat, ago(10), target="ET + TT")
        body = await voided_ok(client, owner, wrong)
        catch_up_id = json_int(body["catch_up_task_id"])
        await vaccine(client, owner, goat, ago(100), target=target, template=linked)
        assert (await task_row(catch_up_id)).status == "DONE"
        for programme in (ET, TT):
            assert (await schedule_row(client, owner, goat, programme))["status"] == "DONE"
        control = await adult(client, owner, f"R7-FWD-{index}")
        await seed_dose(farm_id, control, ET, ago(500))
        await vaccine(client, owner, control, ago(100), target=target, template=linked)
        wrong = await vaccine(client, owner, control, ago(10), target="ET + TT")
        body = await voided_ok(client, owner, wrong)
        assert body["catch_ups"] == [] and body["unasked"] == []
    # A linked PPR voided while an unlinked 'PPR + Goat Pox' at -200 is live.
    goat = await adult(client, owner, "R5-NOTE-1")
    await vaccine(client, owner, goat, ago(200), target="PPR + Goat Pox")
    wrong = await vaccine(client, owner, goat, ago(10), target="PPR", template="PPR")
    body = await voided_ok(client, owner, wrong)
    assert body["catch_ups"] == [] and body["unasked"] == []


V25_BUSINESS_DAY = date(2026, 12, 19)


@pytest.mark.parametrize(
    ("programme", "snapshot_ago", "earlier", "right_ago", "wrong_ago", "asked"),
    [
        ("PPR", 70, [], 220, 100, False),
        ("FMD", 75, [145], 120, 80, False),
        # hfu-08 (register Q1): a PPR round credits an adult dose while its
        # 36-month repeat reaches the next 15 December less 28 days, which
        # from a round 70 days ago is never more than about 1,194 days back:
        # a dose 1,200 days old is out of reach (and past its repeat).
        ("PPR", 70, [], 1200, 100, True),
    ],
    ids=["ppr", "fmd-primed", "ppr-control-outside-window"],
)
async def test_v25_closed_and_open_rounds_ask_the_same_in_both_orders(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    programme: str,
    snapshot_ago: int,
    earlier: list[int],
    right_ago: int,
    wrong_ago: int,
    asked: bool,
) -> None:
    """V25 (critique #1): a herd round snapshotted at S credited a wrong copy
    W; the real dose is R. DONE or PENDING, void-first or record-first: the
    same asks, and the DONE void-first catch-up is anchored on S and closed
    by R exactly when an open round would credit R.

    hfu-08 verification round 1: the reach rule reads the calendar (whether
    R reaches the next FMD round less 28 days depends on S), so the business
    day is pinned to the day these rows were written for, 19 December 2026
    (S in October 2026, as the round's args say)."""
    pin_business_day(monkeypatch, V25_BUSINESS_DAY, modules=(test_health_event_void,))
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    snapshot = ago(snapshot_ago)
    outcomes: dict[tuple[str, str], tuple[bool, str]] = {}
    for status in ("DONE", "PENDING"):
        goats = {
            order: await adult(
                client, owner, f"V25-{status}-{order}", age_days=max(900, right_ago + 300)
            )
            for order in ("record-first", "void-first")
        }
        await adult(client, owner, f"V25-{status}-OPEN", bucket="BREEDING")
        wrongs: dict[str, int] = {}
        async with get_sessionmaker()() as db:
            template = (
                await db.execute(
                    select(VaccineTemplateModel).where(VaccineTemplateModel.name == programme)
                )
            ).scalar_one()
        for order, goat in goats.items():
            for days in earlier:
                await dose(client, owner, goat, programme, ago(days))
            wrongs[order] = await dose(client, owner, goat, programme, ago(wrong_ago))
        title = PPR_TITLE if programme == "PPR" else "FMD vaccination round ({year})"
        task_id = await declared_round(
            farm_id,
            title=title,
            title_key=f"{programme.lower()}_vaccination_round",
            on=snapshot,
            title_args={"year": 2026, "month": "October", "due_date": snapshot.isoformat()},
        )
        assert {(goat, programme): wrongs[order] for order, goat in goats.items()}.items() <= (
            await coverage(task_id)
        ).items()
        if status == "DONE":
            await close_round(task_id)
        goat = goats["record-first"]
        await dose(client, owner, goat, programme, ago(right_ago))
        await voided_ok(client, owner, wrongs["record-first"])
        goat = goats["void-first"]
        body = await voided_ok(client, owner, wrongs["void-first"])
        if status == "DONE" and asked:
            assert [row["herd_components"] for row in body["catch_ups"]] == [[programme]]
        await dose(client, owner, goat, programme, ago(right_ago))
        for order, goat in goats.items():
            row = await schedule_row(client, owner, goat, programme)
            outcomes[(status, order)] = (bool(await asks(goat, programme)), row["status"])
        del template
    assert len(set(outcomes.values())) == 1, outcomes
    assert next(iter(outcomes.values()))[0] is asked
    anchors = [task.title_args.get("herd_anchors") for task in await catch_up_rounds(farm_id)]
    assert all(anchor == {programme: snapshot.isoformat()} for anchor in anchors), anchors


async def test_v26_a_vet_set_next_due_date_is_the_documented_exception(
    client: httpx.AsyncClient,
) -> None:
    """V26 (critique #5): D at -1300 carries a vet next-due date 600 days
    ahead; R is a camp dose at -1200 (PPR repeats every 36 months since
    health-07); W a mistyped copy of R at -20.
    Record-first: R is the latest dose, its repeat is overdue, a catch-up
    asks. Void-first: D's vet date keeps PPR DONE, nothing is asked or
    claimed; recording R after shows OVERDUE with no catch-up."""
    owner = await owner_with_farm(client)
    farm_id = int(owner["X-Farm-Id"])
    results: dict[str, tuple[list[Any], str]] = {}
    for order in ("record-first", "void-first"):
        goat = await adult(client, owner, f"V26-{order}", age_days=1500)
        async with get_sessionmaker()() as db:
            template = (
                await db.execute(
                    select(VaccineTemplateModel).where(VaccineTemplateModel.name == "PPR")
                )
            ).scalar_one()
            db.add(
                HealthEvent(
                    farm_id=farm_id,
                    animal_id=goat,
                    date=ago(1300),
                    type="VACCINE",
                    disease_target="PPR",
                    schedule_template_name="PPR",
                    schedule_template_id=template.id,
                    next_due_date=farm_today() + timedelta(days=600),
                    next_due_authority="Farm vet",
                )
            )
            await db.commit()
        wrong = await dose(client, owner, goat, "PPR", ago(20))
        if order == "record-first":
            await dose(client, owner, goat, "PPR", ago(1200))
            body = await voided_ok(client, owner, wrong)
        else:
            body = await voided_ok(client, owner, wrong)
            await dose(client, owner, goat, "PPR", ago(1200))
        results[order] = (
            [row["components"] for row in body["catch_ups"]],
            (await schedule_row(client, owner, goat, "PPR"))["status"],
        )
    assert results["record-first"] == ([["PPR"]], "OVERDUE")
    assert results["void-first"] == ([], "OVERDUE")


# ---------------------------------------------------------------------------
# U11 (backend half): every seeded programme has a Telugu label key
# ---------------------------------------------------------------------------
def test_u11_every_seeded_programme_has_a_label_key() -> None:
    source = (FRONTEND / "lib" / "task-title.ts").read_text(encoding="utf-8")
    start = source.index("const PROGRAMME_LABEL_KEYS")
    block = source[start : source.index("};", start)]
    keys = set(re.findall(r'^\s*(?:"([^"]+)"|([A-Za-z]+)):', block, re.MULTILINE))
    labelled = {quoted or bare for quoted, bare in keys}
    assert {row[0] for row in VACCINE_TEMPLATES} <= labelled, sorted(
        {row[0] for row in VACCINE_TEMPLATES} - labelled
    )
