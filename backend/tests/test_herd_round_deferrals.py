"""herd-round-deferrals-and-spacing: the one deferral rule on the herd rounds.

Register Q17, CAL-GOAT-POX, CAL-FMD, CAL-BAKRID, Q2, Q14 and H06-PARTIAL
(decided 18 December 2026) and the principles audit's pa-01: a herd round
lists its cohort as before, and the rule (services/vaccine_deferrals) writes
one author-less row per goat and vaccine it defers on the round's day
(vaccine_deferrals). A row settles the unit for the round's completion and
is owed at the farm's next 1st or 15th session once its reason has passed.
The sweep refreshes the open rounds for reasons that begin later.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import HealthRound, HealthRoundExclusion, Task
from app.services.health_rounds import ensure_round_snapshot, round_counts, round_deferral_counts

from .herd_round_deferrals_helpers import (
    animal,
    clear_hold,
    deferral_rows,
    farm,
    march_farm,
    pin_day,
    place_hold,
    service,
    set_animal,
    set_bucket,
    sweep,
    task_of,
    weigh,
)
from .test_cadence import herd_rounds, round_target_ids
from .test_hfu_02_release_rounds import herd_round
from .test_young_stock_course import seed_dose

FMD_KEY = "fmd_vaccination_round"


async def the_round(farm_id: int, key: str) -> Task:
    rounds = await herd_rounds(farm_id, key)
    assert rounds, key
    return rounds[-1]


async def counts(task_id: int) -> tuple[tuple[int, int, int, int], tuple[int, int]]:
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, task_id)
        assert round_ is not None
        return await round_counts(db, round_), await round_deferral_counts(db, round_)


# ---------------------------------------------------------------------------
# S-FMD-MARCH, S-REFRESH
# ---------------------------------------------------------------------------


async def test_s_fmd_march_the_round_writes_each_reason_and_counts_them(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-FMD-MARCH
    """
    goats = await march_farm(client, monkeypatch)
    farm_id = goats["farm"]
    await sweep(monkeypatch, farm_id, date(2027, 3, 1))
    fmd = await the_round(farm_id, FMD_KEY)
    targets = set(await round_target_ids(fmd.id))
    rows = await deferral_rows(fmd.id)
    reasons = {animal_id: row.reason for (animal_id, _programme), row in rows.items()}
    give_from = {animal_id: row.give_from for (animal_id, _programme), row in rows.items()}
    assert reasons == {
        goats["served_jan30"]: "EARLY_PREGNANCY",
        goats["served_feb20"]: "EARLY_PREGNANCY",
        goats["ekd_mar10"]: "QUIET_PERIOD",
        goats["kidded_feb20"]: "QUIET_PERIOD",
        goats["grower"]: "FMD_CLOSTRIDIAL_SPACING",
        goats["market"]: "MARKET_READY_FMD",
    }
    assert give_from[goats["served_jan30"]] == date(2027, 3, 13)
    assert give_from[goats["served_feb20"]] == date(2027, 4, 3)
    assert give_from[goats["ekd_mar10"]] == date(2027, 3, 24)
    assert rows[(goats["ekd_mar10"], "FMD")].give_from_estimated
    assert give_from[goats["kidded_feb20"]] == date(2027, 3, 6)
    # The refresh of the same sweep saw the ET booster round's ask.
    assert give_from[goats["grower"]] == date(2027, 3, 8)
    assert rows[(goats["grower"], "FMD")].give_from_estimated
    assert give_from[goats["market"]] == date(2027, 4, 30)
    # The lot male and the ordinary adults are asked.
    assert {goats["lot"], goats["adult_a"], goats["adult_b"]} <= targets
    assert all(
        (animal_id, "FMD") not in rows
        for animal_id in (goats["lot"], goats["adult_a"], goats["adult_b"])
    )
    (total, excluded, _covered, remaining), (deferred_targets, deferred_units) = await counts(
        fmd.id
    )
    assert deferred_targets == deferred_units == 6
    assert remaining == total - excluded - 6


