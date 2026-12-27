"""signoff-fu-01, independent verification (round 1).

The cluster changes only the vet sign-off sheet (docs/clinical-signoff.md:
Q17 the PPR repeat interval, Q18 the quarantine protocol's duties after a
dose given since arrival, and the hfu-11/16/18 riders) and its doc test. A
sheet the vet signs is only as good as its statements, so these tests check
what the new text says against the running code: through the API, the
record route and the real cadence sweep, at the boundaries and on the
neighbouring cases the doc test reaches only by date arithmetic.

- The page's structure: every decision heading, summary link and "Qn"
  citation resolves (the new rows took Q17 and Q18, not the spec's Q16/Q17).
- Q17: the schedule page follows the PPR template's repeat_months while the
  annual round does not (a shorter template too); a round credits a PPR dose
  only inside Q1's half-interval window, the protocol's day-10 dose included;
  the retention and 54-month arithmetic.
- Q18 (1)/(2): every single-programme protocol duty leaves out an animal
  dosed since arrival and the ET + Tetanus duty keeps and marks her; a pen
  drench leaves the whole batch out of the day-4 combination drench; a drench
  dated after the record's date and a fenbendazole TREATMENT do not count
  (medicine-register: the drenches are fenbendazole, since albendazole is
  cautioned for a doe from 6 months, CAL-DEWORMING).
- Q18 (3): end to end, a herd-round FMD dose on quarantine day 5
  is boosted on release day (40 days after it) when the month's booster round
  is not yet on the board, and on the next month's 1st (61 days) when it is.
- Q6 riders: the next-due confirmation threshold per seeded programme on the
  record route, and a lone dose recorded after the month's booster round was
  declared waiting for next month's round.
"""

import re
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.api.health import NEXT_DUE_SHORT_GAP_DETAIL
from app.core.config import Settings
from app.db import get_sessionmaker
from app.models import HealthEvent, HealthRoundCoverage, Task, VaccineTemplate
from app.seed import VACCINE_TEMPLATES
from app.services.cadence import _PPR_TITLE_KEY
from app.services.health import _booster_interval
from app.services.health_rounds import (
    PRECREDIT_REACH_TOLERANCE_DAYS,
    earliest_reaching_dose_day,
    reach_threshold,
)
from app.services.young_stock import (
    COHORT_LEAD_DAYS,
    KIDS_ROUND_GIVE_FROM_DAY,
    KIDS_ROUND_GIVE_FROM_MONTHS,
    MONTH_NAMES,
    NEXT_DUE_SHORT_GAP_FLOOR_DAYS,
    cohort_window,
    next_due_short_gap_days,
)
from app.utils import add_months, today

from .conftest import owner_with_farm
from .test_cadence import (
    age_animal_introduction,
    age_farm_creation,
    farm_tasks,
    herd_rounds,
    make_animal,
    purchase_batch,
    round_target_ids,
)
from .test_clinical_signoff_doc import (
    DECISIONS,
    DOCS,
    decision_fields,
    signoff_text,
    squash,
    summary_cells,
)
from .test_hfu_02_independent import (
    batch_animal_ids,
    dose_round,
    release,
    sweep,
    work_protocol,
)
from .test_young_stock_course import BOOSTER, components_of, seed_dose
from .type_helpers import Headers, json_int

PREVIEW = "/api/health/events/preview"
EVENTS = "/api/health/events"
ET = "Enterotoxaemia (ET)"

# The half-interval credit Q17's options weighed (PRECREDIT_REPEAT_FRACTION
# before hfu-08; health-08-worm-checks deleted it).
HALF_INTERVAL_BEFORE_HFU_08 = 0.5


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def github_slug(heading: str) -> str:
    """GitHub's heading anchor: lower case, punctuation other than '-' and
    '_' dropped, spaces turned into hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


async def batch_duties(farm_id: int, batch_id: int) -> dict[str, Task]:
    duties: dict[str, Task] = {}
    for task in await farm_tasks(farm_id):
        if task.purchase_batch_id == batch_id and task.title_key is not None:
            duties[task.title_key] = task
    return duties


async def review_duty(
    client: httpx.AsyncClient,
    headers: Headers,
    batch_id: int,
    duty: Task,
    *,
    event_date: date | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"scope": "batch", "purchase_batch_id": batch_id, "task_id": duty.id}
    if event_date is not None:
        body["event_date"] = event_date.isoformat()
    review = await client.post(PREVIEW, json=body, headers=headers)
    assert review.status_code == 200, review.text
    result: dict[str, Any] = review.json()
    return result


def dosed_rows(review: dict[str, Any]) -> list[tuple[int, str, str, bool]]:
    return [
        (int(row["animal_id"]), str(row["component"]), str(row["date"]), bool(row["left_out"]))
        for row in review["already_dosed"]
    ]


async def record_one(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    *,
    event_type: str,
    on: date,
    template: str | None = None,
    product: str = "Field dose",
    **extra: object,
) -> httpx.Response:
    body: dict[str, Any] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": event_type,
        "product_name": product,
        "date": on.isoformat(),
        **extra,
    }
    if template is not None:
        body["schedule_template_name"] = template
        body["disease_target"] = template
    return await client.post(EVENTS, json=body, headers=headers)


async def booster_round(farm_id: int, programme: str, day: date) -> Task | None:
    """The young-stock booster round of ``programme`` for ``day``'s month."""
    rounds = [
        task
        for task in await herd_rounds(farm_id, BOOSTER)
        if components_of(task) == [programme]
        and task.title_args.get("month") == MONTH_NAMES[day.month - 1]
        and task.title_args.get("year") == day.year
    ]
    assert len(rounds) <= 1, [task.title for task in rounds]
    return rounds[0] if rounds else None


