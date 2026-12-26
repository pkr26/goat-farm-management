"""dated-repeats-and-young-stock-guards: the Bakrid guard, the quiet period
and the statement budget on the kids' rounds.

The kids' and booster and repeat rounds are vaccine lists of the one deferral
rule (herd-round-deferrals-and-spacing, services/vaccine_deferrals): its
BAKRID_FMD and BAKRID_VACCINE rows keep the Qurbani lot (12-24 months on
Bakrid, male kids' pen, not kept as a sire) from FMD from Bakrid - 60 and from
every other vaccine from Bakrid - 28 through Bakrid + 6, judged on the round's
snapshot and again on every sweep's day (the dose-day guard,
refresh_round_deferrals), with the held dose owed on the catch-up day; a record
for a held goat is refused (VACCINE_DEFERRED) unless the crew names her. An
FMD hold never drops the round's PPR and goat pox (a row per vaccine). The
quiet period of an open pregnancy with no kidding recorded ends at EKD + 18
(plan REQ-10, R27). The dated-repeat inputs are read in a fixed number of
statements whatever the herd's size (REQ-24).
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import event

from app.db import get_sessionmaker
from app.models import DeferralReason, HealthRound, Task
from app.services.health import load_dated_repeat_inputs
from app.services.health_rounds import round_cohort_for_task
from app.services.young_stock import KIDDING_LATEST_AFTER_EKD_DAYS, course_credited_dose_ids

from . import herd_round_deferrals_helpers as hrd
from .dated_repeats_helpers import (
    BOOSTER,
    ET,
    FIRST_DOSE,
    FOUR_MONTH,
    close,
    deferrals,
    dose,
    farm,
    goat,
    sweep,
    targets,
    young_round,
    young_stock_only,
)
from .test_cadence import herd_rounds

D = date
FMD = "FMD"


async def deferral_check(
    client: httpx.AsyncClient, headers: dict[str, str], animal_id: int, on: date, programme: str
) -> list[str]:
    """The one-animal pre-save check's reasons for a ``programme`` dose."""
    response = await client.post(
        "/api/health/events/vaccine-deferral-check",
        json={
            "animal_id": animal_id,
            "date": on.isoformat(),
            "type": "VACCINE",
            "schedule_template_name": programme,
            "disease_target": programme,
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert body["applies"] is True, body
    return [str(row["reason"]) for row in body["deferrals"]]


# ---------------------------------------------------------------------------
# T10 (b), T44: the FMD hold on a kids' booster round, from its first day
# ---------------------------------------------------------------------------
async def test_a_lot_males_fmd_booster_is_held_from_bakrid_minus_60(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bakrid 17 May 2027 (FMD hold from 18 March, catch-up 24 May). A lot
    male (DOB 1 Mar 2026) whose lone FMD dose of 5 Feb asks its booster on
    5 March is listed by the 1 March FMD booster and repeat round and not
    held that day. On the 18 March sweep the guard holds his FMD there (owed
    on 24 May), and a record of FMD for him on 20 March is refused unless the
    crew names him. A control male of 30 months is never held."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await goat(client, headers, "LOT-F", sex="M", born=D(2026, 3, 1))
    old = await goat(client, headers, "OLD-F", sex="M", born=D(2024, 11, 1))
    for animal_id in (lot, old):
        await dose(farm_id, animal_id, FMD, D(2027, 2, 5))
    await sweep(monkeypatch, farm_id, D(2027, 3, 1))
    march = await young_round(farm_id, BOOSTER, [FMD], D(2027, 3, 1))
    assert {lot, old} <= await targets(march)
    assert march is not None and not await deferrals(march)
    await sweep(monkeypatch, farm_id, D(2027, 3, 18))
    rows = await deferrals(march)
    assert set(rows) == {(lot, FMD)}
    assert rows[(lot, FMD)].reason == DeferralReason.BAKRID_FMD.value
    assert rows[(lot, FMD)].give_from == D(2027, 5, 24)
    hrd.pin_routes(monkeypatch, D(2027, 3, 20))
    assert await deferral_check(client, headers, lot, D(2027, 3, 20), FMD) == [
        DeferralReason.BAKRID_FMD.value
    ]
    assert await deferral_check(client, headers, old, D(2027, 3, 20), FMD) == []
    refused = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": lot,
            "type": "VACCINE",
            "disease_target": FMD,
            "schedule_template_name": FMD,
            "date": "2027-03-20",
        },
        headers=headers,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["reason"] == "VACCINE_DEFERRED"


# ---------------------------------------------------------------------------
# T11: the FMD hold never drops the kids' PPR and goat pox (REQ-13)
# ---------------------------------------------------------------------------
async def test_the_fmd_hold_keeps_the_4_month_rounds_ppr_and_goat_pox(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T11. A lot male (DOB 10 Apr 2026: 13 months on Bakrid 2027) with no
    FMD, PPR or goat pox is listed by the 1 March 2027 4-month round for all
    three. From 18 March the guard holds his FMD only: the round still asks
    his PPR and goat pox (a deferral is per vaccine). From 19 April (the
    28-day hold) PPR and goat pox are held too, each owed on 24 May."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await goat(client, headers, "LOT-4M", sex="M", born=D(2026, 4, 10))
    await sweep(monkeypatch, farm_id, D(2027, 3, 1))
    march = await young_round(farm_id, FIRST_DOSE, FOUR_MONTH, D(2027, 3, 1))
    assert lot in await targets(march)
    await sweep(monkeypatch, farm_id, D(2027, 3, 18))
    rows = await deferrals(march)  # type: ignore[arg-type]
    assert {key: row.reason for key, row in rows.items()} == {
        (lot, FMD): DeferralReason.BAKRID_FMD.value
    }
    await sweep(monkeypatch, farm_id, D(2027, 4, 19))
    rows = await deferrals(march)  # type: ignore[arg-type]
    assert {key: (row.reason, row.give_from) for key, row in rows.items()} == {
        (lot, FMD): (DeferralReason.BAKRID_FMD.value, D(2027, 5, 24)),
        (lot, "PPR"): (DeferralReason.BAKRID_VACCINE.value, D(2027, 5, 24)),
        (lot, "Goat Pox"): (DeferralReason.BAKRID_VACCINE.value, D(2027, 5, 24)),
    }


# ---------------------------------------------------------------------------
# T44 (2027 ET): the pulled-forward ET round is guarded from 19 April
# ---------------------------------------------------------------------------
async def test_the_april_et_round_holds_an_undosed_lot_male_from_the_28_day_hold(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T44. The 1 April 2027 ET booster and repeat round pulls forward a lot
    male's ET due in May (his stamped date 1 May). Still undosed on the
    19 April sweep (Bakrid - 28), he is held on that round (BAKRID_VACCINE,
    owed on 24 May) and a record for him is refused unless he is named."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await goat(client, headers, "LOT-ET", sex="M", born=D(2026, 3, 1))
    await dose(farm_id, lot, ET, D(2026, 6, 1))
    await dose(farm_id, lot, ET, D(2026, 9, 1))
    await dose(
        farm_id,
        lot,
        ET,
        D(2027, 1, 10),
        next_due=D(2027, 5, 1),
        authority="Farm protocol: finisher ET",
    )
    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await young_round(farm_id, BOOSTER, [ET], D(2027, 4, 1))
    assert april is not None and lot in await targets(april)
    assert not await deferrals(april)
    await sweep(monkeypatch, farm_id, D(2027, 4, 19))
    rows = await deferrals(april)
    assert {key: (row.reason, row.give_from) for key, row in rows.items()} == {
        (lot, ET): (DeferralReason.BAKRID_VACCINE.value, D(2027, 5, 24))
    }
    hrd.pin_routes(monkeypatch, D(2027, 4, 22))
    assert await deferral_check(client, headers, lot, D(2027, 4, 22), ET) == [
        DeferralReason.BAKRID_VACCINE.value
    ]


# ---------------------------------------------------------------------------
# T45 (REQ-10, R27): an unrecorded kidding keeps her quiet through EKD + 18
# ---------------------------------------------------------------------------
async def test_an_open_pregnancy_with_no_kidding_recorded_is_quiet_through_ekd_plus_18(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T45. A doe served on 10 Jan 2027 and scanned pregnant (EKD 9 June),
    with a vet's ET repeat date in June and no kidding or loss recorded: the
    1 June ET booster and repeat round lists her and the quiet period leaves
    her out (owed on 23 June, kidding + 14 at her expected date). Her quiet
    period ends at EKD + 18 (27 June: her latest planned kidding, EKD + 5,
    plus 13): an ET dose is held on 27 June and not on 28 June (before this
    fix she stayed quiet to service + 213, 11 August)."""
    assert KIDDING_LATEST_AFTER_EKD_DAYS == 5
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    buck = await goat(client, headers, "BUCK", sex="M", born=D(2024, 1, 1), bucket="BREEDING")
    doe = await goat(client, headers, "DOE-Q", sex="F", born=D(2025, 1, 1), bucket="FOUNDATION")
    await dose(farm_id, doe, ET, D(2026, 10, 1))
    await dose(farm_id, doe, ET, D(2026, 11, 1), next_due=D(2027, 6, 5))
    await hrd.confirmed_pregnancy(farm_id, doe, buck, D(2027, 1, 10), D(2027, 6, 9))
    await sweep(monkeypatch, farm_id, D(2027, 6, 1))
    june = await young_round(farm_id, BOOSTER, [ET], D(2027, 6, 1))
    assert june is not None and doe in await targets(june)
    rows = await deferrals(june)
    assert rows[(doe, ET)].reason == DeferralReason.QUIET_PERIOD.value
    assert rows[(doe, ET)].give_from == D(2027, 6, 23)
    hrd.pin_routes(monkeypatch, D(2027, 6, 28))
    assert await deferral_check(client, headers, doe, D(2027, 6, 27), ET) == [
        DeferralReason.QUIET_PERIOD.value
    ]
    assert DeferralReason.QUIET_PERIOD.value not in await deferral_check(
        client, headers, doe, D(2027, 6, 28), ET
    )


# ---------------------------------------------------------------------------
# T49 (REQ-24): the dated-repeat inputs cost a fixed number of statements
# ---------------------------------------------------------------------------
async def _statements(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        connection = await db.connection()
        engine = connection.sync_engine
        seen: list[str] = []

        def count(*_args: object, **_kwargs: object) -> None:
            seen.append("statement")

        event.listen(engine, "before_cursor_execute", count)
        try:
            inputs = await load_dated_repeat_inputs(db, farm_id)
            inputs.repeats(ET, D(2027, 6, 1))
            inputs.repeats("FMD", D(2027, 6, 1))
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(seen)


async def test_the_dated_repeat_inputs_are_read_in_the_same_statements_for_any_herd(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T49. The farm's dated-repeat inputs (evidence, dam protection, the
    protocol facts) for 6 animals and for 18 of the same mix are read in the
    same number of statements (no statement per animal)."""
    young_stock_only(monkeypatch)

    async def herd(client: httpx.AsyncClient, size: int, email: str) -> int:
        from .conftest import owner_with_farm

        headers = await owner_with_farm(client, email=email, farm_name=email)
        farm_id = int(headers["X-Farm-Id"])
        for index in range(size):
            sex = "M" if index % 2 else "F"
            animal_id = await goat(
                client, headers, f"H{index}", sex=sex, born=D(2026, 7, 1 + index % 20)
            )
            await dose(farm_id, animal_id, ET, D(2026, 9, 1))
            await dose(farm_id, animal_id, ET, D(2026, 10, 1))
            await dose(farm_id, animal_id, FMD, D(2026, 11, 1))
        return farm_id

    small = await herd(client, 6, "small@farm.in")
    large = await herd(client, 18, "large@farm.in")
    assert await _statements(small) == await _statements(large)


# ---------------------------------------------------------------------------
# T41 (REQ-12): an ET repeat on the herd FMD round's day holds her FMD
# ---------------------------------------------------------------------------
async def test_a_growers_et_repeat_on_the_herd_fmd_round_day_holds_her_fmd(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T41. A young female in FOUNDATION whose ET course was 10 Apr and
    1 May 2027 (stamped grower, 1 Sep: 4 months on) and whose FMD is due at
    the 1 Sep 2027 herd FMD round. The sweep issues the herd round before the
    kids' rounds; the September ET booster and repeat round lists her, and
    the sweep's refresh then leaves her out of the herd round's FMD (FMD
    waits 7 days after an ET dose listed for her, register CAL-FMD (3)), its
    dose owed after her ET, so FMD and ET are never asked of her in one
    handling."""
    hrd.no_other_herd_rounds(
        monkeypatch, keep={"_ensure_calendar_rounds", "_ensure_young_stock_rounds"}
    )
    headers, farm_id = await farm(client)
    doe = await goat(client, headers, "GRO-FMD", sex="F", born=D(2025, 1, 1), bucket="FOUNDATION")
    await dose(farm_id, doe, FMD, D(2026, 2, 1))
    await dose(farm_id, doe, FMD, D(2026, 3, 1))
    await dose(farm_id, doe, ET, D(2027, 4, 10))
    await dose(
        farm_id,
        doe,
        ET,
        D(2027, 5, 1),
        next_due=D(2027, 9, 1),
        authority="Farm protocol: grower ET",
    )
    # The earlier herd rounds a sweep backfills (March FMD, May ET + HS),
    # closed as a farm that worked them would have them.
    await sweep(monkeypatch, farm_id, D(2027, 8, 1))
    for key in ("fmd_vaccination_round", "et_hs_premonsoon_round"):
        for task in await herd_rounds(farm_id, key):
            await close(task)
    await sweep(monkeypatch, farm_id, D(2027, 9, 1))
    (herd_fmd,) = [
        task
        for task in await herd_rounds(farm_id, "fmd_vaccination_round")
        if task.title_args.get("month") == "September" and task.title_args.get("year") == 2027
    ]
    et_round = await young_round(farm_id, BOOSTER, [ET], D(2027, 9, 1))
    assert et_round is not None and doe in await targets(et_round)
    assert doe in await targets(herd_fmd)
    rows = await deferrals(herd_fmd)
    assert rows[(doe, FMD)].reason == DeferralReason.FMD_CLOSTRIDIAL_SPACING.value
    owed = rows[(doe, FMD)].give_from
    assert owed is not None and owed >= D(2027, 9, 8)


# ---------------------------------------------------------------------------
# Plan D (REQ-05, REQ-07): a pulled-forward repeat is owed only for the lot
# ---------------------------------------------------------------------------
async def test_only_a_lot_males_pulled_forward_repeat_is_owed_at_the_snapshot(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bakrid 17 May 2027: April's ET booster and repeat round pulls forward
    the lot's ET due up to the hold. Two meat males with the same course
    (latest dose 10 Jan 2027, stamped 1 May): the lot male (14 months on
    Bakrid) is listed and his dose is owed, so the round's credit rule does
    not count it; a male of 30 months (no lot) is not pulled forward, so the
    same rule credits his dose (May's round asks his 1 May date): an animal
    added to April's round by hand is never dosed a month early."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await goat(client, headers, "LOT-OWE", sex="M", born=D(2026, 3, 1))
    old = await goat(client, headers, "OLD-OWE", sex="M", born=D(2024, 11, 1))
    latest: dict[int, int] = {}
    for animal_id in (lot, old):
        await dose(farm_id, animal_id, ET, D(2026, 6, 1))
        await dose(farm_id, animal_id, ET, D(2026, 9, 1))
        latest[animal_id] = await dose(
            farm_id,
            animal_id,
            ET,
            D(2027, 1, 10),
            next_due=D(2027, 5, 1),
            authority="Farm protocol: finisher ET",
        )
    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await young_round(farm_id, BOOSTER, [ET], D(2027, 4, 1))
    assert april is not None and await targets(april) == {lot}
    async with get_sessionmaker()() as db:
        round_ = await db.get(HealthRound, april.id)
        task = await db.get(Task, april.id)
        assert round_ is not None and task is not None
        cohort = await round_cohort_for_task(db, task)
        assert cohort.young_stock is not None
        credited = await course_credited_dose_ids(
            db,
            round_,
            cohort.young_stock.step,
            ET,
            D(2027, 4, 1),
            category="VACCINE",
            event_ids=sorted(latest.values()),
            anchor=cohort.young_stock.anchor,
        )
    assert credited == {latest[old]}
