"""health-03 independent verification: the young-stock course and litter checks.

Written by the independent tester (round 1) from the finding
domain-osmanabadi-telangana-3 and the health-03 plan, not from the
implementer's tests. Each case aims at a seam those tests do not pin:

* the cohort window edges (1st + 7 days lead, 120-day catch-up) for first
  doses and for boosters, and the herd-round age gate's exact boundary;
* effective birth date (estimated DOB), unknown DOB, departed kids;
* dedupe across the month (a skipped round still stands for its month), the
  next month's catch-up, and a course recorded end to end through the API;
* tenancy of the rounds and of the "already owed elsewhere" rule;
* that an animal left out of one round because another round "owns" it is
  really asked by that other round (no kid falls between two rounds);
* the per-litter coccidiosis and weaning parasite checks across every way the
  last kid can leave the herd, sibling litters and completed checks.

Round 2 (after the per-programme "owed elsewhere" rule and evidence
crediting) adds: the finding's July-born kid worked through a whole year the
way the board asks for it; off-round doses crediting only what each round
would count; concurrent camp doses closing a round once; an overdue course
round never hiding an animal from a later whole-herd round; and an explicitly
added arrival never asked for its booster days after its protocol dose.

Business dates are frozen in the past (2025-2026) so health events can be
recorded through the API against the rounds without postdating the farm's
real date.

health-07 re-baseline (register H07-VALUES, Q6): the course is ET at 2 months
and FMD, PPR and Goat Pox at 4 months, FMD and ET boosted 28 days later, PPR
and Goat Pox (live vaccines) never; a dose counts from 14 days before its
first-dose age (7 for PPR and Goat Pox). Each case keeps its scenario with
the kids' birth dates moved to the new ages.

herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox herd rounds are
the 15 December series rounds (no anniversary PPR round, no November Goat
Pox round); before a farm's first 15 December round, its first PPR and Goat
Pox rounds come at the 1st and 15th sessions and leave a goat another open
round asks to that round. The 1 May round asks ET only (HS is conditional:
no cadence round asks it), so a case that needs an ET + HS round uses one
the farm declares.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import (
    Animal,
    HealthEvent,
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
)
from app.services.health import canonical_target_for_task, programme_components_for_task
from app.utils import today

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import deferral_rows, et_course, owed_listing, owed_rounds
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_counts_for,
    round_coverage,
    round_target_ids,
    run_ensure,
    work_quarantine_protocol,
)
from .test_hfu_02_independent import declare_round
from .test_kidding_husbandry import breeding_tasks, confirmed_pregnancy, iso, post_kidding
from .test_young_stock_course import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    components_of,
    make_kid,
    record_round_component,
    seed_dose,
    task_by_id,
    young_stock_rounds,
)
from .type_helpers import Headers, JsonObject, json_int, json_object

HS = "Haemorrhagic Septicaemia (HS)"
LITTER_KEYS = ("kid_coccidiosis_check", "kid_weaning_parasite_check")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def new_farm(client: httpx.AsyncClient, email: str = "owner@farm.in") -> tuple[Headers, int]:
    headers = await owner_with_farm(client, email=email, farm_name=f"Farm of {email}")
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    return headers, farm_id


async def first_dose_round(farm_id: int, age_months: int) -> Task | None:
    rounds = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == age_months
    ]
    assert len(rounds) <= 1, [task.title for task in rounds]
    return rounds[0] if rounds else None


async def booster_round(farm_id: int, component: str, month: str) -> Task | None:
    rounds = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == [component] and task.title_args.get("month") == month
    ]
    assert len(rounds) <= 1, [task.title for task in rounds]
    return rounds[0] if rounds else None


async def rounds_asking(
    farm_id: int, animal_id: int, component: str, *, pending_only: bool
) -> list[Task]:
    """Herd-level rounds that list ``animal_id`` as a live target for ``component``.

    A live target is snapshotted or added, not excluded, and (for a pending
    round) not yet covered for that component.
    """
    asking: list[Task] = []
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
        for task, round_ in rows:
            if component not in round_.required_components:
                continue
            if pending_only and task.status != "PENDING":
                continue
            excluded = (
                await db.execute(
                    select(HealthRoundExclusion.animal_id).where(
                        HealthRoundExclusion.task_id == task.id,
                        HealthRoundExclusion.animal_id == animal_id,
                    )
                )
            ).first()
            if excluded is not None:
                continue
            if pending_only:
                covered = (
                    await db.execute(
                        select(HealthRoundCoverage.animal_id).where(
                            HealthRoundCoverage.task_id == task.id,
                            HealthRoundCoverage.animal_id == animal_id,
                            HealthRoundCoverage.component == component,
                        )
                    )
                ).first()
                if covered is not None:
                    continue
            asking.append(task)
    return asking


async def change_status(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, status: str
) -> httpx.Response:
    return await client.post(
        f"/api/animals/{animal_id}/status",
        json={"new_status": status, "date": iso(today())},
        headers=headers,
    )


def litter_checks(tasks: list[Task]) -> dict[str, Task]:
    return {str(task.title_key): task for task in tasks if task.title_key in LITTER_KEYS}


# ---------------------------------------------------------------------------
# cohort window edges
# ---------------------------------------------------------------------------
async def test_first_dose_window_takes_kids_due_by_the_8th_and_back_240_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anchor 1 Dec 2025: the window is 5 Apr .. 8 Dec 2025 (inclusive).

    A kid reaching 4 months on 8 Dec is in; on 9 Dec it waits for January.
    A kid that reached 4 months exactly 240 days before (5 Apr) is still
    caught up; one day older (4 Apr) is not and is left to the herd rounds
    (it is old enough for the December PPR round instead). hfu-08 re-baseline
    (register Q6): the catch-up is 240 days; with 120 the window opened on
    3 Aug."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    lead_in = await make_kid(client, headers, "LEAD-IN", sex="M", born=date(2025, 8, 8))
    lead_out = await make_kid(client, headers, "LEAD-OUT", sex="F", born=date(2025, 8, 9))
    catch_in = await make_kid(client, headers, "CATCH-IN", sex="M", born=date(2024, 12, 5))
    catch_out = await make_kid(client, headers, "CATCH-OUT", sex="F", born=date(2024, 12, 4))
    # herd-round-deferrals-and-spacing re-baseline: their ET courses, so no
    # kids' ET round holds the 4-month FMD (FMD 7 days after ET, CAL-FMD).
    for each in (lead_in, lead_out, catch_in, catch_out):
        await et_course(
            farm_id, json_int(each["id"]), date.fromisoformat(str(each["date_of_birth"]))
        )

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await first_dose_round(farm_id, 4)
    assert december is not None
    assert await round_target_ids(december.id) == sorted([lead_in["id"], catch_in["id"]])
    # The over-age kid goes to the farm's PPR round and the under-age ones
    # are left out of it. CATCH-IN is in the last month of its catch-up:
    # January's round cannot take it, so the PPR round lists it as well
    # (remediation round 3: were the December round skipped, nothing else
    # would ask it for PPR for a year). The PPR dose recorded in either
    # round counts in both. herd-vaccines-01-cadence re-baseline: the PPR
    # round is the 15 December one (on 1 December none is due).
    assert await herd_rounds(farm_id, "ppr_vaccination_round") == []
    freeze_business_date(monkeypatch, date(2025, 12, 15))
    await run_ensure(farm_id)
    (ppr,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    ppr_targets = await round_target_ids(ppr.id)
    assert {catch_out["id"], catch_in["id"]} <= set(ppr_targets)
    assert {lead_in["id"], lead_out["id"]}.isdisjoint(ppr_targets)

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    january = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4 and task.title_args.get("month") == "January"
    ]
    assert len(january) == 1
    # LEAD-OUT joins in January; LEAD-IN is still owed by the open December
    # round, so it is not asked twice.
    assert await round_target_ids(january[0].id) == [lead_out["id"]]


async def test_booster_window_edges_and_lone_valid_dose_rule(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FMD booster interval is 28 days (4 weeks, health-07). Anchor 1 Jan
    2026: booster dates 3 Sep 2025 .. 8 Jan 2026, so lone doses 6 Aug .. 11 Dec.

    * lone dose 11 Dec (booster 8 Jan) -> January booster round;
    * lone dose 12 Dec (booster 9 Jan) -> not January; February;
    * an under-age dose at 6 weeks (more than 14 days before 4 months, with
      no dated booster to start an early course) does not count, so a later
      valid dose is still the lone primary dose and is boosted;
    * two valid doses (already boosted) -> never in a booster round."""
    headers, farm_id = await new_farm(client)
    born = date(2025, 7, 1)  # 4 months on 1 Nov 2025
    edge_in = await make_kid(client, headers, "EDGE-IN", sex="M", born=born)
    edge_out = await make_kid(client, headers, "EDGE-OUT", sex="F", born=born)
    early = await make_kid(client, headers, "EARLY-DOSE", sex="M", born=born)
    boosted = await make_kid(client, headers, "BOOSTED", sex="F", born=born)
    for kid in (edge_in, edge_out, early, boosted):
        for name in ("PPR", "Goat Pox"):
            await seed_dose(farm_id, json_int(kid["id"]), name, date(2025, 11, 3))
        # ET first dose at 2 months, boosted: keeps them out of ET rounds.
        # dated-repeats-and-young-stock-guards re-baseline: the booster
        # carries the vet's yearly date, so no farm-protocol ET repeat (a
        # finisher's 1 Dec, a grower's 1 Jan) is asked in these months: an ET
        # step that month would hold the kids' FMD to the next month
        # (register Q6).
        await seed_dose(farm_id, json_int(kid["id"]), ET, date(2025, 9, 1))
        await seed_dose(
            farm_id, json_int(kid["id"]), ET, date(2025, 9, 29), next_due=date(2026, 9, 29)
        )
    await seed_dose(farm_id, json_int(edge_in["id"]), "FMD", date(2025, 12, 11))
    await seed_dose(farm_id, json_int(edge_out["id"]), "FMD", date(2025, 12, 12))
    await seed_dose(farm_id, json_int(early["id"]), "FMD", date(2025, 8, 12))
    await seed_dose(farm_id, json_int(early["id"]), "FMD", date(2025, 12, 10))
    await seed_dose(farm_id, json_int(boosted["id"]), "FMD", date(2025, 11, 3))
    await seed_dose(farm_id, json_int(boosted["id"]), "FMD", date(2025, 12, 1))

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    january = await booster_round(farm_id, "FMD", "January")
    assert january is not None
    assert await round_target_ids(january.id) == sorted([edge_in["id"], early["id"]])
    assert await round_counts_for(january.id) == (2, 0, 0, 2)

    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # February is a worm-check month, so the FMD booster round comes on the
    # 10th.
    freeze_business_date(monkeypatch, date(2026, 2, 10))
    await run_ensure(farm_id)
    february = await booster_round(farm_id, "FMD", "February")
    assert february is not None
    # EDGE-IN and EARLY-DOSE are still owed by the open January round.
    assert await round_target_ids(february.id) == [edge_out["id"]]
    assert boosted["id"] not in await round_target_ids(february.id)