async def test_s_refresh_writes_rows_for_reasons_that_begin_later_once(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-REFRESH, HRDS-S-REFRESH-ROWS
    """
    goats = await march_farm(client, monkeypatch)
    farm_id = goats["farm"]
    await sweep(monkeypatch, farm_id, date(2027, 3, 1))
    fmd = await the_round(farm_id, FMD_KEY)
    before = await deferral_rows(fmd.id)
    # A service recorded on 2 March; a doe due 16 March is quiet from 3 March.
    await service(
        farm_id, goats["adult_a"], date(2027, 3, 2), outcome="PENDING", buck_id=goats["buck"]
    )
    await service(farm_id, goats["adult_b"], date(2026, 10, 17), expected=date(2027, 3, 16))
    await sweep(monkeypatch, farm_id, date(2027, 3, 2))
    rows = await deferral_rows(fmd.id)
    assert rows[(goats["adult_a"], "FMD")].reason == "EARLY_PREGNANCY"
    assert rows[(goats["adult_a"], "FMD")].deferred_on == date(2027, 3, 2)
    assert (goats["adult_b"], "FMD") not in rows
    await sweep(monkeypatch, farm_id, date(2027, 3, 3))
    rows = await deferral_rows(fmd.id)
    assert rows[(goats["adult_b"], "FMD")].reason == "QUIET_PERIOD"
    assert rows[(goats["adult_b"], "FMD")].deferred_on == date(2027, 3, 3)
    assert set(rows) - set(before) == {(goats["adult_a"], "FMD"), (goats["adult_b"], "FMD")}
    # A repeat sweep the same day writes nothing more.
    await sweep(monkeypatch, farm_id, date(2027, 3, 3))
    assert set(await deferral_rows(fmd.id)) == set(rows)


async def test_s_refresh_closes_a_round_once_only_deferred_units_remain(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-REFRESH
    """
    headers, farm_id = await farm(client)
    buck = await animal(client, headers, "BUCK", sex="M")
    doe = await animal(client, headers, "LAST-DOE")
    await set_animal(buck, status="SOLD", status_date=date(2027, 2, 1))
    task_id = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title="FMD vaccination round (March {year}) — listed animals only",
        snapshot_day=date(2027, 3, 1),
        title_args={"year": 2027, "month": "March", "due_date": "2027-03-01"},
    )
    assert await round_target_ids(task_id) == [doe]
    await service(farm_id, doe, date(2027, 3, 2), outcome="PENDING", buck_id=buck)
    await sweep(monkeypatch, farm_id, date(2027, 3, 2))
    closed = await task_of(task_id)
    assert closed.status == "DONE"
    assert closed.completed_by_id is None


