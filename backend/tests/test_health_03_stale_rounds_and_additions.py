"""health-03 remediation round 2: stale course rounds and booster-round additions.

Verification round 2 found two ways the young-stock rounds could still cost
an animal a dose or give it one too early:

* an open young-stock round kept an animal off every later whole-herd round
  of that vaccine, with no time limit, so a May booster round nobody worked
  kept a kid off September's FMD pen list. A whole-herd round now defers
  only to this or last month's open course round
  (health_rounds.OWING_ROUND_HORIZON_MONTHS); an older one is an overdue
  duty, and the double listing is reconciled by the evidence;
* an animal added by hand to an open booster round was asked for its
  booster at once, even a released arrival days after its quarantine dose.
  A booster round now credits a lone dose until a week (COHORT_LEAD_DAYS,
  the lead its own cohort takes) before its booster date or vet-set
  next-due date, and the booster round of a later month asks for it.

Business dates are frozen in the past (2025-2026) so health events can be
recorded through the API without postdating the farm's real date.
"""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from app.models import Task

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import et_course
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_counts_for,
    round_coverage,
    round_target_ids,
    run_ensure,
)
from .test_young_stock_course import (
    BOOSTER,
    components_of,
    make_kid,
    record_round_component,
    seed_dose,
    task_by_id,
    young_stock_rounds,
)
from .type_helpers import Headers, json_int


async def new_farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


async def fmd_booster_round(farm_id: int, month: str, year: int) -> Task | None:
    rounds = [
        task
        for task in await young_stock_rounds(farm_id, BOOSTER)
        if components_of(task) == ["FMD"]
        and task.title_args.get("month") == month
        and task.title_args.get("year") == year
    ]
    assert len(rounds) <= 1, [task.title for task in rounds]
    return rounds[0] if rounds else None


async def coverage_of(task_id: int) -> dict[tuple[int, str], int]:
    """(animal, component) -> the health event the coverage points at."""
    return {
        (row.animal_id, row.component): row.health_event_id for row in await round_coverage(task_id)
    }