async def test_herd_round_age_gate_is_the_oldest_first_dose_age_of_its_programmes(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """health-07 (register Q5: every round gated at its course age): a
    whole-herd round is age-gated by the oldest first-dose age of its
    programmes, in the course or not (before health-07 only the course
    programmes counted, so a CCPP or deworming round kept every animal).
    Each gate is exact: a kid that age on the round's day joins, one a day
    younger is left out.

    * A CCPP round is gated at CCPP's placeholder 3 months.
    * The 1 May ET+HS round is gated at HS's 4 months (ET's is 2).
    * The June deworming round is gated at deworming's 2 months.

    herd-vaccines-01-cadence re-baseline: the cadence's 1 May round asks ET
    only (gated at ET's 2 months, and these kids, with no ET dose, are the
    kids' 2-month round's), so the ET + HS round is one the farm declares
    on 1 May; its gate is HS's 4 months as before.

    cadence-jan27 re-baseline: the sweep issues no January CCPP or deworming
    round any more (register CAL-CCPP and Q8). The CCPP round is one the farm
    declares on 1 Jan, and the deworming round is June's."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    on_age = await make_kid(client, headers, "ON-AGE", sex="M", born=date(2025, 10, 1))
    day_short = await make_kid(client, headers, "DAY-SHORT", sex="F", born=date(2025, 10, 2))

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, "ccpp_round") == []
    assert await herd_rounds(farm_id, "deworming_round") == []
    ccpp = await declare_round(
        farm_id, title_key="ccpp_round", title="CCPP round ({year})", snapshot_day=date(2026, 1, 1)
    )
    assert await round_target_ids(ccpp) == sorted([adult["id"], on_age["id"]])

    four_months = await make_kid(client, headers, "ET-ON-AGE", sex="M", born=date(2026, 1, 1))
    a_day_short = await make_kid(client, headers, "ET-DAY-SHORT", sex="F", born=date(2026, 1, 2))
    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    (et_round,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert programme_components_for_task(et_round) == (ET,)
    assert {four_months["id"], a_day_short["id"]}.isdisjoint(await round_target_ids(et_round.id))
    et_hs = await declare_round(
        farm_id,
        title_key=None,
        title="ET + HS pre-monsoon round ({year})",
        snapshot_day=date(2026, 5, 1),
    )
    et_hs_targets = await round_target_ids(et_hs)
    assert four_months["id"] in et_hs_targets
    assert a_day_short["id"] not in et_hs_targets

    two_months = await make_kid(client, headers, "DW-ON-AGE", sex="M", born=date(2026, 4, 1))
    await make_kid(client, headers, "DW-DAY-SHORT", sex="F", born=date(2026, 4, 2))
    freeze_business_date(monkeypatch, date(2026, 6, 1))
    await run_ensure(farm_id)
    (deworming,) = await herd_rounds(farm_id, "deworming_round")
    assert deworming.title_args.get("month") == "June"
    assert await round_target_ids(deworming.id) == sorted(
        animal["id"] for animal in (adult, on_age, day_short, four_months, a_day_short, two_months)
    )


# ---------------------------------------------------------------------------
# who is in a cohort
# ---------------------------------------------------------------------------
async def test_estimated_birth_date_counts_and_departed_kids_are_left_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bought kid with only an estimated birth date is in the 4-month round;
    an adult with no birth date is not; a dead or sold kid is not."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "NO-DOB-ADULT")
    estimated = await make_animal(
        client, headers, "EST-DOB", sex="M", estimated_dob=date(2025, 8, 1).isoformat()
    )
    alive = await make_kid(client, headers, "KID-ALIVE", sex="M", born=date(2025, 8, 1))
    dead = await make_kid(client, headers, "KID-DEAD", sex="M", born=date(2025, 8, 1))
    sold = await make_kid(client, headers, "KID-SOLD", sex="F", born=date(2025, 8, 1))
    assert (await change_status(client, headers, json_int(dead["id"]), "DEAD")).status_code == 200
    assert (await change_status(client, headers, json_int(sold["id"]), "SOLD")).status_code == 200

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await first_dose_round(farm_id, 4)
    assert december is not None
    assert await round_target_ids(december.id) == sorted([estimated["id"], alive["id"]])


async def test_rounds_and_the_owed_elsewhere_rule_stay_inside_the_farm(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two farms with kids of the same age: each farm's round targets only
    its own kids, another farm's open round never makes a kid "owed
    elsewhere", and another farm cannot read the round."""
    headers_a, farm_a = await new_farm(client, "a@farm.in")
    headers_b, farm_b = await new_farm(client, "b@farm.in")
    kid_a = await make_kid(client, headers_a, "A-KID", sex="M", born=date(2025, 8, 1))
    kid_b = await make_kid(client, headers_b, "B-KID", sex="M", born=date(2025, 8, 1))

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_b)
    await run_ensure(farm_a)
    round_a = await first_dose_round(farm_a, 4)
    round_b = await first_dose_round(farm_b, 4)
    assert round_a is not None and round_b is not None
    assert await round_target_ids(round_a.id) == [kid_a["id"]]
    assert await round_target_ids(round_b.id) == [kid_b["id"]]

    foreign = await client.get(f"/api/health/rounds/{round_b.id}", headers=headers_a)
    assert foreign.status_code == 404, foreign.text
    own = await client.get(f"/api/health/rounds/{round_a.id}", headers=headers_a)
    assert own.status_code == 200, own.text
    assert own.json()["required_components"] == ["FMD", "PPR", "Goat Pox"]
    assert [row["animal_id"] for row in own.json()["targets"]] == [kid_a["id"]]


# ---------------------------------------------------------------------------
# dedupe, skip, catch-up and the course recorded end to end
# ---------------------------------------------------------------------------
async def test_skipped_round_stands_for_its_month_and_next_month_catches_up(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skipped December round is not re-issued in December, even when a new
    kid enters the December window after it was declared. January's round
    takes both kids (120-day catch-up); repeat sweeps stay idempotent."""
    headers, farm_id = await new_farm(client)
    first = await make_kid(client, headers, "FIRST", sex="M", born=date(2025, 7, 26))

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await first_dose_round(farm_id, 4)
    assert december is not None
    skipped = await client.post(
        f"/api/tasks/{december.id}/skip",
        json={"reason": "Vaccine not available at the veterinary dispensary"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text

    late = await make_kid(client, headers, "LATE-ENTRY", sex="F", born=date(2025, 8, 5))
    freeze_business_date(monkeypatch, date(2025, 12, 15))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    assert [
        task.id
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ] == [december.id]

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    for _ in range(3):
        await run_ensure(farm_id)
    january = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("month") == "January" and task.title_args.get("age_months") == 4
    ]
    assert len(january) == 1
    assert await round_target_ids(january[0].id) == sorted([first["id"], late["id"]])
    assert january[0].status == "PENDING"


async def test_course_recorded_through_the_api_feeds_the_boosters_and_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end through the health form's API: the December 4-month round
    and the kids' 2-month ET round (a catch-up: their ET was due on 26 Sep)
    are recorded pen by pen and close DONE; a later December sweep issues
    nothing; January asks the same kids for their FMD and ET boosters (28
    days, health-07), never for PPR or Goat Pox again (live vaccines, no
    booster) and never in a second first-dose round; once the boosters are
    in, February asks nothing more."""
    headers, farm_id = await new_farm(client)
    buck = await make_kid(client, headers, "B-1", sex="M", born=date(2025, 7, 26))
    doe = await make_kid(client, headers, "D-1", sex="F", born=date(2025, 7, 26))
    kids = sorted([buck["id"], doe["id"]])

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await first_dose_round(farm_id, 4)
    et_round = await first_dose_round(farm_id, 2)
    assert december is not None and et_round is not None
    assert components_of(et_round) == [ET]
    assert await round_target_ids(et_round.id) == kids
    # herd-round-deferrals-and-spacing re-baseline (register CAL-FMD: FMD
    # and an ET dose at least 7 days apart, FMD waits): the ET round asks
    # both kids the day the 4-month round does, so the one deferral rule
    # defers their FMD on it. PPR, Goat Pox and ET are recorded on 2 Dec and
    # both rounds close; the FMD is owed, and the 15 Dec session's owed-doses
    # round asks it (ET + 7 days has passed).
    rows = await deferral_rows(december.id)
    assert set(rows) == {(kid_id, "FMD") for kid_id in kids}
    assert {row.reason for row in rows.values()} == {"FMD_CLOSTRIDIAL_SPACING"}
    for bucket in ("MALE_KIDS", "FEMALE_KIDS"):
        for task, component in (
            (december, "PPR"),
            (december, "Goat Pox"),
            (et_round, ET),
        ):
            recorded = await record_round_component(
                client,
                headers,
                task.id,
                bucket=bucket,
                component=component,
                on=date(2025, 12, 2),
            )
            assert recorded.status_code == 201, (bucket, component, recorded.text)
    for task in (december, et_round):
        assert (await task_by_id(task.id)).status == "DONE"
    first_doses = sorted([december.id, et_round.id])

    # dated-repeats-and-young-stock-guards re-baseline (register Q6: 'a kid
    # listed for an ET step in a month gets its FMD the next month'): on the
    # kids' lists the spacing holds the FMD to January's kids' round, so the
    # 15 Dec session owes nothing.
    assert {row.give_from for row in rows.values()} == {date(2026, 1, 1)}
    freeze_business_date(monkeypatch, date(2025, 12, 15))
    await run_ensure(farm_id)
    assert owed_listing(await owed_rounds(farm_id), date(2025, 12, 15)) == {}

    freeze_business_date(monkeypatch, date(2025, 12, 20))
    await run_ensure(farm_id)
    assert sorted(task.id for task in await young_stock_rounds(farm_id, FIRST_DOSE)) == first_doses
    assert await young_stock_rounds(farm_id, BOOSTER) == []

    # January asks the ET booster (28 days after 2 Dec) and, by January's
    # 4-month round, the FMD. The ET booster is on January's ET list too, so
    # the FMD waits again, now 7 days (the month-later spacing applies once
    # per due dose): owed from 8 January, at the 15 January session.
    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    january_first = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("month") == "January"
    ]
    assert [components_of(task) for task in january_first] == [["FMD", "PPR", "Goat Pox"]]
    assert await round_target_ids(january_first[0].id) == kids
    january_rows = await deferral_rows(january_first[0].id)
    assert set(january_rows) == {(kid_id, "FMD") for kid_id in kids}
    assert {row.give_from for row in january_rows.values()} == {date(2026, 1, 8)}
    boosters = {components_of(task)[0]: task for task in await young_stock_rounds(farm_id, BOOSTER)}
    assert set(boosters) == {ET}
    assert await round_target_ids(boosters[ET].id) == kids
    for bucket in ("MALE_KIDS", "FEMALE_KIDS"):
        recorded = await record_round_component(
            client, headers, boosters[ET].id, bucket=bucket, component=ET, on=date(2026, 1, 2)
        )
        assert recorded.status_code == 201, recorded.text
    assert (await task_by_id(boosters[ET].id)).status == "DONE"

    freeze_business_date(monkeypatch, date(2026, 1, 15))
    await run_ensure(farm_id)
    assert owed_listing(await owed_rounds(farm_id), date(2026, 1, 15)) == {("FMD",): kids}
    (owed_fmd,) = await owed_rounds(farm_id)
    for bucket in ("MALE_KIDS", "FEMALE_KIDS"):
        recorded = await record_round_component(
            client, headers, owed_fmd.id, bucket=bucket, component="FMD", on=date(2026, 1, 16)
        )
        assert recorded.status_code == 201, (bucket, recorded.text)
    assert (await task_by_id(owed_fmd.id)).status == "DONE"

    # The FMD booster (28 days after 16 Jan, 13 Feb) falls after February's
    # window (its 8th), so March's: the herd's 1 March FMD round asks it
    # (the kids' booster round leaves them to it while April's would take
    # them). February, a worm-check month, gives its FMD steps from the 10th.
    freeze_business_date(monkeypatch, date(2026, 2, 10))
    await run_ensure(farm_id)
    assert [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if task.title_args.get("month") == "February"
    ] == []
    freeze_business_date(monkeypatch, date(2026, 3, 1))
    await run_ensure(farm_id)
    assert [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if task.title_args.get("month") == "March"
    ] == []
    (march,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "March"
    ]
    assert set(kids) <= set(await round_target_ids(march.id))
    for bucket in ("MALE_KIDS", "FEMALE_KIDS"):
        recorded = await record_round_component(
            client, headers, march.id, bucket=bucket, component="FMD", on=date(2026, 3, 2)
        )
        assert recorded.status_code == 201, recorded.text
    # Fully boosted FMD and ET, never PPR or Goat Pox again: the course's
    # next ask is the farm protocol's dated ET repeat (the buck's 1 April,
    # 3 months after his 2 January dose; the doe's 1 May, 4 months).
    assert sorted(task.id for task in await young_stock_rounds(farm_id, FIRST_DOSE)) == sorted(
        [*first_doses, january_first[0].id]
    )
    freeze_business_date(monkeypatch, date(2026, 4, 1))
    await run_ensure(farm_id)
    april = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if task.title_args.get("month") == "April"
    ]
    assert [components_of(task) for task in april] == [[ET]]
    assert await round_target_ids(april[0].id) == [buck["id"]]