# ---------------------------------------------------------------------------
# S-PPR-ROUND, S-GOATPOX-ROUND
# ---------------------------------------------------------------------------
async def test_s_ppr_round_follows_the_does_ppr_history_and_her_gestation_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-PPR-ROUND
    """
    headers, farm_id = await farm(client)
    day = date(2027, 3, 1)
    buck = await animal(client, headers, "BUCK", sex="M")
    dosed_60 = await animal(client, headers, "G60-DOSED")
    naive_50 = await animal(client, headers, "G50-NAIVE")
    naive_30 = await animal(client, headers, "G30-NAIVE")
    naive_95 = await animal(client, headers, "G95-NAIVE")
    breeding = await animal(client, headers, "BREEDING-NAIVE")
    resting = await animal(client, headers, "RESTING-DOSED")
    for doe, gestation in ((dosed_60, 60), (naive_50, 50), (naive_95, 95)):
        await service(farm_id, doe, day - timedelta(days=gestation))
    await service(farm_id, naive_30, day - timedelta(days=30), outcome="PENDING", buck_id=buck)
    await seed_dose(farm_id, dosed_60, "PPR", date(2024, 3, 1))
    await seed_dose(farm_id, resting, "PPR", date(2024, 3, 1))
    await set_bucket(breeding, "BREEDING")
    await set_bucket(resting, "RESTING")
    task_id = await herd_round(
        farm_id,
        title_key="ppr_vaccination_round",
        title="PPR vaccination round",
        snapshot_day=day,
        title_args={"due_date": day.isoformat()},
    )
    rows = await deferral_rows(task_id)
    reasons = {animal_id: row.reason for (animal_id, _p), row in rows.items()}
    assert reasons.get(dosed_60) == "PPR_POSSIBLE_PREGNANCY"
    assert reasons.get(naive_30) == "EARLY_PREGNANCY"
    assert reasons.get(naive_95) == "PPR_LATE_PREGNANCY"
    assert reasons.get(breeding) == "PPR_PREGNANCY_DAY_UNKNOWN"
    assert rows[(breeding, "PPR")].give_from is None
    assert naive_50 not in reasons
    assert resting not in reasons
    assert {naive_50, resting} <= set(await round_target_ids(task_id))


async def test_s_goat_pox_round_leaves_out_every_doe_that_may_be_in_kid(
    client: httpx.AsyncClient,
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-GOATPOX-ROUND
    """
    headers, farm_id = await farm(client)
    day = date(2027, 3, 1)
    breeding = await animal(client, headers, "BREEDING")
    resting = await animal(client, headers, "RESTING")
    bought = await animal(client, headers, "BOUGHT", estimated_dob=None)
    doeling = await animal(client, headers, "DOELING", born=date(2026, 7, 1))
    imported = await animal(client, headers, "IMPORTED")
    await set_bucket(breeding, "BREEDING")
    await set_bucket(resting, "RESTING")
    await set_bucket(doeling, "FEMALE_KIDS")
    # Bought (unknown age) 15 November 2026, released to FOUNDATION.
    await set_animal(bought, purchase_date=date(2026, 11, 15))
    task_id = await herd_round(
        farm_id,
        title_key="goat_pox_round",
        title="Goat Pox round ({year})",
        snapshot_day=day,
        title_args={"year": 2027, "due_date": day.isoformat()},
    )
    rows = await deferral_rows(task_id)
    reasons = {animal_id: row.reason for (animal_id, _p), row in rows.items()}
    assert reasons == {
        breeding: "LIVE_VACCINE_POSSIBLE_PREGNANCY",
        bought: "LIVE_VACCINE_POSSIBLE_PREGNANCY",
    }
    # Bought: owed from purchase + 214 (estimated) under the purchase clause.
    assert rows[(bought, "Goat Pox")].give_from == date(2026, 11, 15) + timedelta(days=214)
    assert rows[(bought, "Goat Pox")].give_from_estimated
    assert rows[(breeding, "Goat Pox")].give_from is None
    # The resting doe and the imported doe (no breeding history: outside the
    # register's definition) are asked; the doeling is not possibly pregnant
    # (her pen), and the kids' course gives her first dose.
    assert {resting, imported} <= set(await round_target_ids(task_id))
    assert doeling not in reasons