async def coverage_of(task_id: int, component: str) -> dict[int, int | None]:
    """animal id -> the health event a round credits for ``component``."""
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthRoundCoverage.animal_id, HealthRoundCoverage.health_event_id).where(
                    HealthRoundCoverage.task_id == task_id,
                    HealthRoundCoverage.component == component,
                )
            )
        ).all()
    return {int(animal_id): event_id for animal_id, event_id in rows}


async def set_template_repeat(name: str, months: float) -> None:
    async with get_sessionmaker()() as db:
        template = (
            await db.execute(select(VaccineTemplate).where(VaccineTemplate.name == name))
        ).scalar_one()
        template.repeat_months = months
        await db.commit()


async def ppr_round_dues(farm_id: int) -> list[date]:
    return [task.due_date for task in await herd_rounds(farm_id, _PPR_TITLE_KEY)]


# ---------------------------------------------------------------------------
# The page's structure
# ---------------------------------------------------------------------------
DECISION_HEADING = re.compile(r"^### (Q\d+|Known gap)\. (.+)$", re.M)


def test_every_decision_heading_link_and_citation_resolves() -> None:
    """Q17 and Q18 are the numbers after decision-7-extras' Q16 (the spec's
    Q16/Q17 were taken). Every summary link is its heading's GitHub anchor,
    every in-page decision link resolves, and every "Qn" the page cites is a
    decision on it (no stray Q19, no reference left at the spec's numbers)."""
    text = signoff_text()
    headings = DECISION_HEADING.findall(text)
    assert [decision for decision, _title in headings] == list(DECISIONS)
    slugs = {decision: github_slug(f"{decision}. {title}") for decision, title in headings}
    assert slugs["Q17"] == "q17-ppr-repeat-interval"
    assert slugs["Q18"] == "q18-quarantine-protocol-duties-and-doses-given-since-arrival-hfu-17"
    links = re.findall(r"^\| \[(Q\d+|Known gap)\]\(#([^)]+)\)", text, re.M)
    assert [decision for decision, _anchor in links] == list(DECISIONS)
    for decision, anchor in links:
        assert anchor == slugs[decision], (decision, anchor)
    every_anchor = {github_slug(line.lstrip("#")) for line in text.splitlines() if line[:1] == "#"}
    for anchor in re.findall(r"\]\(#([^)]+)\)", text):
        assert anchor in every_anchor, anchor
    numbers = {int(decision[1:]) for decision in DECISIONS if decision.startswith("Q")}
    cited = {int(number) for number in re.findall(r"\bQ(\d+)\b", text)}
    assert cited <= numbers, sorted(cited - numbers)


def test_q17_and_q18_cite_the_decisions_that_hold_their_neighbouring_questions() -> None:
    """The cross-references in the new rows point at the decision that asks
    that question: Q1 the pre-credit window, Q6 the course ages, Q3 the Goat
    Pox booster; the summary rows name the vet as the decider."""
    titles = dict(DECISION_HEADING.findall(signoff_text()))
    assert "pre-credit window" in titles["Q1"]
    assert "Course ages" in titles["Q6"]
    assert "Goat Pox need a booster" in titles["Q3"]
    q17 = decision_fields("Q17")
    assert "Q1's credit window" in q17["Current behaviour"]
    assert "the first dose at 4 months (Q6)" in q17["Current behaviour"]
    q18 = decision_fields("Q18")
    # health-07 decided Q3: live Goat Pox has no booster.
    assert "Goat Pox has no booster since health-07 (Q3)" in q18["Current behaviour"]
    for decision in ("Q17", "Q18"):
        _name, _first, who, answer = summary_cells(signoff_text(), decision)
        assert who.startswith("Vet"), who
        # signoff-answers: both were decided by research on 18 December 2026.
        assert answer.startswith("Decided 2026-12-18: "), answer


def test_q17_quotes_the_seeded_ppr_template_and_the_domain_models_default() -> None:
    """Q17 quotes the PPR template's own timing note. The domain model called
    the annual round an app default to confirm before deployment (the
    sentence that made this a decision); since health-07 it gives the
    template's 3 years and the yearly herd round. The Q6 rider's link to the
    domain model's Young-stock course resolves."""
    (note,) = [note for name, _age, _weeks, _repeat, note in VACCINE_TEMPLATES if name == "PPR"]
    current = decision_fields("Q17")["Current behaviour"]
    assert f'noted "{note}"' in current, current
    domain = (DOCS / "domain.md").read_text(encoding="utf-8")
    # herd-vaccines-01-cadence re-baseline: the yearly herd round is the
    # 15 December round, with Goat Pox.
    assert (
        "PPR (every 3 years on the template; the PPR herd round comes once a year on 15 December"
        in squash(domain)
    )
    assert "## Young-stock course" in domain.splitlines()
    assert github_slug("Young-stock course") == "young-stock-course"