async def test_young_stock_round_refuses_foreign_templates_and_mismatched_targets(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record path validates against the round's server-owned
    components: an ET record cannot close the 4-month round, and a target
    naming a different programme from the chosen template is refused."""
    headers, farm_id = await new_farm(client)
    kid = await make_kid(client, headers, "KID", sex="M", born=date(2025, 7, 26))
    # herd-round-deferrals-and-spacing re-baseline: his ET course, so no kids'
    # ET round holds his 4-month FMD (FMD 7 days after ET, CAL-FMD).
    await et_course(farm_id, json_int(kid["id"]), date(2025, 7, 26))
    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await first_dose_round(farm_id, 4)
    assert december is not None

    base = {
        "scope": "bucket",
        "bucket": "MALE_KIDS",
        "expected_animal_ids": [kid["id"]],
        "type": "VACCINE",
        "task_id": december.id,
        "date": "2025-12-02",
    }
    wrong_template = await client.post(
        "/api/health/events",
        json=base | {"disease_target": ET, "schedule_template_name": ET},
        headers=headers,
    )
    assert wrong_template.status_code == 422, wrong_template.text
    mismatched = await client.post(
        "/api/health/events",
        json=base | {"disease_target": "PPR", "schedule_template_name": "FMD"},
        headers=headers,
    )
    assert mismatched.status_code == 422, mismatched.text
    assert await round_counts_for(december.id) == (1, 0, 0, 3)
    assert (await task_by_id(december.id)).status == "PENDING"


# ---------------------------------------------------------------------------
# no kid falls between two rounds
# ---------------------------------------------------------------------------
async def test_kid_in_an_open_mid_month_ppr_round_still_gets_its_fmd_and_goat_pox(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 12 Oct 2024 reaches 4 months on 12 Feb 2025, after the
    February window (1 Feb + 7 days). The farm's annual PPR round falls on
    20 Feb, when the kid is old enough, so the PPR round takes it.
    (herd-vaccines-01-cadence re-baseline: no anniversary round; the farm's
    first PPR round comes at the 15 Feb session, February being a worm-check
    month, whose 1st carries none.)

    On 1 Mar the March FMD herd round leaves the kid out because "the course
    gives it FMD this month". But the course's 4-month round [FMD, PPR,
    Goat Pox] leaves out any animal still owed one of its components by
    another open round, and the PPR round is still being worked pen by pen.
    Before health-03 the March FMD round took every active animal, so the
    kid got FMD at 4.5 months; it must still be asked for FMD in March, and
    for Goat Pox by the course while the PPR round is still open."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    kid = await make_kid(client, headers, "KID-OCT", sex="M", born=date(2024, 10, 12))
    # herd-round-deferrals-and-spacing re-baseline: his ET course, so no kids'
    # ET round holds his FMD (FMD 7 days after ET, CAL-FMD).
    await et_course(farm_id, json_int(kid["id"]), date(2024, 10, 12))

    freeze_business_date(monkeypatch, date(2025, 2, 15))
    await run_ensure(farm_id)
    (ppr,) = await herd_rounds(farm_id, "ppr_first_round")
    # The PPR round stays open (the adult's pen is not recorded yet); whether
    # it takes the kid is the implementation's choice, but the kid must not
    # lose its other first doses either way.
    assert adult["id"] in await round_target_ids(ppr.id)
    assert ppr.status == "PENDING"

    freeze_business_date(monkeypatch, date(2025, 3, 1))
    await run_ensure(farm_id)
    assert await rounds_asking(farm_id, json_int(kid["id"]), "FMD", pending_only=True) != [], (
        "the kid is in neither the March FMD herd round nor a young-stock round"
    )

    freeze_business_date(monkeypatch, date(2025, 4, 1))
    await run_ensure(farm_id)
    assert await rounds_asking(farm_id, json_int(kid["id"]), "Goat Pox", pending_only=True) != []
    # Nor is it ever asked for PPR twice at once.
    assert len(await rounds_asking(farm_id, json_int(kid["id"]), "PPR", pending_only=True)) <= 1


async def test_kid_under_six_months_at_the_premonsoon_round_still_gets_hs(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 20 Nov 2025 with its whole course done on time (FMD, PPR,
    Goat Pox at 3 months, boosters, ET at 4 months and its booster) is 5.4
    months old at the 1 May 2026 ET + HS pre-monsoon round.

    The new age gate leaves it out of that round because HS is first given
    at 6 months, on the premise that "the young-stock course covers them".
    The course does not include HS, and no later round in the monsoon asks
    it either, so the kid goes through its first monsoon (HS season) with no
    HS dose; before health-03 the May round gave it one. Some round must
    ask the kid for HS by the end of the monsoon.

    herd-vaccines-01-cadence re-baseline (register CAL-ET-HS, Q5): HS is a
    conditional vaccine (WHOLE_HERD_SERIES: off unless the farm enables it,
    herd-vaccines-02's switch), so the 1 May round asks ET only and no
    cadence round asks anyone for HS, this kid included. The case now pins
    that: the May round's components are ET's alone and no round asks HS
    through the monsoon."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    kid = await make_kid(client, headers, "KID-HS", sex="F", born=date(2025, 11, 20))
    kid_id = json_int(kid["id"])
    for name in ("FMD", "PPR", "Goat Pox"):
        await seed_dose(farm_id, kid_id, name, date(2026, 2, 21))
    for name in ("FMD", "Goat Pox"):
        await seed_dose(farm_id, kid_id, name, date(2026, 3, 18))
    await seed_dose(farm_id, kid_id, ET, date(2026, 3, 21))
    await seed_dose(farm_id, kid_id, ET, date(2026, 4, 15))

    for month in range(5, 11):
        freeze_business_date(monkeypatch, date(2026, month, 1))
        await run_ensure(farm_id)
    (et_round,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert await _required_components(et_round.id) == [ET]
    assert await rounds_asking(farm_id, kid_id, HS, pending_only=False) == []


async def _required_components(task_id: int) -> list[str]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return list(round_.required_components)


# ---------------------------------------------------------------------------
# per-litter early-life checks
# ---------------------------------------------------------------------------
async def test_litter_checks_close_when_the_last_kids_are_sold_or_culled(
    client: httpx.AsyncClient,
) -> None:
    """Death is not the only way a litter leaves: a doeling sold and a
    buckling culled leave no kid to check, so both checks are skipped."""
    headers, farm_id = await new_farm(client)
    _doe, _buck, br = await confirmed_pregnancy(client, headers, tag="LIT-1", bred_days_ago=160)
    born = await post_kidding(
        client,
        headers,
        br["id"],
        iso(today() - timedelta(days=12)),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert born.status_code == 201, born.text
    by_sex = {row["sex"]: json_int(row["animal_id"]) for row in born.json()["kids"]}

    assert (await change_status(client, headers, by_sex["F"], "SOLD")).status_code == 200
    checks = litter_checks(await breeding_tasks(farm_id, br["id"]))
    assert {task.status for task in checks.values()} == {"PENDING"}

    culled = await change_status(client, headers, by_sex["M"], "CULLED")
    assert culled.status_code == 200, culled.text
    checks = litter_checks(await breeding_tasks(farm_id, br["id"]))
    assert len(checks) == 2
    assert {task.status for task in checks.values()} == {"SKIPPED"}


async def test_another_litters_checks_are_untouched_and_done_checks_stay_done(
    client: httpx.AsyncClient,
) -> None:
    """Litter A's coccidiosis check is completed by the owner; then A's only
    kid dies. A's weaning check is skipped but the completed check stays
    DONE, and litter B (another doe, same days) keeps both checks pending."""
    headers, farm_id = await new_farm(client)
    _doe_a, _buck_a, br_a = await confirmed_pregnancy(
        client, headers, tag="LIT-A", bred_days_ago=180
    )
    _doe_b, _buck_b, br_b = await confirmed_pregnancy(
        client, headers, tag="LIT-B", bred_days_ago=180
    )
    kidding_day = today() - timedelta(days=30)
    born_a = await post_kidding(client, headers, br_a["id"], iso(kidding_day), kids=[{"sex": "F"}])
    born_b = await post_kidding(client, headers, br_b["id"], iso(kidding_day), kids=[{"sex": "F"}])
    assert born_a.status_code == 201, born_a.text
    assert born_b.status_code == 201, born_b.text

    coccidiosis_a = litter_checks(await breeding_tasks(farm_id, br_a["id"]))[
        "kid_coccidiosis_check"
    ]
    assert coccidiosis_a.due_date == kidding_day + timedelta(days=28)
    done = await client.post(f"/api/tasks/{coccidiosis_a.id}/complete", headers=headers)
    assert done.status_code == 200, done.text

    kid_a = json_int(born_a.json()["kids"][0]["animal_id"])
    assert (await change_status(client, headers, kid_a, "DEAD")).status_code == 200
    checks_a = litter_checks(await breeding_tasks(farm_id, br_a["id"]))
    assert checks_a["kid_coccidiosis_check"].status == "DONE"
    assert checks_a["kid_weaning_parasite_check"].status == "SKIPPED"
    checks_b = litter_checks(await breeding_tasks(farm_id, br_b["id"]))
    assert {task.status for task in checks_b.values()} == {"PENDING"}
    assert len(checks_b) == 2


async def test_neonatal_deaths_at_kidding_decide_whether_the_litter_gets_checks(
    client: httpx.AsyncClient,
) -> None:
    """A litter with one kid that died shortly after birth and one alive gets
    the checks (and loses them when the survivor dies); a litter whose kids
    all died shortly after birth gets none."""
    headers, farm_id = await new_farm(client)
    kidding_day = today() - timedelta(days=5)
    died = {"sex": "M", "status": "DIED", "mortality_reported_at": iso(kidding_day)}
    _d1, _b1, mixed = await confirmed_pregnancy(client, headers, tag="NEO-1", bred_days_ago=160)
    _d2, _b2, lost = await confirmed_pregnancy(client, headers, tag="NEO-2", bred_days_ago=160)
    born = await post_kidding(
        client, headers, mixed["id"], iso(kidding_day), kids=[died, {"sex": "F"}]
    )
    assert born.status_code == 201, born.text
    none_alive = await post_kidding(
        client, headers, lost["id"], iso(kidding_day), kids=[died, died | {"sex": "F"}]
    )
    assert none_alive.status_code == 201, none_alive.text

    assert set(litter_checks(await breeding_tasks(farm_id, mixed["id"]))) == set(LITTER_KEYS)
    assert litter_checks(await breeding_tasks(farm_id, lost["id"])) == {}

    survivor = next(
        json_int(row["animal_id"]) for row in born.json()["kids"] if row["status"] == "ALIVE"
    )
    assert (await change_status(client, headers, survivor, "DEAD")).status_code == 200
    checks = litter_checks(await breeding_tasks(farm_id, mixed["id"]))
    assert {task.status for task in checks.values()} == {"SKIPPED"}


async def test_purchased_young_kids_protocol_doses_count_inside_their_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three 3-month-old kids bought on 1 Oct 2025 (by the batch's average
    age, no own age recorded) work the 45-day protocol.

    quarantine-v2 round A, repair 1 re-baseline (S1, S6, S9): protocol v2
    gives the drench and ET + TT dose 1 on day 4 (4 Oct) and the ET + TT
    booster on day 25 (25 Oct), PPR and FMD dose 1 on day 11 (11 Oct: an age
    the batch only estimates counts as of valid age for a step, R28) and the
    FMD booster on day 39 (8 Nov). No Goat Pox: a female bought at 3 months or
    older, or of unknown own age, may be in kid for 213 days (the one deferral
    rule's purchase clause), so the step left them out.

    health-07: ET (first given at 2 months) came inside its valid window, so
    their ET course is complete and no ET booster round asks them. The kids'
    course judges the day-11 FMD by their estimated birth date: at 3 months
    10 days it is more than 14 days before FMD's 4 months, so the 8 Nov dose
    is their first valid FMD dose, credited by the 1 December 4-month round,
    and the December FMD booster round asks them for its booster. That round
    leaves them out of PPR and Goat Pox (PPR_PREGNANCY_DAY_UNKNOWN and
    LIVE_VACCINE_POSSIBLE_PREGNANCY, owed after the purchase clause ends) and
    closes at once; no Goat Pox herd round asks them on 15 December."""
    headers, farm_id = await new_farm(client)
    bought = await client.post(
        "/api/purchases/new",
        json={
            "date": "2025-10-01",
            "supplier": "Nizamabad weekly market",
            "count": 3,
            "avg_age_months": 3,
            "create_animals": True,
        },
        headers=headers,
    )
    assert bought.status_code == 201, bought.text
    batch_id = json_int(bought.json()["id"])
    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(Animal.id, Animal.estimated_dob, Animal.current_bucket)
                .where(Animal.farm_id == farm_id)
                .order_by(Animal.id)
            )
        ).all()
    kids = [row.id for row in rows]
    assert len(kids) == 3
    assert {row.current_bucket for row in rows} == {"FOUNDATION"}
    assert {row.estimated_dob for row in rows} == {date(2025, 7, 1)}
    assert {key: len(ids) for key, ids in protocol.items()} == {
        "quarantine_deworm": 3,
        "quarantine_et_dose1": 3,
        "quarantine_ppr_vaccine": 3,
        "quarantine_goat_pox_vaccine": 0,
        "quarantine_fmd_vaccine": 3,
        "quarantine_et_booster": 3,
        "quarantine_fmd_booster": 3,
    }

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    (four_month,) = await young_stock_rounds(farm_id, FIRST_DOSE)
    assert components_of(four_month) == ["FMD", "PPR", "Goat Pox"]
    assert await round_target_ids(four_month.id) == kids
    assert four_month.status == "DONE"
    assert {
        (row.animal_id, row.component): row.health_event_id
        for row in await round_coverage(four_month.id)
    }.keys() == {(kid, "FMD") for kid in kids}
    assert {row.health_event_id for row in await round_coverage(four_month.id)} == set(
        protocol["quarantine_fmd_booster"]
    )
    assert {key: row.reason for key, row in (await deferral_rows(four_month.id)).items()} == {
        **{(kid, "PPR"): "PPR_PREGNANCY_DAY_UNKNOWN" for kid in kids},
        **{(kid, "Goat Pox"): "LIVE_VACCINE_POSSIBLE_PREGNANCY" for kid in kids},
    }
    december = await booster_round(farm_id, "FMD", "December")
    assert december is not None
    assert await round_target_ids(december.id) == kids
    assert await booster_round(farm_id, ET, "December") is None
    assert await booster_round(farm_id, "Goat Pox", "December") is None
    assert await herd_rounds(farm_id, "goat_pox_round") == []
    for kid in kids:
        for component, expected in (
            ("FMD", [BOOSTER]),
            (ET, []),
            ("Goat Pox", []),
            ("PPR", []),
        ):
            asking = await rounds_asking(farm_id, kid, component, pending_only=True)
            assert [task.title_key for task in asking] == expected, (kid, component)
    freeze_business_date(monkeypatch, date(2025, 12, 15))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, "goat_pox_round") == []
    for kid in kids:
        assert await rounds_asking(farm_id, kid, "Goat Pox", pending_only=True) == []


