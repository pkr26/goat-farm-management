"""hfu-08: one counting rule in the kids' course SQL, and the pre-kidding dose.

Register Q2, Q4, Q6 and H07-VALUES (decided 18 December 2026):

* the booster rounds list an *unboosted* course: doses less than 14 days
  apart are one dose, and a dose 14 or more days after the first completes
  the course (before hfu-08 any second dose, a day later or a duplicate
  entry, ended the booster); a booster on a vet's date is never asked
  before day 14;
* the catch-up window is 240 days (was 120);
* an early ET course (a dose in the first week with a dated booster 14-42
  days later) counts for a kid of an unprotected dam, so its 2-month round
  does not dose it again;
* a pre-kidding ET + TT dose counts as an ET and a Tetanus dose everywhere
  (before, a doe with one pre-kidding dose and the May ET dose got a June
  ET booster round);
* the booster rounds leave out a doe from 14 days before her expected
  kidding date to 14 days after kidding (since herd-round-deferrals-and-
  spacing the round lists her and the one deferral rule leaves her out with
  a QUIET_PERIOD row, owed after kidding + 14: S-BOOSTER-QUIET below).

The sweep's business date is pinned; doses are recorded with fixed dates.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import update

from app.db import get_sessionmaker
from app.models import Animal, BreedingRecord, KiddingRecord
from app.services.health import SEEDED_PROGRAMMES, record_programme_names
from app.services.health_rounds import owed_doses
from app.services.young_stock import COHORT_CATCH_UP_DAYS, COHORT_LEAD_DAYS

from .conftest import owner_with_farm
from .herd_round_deferrals_helpers import deferral_rows, owed_listing, owed_rounds
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    round_counts_for,
    round_target_ids,
    run_ensure,
)
from .test_hfu_02_release_rounds import ET_HS_TITLE, coverage, herd_round
from .test_young_stock_course import BOOSTER, FIRST_DOSE, components_of, make_kid, seed_dose
from .type_helpers import Headers, json_int

ET = "Enterotoxaemia (ET)"
TT = "Tetanus (TT)"
PRE_KIDDING = "ET + TT pre-kidding"


async def booster_round_targets(farm_id: int, programme: str) -> list[int]:
    """The targets of the pinned month's booster round of ``programme`` ([]
    when the sweep issued none)."""
    rounds = [
        task for task in await herd_rounds(farm_id, BOOSTER) if components_of(task) == [programme]
    ]
    if not rounds:
        return []
    (task,) = rounds[-1:]
    return await round_target_ids(task.id)


async def first_dose_round_targets(farm_id: int, components: list[str]) -> list[int]:
    rounds = [
        task for task in await herd_rounds(farm_id, FIRST_DOSE) if components_of(task) == components
    ]
    if not rounds:
        return []
    return await round_target_ids(rounds[-1].id)


async def farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2024, 1, 1))
    return headers, farm_id


async def adult(client: httpx.AsyncClient, headers: Headers, tag: str) -> int:
    return json_int((await make_animal(client, headers, tag, estimated_dob="2022-01-01"))["id"])


async def sweep(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> None:
    freeze_business_date(monkeypatch, day)
    await run_ensure(farm_id)


# ---------------------------------------------------------------------------
# The pre-kidding dose counts as ET and Tetanus
# ---------------------------------------------------------------------------
def test_a_pre_kidding_record_is_a_dose_of_its_course_et_and_tetanus() -> None:
    def names(**record: str) -> tuple[str, ...]:
        return record_programme_names(
            linked=record.get("linked"),
            event_type="VACCINE",
            schedule_template_name=record.get("recorded"),
            product_name=None,
            disease_target=record.get("target"),
            programmes=SEEDED_PROGRAMMES,
            seller_unverified=False,
        )

    all_three = tuple(sorted((PRE_KIDDING, ET, TT)))
    assert names(linked=PRE_KIDDING, target="Enterotoxaemia (ET) + Tetanus (TT)") == all_three
    assert names(linked=PRE_KIDDING) == all_three
    assert names(recorded=PRE_KIDDING) == all_three
    # An ET record is no pre-kidding dose (the pregnancy planner decides that).
    assert names(linked=ET) == (ET,)


async def test_a_pre_kidding_dose_and_the_may_et_dose_leave_no_june_booster_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await farm(client)
    doe = await adult(client, headers, "PK-MAY")
    lone = await adult(client, headers, "ET-LONE")
    await seed_dose(farm_id, doe, PRE_KIDDING, date(2026, 4, 10))
    await seed_dose(farm_id, doe, ET, date(2026, 5, 1))
    await seed_dose(farm_id, lone, ET, date(2026, 5, 1))
    await sweep(monkeypatch, farm_id, date(2026, 6, 1))
    targets = await booster_round_targets(farm_id, ET)
    assert lone in targets
    assert doe not in targets


async def test_the_may_round_credits_a_pre_kidding_dose_as_the_does_et(
    client: httpx.AsyncClient,
) -> None:
    headers, farm_id = await farm(client)
    doe = await adult(client, headers, "PK-ROUND")
    await seed_dose(farm_id, doe, ET, date(2025, 3, 1))
    await seed_dose(farm_id, doe, ET, date(2025, 3, 29))
    pre_kidding = await seed_dose(farm_id, doe, PRE_KIDDING, date(2026, 4, 15))
    task_id = await herd_round(
        farm_id,
        title_key="et_hs_premonsoon_round",
        title=ET_HS_TITLE,
        snapshot_day=date(2026, 5, 1),
    )
    assert (await coverage(task_id))[(doe, ET)] == pre_kidding


async def test_the_schedule_shows_a_pre_kidding_dose_as_et_and_tetanus(
    client: httpx.AsyncClient,
) -> None:
    headers, farm_id = await farm(client)
    doe = await adult(client, headers, "PK-SCHED")
    given = date(2026, 10, 20)
    await seed_dose(farm_id, doe, PRE_KIDDING, given)
    read = await client.get(f"/api/health/schedule/{doe}", headers=headers)
    assert read.status_code == 200, read.text
    rows = {row["template_name"]: row for row in read.json()["rows"]}
    assert rows[ET]["last_done"] == given.isoformat()
    assert rows[TT]["last_done"] == given.isoformat()


# ---------------------------------------------------------------------------
# course_boosted in the booster rounds, and the dated-ask floor
# ---------------------------------------------------------------------------
async def test_a_second_dose_days_after_the_first_is_no_booster(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await farm(client)
    near = await adult(client, headers, "FMD-NEAR")
    boosted = await adult(client, headers, "FMD-14")
    await seed_dose(farm_id, near, "FMD", date(2026, 11, 1))
    await seed_dose(farm_id, near, "FMD", date(2026, 11, 6))
    await seed_dose(farm_id, boosted, "FMD", date(2026, 10, 20))
    await seed_dose(farm_id, boosted, "FMD", date(2026, 11, 3))
    await sweep(monkeypatch, farm_id, date(2026, 12, 1))
    targets = await booster_round_targets(farm_id, "FMD")
    assert near in targets
    assert boosted not in targets


async def test_a_booster_on_a_vets_date_is_never_asked_before_day_14(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await farm(client)
    early = await adult(client, headers, "FMD-VET7")
    await seed_dose(farm_id, early, "FMD", date(2026, 11, 25), next_due=date(2026, 12, 2))
    await sweep(monkeypatch, farm_id, date(2026, 12, 1))
    assert early not in await booster_round_targets(farm_id, "FMD")
    # January's round, the vet's date inside its catch-up window, asks.
    await sweep(monkeypatch, farm_id, date(2027, 1, 1))
    assert early in await booster_round_targets(farm_id, "FMD")


# ---------------------------------------------------------------------------
# Catch-up 240
# ---------------------------------------------------------------------------
async def test_a_kids_round_catches_up_a_first_dose_missed_up_to_240_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert COHORT_CATCH_UP_DAYS == 240
    headers, farm_id = await farm(client)
    anchor = date(2026, 12, 1)
    # ET is due at 2 months: 15 May 2026 for a kid born on 15 March, 200
    # days before the 1st; 1 April 2026 (244 days) for one born 1 February.
    caught = json_int(
        (await make_kid(client, headers, "CU-200", sex="M", born=date(2026, 3, 15)))["id"]
    )
    missed = json_int(
        (await make_kid(client, headers, "CU-244", sex="M", born=date(2026, 2, 1)))["id"]
    )
    await sweep(monkeypatch, farm_id, anchor)
    targets = await first_dose_round_targets(farm_id, [ET])
    assert caught in targets
    assert missed not in targets


# ---------------------------------------------------------------------------
# The early ET course of a kid of an unprotected dam
# ---------------------------------------------------------------------------
async def set_dam(kid_id: int, dam_id: int) -> None:
    async with get_sessionmaker()() as db:
        await db.execute(update(Animal).where(Animal.id == kid_id).values(dam_id=dam_id))
        await db.commit()


async def test_a_day_7_et_course_counts_for_a_kid_of_an_unprotected_dam_only(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, farm_id = await farm(client)
    born = date(2026, 6, 20)
    unprotected_dam = await adult(client, headers, "DAM-NONE")
    protected_dam = await adult(client, headers, "DAM-ET")
    # The protected dam's pre-kidding pair: 50 and 30 days before kidding.
    await seed_dose(farm_id, protected_dam, ET, born - timedelta(days=50))
    await seed_dose(farm_id, protected_dam, PRE_KIDDING, born - timedelta(days=30))
    early = json_int((await make_kid(client, headers, "KID-EARLY", sex="F", born=born))["id"])
    covered = json_int((await make_kid(client, headers, "KID-DAM", sex="F", born=born))["id"])
    await set_dam(early, unprotected_dam)
    await set_dam(covered, protected_dam)
    for kid in (early, covered):
        await seed_dose(
            farm_id, kid, ET, born + timedelta(days=7), next_due=born + timedelta(days=35)
        )
    # August: the early course's dated booster (25 July) is asked; the kid of
    # the protected dam has no course to boost.
    await sweep(monkeypatch, farm_id, date(2026, 8, 1))
    boosters = await booster_round_targets(farm_id, ET)
    assert early in boosters
    assert covered not in boosters
    # September: the 2-month round (20 August) asks only the kid whose day-7
    # dose does not count.
    await sweep(monkeypatch, farm_id, date(2026, 9, 1))
    targets = await first_dose_round_targets(farm_id, [ET])
    assert covered in targets
    assert early not in targets


# ---------------------------------------------------------------------------
# The booster rounds' quiet period around kidding
# ---------------------------------------------------------------------------
async def pregnant(farm_id: int, doe_id: int, expected: date) -> int:
    """An off-farm service confirmed pregnant, due on ``expected``."""
    served = expected - timedelta(days=150)
    async with get_sessionmaker()() as db:
        record = BreedingRecord(
            farm_id=farm_id,
            doe_id=doe_id,
            buck_id=None,
            service_origin="EXTERNAL",
            method="NATURAL",
            service_date_estimated=True,
            breeding_date=served,
            ultrasound_done=True,
            ultrasound_result_date=served + timedelta(days=45),
            pregnant=True,
            kid_count_detected=1,
            expected_kidding_date=expected,
            outcome="CONFIRMED_PREGNANT",
        )
        db.add(record)
        await db.commit()
        return record.id


async def kidded(farm_id: int, doe_id: int, on: date, *, record_id: int | None = None) -> None:
    """The doe kidded on ``on`` (her pregnancy ``record_id``, else a new one due then)."""
    if record_id is None:
        record_id = await pregnant(farm_id, doe_id, on)
    async with get_sessionmaker()() as db:
        db.add(
            KiddingRecord(
                farm_id=farm_id, doe_id=doe_id, date=on, breeding_record_id=record_id, parity=1
            )
        )
        await db.commit()


async def test_a_booster_round_leaves_out_a_doe_in_her_quiet_period(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """S-BOOSTER-QUIET (herd-round-deferrals-and-spacing rewrites this hfu-08
    test; register Q4, R13). The 1 December 2026 ET booster round lists every
    doe whose lone ET dose (5 November) is due its booster, a doe in her
    vaccine quiet period included, and the one deferral rule leaves each
    quiet doe out on the day her quiet period reaches the round (a
    QUIET_PERIOD row): the doe that kidded on 18 November on 1 December
    (owed from 2 December), the doe due on 15 December on 2 December, the
    one due on 21 December on 8 December and the one due on 22 December on
    9 December. The doe that kidded on 17 November and the open doe stay
    asked. No owed booster is settled by the lone dose it boosts. The
    15 December owed round lists the 18-November doe; on 1 January the
    January booster round lists the doe that kidded on 15 December, and the
    1 January owed round does not (one ask per dose).

    matrix: HRDS-S-BOOSTER-QUIET
    """
    assert COHORT_LEAD_DAYS == 7
    headers, farm_id = await farm(client)
    anchor = date(2026, 12, 1)
    does = {
        tag: await adult(client, headers, tag)
        for tag in ("Q-DUE15", "Q-DUE21", "P-DUE22", "K-18NOV", "K-17NOV", "OPEN")
    }
    tags = {animal_id: tag for tag, animal_id in does.items()}
    for doe in does.values():
        # A lone ET dose: booster 3 December, in December's window.
        await seed_dose(farm_id, doe, ET, date(2026, 11, 5))
    due_15 = await pregnant(farm_id, does["Q-DUE15"], date(2026, 12, 15))
    await pregnant(farm_id, does["Q-DUE21"], date(2026, 12, 21))
    await pregnant(farm_id, does["P-DUE22"], date(2026, 12, 22))
    # Kidded on 18 November: quiet through 1 December. On 17 November: not.
    await kidded(farm_id, does["K-18NOV"], date(2026, 11, 18))
    await kidded(farm_id, does["K-17NOV"], date(2026, 11, 17))

    async def quiet_rows(task_id: int) -> dict[str, tuple[date, date | None]]:
        return {
            tags[animal_id]: (row.deferred_on, row.give_from)
            for (animal_id, _programme), row in (await deferral_rows(task_id)).items()
            if row.reason == "QUIET_PERIOD"
        }

    await sweep(monkeypatch, farm_id, anchor)
    (december,) = [
        task for task in await herd_rounds(farm_id, BOOSTER) if components_of(task) == [ET]
    ]
    assert set(await round_target_ids(december.id)) == set(does.values())
    assert await quiet_rows(december.id) == {"K-18NOV": (anchor, date(2026, 12, 2))}
    # Daily sweeps with nothing dosed: each quiet period that reaches the
    # round writes its row that day.
    for day in (date(2026, 12, 2), date(2026, 12, 8), date(2026, 12, 9)):
        await sweep(monkeypatch, farm_id, day)
    assert {tag: on for tag, (on, _give) in (await quiet_rows(december.id)).items()} == {
        "K-18NOV": date(2026, 12, 1),
        "Q-DUE15": date(2026, 12, 2),
        "Q-DUE21": date(2026, 12, 8),
        "P-DUE22": date(2026, 12, 9),
    }
    # The doe that kidded on 17 November and the open doe are still asked.
    assert await round_counts_for(december.id) == (6, 0, 0, 2)
    # A quiet doe's booster stays owed: her lone 5 November dose is the dose
    # it boosts, never its settlement (the course rule).
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, programmes=[ET])
    assert {tags[animal_id] for animal_id, _programme in owed} == {
        "K-18NOV",
        "Q-DUE15",
        "Q-DUE21",
        "P-DUE22",
    }

    # 15 December: the session's owed ET round lists the 18-November doe,
    # owed from 2 December; the others are still quiet. (Her PPR, which the
    # December PPR round left out the same way, has its own owed round.) The
    # 15-December doe kids that day.
    await kidded(farm_id, does["Q-DUE15"], date(2026, 12, 15), record_id=due_15)
    await sweep(monkeypatch, farm_id, date(2026, 12, 15))
    listed = owed_listing(await owed_rounds(farm_id), date(2026, 12, 15))
    assert listed[(ET,)] == [does["K-18NOV"]]
    # 1 January: her quiet period over (29 December), the January booster
    # round lists the doe that kidded on 15 December (her booster date stays
    # inside the 240-day catch-up window), so the 1 January owed round does
    # not list her too.
    await sweep(monkeypatch, farm_id, date(2027, 1, 1))
    assert does["Q-DUE15"] in await booster_round_targets(farm_id, ET)
    listed_january = owed_listing(await owed_rounds(farm_id), date(2027, 1, 1))
    assert does["Q-DUE15"] not in listed_january.get((ET,), [])
    # Her PPR, which the December PPR round left out in her quiet period, is
    # asked by the 1 January owed round.
    assert does["Q-DUE15"] in listed_january[("PPR",)]


async def test_a_live_vaccine_dose_below_its_window_never_counts_whatever_its_next_due_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Register H07-VALUES: PPR and Goat Pox never count below their window
    (4 months less 7 days), whatever the next-due date, so a camp's PPR dose
    at 3 months with a 12-month next-due leaves the kid in the 4-month round.
    An ET dose below its window with a dated booster 14-42 days later counts
    only for a kid whose dam did not protect it (the early course)."""
    headers, farm_id = await farm(client)
    born = date(2026, 7, 20)
    kid = json_int((await make_kid(client, headers, "CAMP-PPR", sex="F", born=born))["id"])
    camp = date(2026, 10, 20)
    await seed_dose(farm_id, kid, "PPR", camp, next_due=date(2027, 10, 20))
    # The 4-month date, 20 November, is in December's window.
    await sweep(monkeypatch, farm_id, date(2026, 12, 1))
    assert kid in await first_dose_round_targets(farm_id, ["FMD", "PPR", "Goat Pox"])