# ---------------------------------------------------------------------------
# Q17: what the template sets, and what the round holds itself
# ---------------------------------------------------------------------------
Q17_FIRST = date(2025, 12, 15)


async def test_q17_the_schedule_page_follows_the_ppr_template_and_the_round_does_not(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A camp PPR dose on the round's day: the schedule page shows the next
    dose 36 months on (the template's repeat since health-07), and 6 months
    on once the template says 6 (the page follows the template), but the
    sweep still issues no PPR round at 6 months nor the day before the next
    15 December, and one on it. herd-vaccines-01-cadence re-baseline: the
    round is the 15 December series round (no anniversary round), so the
    calendar, not the template, dates it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, Q17_FIRST - timedelta(days=30))
    animal = json_int((await make_animal(client, headers, "Q17-SCHED"))["id"])
    await age_animal_introduction(farm_id, Q17_FIRST - timedelta(days=30))
    await sweep(monkeypatch, farm_id, Q17_FIRST)
    assert await ppr_round_dues(farm_id) == [Q17_FIRST]
    recorded = await record_one(
        client, headers, animal, event_type="VACCINE", on=Q17_FIRST, template="PPR"
    )
    assert recorded.status_code == 201, recorded.text

    async def ppr_next_due() -> date:
        read = await client.get(f"/api/health/schedule/{animal}", headers=headers)
        assert read.status_code == 200, read.text
        (row,) = [row for row in read.json()["rows"] if row["template_name"] == "PPR"]
        assert row["last_done"] == Q17_FIRST.isoformat()
        return date.fromisoformat(row["next_due"])

    assert await ppr_next_due() == add_months(Q17_FIRST, 36)
    await set_template_repeat("PPR", 6)
    assert await ppr_next_due() == add_months(Q17_FIRST, 6)
    for day in (add_months(Q17_FIRST, 6), add_months(Q17_FIRST, 12) - timedelta(days=1)):
        await sweep(monkeypatch, farm_id, day)
        assert await ppr_round_dues(farm_id) == [Q17_FIRST], day
    anniversary = add_months(Q17_FIRST, 12)
    assert anniversary == date(2026, 12, 15)
    await sweep(monkeypatch, farm_id, anniversary)
    await sweep(monkeypatch, farm_id, anniversary + timedelta(days=1))
    assert await ppr_round_dues(farm_id) == [Q17_FIRST, anniversary]


# herd-vaccines-01-cadence re-baseline: the 15 December series rounds.
Q17_LAST_ROUND = date(2025, 12, 15)
Q17_ANNIVERSARY = date(2026, 12, 15)


async def test_q17_the_annual_round_credits_ppr_doses_only_inside_q1s_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q17: each round credits a PPR dose within Q1's window: the
    quarantine protocol's day-10 dose, or a camp dose recorded on the
    animal. hfu-08 re-baseline (register Q1): the window is the reach rule,
    a dose whose 36-month repeat date reaches the next 15 December round
    (WHOLE_HERD_SERIES) less 28 days, so for the round of 15 Dec 2026
    doses from 17 Nov 2024 (herd-vaccines-01-cadence re-baseline: the
    15 December series round, in place of the anniversary round of 1 Sep
    2026, which credited doses from 17 Nov 2023). On the round's sweep a
    batch bought on the window's first day (its day-10 dose 9 days inside
    it) and a camp dose on the day the window opens are credited; a camp
    dose the day before it opens, and an animal with no dose, are asked.
    The window opens before the farm's last round, so the doses and the
    batch come before it."""
    (repeat,) = [repeat for name, _a, _w, repeat, _n in VACCINE_TEMPLATES if name == "PPR"]
    assert repeat == 36
    threshold = reach_threshold("PPR", Q17_ANNIVERSARY, float(repeat))
    assert threshold == date(2027, 12, 15) - timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)
    window_start = earliest_reaching_dose_day(threshold, float(repeat))
    assert window_start == date(2024, 11, 17)
    # The series is yearly (15 December), not the template's 36 months.
    assert add_months(Q17_LAST_ROUND, 12) == Q17_ANNIVERSARY
    assert window_start < Q17_LAST_ROUND

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, window_start - timedelta(days=31))
    edge, inside, undosed = [
        json_int((await make_animal(client, headers, f"Q17-{name}"))["id"])
        for name in ("EDGE", "INSIDE", "NONE")
    ]
    await age_animal_introduction(farm_id, window_start - timedelta(days=31))
    await seed_dose(farm_id, edge, "PPR", window_start - timedelta(days=1))
    inside_event = await seed_dose(farm_id, inside, "PPR", window_start)
    batch_id = await purchase_batch(client, headers, window_start, count=2)
    arrivals = await batch_animal_ids(batch_id)
    release_id = await work_protocol(client, headers, farm_id, batch_id)
    await release(client, headers, monkeypatch, release_id, window_start + timedelta(days=44))

    await sweep(monkeypatch, farm_id, Q17_LAST_ROUND)
    assert await ppr_round_dues(farm_id) == [Q17_LAST_ROUND]
    await sweep(monkeypatch, farm_id, Q17_ANNIVERSARY - timedelta(days=1))
    assert await ppr_round_dues(farm_id) == [Q17_LAST_ROUND]
    await sweep(monkeypatch, farm_id, Q17_ANNIVERSARY)
    assert await ppr_round_dues(farm_id) == [Q17_LAST_ROUND, Q17_ANNIVERSARY]
    (new_round,) = [
        task
        for task in await herd_rounds(farm_id, _PPR_TITLE_KEY)
        if task.due_date == Q17_ANNIVERSARY
    ]
    assert set(await round_target_ids(new_round.id)) == {edge, inside, undosed, *arrivals}
    credited = await coverage_of(new_round.id, "PPR")
    assert set(credited) == {inside, *arrivals}, credited
    assert credited[inside] == inside_event
    async with get_sessionmaker()() as db:
        protocol_dose_days = set(
            (
                await db.execute(
                    select(HealthEvent.date).where(
                        HealthEvent.id.in_([credited[animal] for animal in arrivals])
                    )
                )
            ).scalars()
        )
    # The day-10 protocol dose: the purchase day plus 9.
    assert protocol_dose_days == {window_start + timedelta(days=9)}


def test_q17_the_three_year_arithmetic_the_options_state() -> None:
    """Q17's 3-year option: Q1's half-interval credits a dose up to 18
    months back and a gap reaches 54 months, and the 1200-day herd-round
    retention outlasts every 36-month cycle from any due date (leap days
    included), counted from the round's completion, which is never before
    its due date."""
    retention = Settings.model_fields["retention_cadence_round_days"].default
    assert retention == 1200
    fields = decision_fields("Q17")
    assert f"Herd rounds are kept for {retention} days" in fields["Options"]
    # health-08-worm-checks deleted PRECREDIT_REPEAT_FRACTION (register Q1):
    # the option's arithmetic is the half-interval rule's before hfu-08.
    assert int(36 * HALF_INTERVAL_BEFORE_HFU_08) == 18
    assert int(36 * (1 + HALF_INTERVAL_BEFORE_HFU_08)) == 54
    day = date(2026, 1, 1)
    longest = 0
    while day < date(2030, 1, 1):
        longest = max(longest, (add_months(day, 36) - day).days)
        day += timedelta(days=1)
    assert longest < retention, longest


# ---------------------------------------------------------------------------
# Q18 (1) and (2): which protocol duties leave a dosed animal out
# ---------------------------------------------------------------------------
async def quarantine_batch(
    client: httpx.AsyncClient, count: int, *, days_ago: int = 45
) -> tuple[Headers, int, int, list[int], date]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    arrived = today() - timedelta(days=days_ago)
    # herd-round-deferrals-and-spacing re-baseline: bucks, since a doe bought
    # as an adult may be in kid and the one deferral rule leaves her out of the
    # live vaccines (and, on a herd round, of PPR).
    batch_id = await purchase_batch(client, headers, arrived, count=count, sex="M")
    return headers, farm_id, batch_id, await batch_animal_ids(batch_id), arrived


async def test_q18_every_single_programme_vaccine_duty_leaves_out_and_et_tetanus_marks(
    client: httpx.AsyncClient,
) -> None:
    """Q18: "Four give one programme each ... Each of these leaves out a
    batch animal that already has a dose of its programme ... The day-20 ET
    + Tetanus duty is the exception: it keeps such an animal listed and
    marks her". A camp dose on day 3 of PPR, Goat Pox, FMD and ET, one per
    animal: the day-10, day-30 and day-40 duties each drop their dosed
    animal and keep the rest; the day-20 duty lists all four and marks the
    ET one."""
    headers, farm_id, batch_id, animals, arrived = await quarantine_batch(client, 4)
    day_3 = arrived + timedelta(days=2)
    programmes = ("PPR", "Goat Pox", "FMD", ET)
    for animal_id, programme in zip(animals, programmes, strict=True):
        dosed = await record_one(
            client, headers, animal_id, event_type="VACCINE", on=day_3, template=programme
        )
        assert dosed.status_code == 201, dosed.text
    duties = await batch_duties(farm_id, batch_id)
    expected = {
        "quarantine_ppr_vaccine": (animals[0], "PPR"),
        "quarantine_goat_pox_vaccine": (animals[1], "Goat Pox"),
        "quarantine_fmd_vaccine": (animals[2], "FMD"),
    }
    for key, (left_out, programme) in expected.items():
        # herd-round-deferrals-and-spacing re-baseline: each duty reviewed for
        # its own day; reviewed for today, the day-40 FMD would leave out
        # every animal while the day-20 ET + Tetanus duty is still pending (the
        # one deferral rule holds FMD 7 days after an ET ask).
        review = await review_duty(
            client, headers, batch_id, duties[key], event_date=duties[key].due_date
        )
        assert review["target_animal_ids"] == [a for a in animals if a != left_out], key
        assert dosed_rows(review) == [(left_out, programme, day_3.isoformat(), True)], key
    combined = await review_duty(client, headers, batch_id, duties["quarantine_et_tetanus_vaccine"])
    assert combined["target_animal_ids"] == animals
    assert dosed_rows(combined) == [(animals[3], ET, day_3.isoformat(), False)]


async def test_q18_a_pen_drench_leaves_the_whole_batch_without_the_combination(
    client: httpx.AsyncClient,
) -> None:
    """Q18 (1): "Any dose counts ... one recorded for her alone or for her
    pen". A single fenbendazole drench recorded for the QUARANTINE pen on day
    2 leaves every batch animal out of the day-4 combination drench: its
    review lists nobody, the duty closes with an empty set, and no batch
    animal ever gets a second drench recorded."""
    headers, farm_id, batch_id, animals, arrived = await quarantine_batch(client, 3)
    day_2 = arrived + timedelta(days=1)
    pen = await client.post(
        PREVIEW, json={"scope": "bucket", "bucket": "QUARANTINE"}, headers=headers
    )
    assert pen.status_code == 200, pen.text
    assert pen.json()["target_animal_ids"] == animals
    drenched = await client.post(
        EVENTS,
        json={
            "scope": "bucket",
            "bucket": "QUARANTINE",
            "expected_animal_ids": animals,
            "type": "DEWORMING",
            # medicine-register (CAL-DEWORMING): albendazole is cautioned for
            # these does, so the single drench is fenbendazole.
            "product_name": "Fenbendazole",
            "date": day_2.isoformat(),
        },
        headers=headers,
    )
    assert drenched.status_code == 201, drenched.text
    deworm = (await batch_duties(farm_id, batch_id))["quarantine_deworm"]
    review = await review_duty(client, headers, batch_id, deworm)
    assert review["target_animal_ids"] == []
    assert dosed_rows(review) == [
        (animal_id, "Deworming", day_2.isoformat(), True) for animal_id in animals
    ]
    closed = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": [],
            "type": "DEWORMING",
            "product_name": "Albendazole + Closantel + Ivermectin",
            "task_id": deworm.id,
            "date": today().isoformat(),
        },
        headers=headers,
    )
    assert closed.status_code == 201, closed.text
    assert closed.json() == []
    async with get_sessionmaker()() as db:
        task = await db.get(Task, deworm.id)
        assert task is not None and task.status == "DONE"
        drenches = (
            await db.execute(
                select(HealthEvent.animal_id, HealthEvent.date).where(
                    HealthEvent.animal_id.in_(animals), HealthEvent.type == "DEWORMING"
                )
            )
        ).all()
    assert sorted(drenches) == [(animal_id, day_2) for animal_id in animals]


async def test_q18_only_a_deworming_record_up_to_the_records_date_counts(
    client: httpx.AsyncClient,
) -> None:
    """Q18: a dose counts "from the purchase day, that day included, to the
    day the duty is recorded", and "every deworming record" counts. A drench
    dated day 6 does not keep an animal out of the day-4 duty recorded on day
    4 (it does once the record's date reaches it); fenbendazole recorded as a
    TREATMENT for a sick arrival on day 2 is no deworming record and never
    counts. The day-4 record then doses all three (medicine-register: the
    drugs are fenbendazole, as albendazole is cautioned for these does)."""
    headers, farm_id, batch_id, animals, arrived = await quarantine_batch(client, 3)
    later, treated, _plain = animals
    day_2, day_4, day_6 = (arrived + timedelta(days=offset) for offset in (1, 3, 5))
    drench = await record_one(
        client, headers, later, event_type="DEWORMING", on=day_6, product="Fenbendazole"
    )
    assert drench.status_code == 201, drench.text
    treatment = await record_one(
        client, headers, treated, event_type="TREATMENT", on=day_2, product="Fenbendazole"
    )
    assert treatment.status_code == 201, treatment.text
    deworm = (await batch_duties(farm_id, batch_id))["quarantine_deworm"]
    assert deworm.due_date == day_4

    on_day_4 = await review_duty(client, headers, batch_id, deworm, event_date=day_4)
    assert on_day_4["target_animal_ids"] == animals
    assert dosed_rows(on_day_4) == []
    on_day_6 = await review_duty(client, headers, batch_id, deworm, event_date=day_6)
    assert on_day_6["target_animal_ids"] == [a for a in animals if a != later]
    assert dosed_rows(on_day_6) == [(later, "Deworming", day_6.isoformat(), True)]

    recorded = await client.post(
        EVENTS,
        json={
            "scope": "batch",
            "purchase_batch_id": batch_id,
            "expected_animal_ids": animals,
            "type": "DEWORMING",
            "product_name": "Fenbendazole + Closantel + Ivermectin",
            "task_id": deworm.id,
            "date": day_4.isoformat(),
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    assert sorted(json_int(row["animal_id"]) for row in recorded.json()) == animals


# ---------------------------------------------------------------------------
# Q18 (3): the booster after a herd-round dose on quarantine day 5
# ---------------------------------------------------------------------------
# (programme, the herd round's title key, its day, the protocol duty that
# leaves the animals out, that duty's day). The round lies in the past, so
# every protocol duty can be recorded on its own due day. Goat Pox has no
# booster since health-07 (register Q3): a day-5 round dose is its whole
# course (test_q18_a_goat_pox_round_dose_in_quarantine_needs_no_booster).
Q18_ROUNDS = {
    "FMD": ("fmd_vaccination_round", date(2026, 9, 1), "quarantine_fmd_vaccine", 40),
}
Q18_DOSE_DAY = 5
Q18_RELEASE_DAY = 45


@pytest.mark.parametrize("programme", sorted(Q18_ROUNDS))
@pytest.mark.parametrize("case", ["round-on-board", "no-round-yet", "added-by-hand"])
async def test_q18_a_round_dose_on_quarantine_day_5_is_boosted_40_or_61_days_later(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    programme: str,
    case: str,
) -> None:
    """Q18 (3), end to end. A batch bought 4 days before the herd's round:
    the vet adds it to the round and it is dosed on its day 5. The protocol's
    own duty for that programme then leaves every animal out, so the round
    dose stays their only one; its booster date falls in quarantine, where
    the month's booster round (declared on its 1st for a herd animal whose
    first dose was that round's) does not list them. The release (day 45,
    40 days after the dose) does not add them to that open booster round:
    they are first asked on the next month's 1st, 61 days after the dose,
    "unless someone adds them to April's round by hand" (then that round
    asks them, and the next month's does not ask again). With no booster
    round on the board yet, the first sweep after the release issues the
    month's round with them, due that day: 40 days.

    dated-repeats-and-young-stock-guards re-baseline (H08-GAP): the release
    month is October, a worm-check month, whose FMD booster round is given
    from the 10th: it is declared on 10 October (1 October before), still
    before the day-45 release on 11 October."""
    booster_round_on_board = case != "no-round-yet"
    round_key, round_day, duty_key, duty_day = Q18_ROUNDS[programme]
    arrival = round_day - timedelta(days=Q18_DOSE_DAY - 1)
    release_day = arrival + timedelta(days=Q18_RELEASE_DAY - 1)
    weeks = {name: w for name, _a, w, _r, _n in VACCINE_TEMPLATES}[programme]
    assert weeks is not None
    booster_day = round_day + _booster_interval(weeks)
    next_first = add_months(round_day.replace(day=1), 2)
    assert (release_day - round_day).days == Q18_RELEASE_DAY - Q18_DOSE_DAY == 40
    assert (next_first - round_day).days == 61
    assert round_day < booster_day < release_day
    for anchor in (release_day.replace(day=1), next_first):
        start, end = cohort_window(anchor)
        assert start <= booster_day <= end

    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, round_day - timedelta(days=31))
    herd = json_int((await make_animal(client, headers, "Q18-HERD"))["id"])
    batch_id = await purchase_batch(client, headers, arrival, count=2)
    arrivals = await batch_animal_ids(batch_id)
    await age_animal_introduction(farm_id, round_day - timedelta(days=31))

    await sweep(monkeypatch, farm_id, round_day)
    (herd_round,) = [
        task for task in await herd_rounds(farm_id, round_key) if task.due_date == round_day
    ]
    assert await round_target_ids(herd_round.id) == [herd]
    # herd-round-deferrals-and-spacing re-baseline: the addition and the round
    # doses are judged on the round's day, when the crew works them; judged on
    # the real today, the batch's day-20 ET + Tetanus duty (then pending and
    # overdue) would hold the arrivals' FMD for 7 days after it (the one
    # deferral rule).
    with monkeypatch.context() as on_round_day:
        for target in ("app.api.health.today", "app.services.health_rounds.today"):
            on_round_day.setattr(target, lambda *_args, _day=round_day, **_kwargs: _day)
        added = await client.post(
            f"/api/health/rounds/{herd_round.id}/targets",
            json={
                "animal_ids": arrivals,
                "reason": "Vet ordered the round's dose in quarantine",
                "quarantine_acknowledged": True,
            },
            headers=headers,
        )
        assert added.status_code == 200, added.text
        await dose_round(client, headers, herd_round.id, programme, round_day, bucket="QUARANTINE")
        if booster_round_on_board:
            # The herd animal's first-ever dose is this round's: it is due its
            # booster on the same day as the arrivals.
            await dose_round(client, headers, herd_round.id, programme, round_day)

    duties = await batch_duties(farm_id, batch_id)
    duty = duties[duty_key]
    assert duty.due_date == arrival + timedelta(days=duty_day - 1)
    review = await review_duty(client, headers, batch_id, duty)
    assert review["target_animal_ids"] == []
    assert dosed_rows(review) == [
        (animal_id, programme, round_day.isoformat(), True) for animal_id in arrivals
    ]

    month_first = release_day.replace(day=1)
    if month_first.month in KIDS_ROUND_GIVE_FROM_MONTHS:
        month_first = month_first.replace(day=KIDS_ROUND_GIVE_FROM_DAY)
    assert month_first < release_day
    await sweep(monkeypatch, farm_id, month_first)
    on_board = await booster_round(farm_id, programme, month_first)
    if booster_round_on_board:
        assert on_board is not None and on_board.due_date == month_first
        assert await round_target_ids(on_board.id) == [herd]
    else:
        assert on_board is None

    release_id = await work_protocol(client, headers, farm_id, batch_id)
    await release(client, headers, monkeypatch, release_id, release_day)
    async with get_sessionmaker()() as db:
        doses = (
            await db.execute(
                select(HealthEvent.animal_id, HealthEvent.date)
                .join(VaccineTemplate, VaccineTemplate.id == HealthEvent.schedule_template_id)
                .where(HealthEvent.animal_id.in_(arrivals), VaccineTemplate.name == programme)
            )
        ).all()
    # The protocol's own duty gave nothing: the round dose is the only one.
    assert sorted(doses) == [(animal_id, round_day) for animal_id in arrivals]

    await sweep(monkeypatch, farm_id, release_day)
    this_month = await booster_round(farm_id, programme, month_first)
    assert this_month is not None
    if case == "added-by-hand":
        assert on_board is not None and this_month.id == on_board.id
        by_hand = await client.post(
            f"/api/health/rounds/{on_board.id}/targets",
            json={"animal_ids": arrivals, "reason": "Booster due since quarantine"},
            headers=headers,
        )
        assert by_hand.status_code == 200, by_hand.text
        assert await round_target_ids(on_board.id) == sorted([herd, *arrivals])
        # Asked, not credited with the round dose as if it were the booster.
        assert set(arrivals).isdisjoint(await coverage_of(on_board.id, programme))
        await sweep(monkeypatch, farm_id, next_first)
        following = await booster_round(farm_id, programme, next_first)
        if following is not None:
            assert set(arrivals).isdisjoint(await round_target_ids(following.id))
    elif booster_round_on_board:
        assert on_board is not None and this_month.id == on_board.id
        assert await round_target_ids(this_month.id) == [herd]
        await sweep(monkeypatch, farm_id, next_first)
        following = await booster_round(farm_id, programme, next_first)
        assert following is not None and following.due_date == next_first
        assert set(arrivals) <= set(await round_target_ids(following.id))
        assert set(arrivals).isdisjoint(await coverage_of(following.id, programme))
        assert (following.due_date - round_day).days == 61
    else:
        assert this_month.due_date == release_day
        assert await round_target_ids(this_month.id) == arrivals
        assert set(arrivals).isdisjoint(await coverage_of(this_month.id, programme))
        assert (this_month.due_date - round_day).days == 40


async def test_q18_a_goat_pox_round_dose_in_quarantine_needs_no_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q18 (3) for Goat Pox since health-07 (register Q3: a live vaccine, no
    booster). A batch bought 4 days before the Goat Pox round is added to it
    and dosed on its day 5; the day-30 duty leaves them out, and after the
    release no booster round ever asks them for Goat Pox: the round dose is
    their whole course, next due 36 months later. herd-vaccines-01-cadence
    re-baseline: the Goat Pox round is the 15 December one."""
    round_day = date(2025, 12, 15)
    arrival = round_day - timedelta(days=Q18_DOSE_DAY - 1)
    release_day = arrival + timedelta(days=Q18_RELEASE_DAY - 1)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, round_day - timedelta(days=31))
    herd = json_int((await make_animal(client, headers, "Q18-POX-HERD"))["id"])
    # herd-round-deferrals-and-spacing re-baseline: bucks, since a doe bought
    # as an adult may be in kid and the one deferral rule leaves her out of the
    # live vaccines (and, on a herd round, of PPR).
    batch_id = await purchase_batch(client, headers, arrival, count=2, sex="M")
    arrivals = await batch_animal_ids(batch_id)
    await age_animal_introduction(farm_id, round_day - timedelta(days=31))

    await sweep(monkeypatch, farm_id, round_day)
    (herd_round,) = [
        task for task in await herd_rounds(farm_id, "goat_pox_round") if task.due_date == round_day
    ]
    assert await round_target_ids(herd_round.id) == [herd]
    added = await client.post(
        f"/api/health/rounds/{herd_round.id}/targets",
        json={
            "animal_ids": arrivals,
            "reason": "Vet ordered the round's dose in quarantine",
            "quarantine_acknowledged": True,
        },
        headers=headers,
    )
    assert added.status_code == 200, added.text
    await dose_round(client, headers, herd_round.id, "Goat Pox", round_day, bucket="QUARANTINE")
    duties = await batch_duties(farm_id, batch_id)
    review = await review_duty(client, headers, batch_id, duties["quarantine_goat_pox_vaccine"])
    assert review["target_animal_ids"] == []

    release_id = await work_protocol(client, headers, farm_id, batch_id)
    await release(client, headers, monkeypatch, release_id, release_day)
    for day in (release_day, add_months(round_day, 1), add_months(round_day, 2)):
        await sweep(monkeypatch, farm_id, day)
        assert await booster_round(farm_id, "Goat Pox", day) is None, day
    for animal_id in arrivals:
        read = await client.get(f"/api/health/schedule/{animal_id}", headers=headers)
        assert read.status_code == 200, read.text
        (row,) = [row for row in read.json()["rows"] if row["template_name"] == "Goat Pox"]
        assert (row["status"], row["last_done"], row["next_due"]) == (
            "DONE",
            round_day.isoformat(),
            add_months(round_day, 36).isoformat(),
        )