async def test_concurrent_sweeps_issue_each_course_round_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The background sweep can overlap itself (several workers, a slow
    sweep): four simultaneous sweeps on 1 Jan still declare one round per
    course step, each with one snapshot."""
    headers, farm_id = await new_farm(client)
    kid = await make_kid(client, headers, "KID-CONC", sex="M", born=date(2025, 7, 26))
    for name in ("FMD", "PPR", "Goat Pox"):
        await seed_dose(farm_id, json_int(kid["id"]), name, date(2025, 12, 1))
    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await asyncio.gather(*(run_ensure(farm_id) for _ in range(4)))
    steps = sorted(
        (str(task.title_key), tuple(components_of(task)))
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        + await young_stock_rounds(farm_id, BOOSTER)
    )
    # health-07: no Goat Pox booster; the 2-month ET (due 26 Sep) is caught up.
    assert steps == [
        (BOOSTER, ("FMD",)),
        (FIRST_DOSE, (ET,)),
    ]
    for task in await young_stock_rounds(farm_id, BOOSTER):
        assert await round_target_ids(task.id) == [kid["id"]]


# ---------------------------------------------------------------------------
# round 2: the finding's July kid, worked the way the board asks
# ---------------------------------------------------------------------------
BOARD_VACCINES = ("FMD", "PPR", "Goat Pox", ET, HS, "CCPP")


async def record_what_the_board_asks(
    client: httpx.AsyncClient,
    headers: Headers,
    farm_id: int,
    animal_id: int,
    *,
    bucket: str,
    on: date,
) -> None:
    """Give the animal every vaccine an open round still asks it for, once.

    The worker opens the first round that lists the animal for a vaccine,
    reviews the pen and records it. A dose counts in every open round that
    lists the animal, so after that no other round may still ask for it.

    herd-round-deferrals-and-spacing re-baseline: the pen review leaves out
    a goat the one deferral rule defers that day (FMD within 7 days of an ET
    dose or ask, register CAL-FMD), so the worker does not dose her from
    that list: her dose is owed and asked at a later 1st or 15th session.

    dated-repeats-and-young-stock-guards re-baseline: the review is read on
    the day the worker doses (event_date), as the health form sends it: a
    kid given an ET dose since the round was declared is left out of its
    FMD that day (register Q6: FMD next month after an ET step), as the
    round panel shows her after the next sweep.
    """
    for component in BOARD_VACCINES:
        asking = await rounds_asking(farm_id, animal_id, component, pending_only=True)
        # dated-repeats-and-young-stock-guards re-baseline: the worker opens
        # each round listing the goat in turn and doses her from the first
        # whose review lists her (an earlier round may have deferred her
        # dose, which a later round asks: the booster after a spacing hold).
        for task in asking:
            reviewed = await client.post(
                "/api/health/events/preview",
                json={
                    "scope": "bucket",
                    "bucket": bucket,
                    "task_id": task.id,
                    "round_component": component,
                    "allow_partial": True,
                    "event_date": on.isoformat(),
                },
                headers=headers,
            )
            if (
                reviewed.status_code == 200
                and animal_id not in reviewed.json()["target_animal_ids"]
            ):
                continue
            recorded = await record_round_component(
                client, headers, task.id, bucket=bucket, component=component, on=on
            )
            assert recorded.status_code == 201, (on, component, task.title, recorded.text)
            still = await rounds_asking(farm_id, animal_id, component, pending_only=True)
            assert still == [], (on, component, [item.title for item in still])
            break


async def vaccine_dates(farm_id: int, animal_id: int) -> dict[str, list[date]]:
    async with get_sessionmaker()() as db:
        rows = (
            await db.execute(
                select(HealthEvent.schedule_template_name, HealthEvent.date)
                .where(
                    HealthEvent.farm_id == farm_id,
                    HealthEvent.animal_id == animal_id,
                    HealthEvent.type == "VACCINE",
                )
                .order_by(HealthEvent.date, HealthEvent.id)
            )
        ).all()
    dates: dict[str, list[date]] = {}
    for name, on in rows:
        dates.setdefault(str(name), []).append(on)
    return dates


async def test_r2_july_born_kid_gets_its_course_on_time_and_each_dose_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The finding's failure scenario, worked through the API for a year.

    A buckling born on 1 Jul 2025. The farm sweeps on the 1st and gives the
    kid, on the 2nd, whatever an open round asks it for. Before health-03 it
    got FMD at 2 months (the September round) with no booster, Goat Pox once
    in November, its first ET in May at 10 months and PPR at the next
    anniversary. Now:

    health-07 re-baseline (register H07-VALUES, Q6):

    * September: the first ET (2-month round; the September FMD round leaves
      it out, FMD being first given at 4 months);
    * October: its ET booster (booster round, 28 days later);
    * November: FMD, PPR and Goat Pox (4-month round; the November Goat Pox
      herd round asks no second dose);
    * December: the FMD booster; January and February: nothing
      (cadence-jan27 re-baseline: the January CCPP round, which asked it for
      CCPP with no age gate, is gone, register CAL-CCPP);
    * March: FMD from the herd round (hfu-08 re-baseline, register Q1: the
      December booster's 6-month repeat, 2 June, falls short of the
      September round less 28 days, so the round no longer credits it and
      gives the dose that puts the kid on the herd's cycle);
    * May: ET and HS (the ET + HS round: the October ET booster is older
      than the round's 6-month window).

    dated-repeats-and-young-stock-guards re-baseline (register KNOWN-GAP,
    Q6, Q17):

    * January: the farm protocol's first ET repeat for a meat male, 3 months
      after the October booster (the booster and repeat round);
    * March: the second PPR and Goat Pox (his first was given under 6
      months; 7 months on 1 Feb, and February's FMD, PPR and Goat Pox steps
      come from the 10th, after this farm's sweep on the 1st), given with
      the herd round's FMD;
    * May: ET once, for the protocol's 4-monthly repeat (1 May) and the
      ET + HS round alike.

    herd-vaccines-01-cadence re-baseline (register CAL-ET-HS): the 1 May
    round asks ET only, so May gives ET once and no HS (HS is conditional:
    no cadence round asks it).

    So by 8 months, when males start to be sold, it has its ET course and
    the protocol's repeats, PPR and its FMD course, and no vaccine is ever
    asked twice for the same dose."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    kid = await make_kid(client, headers, "JULY-KID", sex="M", born=date(2025, 7, 1))
    kid_id = json_int(kid["id"])

    for year, month in [(2025, m) for m in range(8, 13)] + [(2026, m) for m in range(1, 7)]:
        freeze_business_date(monkeypatch, date(year, month, 1))
        await run_ensure(farm_id)
        await run_ensure(farm_id)
        await record_what_the_board_asks(
            client, headers, farm_id, kid_id, bucket="MALE_KIDS", on=date(year, month, 2)
        )
        if (year, month) == (2025, 9):
            (september,) = await herd_rounds(farm_id, "fmd_vaccination_round")
            assert await round_target_ids(september.id) == [adult["id"]]

    assert await vaccine_dates(farm_id, kid_id) == {
        ET: [date(2025, 9, 2), date(2025, 10, 2), date(2026, 1, 2), date(2026, 5, 2)],
        "FMD": [date(2025, 11, 2), date(2025, 12, 2), date(2026, 3, 2)],
        "PPR": [date(2025, 11, 2), date(2026, 3, 2)],
        "Goat Pox": [date(2025, 11, 2), date(2026, 3, 2)],
    }


# ---------------------------------------------------------------------------
# round 2: off-round evidence credits only what each round would count
# ---------------------------------------------------------------------------
async def record_on_animal(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    component: str,
    on: date,
    *,
    event_type: str = "VACCINE",
) -> httpx.Response:
    """A per-animal dose recorded with no task (a department camp, a vet visit)."""
    body: dict[str, object] = {
        "scope": "animal",
        "animal_id": animal_id,
        "type": event_type,
        "date": on.isoformat(),
    }
    if event_type in ("VACCINE", "DEWORMING"):
        body |= {"disease_target": component, "schedule_template_name": component}
    else:
        # medicine-fu-01 (pa-22): the antibiotic's prescription.
        body |= {
            "disease_target": component,
            "product_name": "Oxytetracycline LA",
            "vet_name": "Dr Rao",
            "prescription_ref": "Rx 1",
        }
    return await client.post("/api/health/events", json=body, headers=headers)


async def test_r2_off_round_doses_credit_only_what_each_round_would_count(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three kids in the December 4-month round get FMD outside it:

    * an excluded kid (sick on the round day) vaccinated later at a camp: the
      round's exclusion stands, the dose is not written into the round;
    * a kid whose camp FMD dose, entered late, was given at 3 months: no
      valid first dose, so the round keeps asking it for FMD;
    * a kid whose late-entered dose was given 6 days before 4 months: a valid
      first dose, credited (pointing at that event).

    A deworming dose or a treatment for the same kid touches no vaccine
    round."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    born = date(2025, 7, 26)  # 4 months on 26 Nov; first-dose validity from 12 Nov
    sick = await make_kid(client, headers, "KID-SICK", sex="M", born=born)
    early = await make_kid(client, headers, "KID-EARLY", sex="M", born=born)
    valid = await make_kid(client, headers, "KID-VALID", sex="F", born=born)
    ids = {
        name: json_int(kid["id"])
        for name, kid in (("sick", sick), ("early", early), ("valid", valid))
    }
    # herd-round-deferrals-and-spacing re-baseline: their ET courses, so no
    # kids' ET round holds the 4-month FMD (FMD 7 days after ET, CAL-FMD).
    for kid_id in ids.values():
        await et_course(farm_id, kid_id, born, first=50, second=78)

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await first_dose_round(farm_id, 4)
    assert december is not None
    assert await round_target_ids(december.id) == sorted(ids.values())
    excluded = await client.post(
        f"/api/health/rounds/{december.id}/exclusions",
        json={"animal_ids": [ids["sick"]], "reason": "Scouring and weak on the round day"},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text

    for name, on in (
        ("sick", date(2025, 12, 3)),
        ("early", date(2025, 10, 26)),
        ("valid", date(2025, 11, 20)),
    ):
        camp = await record_on_animal(client, headers, ids[name], "FMD", on)
        assert camp.status_code == 201, (name, camp.text)
    dewormed = await record_on_animal(
        client, headers, ids["early"], "Deworming", date(2025, 12, 3), event_type="DEWORMING"
    )
    treated = await record_on_animal(
        client, headers, ids["early"], "Pneumonia", date(2025, 12, 3), event_type="TREATMENT"
    )
    assert dewormed.status_code == 201, dewormed.text
    assert treated.status_code == 201, treated.text

    async with get_sessionmaker()() as db:
        valid_event = (
            await db.execute(
                select(HealthEvent.id).where(
                    HealthEvent.animal_id == ids["valid"],
                    HealthEvent.date == date(2025, 11, 20),
                )
            )
        ).scalar_one()
    coverage = {
        (row.animal_id, row.component): row.health_event_id
        for row in await round_coverage(december.id)
    }
    assert coverage == {(ids["valid"], "FMD"): valid_event}
    asking_early = await rounds_asking(farm_id, ids["early"], "FMD", pending_only=True)
    assert [task.id for task in asking_early] == [december.id]
    # 3 targets, 1 excluded; the two others still owe PPR and Goat Pox, and
    # the early-dosed kid FMD as well.
    assert await round_counts_for(december.id) == (3, 1, 0, 5)
    assert (await task_by_id(december.id)).status == "PENDING"

    # docs/field-workflows.md: an excluded kid "comes back in next month's
    # round while it is still in the catch-up window", with what it got
    # meanwhile (the 3 Dec camp FMD) credited. The two kids the open
    # December round still asks are not asked a second time.
    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    january = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("month") == "January" and task.title_args.get("age_months") == 4
    ]
    assert len(january) == 1
    assert await round_target_ids(january[0].id) == [ids["sick"]]
    async with get_sessionmaker()() as db:
        sick_camp = (
            await db.execute(
                select(HealthEvent.id).where(
                    HealthEvent.animal_id == ids["sick"],
                    HealthEvent.type == "VACCINE",
                    # herd-round-deferrals-and-spacing re-baseline: her ET
                    # course is on record too.
                    HealthEvent.date == date(2025, 12, 3),
                )
            )
        ).scalar_one()
    assert {
        (row.animal_id, row.component): row.health_event_id
        for row in await round_coverage(january[0].id)
    } == {(ids["sick"], "FMD"): sick_camp}


async def test_r2_two_camp_doses_recorded_at_once_close_the_round_exactly_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two kids in the December 4-month round already have valid PPR and
    Goat Pox, so the round asks each only for FMD. Their FMD doses are
    entered per animal at the same moment (two workers' phones): both
    requests lock the round, so the second sees the first's coverage and
    the round is closed by the evidence exactly once, attributed to nobody."""
    headers, farm_id = await new_farm(client)
    born = date(2025, 7, 26)
    kids = [
        json_int((await make_kid(client, headers, f"KID-{n}", sex="M", born=born))["id"])
        for n in (1, 2)
    ]
    for kid_id in kids:
        for name in ("PPR", "Goat Pox"):
            await seed_dose(farm_id, kid_id, name, date(2025, 11, 27))
        # herd-round-deferrals-and-spacing re-baseline: the kid's ET course,
        # so no kids' ET round holds his FMD (FMD 7 days after ET, CAL-FMD).
        await et_course(farm_id, kid_id, born)
    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await first_dose_round(farm_id, 4)
    assert december is not None
    assert await round_target_ids(december.id) == kids
    assert await round_counts_for(december.id) == (2, 0, 0, 2)

    first, second = await asyncio.gather(
        *(record_on_animal(client, headers, kid_id, "FMD", date(2025, 12, 2)) for kid_id in kids)
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    closed = await task_by_id(december.id)
    assert closed.status == "DONE"
    assert closed.completed_by_id is None
    events = {json_int(row["id"]) for response in (first, second) for row in response.json()}
    fmd_coverage = {
        row.health_event_id for row in await round_coverage(december.id) if row.component == "FMD"
    }
    assert fmd_coverage == events
    # A later sweep in the month neither re-issues nor reopens it.
    freeze_business_date(monkeypatch, date(2025, 12, 15))
    await run_ensure(farm_id)
    assert [
        task.id
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("age_months") == 4
    ] == [december.id]


# ---------------------------------------------------------------------------
# round 2: an overdue course round must not hide an animal from the herd
# ---------------------------------------------------------------------------
async def test_r2_an_overdue_fmd_booster_round_does_not_keep_the_kid_out_of_septembers_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid (4 months on 20 Mar 2026) gets its first doses in the April
    4-month round. Its FMD booster round in May is a two-animal duty the farm
    never gets to, so it sits on the board as overdue.

    On 1 Sep the whole herd's 6-monthly FMD round is declared. Before
    health-03 it took every active animal, the kid included. The kid's
    "booster" ask is four months stale by then; leaving the kid out of the
    September round because that overdue round still "owes" it FMD means the
    worker working September's pen list never doses it, and it goes on with
    a single FMD dose until someone closes the May round (while that round
    stays open, the same rule keeps it out of every later FMD round too)."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    kid = await make_kid(client, headers, "KID-MAR", sex="M", born=date(2025, 11, 20))
    kid_id = json_int(kid["id"])
    # herd-round-deferrals-and-spacing re-baseline: his ET course, so no kids'
    # ET round holds his April FMD (FMD 7 days after ET, CAL-FMD).
    await et_course(farm_id, kid_id, date(2025, 11, 20))

    freeze_business_date(monkeypatch, date(2026, 4, 1))
    await run_ensure(farm_id)
    april = await first_dose_round(farm_id, 4)
    assert april is not None
    assert await round_target_ids(april.id) == [kid_id]
    for component in ("FMD", "PPR", "Goat Pox"):
        recorded = await record_round_component(
            client, headers, april.id, bucket="MALE_KIDS", component=component, on=date(2026, 4, 2)
        )
        assert recorded.status_code == 201, recorded.text
    assert (await task_by_id(april.id)).status == "DONE"

    for month in range(5, 10):
        freeze_business_date(monkeypatch, date(2026, month, 1))
        await run_ensure(farm_id)
    may_booster = await booster_round(farm_id, "FMD", "May")
    assert may_booster is not None
    assert await round_target_ids(may_booster.id) == [kid_id]
    # herd-round-deferrals-and-spacing re-baseline: the May ET + HS round asks
    # the kid's ET, so the one deferral rule holds his FMD booster until 7
    # days after it (register CAL-FMD): his only unit is deferred and the
    # May booster round closes (owing it at a session), never left asking.
    # dated-repeats-and-young-stock-guards re-baseline: his ET course now
    # carries the vet's yearly date (herd_round_deferrals_helpers.et_course),
    # which the May ET + HS round credits (a vet date more than 28 days
    # after its day), so no ET is asked in May, nothing holds his FMD
    # booster and the May booster round stays open, asking it: the overdue
    # round this test was written for.
    assert (await task_by_id(may_booster.id)).status == "PENDING"

    (september,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "September"
    ]
    assert adult["id"] in await round_target_ids(september.id)
    assert kid_id in await round_target_ids(september.id), (
        "the 9-month kid is left out of the September FMD round because a "
        "four-month-overdue booster round still lists it"
    )


async def test_r2_an_open_four_month_round_short_of_goat_pox_does_not_skip_novembers_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Goat pox vaccine is often short at the dispensary. A kid in the May
    4-month round gets FMD and PPR; Goat Pox is never given, so the round
    stays open. On 1 Nov the herd's annual Goat Pox round is declared:
    before health-03 it took the kid. It must still ask the 10-month kid for
    Goat Pox rather than defer to a six-month-overdue kids' round.
    (herd-vaccines-01-cadence re-baseline: the herd's Goat Pox round is the
    15 December one, so the kid is nearly 12 months old when it comes.)"""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    kid = await make_kid(client, headers, "KID-DEC", sex="F", born=date(2025, 12, 20))
    kid_id = json_int(kid["id"])

    freeze_business_date(monkeypatch, date(2026, 5, 1))
    await run_ensure(farm_id)
    may = await first_dose_round(farm_id, 4)
    assert may is not None
    assert await round_target_ids(may.id) == [kid_id]
    # herd-round-deferrals-and-spacing re-baseline: the May ET + HS round asks
    # her ET the same day, so the one deferral rule defers her 4-month FMD
    # (FMD 7 days after ET, register CAL-FMD; owed at a session). PPR is
    # given; Goat Pox, short, is not, so the round stays open.
    assert (kid_id, "FMD") in await deferral_rows(may.id)
    recorded = await record_round_component(
        client, headers, may.id, bucket="FEMALE_KIDS", component="PPR", on=date(2026, 5, 2)
    )
    assert recorded.status_code == 201, recorded.text
    assert (await task_by_id(may.id)).status == "PENDING"

    for day in [date(2026, month, 1) for month in range(6, 13)] + [date(2026, 12, 15)]:
        freeze_business_date(monkeypatch, day)
        await run_ensure(farm_id)
    (goat_pox,) = await herd_rounds(farm_id, "goat_pox_round")
    assert kid_id in await round_target_ids(goat_pox.id), (
        "the kid is left out of the 15 December Goat Pox round because the May "
        "4-month round, seven months overdue, still lists it for Goat Pox"
    )


# ---------------------------------------------------------------------------
# round 2: explicit additions to a booster round
# ---------------------------------------------------------------------------
async def test_r2_an_arrival_added_to_an_open_booster_round_is_not_boosted_days_after_its_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round panel tells the manager, while a batch is in quarantine:
    "After release, add them here while the round is open ... Their single
    quarantine dose of FMD, ET or Goat Pox needs a booster on the date shown
    on the animal's vaccination schedule. Never give it earlier: until that
    date the round counts the quarantine dose and does not ask for it."

    quarantine-v2 round A, repair 1 re-baseline (S1, S9): a batch bought on
    26 Oct 2025 gets FMD dose 1 on day 11 (5 Nov) and its booster on day 39
    (3 Dec), so its FMD course is complete in quarantine, and it is released
    on 9 Dec, while the kids' December FMD booster round is open. Adding a
    released animal to that round, as the panel says, must not make the round
    ask it for FMD six days after its booster: health-02's rule for an
    explicit addition credits that dose. Refusing the addition is an
    acceptable alternative (v1 gave a lone day-40 dose on 4 Dec)."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    kid = await make_kid(client, headers, "KID-BOOST", sex="M", born=date(2025, 7, 1))
    kid_id = json_int(kid["id"])
    await seed_dose(farm_id, kid_id, "FMD", date(2025, 11, 10))  # booster 8 Dec
    bought = await client.post(
        "/api/purchases/new",
        json={
            "date": "2025-10-26",
            "supplier": "Nizamabad weekly market",
            "count": 2,
            "avg_age_months": 10,
            "create_animals": True,
        },
        headers=headers,
    )
    assert bought.status_code == 201, bought.text
    batch_id = json_int(bought.json()["id"])

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await booster_round(farm_id, "FMD", "December")
    assert december is not None
    assert await round_target_ids(december.id) == [kid_id]
    progress = await client.get(f"/api/health/rounds/{december.id}", headers=headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["quarantine_animals"] == 2  # the panel shows the note

    protocol = await work_quarantine_protocol(client, headers, farm_id, batch_id)
    async with get_sessionmaker()() as db:
        fmd_doses = (
            await db.execute(
                select(HealthEvent.animal_id, HealthEvent.id, HealthEvent.date).where(
                    HealthEvent.id.in_(protocol["quarantine_fmd_booster"])
                )
            )
        ).all()
        first_days = set(
            (
                await db.execute(
                    select(HealthEvent.date).where(
                        HealthEvent.id.in_(protocol["quarantine_fmd_vaccine"])
                    )
                )
            ).scalars()
        )
    assert first_days == {date(2025, 11, 5)}
    arrival, protocol_dose, dose_day = sorted(fmd_doses)[0]
    assert dose_day == date(2025, 12, 3)

    # The farm's business date for the round routes: the day after release.
    monkeypatch.setattr("app.api.health.today", lambda _tz=None: date(2025, 12, 10))
    added = await client.post(
        f"/api/health/rounds/{december.id}/targets",
        json={"animal_ids": [arrival], "reason": "Released from quarantine on 9 Dec"},
        headers=headers,
    )
    if added.status_code == 200:
        coverage = {
            (row.animal_id, row.component): row.health_event_id
            for row in await round_coverage(december.id)
        }
        assert coverage.get((arrival, "FMD")) == protocol_dose, (
            "the booster round asks the arrival for FMD a week after its quarantine booster"
        )
    else:
        assert added.status_code in (409, 422), added.text


# ---------------------------------------------------------------------------
# round 3: a year of kids, worked the way the board asks
# ---------------------------------------------------------------------------
# programme: (first-dose age in months, doses in the primary course), as
# seeded since health-07 (register H07-VALUES, Q6).
PRIMARY_COURSE: dict[str, tuple[int, int]] = {
    "FMD": (4, 2),
    "PPR": (4, 1),
    "Goat Pox": (4, 1),
    ET: (2, 2),
}
# Kids born across a year, early and late in their months, both sexes.
YEAR_OF_KIDS: tuple[tuple[str, str, date], ...] = (
    ("APR-25", "M", date(2025, 4, 25)),
    ("MAY-09", "F", date(2025, 5, 9)),
    ("JUN-02", "M", date(2025, 6, 2)),
    ("JUN-21", "F", date(2025, 6, 21)),
    ("JUL-12", "M", date(2025, 7, 12)),
    ("AUG-04", "F", date(2025, 8, 4)),
    ("AUG-27", "M", date(2025, 8, 27)),
    ("SEP-15", "F", date(2025, 9, 15)),
    ("OCT-08", "M", date(2025, 10, 8)),
    ("NOV-03", "F", date(2025, 11, 3)),
    ("NOV-26", "M", date(2025, 11, 26)),
    ("DEC-19", "F", date(2025, 12, 19)),
)
SIMULATION_END = date(2026, 8, 17)


def _months_later(born: date, months: int) -> date:
    month = born.month - 1 + months
    year = born.year + month // 12
    month = month % 12 + 1
    day = born.day
    while True:
        try:
            return date(year, month, day)
        except ValueError:
            day -= 1


async def _work_a_year_of_kids(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    lag_days: int,
    work_adults: bool,
) -> list[str]:
    """Run the farm for a year and return every course rule the kids' doses break.

    The farm sweeps on the 1st and the 15th and, ``lag_days`` later, gives
    each kid (and, with ``work_adults``, each adult) whatever an open round
    asks it for, pen by pen. Each kid is entered on the day it is born.
    """
    headers, farm_id = await new_farm(client)
    adults = [json_int((await make_animal(client, headers, f"ADULT-{n}"))["id"]) for n in (1, 2)]
    kids: dict[str, tuple[int, str, date]] = {}

    # From July 2025: the April kid's 2-month ET (25 Jun, health-07) falls
    # before the August sweeps. dated-repeats-and-young-stock-guards
    # re-baseline (register Q6, H08-GAP): the sweep also runs on the 10th of
    # the worm-check months, the day their FMD, PPR and Goat Pox steps come.
    sweep_days = sorted(
        date(year, month, day)
        for year, month in [(2025, m) for m in range(7, 13)] + [(2026, m) for m in range(1, 9)]
        for day in ((1, 10, 15) if month in (2, 6, 8, 10) else (1, 15))
    )
    for sweep_day in sweep_days:
        for tag, sex, born in YEAR_OF_KIDS:
            if tag not in kids and born <= sweep_day:
                kid = await make_kid(client, headers, f"KID-{tag}", sex=sex, born=born)
                kids[tag] = (json_int(kid["id"]), sex, born)
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)
        await run_ensure(farm_id)
        worker_day = sweep_day + timedelta(days=lag_days)
        if work_adults:
            for animal_id in adults:
                await record_what_the_board_asks(
                    client, headers, farm_id, animal_id, bucket="FOUNDATION", on=worker_day
                )
        for kid_id, sex, _born in kids.values():
            await record_what_the_board_asks(
                client,
                headers,
                farm_id,
                kid_id,
                bucket="MALE_KIDS" if sex == "M" else "FEMALE_KIDS",
                on=worker_day,
            )

    problems: list[str] = []
    # Sweeps every fortnight (twice each day) issue each round once.
    identities: dict[tuple[object, ...], int] = {}
    for key in (FIRST_DOSE, BOOSTER, "young_stock_second_dose_round"):
        for task in await young_stock_rounds(farm_id, key):
            identity = (
                key,
                tuple(components_of(task)),
                task.title_args.get("month"),
                task.title_args.get("year"),
            )
            identities[identity] = identities.get(identity, 0) + 1
    problems.extend(
        f"issued {count} times: {key}" for key, count in identities.items() if count > 1
    )
    for tag, (kid_id, _sex, born) in kids.items():
        doses = await vaccine_dates(farm_id, kid_id)
        for programme, (age, primary) in PRIMARY_COURSE.items():
            given = doses.get(programme, [])
            milestone = _months_later(born, age)
            if milestone + timedelta(days=100) <= SIMULATION_END and len(given) < primary:
                problems.append(f"{tag} {programme}: primary course incomplete {given}")
            if not given:
                continue
            if given[0] < milestone - timedelta(days=14):
                problems.append(f"{tag} {programme}: first dose {given[0]} before {milestone}")
            # herd-round-deferrals-and-spacing re-baseline: FMD may wait for
            # the ET dose it is spaced from (FMD 7 days after ET, register
            # CAL-FMD) and then for the next 1st or 15th session that may
            # list it, which a board worked late reaches a session later:
            # up to two sessions (31 days). dated-repeats-and-young-stock-
            # guards re-baseline (register Q6): a kid on an ET list in its
            # FMD's month gets its FMD from next month's kids' round, up to
            # a month and a give-from day (the 10th) later: 40 days; and in
            # a worm-check month the FMD, PPR and Goat Pox steps come from
            # the 10th (9 days).
            fmd_wait = 40 if programme == "FMD" else 0
            give_from = 9 if programme in ("FMD", "PPR", "Goat Pox") else 0
            if given[0] > milestone + timedelta(days=31 + lag_days + fmd_wait + give_from):
                problems.append(f"{tag} {programme}: first dose {given[0]} late for {milestone}")
            for index in range(1, len(given)):
                gap = (given[index] - given[index - 1]).days
                # herd-round-deferrals-and-spacing re-baseline: an FMD
                # booster may wait for an ET dose (the May ET round, a kid's
                # ET booster) and the next sessions that may list it, as the
                # first dose may (fmd_wait).
                if index < primary and not 18 <= gap <= 70 + fmd_wait + give_from:
                    problems.append(f"{tag} {programme}: booster gap {gap} days {given}")
                # hfu-08 re-baseline (register Q1, the reach rule): a herd
                # round credits a completed FMD or ET course only while its
                # repeat date reaches the next round less 28 days, so the
                # next round may give one more dose, which puts the kid on
                # the herd's cycle (never sooner than a booster is asked, 21
                # days); and a PPR or Goat Pox dose given under 6 months is
                # repeated from 7 months. dated-repeats-and-young-stock-guards
                # re-baseline (register Q6, Q17; R35): the kids' second-dose
                # round repeats it at 7 months, never sooner than 28 days
                # after the first; the farm protocol's dated ET repeats come
                # months after the course.
                floor = 28 if programme in ("PPR", "Goat Pox") else 21
                if index >= primary and gap < floor:
                    problems.append(f"{tag} {programme}: extra dose {gap} days later {given}")
        # herd-vaccines-01-cadence re-baseline (register CAL-ET-HS): the May
        # round asks ET only and no cadence round asks HS (conditional), so
        # no kid is given HS from the board.
        if HS in doses:
            problems.append(f"{tag}: HS given {doses[HS]}, but no round asks it")
    return problems


async def test_r3_a_year_of_kids_gets_each_primary_course_on_time_and_no_dose_twice(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Twelve kids born across a year; the farm works the board two days
    after each sweep, adults included.

    For every kid and every course programme the board must give: a valid
    first dose (no earlier than 14 days before the first-dose age, no later
    than a month after it); for a boosted programme a booster 18 to 70 days
    later (never a premature second dose days after the first); no further
    dose of that programme sooner than 21 days after the primary course
    (PPR and Goat Pox: 80 days; hfu-08 re-baseline, register Q1: the herd
    rounds' reach rule gives a course finished months before a round one
    more dose there, and a juvenile PPR dose is repeated from 7 months;
    before, 80 days and 180 days for PPR); and by the end of the year the
    whole primary course. Every
    kid 4 months old by 1 May (the ET + HS round's gate, HS's first-dose age
    since health-07) also gets HS in May. Whenever a dose is
    recorded in one round, no other open round still asks that kid for it
    (record_what_the_board_asks checks). herd-vaccines-01-cadence
    re-baseline: the May round asks ET only, so no kid gets HS (HS is
    conditional: no cadence round asks it)."""
    assert await _work_a_year_of_kids(client, monkeypatch, lag_days=2, work_adults=True) == []


async def test_r3_a_late_farm_that_never_closes_its_herd_rounds_still_courses_every_kid(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same year on a farm that works the board 11 days after each sweep
    (past the cohort lead) and never doses its adults, so every whole-herd
    round stays open for the rest of the year. Open herd rounds must not
    keep any kid from its course, and the late days must not produce a
    premature or doubled dose."""
    assert await _work_a_year_of_kids(client, monkeypatch, lag_days=11, work_adults=False) == []


# ---------------------------------------------------------------------------
# round 3: a kid the herd rounds leave to the course must stay asked
# ---------------------------------------------------------------------------
async def test_r3_kids_left_to_a_skipped_kids_round_still_get_ppr_and_fmd(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1 Sep 2025: the farm's PPR round and the September FMD round are
    declared first, then the 4-month kids' round, which takes two
    unvaccinated kids. Before health-03 both herd rounds took them.

    The manager skips that kids' round ("doing all animals in the herd
    rounds this month" — the herd rounds are titled "all animals"). The
    younger kid (4 months on 20 Aug) comes back in October's round. The
    older one (4 months on 15 Jan, inside September's 240-day catch-up but
    not October's) must not be left with no open round asking it for PPR or
    FMD. (hfu-08 re-baseline, register Q2: the catch-up is 240 days, not
    120, so the older kid is born on 15 Sep 2024, not 15 Jan 2025.)

    (Remediation round 3: the herd rounds originally left out both kids for
    the kids' round's sake, which is the defect; the setup assertion below
    pinned that state. A herd round now leaves a kid to the course only
    while next month's kids' round could still take it, so the older kid,
    in its last catch-up month, stays on both herd pen lists and the
    younger one is left to the course.)

    herd-vaccines-01-cadence re-baseline: the PPR round of 1 Sep is the
    farm's first PPR round, which leaves a goat another open round asks to
    that round (first_round_clause): it lists only the adult while the kids'
    round asks the older kid. Once that round is skipped, the next session's
    first PPR round (15 Sep) lists him, so he is still asked for PPR (and
    for FMD by the September FMD round, as before)."""
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    older = json_int(
        (await make_kid(client, headers, "KID-JAN", sex="M", born=date(2024, 9, 15)))["id"]
    )
    younger = json_int(
        (await make_kid(client, headers, "KID-AUG", sex="M", born=date(2025, 4, 20)))["id"]
    )

    freeze_business_date(monkeypatch, date(2025, 9, 1))
    await run_ensure(farm_id)
    september = await first_dose_round(farm_id, 4)
    assert september is not None
    assert await round_target_ids(september.id) == sorted([older, younger])
    (ppr,) = await herd_rounds(farm_id, "ppr_first_round")
    (fmd,) = await herd_rounds(farm_id, "fmd_vaccination_round")
    assert await round_target_ids(fmd.id) == sorted([adult["id"], older])
    assert await round_target_ids(ppr.id) == [adult["id"]]

    skipped = await client.post(
        f"/api/tasks/{september.id}/skip",
        json={"reason": "Doing all animals in the herd rounds this month"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    freeze_business_date(monkeypatch, date(2025, 9, 15))
    await run_ensure(farm_id)
    (second_ppr,) = [
        task
        for task in await herd_rounds(farm_id, "ppr_first_round")
        if task.title_args.get("session") == "2025-09-15"
    ]
    assert await round_target_ids(second_ppr.id) == [older]

    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # October is a worm-check month, so its 4-month round comes on the 10th.
    freeze_business_date(monkeypatch, date(2025, 10, 10))
    await run_ensure(farm_id)
    october = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("month") == "October" and task.title_args.get("age_months") == 4
    ]
    assert len(october) == 1
    assert await round_target_ids(october[0].id) == [younger]

    for component in ("PPR", "FMD"):
        asking = await rounds_asking(farm_id, older, component, pending_only=True)
        assert asking, (
            f"no open round asks the 8-month kid for {component}: the herd round "
            "left it to the kids' round, which was skipped, and its catch-up has "
            "passed (next herd round: FMD in March, PPR in September 2026)"
        )


# ---------------------------------------------------------------------------
# round 4: the "next month's round could still take it" rule, edge to edge
# ---------------------------------------------------------------------------
async def test_r4_herd_round_leaves_a_kid_to_the_course_only_while_next_months_round_can(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """1 Sep 2025. October's kids' round takes 4-month dates from 3 Feb
    (1 Oct minus 240 days); September's from 4 Jan.

    * K-FEB03 (4 months on 3 Feb): next month's round can still take it, so
      the PPR and FMD herd rounds leave it to the kids' round;
    * K-FEB02 (4 months on 2 Feb): September is its last catch-up month, so
      both herd rounds list it as well as the kids' round;
    * K-YOUNG (3 months): below the age gate.

    The round panel counts the two kids left to the course (and nothing of
    another farm). After the manager skips the September kids' round, the
    October round takes K-FEB03 and the young kid back, and K-FEB02 is
    still asked for PPR and FMD by the herd rounds.

    hfu-08 re-baseline (register Q2: a 240-day catch-up, not 120): the edge
    kids are born on 3 and 2 Oct 2024, not 3 and 2 Feb 2025.

    herd-vaccines-01-cadence re-baseline: the PPR round of 1 Sep is the
    farm's first PPR round. It leaves K-FEB02 to the kids' round that asks
    him (first_round_clause), so it lists only the adult (and counts the
    same two kids as left to the course); after the skip, the 15 Sep
    session's first PPR round lists K-FEB02 and asks him for PPR."""
    headers, farm_id = await new_farm(client)
    adult = json_int((await make_animal(client, headers, "ADULT"))["id"])
    jun03 = json_int(
        (await make_kid(client, headers, "K-FEB03", sex="M", born=date(2024, 10, 3)))["id"]
    )
    jun02 = json_int(
        (await make_kid(client, headers, "K-FEB02", sex="M", born=date(2024, 10, 2)))["id"]
    )
    young = json_int(
        (await make_kid(client, headers, "K-YOUNG", sex="M", born=date(2025, 6, 1)))["id"]
    )
    other_headers, other_farm = await new_farm(client, email="neighbour@farm.in")
    await make_animal(client, other_headers, "N-ADULT")
    for n in (1, 2, 3):
        await make_kid(client, other_headers, f"N-KID-{n}", sex="F", born=date(2025, 6, 1))

    freeze_business_date(monkeypatch, date(2025, 9, 1))
    monkeypatch.setattr("app.api.health.today", lambda _tz=None: date(2025, 9, 1))
    await run_ensure(farm_id)
    await run_ensure(other_farm)
    await run_ensure(farm_id)

    september = await first_dose_round(farm_id, 4)
    assert september is not None
    assert await round_target_ids(september.id) == sorted([jun03, jun02])
    (ppr,) = await herd_rounds(farm_id, "ppr_first_round")
    (fmd,) = await herd_rounds(farm_id, "fmd_vaccination_round")
    for herd_round, listed in ((ppr, [adult]), (fmd, sorted([adult, jun02]))):
        assert await round_target_ids(herd_round.id) == listed
        progress = await client.get(f"/api/health/rounds/{herd_round.id}", headers=headers)
        assert progress.status_code == 200, progress.text
        assert progress.json()["young_stock_animals"] == 2
        assert progress.json()["available_additions"] == 0
        foreign = await client.get(f"/api/health/rounds/{herd_round.id}", headers=other_headers)
        assert foreign.status_code == 404, foreign.text

    skipped = await client.post(
        f"/api/tasks/{september.id}/skip",
        json={"reason": "Vaccine not in stock at the dispensary"},
        headers=headers,
    )
    assert skipped.status_code == 200, skipped.text
    freeze_business_date(monkeypatch, date(2025, 9, 15))
    monkeypatch.setattr("app.api.health.today", lambda _tz=None: date(2025, 9, 15))
    await run_ensure(farm_id)
    (ppr,) = [
        task
        for task in await herd_rounds(farm_id, "ppr_first_round")
        if task.title_args.get("session") == "2025-09-15"
    ]
    assert await round_target_ids(ppr.id) == [jun02]

    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # October is a worm-check month, so its 4-month round comes on the 10th.
    freeze_business_date(monkeypatch, date(2025, 10, 10))
    await run_ensure(farm_id)
    october = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("month") == "October" and task.title_args.get("age_months") == 4
    ]
    assert len(october) == 1
    assert await round_target_ids(october[0].id) == sorted([jun03, young])
    for component, herd_round in (("PPR", ppr), ("FMD", fmd)):
        asking = await rounds_asking(farm_id, jun02, component, pending_only=True)
        assert [task.id for task in asking] == [herd_round.id], component


# ---------------------------------------------------------------------------
# round 4: a year of kids on a farm that skips and excludes
# ---------------------------------------------------------------------------
async def _pending_young_stock_rounds(farm_id: int) -> list[Task]:
    async with get_sessionmaker()() as db:
        return list(
            (
                await db.execute(
                    select(Task)
                    .where(
                        Task.farm_id == farm_id,
                        Task.title_key.in_((FIRST_DOSE, BOOSTER)),
                        Task.status == "PENDING",
                    )
                    .order_by(Task.id)
                )
            ).scalars()
        )


async def _is_target(task_id: int, animal_id: int) -> bool:
    async with get_sessionmaker()() as db:
        return await db.get(HealthRoundTarget, (task_id, animal_id)) is not None


async def _work_a_year_with_a_manager(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    skip_months: frozenset[tuple[int, int]],
    exclude_once: bool,
) -> list[str]:
    """Run the farm for a year, as _work_a_year_of_kids does (sweeps on the
    1st and 15th, the board worked two days later, adults included), with a
    manager who withdraws course asks:

    * in each month of ``skip_months`` every kids' and booster round of the
      month is skipped on the day it is declared (vaccine out of stock);
    * with ``exclude_once`` each kid is excluded, once in its life, from the
      first kids' or booster round that lists it (sick on the round day).

    Returns every course rule the kids' doses break (the floors for a dose
    after the primary course are _work_a_year_of_kids', re-baselined by
    hfu-08). A withdrawn ask may cost a kid a month, never its course: next
    month's round asks instead.
    """
    headers, farm_id = await new_farm(client)
    adults = [json_int((await make_animal(client, headers, f"ADULT-{n}"))["id"]) for n in (1, 2)]
    kids: dict[str, tuple[int, str, date]] = {}
    excluded: set[int] = set()
    # From July 2025: the April kid's 2-month ET (25 Jun, health-07) falls
    # before the August sweeps. dated-repeats-and-young-stock-guards
    # re-baseline (register Q6, H08-GAP): the sweep also runs on the 10th of
    # the worm-check months, the day their FMD, PPR and Goat Pox steps come.
    sweep_days = sorted(
        date(year, month, day)
        for year, month in [(2025, m) for m in range(7, 13)] + [(2026, m) for m in range(1, 9)]
        for day in ((1, 10, 15) if month in (2, 6, 8, 10) else (1, 15))
    )
    for sweep_day in sweep_days:
        for tag, sex, born in YEAR_OF_KIDS:
            if tag not in kids and born <= sweep_day:
                kid = await make_kid(client, headers, f"KID-{tag}", sex=sex, born=born)
                kids[tag] = (json_int(kid["id"]), sex, born)
        freeze_business_date(monkeypatch, sweep_day)
        await run_ensure(farm_id)
        await run_ensure(farm_id)
        if (sweep_day.year, sweep_day.month) in skip_months:
            for task in await _pending_young_stock_rounds(farm_id):
                if (task.due_date.year, task.due_date.month) != (sweep_day.year, sweep_day.month):
                    continue
                skipped = await client.post(
                    f"/api/tasks/{task.id}/skip",
                    json={"reason": "Vaccine out of stock at the dispensary"},
                    headers=headers,
                )
                assert skipped.status_code == 200, skipped.text
        if exclude_once:
            for kid_id, _sex, _born in kids.values():
                if kid_id in excluded:
                    continue
                for task in await _pending_young_stock_rounds(farm_id):
                    if not await _is_target(task.id, kid_id):
                        continue
                    sick = await client.post(
                        f"/api/health/rounds/{task.id}/exclusions",
                        json={"animal_ids": [kid_id], "reason": "Scouring on the round day"},
                        headers=headers,
                    )
                    assert sick.status_code == 200, sick.text
                    excluded.add(kid_id)
                    break
        worker_day = sweep_day + timedelta(days=2)
        for animal_id in adults:
            await record_what_the_board_asks(
                client, headers, farm_id, animal_id, bucket="FOUNDATION", on=worker_day
            )
        for kid_id, sex, _born in kids.values():
            await record_what_the_board_asks(
                client,
                headers,
                farm_id,
                kid_id,
                bucket="MALE_KIDS" if sex == "M" else "FEMALE_KIDS",
                on=worker_day,
            )

    problems: list[str] = []
    identities: dict[tuple[object, ...], int] = {}
    for key in (FIRST_DOSE, BOOSTER, "young_stock_second_dose_round"):
        for task in await young_stock_rounds(farm_id, key):
            identity = (
                key,
                tuple(components_of(task)),
                task.title_args.get("month"),
                task.title_args.get("year"),
            )
            identities[identity] = identities.get(identity, 0) + 1
    problems.extend(
        f"issued {count} times: {key}" for key, count in identities.items() if count > 1
    )
    if exclude_once:
        problems.extend(
            f"{tag}: never excluded"
            for tag, (kid_id, _s, _b) in kids.items()
            if kid_id not in excluded
        )
    for tag, (kid_id, _sex, born) in kids.items():
        doses = await vaccine_dates(farm_id, kid_id)
        for programme, (age, primary) in PRIMARY_COURSE.items():
            given = doses.get(programme, [])
            milestone = _months_later(born, age)
            if milestone + timedelta(days=130) <= SIMULATION_END and len(given) < primary:
                problems.append(f"{tag} {programme}: primary course incomplete {given}")
            if not given:
                continue
            if given[0] < milestone - timedelta(days=14):
                problems.append(f"{tag} {programme}: first dose {given[0]} before {milestone}")
            # dated-repeats-and-young-stock-guards re-baseline: the waits of
            # _work_a_year_of_kids (FMD next month after an ET step, 40 days;
            # the 10th in a worm-check month, 9).
            fmd_wait = 40 if programme == "FMD" else 0
            give_from = 9 if programme in ("FMD", "PPR", "Goat Pox") else 0
            if given[0] > milestone + timedelta(days=64 + fmd_wait + give_from):
                problems.append(f"{tag} {programme}: first dose {given[0]} late for {milestone}")
            for index in range(1, len(given)):
                gap = (given[index] - given[index - 1]).days
                if index < primary and not 18 <= gap <= 100 + fmd_wait + give_from:
                    problems.append(f"{tag} {programme}: booster gap {gap} days {given}")
                # hfu-08 re-baseline: the floors of _work_a_year_of_kids (a
                # herd round's reach-rule dose, a juvenile PPR or Goat Pox
                # dose repeated at 7 months by the kids' second-dose round,
                # dated-repeats-and-young-stock-guards).
                floor = 28 if programme in ("PPR", "Goat Pox") else 21
                if index >= primary and gap < floor:
                    problems.append(f"{tag} {programme}: extra dose {gap} days later {given}")
    return problems


async def test_r4_skipped_kids_and_booster_rounds_cost_a_kid_a_month_never_its_course(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every kids' and booster round of October, January and May (the ET +
    HS month) is skipped the day it is declared. Each kid must still get a
    valid first dose within about two months of its age, a real booster
    (18 to 100 days later, never days after the first dose), no doubled
    dose, and its whole primary course; no course round is issued twice."""
    problems = await _work_a_year_with_a_manager(
        client,
        monkeypatch,
        skip_months=frozenset({(2025, 10), (2026, 1), (2026, 5)}),
        exclude_once=False,
    )
    assert problems == []


async def test_r4_a_kid_excluded_once_from_its_course_round_comes_back_next_month(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every kid is excluded, once, from the first kids' or booster round
    that lists it ("scouring on the round day"). The field workflow promises
    it comes back in next month's round; the same course rules must hold."""
    problems = await _work_a_year_with_a_manager(
        client, monkeypatch, skip_months=frozenset(), exclude_once=True
    )
    assert problems == []


# ---------------------------------------------------------------------------
# round 4: what the duty tells the pen
# ---------------------------------------------------------------------------
async def test_r4_booster_duty_tells_the_pen_to_dose_its_listed_animals_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 1 Mar 2026 the board gets the 4-month kids' round and the FMD
    booster round. Both kids live in MALE_KIDS:

    * KID-A reaches 4 months on 5 Mar and gets its first FMD on 2 Mar in
      the 4-month round;
    * KID-B had its first FMD on 5 Feb, so its booster is due on 5 Mar
      (28 days, health-07).

    On 3 Mar the worker opens "Booster round (March 2026): FMD — second
    dose for animals that have had one". Both kids in the pen have had one
    dose, but the booster round lists only KID-B: a second dose for KID-A a
    day after its first is no booster, yet the schedule would count its
    course complete and never ask for the real one (the hazard health-02
    closed for the herd rounds). Verification round 3 retitled the
    whole-herd duties "listed animals only" for exactly this reason; the
    booster duty, which shares its pen with the kids' round of the same
    month, must say the same."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    kid_a = json_int(
        (await make_kid(client, headers, "KID-A", sex="M", born=date(2025, 11, 5)))["id"]
    )
    kid_b = json_int(
        (await make_kid(client, headers, "KID-B", sex="M", born=date(2025, 10, 1)))["id"]
    )
    # herd-round-deferrals-and-spacing re-baseline: their ET courses, so no
    # kids' ET round holds their FMD (FMD 7 days after ET, CAL-FMD).
    await et_course(farm_id, kid_a, date(2025, 11, 5))
    await et_course(farm_id, kid_b, date(2025, 10, 1))
    for name in ("FMD", "PPR", "Goat Pox"):
        await seed_dose(farm_id, kid_b, name, date(2026, 2, 5))

    freeze_business_date(monkeypatch, date(2026, 3, 1))
    await run_ensure(farm_id)
    three = await first_dose_round(farm_id, 4)
    fmd_booster = await booster_round(farm_id, "FMD", "March")
    assert three is not None and fmd_booster is not None
    assert await round_target_ids(three.id) == [kid_a]
    assert await round_target_ids(fmd_booster.id) == [kid_b]
    recorded = await record_round_component(
        client, headers, three.id, bucket="MALE_KIDS", component="FMD", on=date(2026, 3, 2)
    )
    assert recorded.status_code == 201, recorded.text
    # herd-round-deferrals-and-spacing re-baseline: her ET course is on
    # record too (seeded above).
    assert {
        name: days for name, days in (await vaccine_dates(farm_id, kid_a)).items() if name != ET
    } == {"FMD": [date(2026, 3, 2)]}

    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "task_id": fmd_booster.id,
            "round_component": "FMD",
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert review.json()["target_animal_ids"] == [kid_b]
    title = (await task_by_id(fmd_booster.id)).title
    assert "listed animals only" in title, (
        f"{title!r}: the booster duty invites a second dose for every animal in the "
        "pen that has had one, including KID-A, dosed yesterday by the kids' round"
    )


# ---------------------------------------------------------------------------
# round 4: a course round whose only kid left the herd
# ---------------------------------------------------------------------------
async def test_r4_a_course_round_whose_kid_died_can_still_be_closed(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Young-stock rounds are small: a booster round may list one kid. When
    that kid dies the duty can no longer be recorded. It must not stay on
    the board for good: either it closes with the death, or the manager can
    exclude the dead kid with a reason and that closes it. Either way the
    next sweep issues nothing more for the dead kid."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")
    kid = json_int(
        (await make_kid(client, headers, "KID-LOST", sex="M", born=date(2025, 10, 1)))["id"]
    )
    await seed_dose(farm_id, kid, "FMD", date(2026, 2, 5))
    freeze_business_date(monkeypatch, date(2026, 3, 1))
    await run_ensure(farm_id)
    fmd_booster = await booster_round(farm_id, "FMD", "March")
    assert fmd_booster is not None
    assert await round_target_ids(fmd_booster.id) == [kid]

    died = await change_status(client, headers, kid, "DEAD")
    assert died.status_code == 200, died.text
    if (await task_by_id(fmd_booster.id)).status == "PENDING":
        excluded = await client.post(
            f"/api/health/rounds/{fmd_booster.id}/exclusions",
            json={"animal_ids": [kid], "reason": "Died of pneumonia before the round"},
            headers=headers,
        )
        assert excluded.status_code == 200, excluded.text
    assert (await task_by_id(fmd_booster.id)).status in ("DONE", "SKIPPED")

    freeze_business_date(monkeypatch, date(2026, 4, 1))
    await run_ensure(farm_id)
    assert await rounds_asking(farm_id, kid, "FMD", pending_only=True) == []


# ---------------------------------------------------------------------------
# round 5: a course step first needed mid-month, panels, and the dam's pen
# ---------------------------------------------------------------------------
async def round_panel(client: httpx.AsyncClient, headers: Headers, task_id: int) -> JsonObject:
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    return json_object(progress.json())


async def test_r5_a_kids_round_first_needed_mid_month_is_issued_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sweep runs every few minutes, all month.

    On 1 Dec 2025 nobody is due a first dose, so no kids' round exists. On
    10 Dec a grower is entered (4 months on 20 Nov, inside December's
    window) with a department-camp PPR dose dated 9 Dec: the next sweeps
    issue December's 4-month round once, due that day, crediting the camp
    dose (and December's 2-month ET round, its ET being due since 20 Sep).
    A second grower entered on 15 Dec is not swept into the round
    already declared: the MALE_KIDS pen review lists only the round's own
    kid, so recording the round from the shared pen doses only that kid.
    January's round takes the second grower."""
    headers, farm_id = await new_farm(client)
    await make_animal(client, headers, "ADULT")

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    assert await young_stock_rounds(farm_id, FIRST_DOSE) == []

    late = json_int(
        (await make_kid(client, headers, "KID-LATE", sex="M", born=date(2025, 7, 20)))["id"]
    )
    # herd-round-deferrals-and-spacing re-baseline: his ET course, so no kids'
    # ET round holds his FMD (FMD 7 days after ET, CAL-FMD).
    await et_course(farm_id, late, date(2025, 7, 20))
    camp = await record_on_animal(client, headers, late, "PPR", date(2025, 12, 9))
    assert camp.status_code == 201, camp.text
    for day in (10, 10, 12):
        freeze_business_date(monkeypatch, date(2025, 12, day))
        await run_ensure(farm_id)
    december = await first_dose_round(farm_id, 4)
    assert december is not None
    assert december.due_date == date(2025, 12, 10)
    assert (december.title_args["month"], december.title_args["year"]) == ("December", 2025)
    assert await round_target_ids(december.id) == [late]
    assert {(row.animal_id, row.component) for row in await round_coverage(december.id)} == {
        (late, "PPR")
    }

    later = json_int(
        (await make_kid(client, headers, "KID-NEXT", sex="M", born=date(2025, 7, 25)))["id"]
    )
    await et_course(farm_id, later, date(2025, 7, 25))
    for day in (15, 15, 20, 31):
        freeze_business_date(monkeypatch, date(2025, 12, day))
        await run_ensure(farm_id)
    assert [
        task.id
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("month") == "December" and task.title_args.get("age_months") == 4
    ] == [december.id]
    assert await round_target_ids(december.id) == [late]

    for component in ("FMD", "Goat Pox"):
        recorded = await record_round_component(
            client,
            headers,
            december.id,
            bucket="MALE_KIDS",
            component=component,
            on=date(2025, 12, 16),
        )
        assert recorded.status_code == 201, recorded.text
    # herd-round-deferrals-and-spacing re-baseline: his ET course is on
    # record (seeded above), and nothing else.
    assert {
        name: days for name, days in (await vaccine_dates(farm_id, later)).items() if name != ET
    } == {}
    assert (await task_by_id(december.id)).status == "DONE"

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    await run_ensure(farm_id)
    january = [
        task
        for task in await young_stock_rounds(farm_id, FIRST_DOSE)
        if task.title_args.get("month") == "January" and task.title_args.get("age_months") == 4
    ]
    assert len(january) == 1
    assert await round_target_ids(january[0].id) == [later]


async def test_r5_each_herd_round_panel_counts_only_the_animals_it_leaves_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round panel's young_stock_animals for the other whole-herd rounds
    (verification round 3 pinned the PPR round's), each on its own farm.

    * ET + HS, 1 May 2026: gated at HS's 4 months (health-07; ET's is 2). A
      3.4-month kid is left out and counted (the 2-month ET round asks it for
      ET); a 5-month kid with no ET is a target, gets its first ET there, and
      the ET round does not ask it as well.
    * Goat Pox, 1 Nov 2025: a 2-month kid and one reaching 4 months on 5 Nov
      are below the gate; a kid 4 months on 15 Oct is left to the kids'
      rounds (December's can still take it); all three are counted. A kid
      in the last month of its catch-up (4 months on 10 Mar; hfu-08
      re-baseline, register Q2: the catch-up is 240 days, so not 10 Jul) is
      a target of both the herd round and November's kids' round.
    * CCPP, 1 Jan 2026: gated at CCPP's placeholder 3 months since health-07,
      so a 1-month kid is left out and counted (cadence-jan27 re-baseline:
      the sweep issues no CCPP round any more, so the round is one the farm
      declares under the old key).

    Every retitled duty ("listed animals only ...") still names exactly
    its programmes.

    herd-vaccines-01-cadence re-baseline:

    * The 1 May round asks ET only, gated at ET's 2 months: both kids, with
      no ET dose, are left to the course (the 2-month round lists both) and
      counted; the adult is its target.
    * The Goat Pox round is the 15 December one, so its farm sweeps on
      15 Dec 2025 with the kids a month and a half older: a 2-month kid and
      one reaching 4 months on 20 Dec are below the gate, a kid 4 months on
      15 Nov is left to the kids' rounds (January's can still take it), all
      three counted; a kid in the last month of its catch-up (4 months on
      10 Apr) is a target of both the herd round and December's kids'
      round."""
    # ET (the May round)
    headers, farm_id = await new_farm(client, "et-hs@farm.in")
    adult = json_int((await make_animal(client, headers, "ADULT-E"))["id"])
    under_four = json_int(
        (await make_kid(client, headers, "KID-JAN", sex="F", born=date(2026, 1, 20)))["id"]
    )
    five_months = json_int(
        (await make_kid(client, headers, "KID-DEC", sex="M", born=date(2025, 12, 1)))["id"]
    )
    freeze_business_date(monkeypatch, date(2026, 5, 1))
    monkeypatch.setattr("app.api.health.today", lambda _timezone=None: date(2026, 5, 1))
    await run_ensure(farm_id)
    (may,) = await herd_rounds(farm_id, "et_hs_premonsoon_round")
    assert programme_components_for_task(may) == (ET,)
    assert canonical_target_for_task(may.title, may.category) == ET
    assert await round_target_ids(may.id) == [adult]
    body = await round_panel(client, headers, may.id)
    assert (body["young_stock_animals"], body["available_additions"]) == (2, 0)
    et_round = await first_dose_round(farm_id, 2)
    assert et_round is not None
    assert await round_target_ids(et_round.id) == sorted([under_four, five_months])

    # Goat Pox
    headers, farm_id = await new_farm(client, "goat-pox@farm.in")
    adult = json_int((await make_animal(client, headers, "ADULT-G"))["id"])
    last_month = json_int(
        (await make_kid(client, headers, "KID-DEC", sex="M", born=date(2024, 12, 10)))["id"]
    )
    in_course = json_int(
        (await make_kid(client, headers, "KID-JUL", sex="M", born=date(2025, 7, 15)))["id"]
    )
    await make_kid(client, headers, "KID-AUG", sex="F", born=date(2025, 8, 20))
    await make_kid(client, headers, "KID-OCT", sex="F", born=date(2025, 10, 10))
    freeze_business_date(monkeypatch, date(2025, 12, 15))
    monkeypatch.setattr("app.api.health.today", lambda _timezone=None: date(2025, 12, 15))
    await run_ensure(farm_id)
    (pox,) = await herd_rounds(farm_id, "goat_pox_round")
    assert programme_components_for_task(pox) == ("Goat Pox",)
    assert await round_target_ids(pox.id) == sorted([adult, last_month])
    body = await round_panel(client, headers, pox.id)
    assert (body["young_stock_animals"], body["available_additions"]) == (3, 0)
    (ppr,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    assert programme_components_for_task(ppr) == ("PPR",)
    december = await first_dose_round(farm_id, 4)
    assert december is not None
    assert await round_target_ids(december.id) == sorted([last_month, in_course])

    # CCPP
    headers, farm_id = await new_farm(client, "ccpp@farm.in")
    adult = json_int((await make_animal(client, headers, "ADULT-C"))["id"])
    newborn = json_int(
        (await make_kid(client, headers, "KID-NEW", sex="F", born=date(2025, 12, 1)))["id"]
    )
    freeze_business_date(monkeypatch, date(2026, 1, 1))
    monkeypatch.setattr("app.api.health.today", lambda _timezone=None: date(2026, 1, 1))
    await run_ensure(farm_id)
    assert await herd_rounds(farm_id, "ccpp_round") == []
    ccpp = await task_by_id(
        await declare_round(
            farm_id,
            title_key="ccpp_round",
            title="CCPP round ({year})",
            snapshot_day=date(2026, 1, 1),
        )
    )
    assert programme_components_for_task(ccpp) == ("CCPP",)
    assert await round_target_ids(ccpp.id) == [adult]
    assert newborn not in await round_target_ids(ccpp.id)
    body = await round_panel(client, headers, ccpp.id)
    assert (body["young_stock_animals"], body["available_additions"]) == (1, 0)


async def test_r5_kids_still_with_their_dam_are_dosed_from_her_pen_without_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kids recorded through the kidding form stay in RECOVERY with their
    dam until the weaning duty moves them. On a farm that weans late they
    are still in her pen, about 5 months old, when the 4-month round comes.

    The plan's proof: a bucket-scoped PPR event in RECOVERY covers only PPR.
    The round's RECOVERY pen review lists the twins only; recording PPR
    there doses the twins, not the doe, and leaves FMD and Goat Pox asked."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    real_today = today()
    doe, _buck, br = await confirmed_pregnancy(client, headers, tag="YS-RDOE", bred_days_ago=300)
    born = await post_kidding(
        client,
        headers,
        json_int(br["id"]),
        (real_today - timedelta(days=150)).isoformat(),
        kids=[{"sex": "M"}, {"sex": "F"}],
    )
    assert born.status_code == 201, born.text
    twins = sorted(json_int(row["animal_id"]) for row in born.json()["kids"])
    doe_id = json_int(doe["id"])

    first = real_today.replace(day=1)
    freeze_business_date(monkeypatch, first)
    await run_ensure(farm_id)
    three = await first_dose_round(farm_id, 4)
    assert three is not None
    assert await round_target_ids(three.id) == twins
    async with get_sessionmaker()() as db:
        pens = {
            animal.id: animal.current_bucket
            for animal in (
                await db.execute(select(Animal).where(Animal.id.in_([*twins, doe_id])))
            ).scalars()
        }
    assert pens == dict.fromkeys([*twins, doe_id], "RECOVERY")

    recorded = await record_round_component(
        client, headers, three.id, bucket="RECOVERY", component="PPR", on=first
    )
    assert recorded.status_code == 201, recorded.text
    for kid in twins:
        assert await vaccine_dates(farm_id, kid) == {"PPR": [first]}
    assert await vaccine_dates(farm_id, doe_id) == {}
    assert {(row.animal_id, row.component) for row in await round_coverage(three.id)} == {
        (kid, "PPR") for kid in twins
    }
    assert (await task_by_id(three.id)).status == "PENDING"