async def test_only_last_months_open_booster_round_keeps_a_kid_off_the_herd_fmd_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two kids, each with one valid FMD dose, PPR and Goat Pox:

    * kid B's booster (3 Jul) is asked by the July FMD booster round, which
      nobody works; the August booster round leaves it to July's;
    * kid A's booster (23 Jul) is asked by the August booster round, still
      open on 1 Sep (vaccines spaced over visits, say).

    The 1 Sep herd FMD round defers kid A to last month's round but takes
    kid B: the July round is an overdue duty. No September booster round
    lists either kid a third time. Kid B's dose recorded through the herd
    round is credited to the July round, which closes, attributed to nobody.
    """
    headers, farm_id = await new_farm(client)
    adult = await make_animal(client, headers, "ADULT")
    kid_a = json_int(
        (await make_kid(client, headers, "KID-A", sex="F", born=date(2026, 1, 15)))["id"]
    )
    kid_b = json_int(
        (await make_kid(client, headers, "KID-B", sex="M", born=date(2026, 1, 15)))["id"]
    )
    for name in ("FMD", "PPR", "Goat Pox"):
        await seed_dose(farm_id, kid_a, name, date(2026, 6, 28))
        await seed_dose(farm_id, kid_b, name, date(2026, 6, 8))
    # herd-round-deferrals-and-spacing re-baseline: the kids' ET course is on
    # record, so no kids' ET round asks their ET while a round asks their FMD
    # (the one deferral rule holds FMD 7 days after an ET ask, CAL-FMD).
    for kid in (kid_a, kid_b):
        await et_course(farm_id, kid, date(2026, 1, 15))

    freeze_business_date(monkeypatch, date(2026, 7, 1))
    await run_ensure(farm_id)
    july = await fmd_booster_round(farm_id, "July", 2026)
    assert july is not None
    assert await round_target_ids(july.id) == [kid_b]

    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # in a worm-check month the kids' FMD, PPR and Goat Pox steps come from
    # the 10th.
    freeze_business_date(monkeypatch, date(2026, 8, 10))
    await run_ensure(farm_id)
    august = await fmd_booster_round(farm_id, "August", 2026)
    assert august is not None
    # A course round still defers to an open round of any age.
    assert await round_target_ids(august.id) == [kid_a]

    freeze_business_date(monkeypatch, date(2026, 9, 1))
    await run_ensure(farm_id)
    (september,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "September"
    ]
    assert await round_target_ids(september.id) == sorted([adult["id"], kid_b])
    assert await fmd_booster_round(farm_id, "September", 2026) is None
    for stale in (july, august):
        assert (await task_by_id(stale.id)).status == "PENDING"

    recorded = await record_round_component(
        client, headers, september.id, bucket="MALE_KIDS", component="FMD", on=date(2026, 9, 2)
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = recorded.json()
    assert await coverage_of(september.id) == {(kid_b, "FMD"): event["id"]}
    # The herd round's dose is kid B's (late) booster: the July round is
    # credited with the same event and closed by the evidence.
    assert await coverage_of(july.id) == {(kid_b, "FMD"): event["id"]}
    closed = await task_by_id(july.id)
    assert (closed.status, closed.completed_by_id) == ("DONE", None)
    assert (await task_by_id(august.id)).status == "PENDING"
    assert (await task_by_id(september.id)).status == "PENDING"


async def test_animals_added_to_a_booster_round_are_asked_only_from_a_week_before_their_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The December FMD booster round (declared 1 Dec 2025) asks a kid whose
    booster is due 8 Dec (28 days, health-07). On 10 Dec the manager adds
    five adults by hand:

    * booster 17 Dec (10 Dec + 7, the round's lead): asked now, as the
      round's own cohort would be;
    * booster 18 Dec: credited by its lone dose, never asked 8 days early;
    * vet-set next-due 15 Jan: credited; vet-set next-due 15 Dec on a dose
      of 30 Nov: credited too (hfu-08 re-baseline, register Q6: the dose
      is 10 days old on 10 Dec, and a second dose before day 14 is no
      booster, BOOSTER_COUNT_MIN_DAYS; before, it was asked);
    * already boosted: credited by its second dose, as before.

    The 1 Jan sweep's booster round then asks the 18-Dec animal and the
    15-Dec vet date for their boosters; the vet-dated doses follow the
    vet's dates (hfu-03): 15 Jan is February's."""
    headers, farm_id = await new_farm(client)
    kid = json_int(
        (await make_kid(client, headers, "KID-DEC", sex="M", born=date(2025, 7, 1)))["id"]
    )
    await seed_dose(farm_id, kid, "FMD", date(2025, 11, 10))  # booster 8 Dec
    # herd-round-deferrals-and-spacing re-baseline: the kid's ET course is on
    # record, so no kids' ET round asks its ET while a round asks its FMD
    # (the one deferral rule holds FMD 7 days after an ET ask, CAL-FMD).
    await et_course(farm_id, kid, date(2025, 7, 1))
    ids: dict[str, int] = {}
    for tag in ("LEAD-EDGE", "BEYOND-LEAD", "VET-LATE", "VET-SOON", "BOOSTED"):
        ids[tag] = json_int((await make_animal(client, headers, tag))["id"])
    events = {
        "LEAD-EDGE": await seed_dose(farm_id, ids["LEAD-EDGE"], "FMD", date(2025, 11, 19)),
        "BEYOND-LEAD": await seed_dose(farm_id, ids["BEYOND-LEAD"], "FMD", date(2025, 11, 20)),
        "VET-LATE": await seed_dose(
            farm_id, ids["VET-LATE"], "FMD", date(2025, 11, 30), next_due=date(2026, 1, 15)
        ),
        "VET-SOON": await seed_dose(
            farm_id, ids["VET-SOON"], "FMD", date(2025, 11, 30), next_due=date(2025, 12, 15)
        ),
    }
    await seed_dose(farm_id, ids["BOOSTED"], "FMD", date(2025, 10, 1))
    events["BOOSTED"] = await seed_dose(farm_id, ids["BOOSTED"], "FMD", date(2025, 10, 26))

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await fmd_booster_round(farm_id, "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == [kid]

    monkeypatch.setattr("app.api.health.today", lambda _tz=None: date(2025, 12, 10))
    added = await client.post(
        f"/api/health/rounds/{december.id}/targets",
        json={"animal_ids": sorted(ids.values()), "reason": "Bought stock with one FMD dose"},
        headers=headers,
    )
    assert added.status_code == 200, added.text
    credited_tags = ("BEYOND-LEAD", "VET-LATE", "VET-SOON", "BOOSTED")
    credited = {tag: (ids[tag], "FMD") for tag in credited_tags}
    assert await coverage_of(december.id) == {credited[tag]: events[tag] for tag in credited_tags}
    # The kid and the 17-Dec animal are still asked.
    assert await round_counts_for(december.id) == (6, 0, 4, 2)

    freeze_business_date(monkeypatch, date(2026, 1, 1))
    await run_ensure(farm_id)
    january = await fmd_booster_round(farm_id, "January", 2026)
    assert january is not None
    # The kid and the 17-Dec booster December still asks stay with it; the
    # credited 18-Dec booster and the vet's 15 Dec (credited while its dose
    # was under 14 days old) are January's; the boosted animal is no
    # booster round's.
    assert await round_target_ids(january.id) == sorted([ids["BEYOND-LEAD"], ids["VET-SOON"]])
    assert await coverage_of(january.id) == {}

    # hfu-03: the vet's 15 Jan is the credited VET-LATE dose's booster date,
    # after January's window (8 Jan), so February's round asks for it.
    # dated-repeats-and-young-stock-guards re-baseline (register Q6, H08-GAP):
    # in a worm-check month the kids' FMD, PPR and Goat Pox steps come from
    # the 10th.
    freeze_business_date(monkeypatch, date(2026, 2, 10))
    await run_ensure(farm_id)
    february = await fmd_booster_round(farm_id, "February", 2026)
    assert february is not None
    assert await round_target_ids(february.id) == [ids["VET-LATE"]]
    assert await coverage_of(february.id) == {}


async def test_a_dose_recorded_for_a_booster_round_member_never_credits_its_lone_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid whose booster falls on 8 Dec, the last day the December round
    takes, is asked from 1 Dec. A PPR dose recorded for it at a camp that
    day re-applies the booster round's credit rule to it (every open round
    listing the animal does): its lone FMD dose is still not credited, so
    the booster stays asked."""
    headers, farm_id = await new_farm(client)
    kid = json_int(
        (await make_kid(client, headers, "KID-EDGE", sex="F", born=date(2025, 7, 1)))["id"]
    )
    await seed_dose(farm_id, kid, "FMD", date(2025, 11, 10))  # booster 8 Dec
    # herd-round-deferrals-and-spacing re-baseline: the kid's ET course is on
    # record, so no kids' ET round asks its ET while a round asks its FMD
    # (the one deferral rule holds FMD 7 days after an ET ask, CAL-FMD).
    await et_course(farm_id, kid, date(2025, 7, 1))

    freeze_business_date(monkeypatch, date(2025, 12, 1))
    await run_ensure(farm_id)
    december = await fmd_booster_round(farm_id, "December", 2025)
    assert december is not None
    assert await round_target_ids(december.id) == [kid]
    assert await coverage_of(december.id) == {}

    camp = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": kid,
            "type": "VACCINE",
            "disease_target": "PPR",
            "schedule_template_name": "PPR",
            "date": date(2025, 12, 1).isoformat(),
        },
        headers=headers,
    )
    assert camp.status_code == 201, camp.text
    assert await coverage_of(december.id) == {}
    assert await round_counts_for(december.id) == (1, 0, 0, 1)
    assert (await task_by_id(december.id)).status == "PENDING"