# ---------------------------------------------------------------------------
# Q6 riders
# ---------------------------------------------------------------------------
# (template, event type, the threshold Q6 states): the 28-day booster less
# the 7-day lead since health-07; Goat Pox has no booster, so the floor.
Q6_THRESHOLDS = (
    ("FMD", "VACCINE", 21),
    (ET, "VACCINE", 21),
    ("Goat Pox", "VACCINE", NEXT_DUE_SHORT_GAP_FLOOR_DAYS),
    ("Haemorrhagic Septicaemia (HS)", "VACCINE", 21),
    ("PPR", "VACCINE", NEXT_DUE_SHORT_GAP_FLOOR_DAYS),
    ("CCPP", "VACCINE", NEXT_DUE_SHORT_GAP_FLOOR_DAYS),
    ("Deworming", "DEWORMING", NEXT_DUE_SHORT_GAP_FLOOR_DAYS),
)


@pytest.mark.parametrize(
    ("template", "event_type", "threshold"), Q6_THRESHOLDS, ids=[row[0] for row in Q6_THRESHOLDS]
)
async def test_q6_the_next_due_confirmation_threshold_on_the_record_route(
    client: httpx.AsyncClient, template: str, event_type: str, threshold: int
) -> None:
    """Q6 (hfu-16 rider): a next-due date "fewer days after the dose than
    the programme's booster interval less COHORT_LEAD_DAYS (21 days for FMD,
    ET and HS as seeded since health-07)", or than the 14-day floor for PPR,
    Goat Pox, CCPP and deworming, is saved only with next_due_short_acknowledged (else
    409). One day short is refused, then saved when the vet set it; the
    threshold itself is saved without the box."""
    weeks = {name: w for name, _a, w, _r, _n in VACCINE_TEMPLATES}[template]
    assert next_due_short_gap_days(weeks) == threshold
    if weeks:
        assert threshold == _booster_interval(weeks).days - COHORT_LEAD_DAYS
    fields = decision_fields("Q6")["Current behaviour"]
    assert f"`NEXT_DUE_SHORT_GAP_FLOOR_DAYS` ({NEXT_DUE_SHORT_GAP_FLOOR_DAYS})" in fields

    headers = await owner_with_farm(client)
    dose_day = today() - timedelta(days=60)
    animals = [
        json_int((await make_animal(client, headers, f"Q6-NEXT-{index}"))["id"])
        for index in range(3)
    ]

    async def dose(animal_id: int, gap: int, *, acknowledged: bool) -> httpx.Response:
        return await record_one(
            client,
            headers,
            animal_id,
            event_type=event_type,
            on=dose_day,
            template=template,
            next_due_date=(dose_day + timedelta(days=gap)).isoformat(),
            next_due_authority="Farm vet",
            next_due_short_acknowledged=acknowledged,
        )

    short = await dose(animals[0], threshold - 1, acknowledged=False)
    assert short.status_code == 409, short.text
    assert short.json()["code"] == "LIFECYCLE_CONFLICT"
    assert short.json()["detail"] == NEXT_DUE_SHORT_GAP_DETAIL
    vet_set = await dose(animals[1], threshold - 1, acknowledged=True)
    assert vet_set.status_code == 201, vet_set.text
    at_threshold = await dose(animals[2], threshold, acknowledged=False)
    assert at_threshold.status_code == 201, at_threshold.text
    async with get_sessionmaker()() as db:
        saved = (
            await db.execute(
                select(HealthEvent.animal_id).where(HealthEvent.animal_id == animals[0])
            )
        ).all()
    assert saved == []