# ---------------------------------------------------------------------------
# S-DEWORMING-NONE, holds on a round, departures
# ---------------------------------------------------------------------------
async def test_s_deworming_rounds_are_never_deferred(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-DEWORMING-NONE
    """
    headers, farm_id = await farm(client)
    day = date(2027, 6, 1)
    quiet = await animal(client, headers, "QUIET")
    held = await animal(client, headers, "HELD")
    male = await animal(client, headers, "MARKET", sex="M", born=date(2026, 7, 1))
    await service(farm_id, quiet, date(2027, 1, 7), expected=date(2027, 6, 6))
    await place_hold(farm_id, held, date(2027, 5, 30))
    await weigh(farm_id, male, date(2027, 5, 20), 26.0)
    pin_day(monkeypatch, day)
    # A worm check (a DEWORMING herd round) of these goats writes nothing.
    async with get_sessionmaker()() as db:
        worm = Task(
            farm_id=farm_id,
            title=(
                "Worm check (June 2027) — FAMACHA and Five Point Check, every goat from 1 month "
                "(list: 2 months+); one pooled dung sample per pen; deworm only by the rules: "
                "kid pens by the 3rd, all by the 5th"
            ),
            title_key="deworming_round",
            title_args={"month": "June", "year": 2027, "due_date": day.isoformat()},
            due_date=day,
            category="DEWORMING",
            status="PENDING",
            auto_generated=True,
        )
        db.add(worm)
        await db.flush()
        await ensure_round_snapshot(db, worm, snapshot_day=day)
        await db.commit()
        worm_id = worm.id
    assert {quiet, held, male} <= set(await round_target_ids(worm_id))
    assert await deferral_rows(worm_id) == {}
    await sweep(monkeypatch, farm_id, day)
    assert await deferral_rows(worm_id) == {}


async def test_s_hold_lifecycle_the_refresh_defers_a_goat_held_after_the_snapshot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-HOLD-LIFECYCLE, HRDS-S-HOLD-LIFECYCLE-A
    """
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "HELD-LATER")
    other = await animal(client, headers, "PEN-MATE")
    task_id = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title="FMD vaccination round (March {year}) — listed animals only",
        snapshot_day=date(2027, 3, 1),
        title_args={"year": 2027, "month": "March", "due_date": "2027-03-01"},
    )
    assert await deferral_rows(task_id) == {}
    await place_hold(farm_id, goat, date(2027, 3, 3))
    await sweep(monkeypatch, farm_id, date(2027, 3, 3))
    rows = await deferral_rows(task_id)
    assert rows[(goat, "FMD")].reason == "DISEASE_HOLD"
    assert rows[(goat, "FMD")].give_from is None
    assert rows[(goat, "FMD")].detail["disease"] == "PPR"
    # No other goat of the pen is deferred by her hold (pa-06's in-contacts).
    assert (other, "FMD") not in rows
    await clear_hold(farm_id, goat, date(2027, 3, 10))


async def test_s_departure_a_deferred_goat_leaves_no_exclusion_and_the_round_can_close(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-DEPARTURE
    """
    headers, farm_id = await farm(client)
    quiet = await animal(client, headers, "QUIET-DIES")
    await service(farm_id, quiet, date(2026, 10, 10), expected=date(2027, 3, 10))
    task_id = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title="FMD vaccination round (March {year}) — listed animals only",
        snapshot_day=date(2027, 3, 1),
        title_args={"year": 2027, "month": "March", "due_date": "2027-03-01"},
    )
    assert (quiet, "FMD") in await deferral_rows(task_id)
    pin_day(monkeypatch, date(2026, 12, 20))
    died = await client.post(
        f"/api/animals/{quiet}/status",
        json={"new_status": "DEAD", "date": "2026-12-20"},
        headers=headers,
    )
    assert died.status_code == 200, died.text
    async with get_sessionmaker()() as db:
        exclusion = await db.get(HealthRoundExclusion, (task_id, quiet))
    assert exclusion is None


async def test_leave_open_rounds_writes_left_the_herd_for_an_asked_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Approved test matrix scenario.

    matrix: HRDS-S-DEPARTURE
    """
    headers, farm_id = await farm(client)
    goat = await animal(client, headers, "SOLD-ASKED")
    await animal(client, headers, "STAYS")
    task_id = await herd_round(
        farm_id,
        title_key=FMD_KEY,
        title="FMD vaccination round (March {year}) — listed animals only",
        snapshot_day=date(2026, 3, 1),
        title_args={"year": 2026, "month": "March", "due_date": "2026-03-01"},
    )
    pin_day(monkeypatch, date(2026, 3, 5))
    sold = await client.post(
        f"/api/animals/{goat}/status",
        json={"new_status": "DEAD", "date": "2026-03-05"},
        headers=headers,
    )
    assert sold.status_code == 200, sold.text
    async with get_sessionmaker()() as db:
        exclusion = (
            await db.execute(
                select(HealthRoundExclusion).where(
                    HealthRoundExclusion.task_id == task_id, HealthRoundExclusion.animal_id == goat
                )
            )
        ).scalar_one()
    assert exclusion.exclusion_kind == "LEFT_THE_HERD"