Q6_DECEMBER = date(2026, 12, 1)


async def test_q6_a_lone_dose_recorded_after_the_booster_round_waits_for_next_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Q6 rider: "An animal registered, or a lone dose recorded, after the
    month's round was declared waits for next month's round ... unless
    someone adds it to the open round by hand: a round keeps the list it was
    declared with". Two adults with a lone FMD dose whose booster dates (5
    and 7 December) are both inside December's window: the one recorded
    before the 1 December round is on it; the one recorded on 3 December is
    not added by the later sweeps that month, no second December round is
    issued, and January's round asks it, 25 days after its booster date."""
    early_dose = date(2026, 11, 10)
    late_dose = date(2026, 11, 12)
    booster = _booster_interval(3.5)
    _start, end = cohort_window(Q6_DECEMBER)
    assert early_dose + booster <= end and late_dose + booster <= end
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2026, 10, 1))
    early, late = [
        json_int((await make_animal(client, headers, f"Q6-LONE-{name}"))["id"])
        for name in ("EARLY", "LATE")
    ]
    await age_animal_introduction(farm_id, date(2026, 10, 1))
    await seed_dose(farm_id, early, "FMD", early_dose)
    await sweep(monkeypatch, farm_id, Q6_DECEMBER)
    december = await booster_round(farm_id, "FMD", Q6_DECEMBER)
    assert december is not None and december.due_date == Q6_DECEMBER
    assert await round_target_ids(december.id) == [early]

    # Recorded through the health form on 3 December (backdated to the
    # dose day), after the 1 December round was declared.
    recorded = await record_one(
        client, headers, late, event_type="VACCINE", on=late_dose, template="FMD"
    )
    assert recorded.status_code == 201, recorded.text
    for day in (date(2026, 12, 3), date(2026, 12, 8), date(2026, 12, 20)):
        await sweep(monkeypatch, farm_id, day)
        still = await booster_round(farm_id, "FMD", day)
        assert still is not None and still.id == december.id, day
        assert await round_target_ids(december.id) == [early], day

    january_first = add_months(Q6_DECEMBER, 1)
    await sweep(monkeypatch, farm_id, january_first)
    january = await booster_round(farm_id, "FMD", january_first)
    assert january is not None and january.due_date == january_first
    assert late in await round_target_ids(january.id)
    assert late not in await coverage_of(january.id, "FMD")
    assert (january_first - (late_dose + booster)).days == 25
