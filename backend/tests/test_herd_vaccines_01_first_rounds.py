"""herd-vaccines-01-cadence: a farm's first PPR and Goat Pox rounds.

The register (Q17, CAL-GOAT-POX) gives a farm with no 15 December round yet
its first PPR and Goat Pox rounds. Read literally ('on the first sweep') one
round would list only the goats recorded before it, so (the plan's R5, R16,
R18, decided by the owner's take-the-recommended-option rule) until the farm
holds its first 15 December round of a programme each vaccination session
(the 1st and 15th; only the 15th in February, June, August and October,
after the worm check's drench) issues one first round of it for the goats no
earlier first round holds (her latest first-round listing, on a round nobody
skipped; a person's 'Not eligible' or 'No dose owed' holds her through a
skip) and no other open round asks, only when one of them is not covered by
the reach rule, and none from 17 November (the 15 December round is within
28 days). Credit, the one deferral rule and the close-at-once rule are every
herd list's.

Matrix: HV-B17 to HV-B20, HV-B25, HV-B35 to HV-B39, HV-B44.
"""

from __future__ import annotations

import runpy
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import Animal, Task, TaskStatus
from app.services.cadence import first_round_session, next_first_round_day
from app.services.health_rounds import add_released_animals_to_open_rounds, list_kind_for_task
from app.services.vaccine_deferrals import ListKind

from . import herd_round_deferrals_helpers as hrd
from . import herd_vaccines_01_helpers as hv
from .dated_repeats_helpers import coverage, deferrals, dose, goat
from .test_cadence import purchase_batch

D = date
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "report_vaccination_gaps.py"
PPR = hv.PPR
GOAT_POX = hv.GOAT_POX


async def _first(farm_id: int, key: str, session: date) -> Task | None:
    found = [
        task
        for task in await hv.rounds(farm_id, key)
        if task.title_args.get("session") == session.isoformat()
    ]
    assert len(found) <= 1, found
    return found[0] if found else None


# ---------------------------------------------------------------------------
# HV-B17: the first session after the goats are recorded, credited by reach
# ---------------------------------------------------------------------------
async def test_the_first_rounds_come_at_the_first_session_and_credit_by_reach(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B17 (R5, R7, I5, I7): first animals 10 March 2027, with PPR on
    20 November 2024 (reaches 17 November 2027: covered) and 16 November
    2024 (does not: listed); nothing on 10 March (no session); one first
    round of each programme on 15 March, due that day, session 2027-03-15,
    its component, the English title; nothing on 16 March; a goat dosed on
    15 March is covered on 15 December."""
    headers, farm_id = await hv.farm(client)
    reaches = await hv.adult(client, headers, "FR-REACH")
    short = await hv.adult(client, headers, "FR-SHORT")
    dosed = await hv.adult(client, headers, "FR-DOSED")
    await hv.stocked(farm_id, D(2027, 3, 10))
    await dose(farm_id, reaches, PPR, D(2024, 11, 20))
    await dose(farm_id, short, PPR, D(2024, 11, 16))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 10))
    assert await hv.rounds(farm_id, hv.PPR_FIRST) == []
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    for key, programme in ((hv.PPR_FIRST, PPR), (hv.GOAT_POX_FIRST, GOAT_POX)):
        (task,) = await hv.rounds(farm_id, key)
        assert task.due_date == D(2027, 3, 15)
        assert task.title_args == {
            "session": "2027-03-15",
            "due_date": "2027-03-15",
            "components": [programme],
        }
        assert task.title == hv.first_title(key, D(2027, 3, 15))
        assert await hv.components_of(task) == [programme]
        assert list_kind_for_task(task) == ListKind.HERD
    (ppr_first,) = await hv.rounds(farm_id, hv.PPR_FIRST)
    assert {animal for animal, component in await coverage(ppr_first) if component == PPR} == {
        reaches
    }
    assert {reaches, short, dosed} <= await hv.listed(ppr_first)
    await dose(farm_id, dosed, PPR, D(2027, 3, 15))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 16))
    assert len(await hv.rounds(farm_id, hv.PPR_FIRST)) == 1
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (december,) = await hv.rounds(farm_id, hv.PPR_KEY)
    covered = {animal for animal, component in await coverage(december) if component == PPR}
    assert dosed in covered
    assert reaches not in covered


# ---------------------------------------------------------------------------
# HV-B35: a herd recorded in parts
# ---------------------------------------------------------------------------
async def test_a_herd_recorded_in_parts_is_listed_as_it_is_recorded_never_twice(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B35 (R5, I5): one goat on 10 March (nothing that day), more on
    12 March (all on the 15 March first round), more on 20 March (only they
    on the 1 April one), one on 5 April after the 1 April rounds closed (only
    she on 15 April); no goat is on two non-skipped first rounds."""
    headers, farm_id = await hv.farm(client)
    first = [await hv.adult(client, headers, "PART-1")]
    await hv.stocked(farm_id, D(2027, 3, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 10))
    assert await hv.rounds(farm_id, hv.PPR_FIRST) == []
    first += [
        await hv.adult(client, headers, f"PART-1{n}", recorded=D(2027, 3, 12)) for n in range(4)
    ]
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    second = [
        await hv.adult(client, headers, f"PART-2{n}", recorded=D(2027, 3, 20)) for n in range(3)
    ]
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 1))
    for key in (hv.PPR_FIRST, hv.GOAT_POX_FIRST):
        march = await _first(farm_id, key, D(2027, 3, 15))
        april = await _first(farm_id, key, D(2027, 4, 1))
        assert march is not None and april is not None
        assert await hv.listed(march) == set(first)
        assert await hv.listed(april) == set(second)
        await hv.set_status(april, TaskStatus.DONE.value)
    last = await hv.adult(client, headers, "PART-3", recorded=D(2027, 4, 5))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 15))
    for key in (hv.PPR_FIRST, hv.GOAT_POX_FIRST):
        later = await _first(farm_id, key, D(2027, 4, 15))
        assert later is not None
        assert await hv.listed(later) == {last}
        seen: list[int] = []
        for task in await hv.rounds(farm_id, key):
            seen.extend(await hv.listed(task))
        assert len(seen) == len(set(seen))


# ---------------------------------------------------------------------------
# HV-B36, HV-B37: the session rule
# ---------------------------------------------------------------------------
def test_the_session_rule_is_the_owed_doses_rule() -> None:
    """HV-B36, HV-B37 (R16, I17): the 1st and 15th only; the 15th only in a
    worm-check month; never while the 15 December round is 28 days away or
    less; next_first_round_day finds the next one, or None in the band."""
    assert first_round_session(D(2027, 3, 15), PPR)
    assert first_round_session(D(2027, 3, 1), GOAT_POX)
    assert not first_round_session(D(2027, 3, 10), PPR)
    for month in (2, 6, 8, 10):
        assert not first_round_session(D(2027, month, 1), PPR)
        assert first_round_session(D(2027, month, 15), GOAT_POX)
    assert first_round_session(D(2027, 11, 15), PPR)
    assert not first_round_session(D(2027, 12, 1), PPR)
    assert not first_round_session(D(2027, 12, 15), PPR)
    assert next_first_round_day(D(2027, 1, 16), PPR) == D(2027, 2, 15)
    assert next_first_round_day(D(2027, 6, 2), PPR) == D(2027, 6, 15)
    assert next_first_round_day(D(2027, 11, 16), PPR) is None
    assert next_first_round_day(D(2027, 12, 16), PPR) == D(2028, 1, 1)


@pytest.mark.parametrize(
    ("recorded", "no_round", "round_day"),
    [
        (D(2027, 6, 2), (D(2027, 6, 2),), D(2027, 6, 15)),
        (D(2027, 1, 16), (D(2027, 2, 1),), D(2027, 2, 15)),
        (D(2027, 9, 20), (D(2027, 10, 1),), D(2027, 10, 15)),
    ],
)
async def test_in_a_worm_check_month_the_first_rounds_wait_for_the_15th(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    recorded: date,
    no_round: tuple[date, ...],
    round_day: date,
) -> None:
    """HV-B36 (R16): the worm check's drench by the 5th comes first."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "WM-1")
    await hv.stocked(farm_id, recorded)
    for day in no_round:
        await hrd.sweep(monkeypatch, farm_id, day)
        assert await hv.rounds(farm_id, hv.PPR_FIRST) == []
        assert await hv.rounds(farm_id, hv.GOAT_POX_FIRST) == []
    await hrd.sweep(monkeypatch, farm_id, round_day)
    for key in (hv.PPR_FIRST, hv.GOAT_POX_FIRST):
        assert [task.due_date for task in await hv.rounds(farm_id, key)] == [round_day]


async def test_from_17_november_the_15_december_round_takes_the_goats(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B37 (R5, R7, R16): a first round on 15 November 2027 and a goat
    recorded on the 20th: no first round on 1 December; on 15 December the
    series round lists the new goat and credits the doses given on the
    15 November first round."""
    headers, farm_id = await hv.farm(client)
    early = await hv.adult(client, headers, "BAND-1")
    await hv.stocked(farm_id, D(2027, 11, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 11, 15))
    assert await _first(farm_id, hv.PPR_FIRST, D(2027, 11, 15)) is not None
    await dose(farm_id, early, PPR, D(2027, 11, 15))
    late = await hv.adult(client, headers, "BAND-2", recorded=D(2027, 11, 20))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 1))
    assert len(await hv.rounds(farm_id, hv.PPR_FIRST)) == 1
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (december,) = await hv.rounds(farm_id, hv.PPR_KEY)
    assert {early, late} <= await hv.listed(december)
    covered = {animal for animal, component in await coverage(december) if component == PPR}
    assert early in covered and late not in covered


# ---------------------------------------------------------------------------
# HV-B18: farms that get no first round, or their own
# ---------------------------------------------------------------------------
async def test_a_farm_holding_a_series_row_of_one_programme_gets_only_the_others_first_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B18 F3: a goat_pox_round row of any year stops goat_pox_first_round
    only; PPR's first round comes as normal."""
    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "F3-1")
    await hv.stocked(farm_id, D(2027, 3, 10))
    await hv.seed_series_row(farm_id, GOAT_POX, D(2025, 12, 15))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    assert await hv.rounds(farm_id, hv.GOAT_POX_FIRST) == []
    assert len(await hv.rounds(farm_id, hv.PPR_FIRST)) == 1


async def test_no_first_round_while_every_goat_is_a_young_kid_or_covered(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B18 F4, F5 (I8): only kids under 4 months, or only goats the reach
    rule covers: no first round (the probe finds nobody uncovered)."""
    headers, farm_id = await hv.farm(client)
    await goat(client, headers, "F4-KID", sex="F", born=D(2027, 1, 20))
    covered = await hv.adult(client, headers, "F5-COV")
    await hv.stocked(farm_id, D(2027, 3, 10))
    for programme in (PPR, GOAT_POX):
        await dose(farm_id, covered, programme, D(2026, 6, 1))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    assert await hv.rounds(farm_id, hv.PPR_FIRST) == []
    assert await hv.rounds(farm_id, hv.GOAT_POX_FIRST) == []


async def test_another_farms_first_rounds_do_not_stand_for_this_farms(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B18 F6 (I5): each farm gets its own first rounds; one farm's series
    row stops nobody else's."""
    headers_a, farm_a = await hv.farm(client, email="farm-a@farm.in")
    await hv.adult(client, headers_a, "FA-1")
    await hv.stocked(farm_a, D(2027, 3, 10))
    await hv.seed_series_row(farm_a, PPR, D(2026, 12, 15))
    headers_b, farm_b = await hv.farm(client, email="farm-b@farm.in")
    await hv.adult(client, headers_b, "FB-1")
    await hv.stocked(farm_b, D(2027, 3, 10))
    await hrd.sweep(monkeypatch, farm_a, D(2027, 3, 15))
    await hrd.sweep(monkeypatch, farm_b, D(2027, 3, 15))
    assert await hv.rounds(farm_a, hv.PPR_FIRST) == []
    assert len(await hv.rounds(farm_a, hv.GOAT_POX_FIRST)) == 1
    assert len(await hv.rounds(farm_b, hv.PPR_FIRST)) == 1
    assert len(await hv.rounds(farm_b, hv.GOAT_POX_FIRST)) == 1


# ---------------------------------------------------------------------------
# HV-B19: quarantine stock, released stock
# ---------------------------------------------------------------------------
async def test_quarantine_stock_gets_no_first_round_and_a_release_joins_an_open_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B19 (R5, I8): while the farm's only stock is a batch in quarantine
    no first round comes; once a goat outside quarantine is recorded, the
    15 March first rounds list her; a released batch joins the open ones
    (credited by its doses, by the reach rule)."""
    headers, farm_id = await hv.farm(client)
    hrd.pin_routes(monkeypatch, D(2027, 2, 1))
    batch_id = await purchase_batch(client, headers, D(2027, 2, 1), count=2, sex="M")
    await hv.stocked(farm_id, D(2027, 2, 1))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 1))
    assert await hv.rounds(farm_id, hv.PPR_FIRST) == []
    assert await hv.rounds(farm_id, hv.GOAT_POX_FIRST) == []
    herd = await hv.adult(client, headers, "QF-HERD", recorded=D(2027, 3, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    (ppr_first,) = await hv.rounds(farm_id, hv.PPR_FIRST)
    assert await hv.listed(ppr_first) == {herd}
    async with get_sessionmaker()() as db:
        arrivals = list(
            (
                await db.execute(select(Animal.id).where(Animal.purchase_batch_id == batch_id))
            ).scalars()
        )
    for arrival in arrivals:
        await dose(farm_id, arrival, PPR, D(2027, 2, 11))
        await hrd.set_bucket(arrival, "MALE_KIDS", moved_on=D(2027, 3, 18))
    async with get_sessionmaker()() as db:
        await add_released_animals_to_open_rounds(
            db, farm_id, batch_id, arrivals, D(2027, 3, 18), None
        )
        await db.commit()
    assert set(arrivals) <= await hv.listed(ppr_first)
    covered = {animal for animal, component in await coverage(ppr_first) if component == PPR}
    assert set(arrivals) <= covered


# ---------------------------------------------------------------------------
# HV-B20, HV-B44: the one deferral rule on a first round
# ---------------------------------------------------------------------------
async def test_the_one_deferral_rule_judges_every_first_round_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B20 (R8, I9): a doe in the BREEDING pen with no PPR dose and no
    recorded service gets no goat pox (LIVE_VACCINE_POSSIBLE_PREGNANCY) and
    no PPR (PPR_PREGNANCY_DAY_UNKNOWN); a goat marked not fit (FAMACHA 4-5)
    on 12 March is FITNESS-deferred on both; each is owed, never credited."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "DF-DOE")
    unfit = await hv.adult(client, headers, "DF-UNFIT")
    await hv.adult(client, headers, "DF-OK")
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hrd.set_bucket(doe, "BREEDING", moved_on=D(2027, 2, 1))
    await hrd.mark(farm_id, unfit, D(2027, 3, 12), ["FAMACHA_4_5"])
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    (ppr_first,) = await hv.rounds(farm_id, hv.PPR_FIRST)
    (pox_first,) = await hv.rounds(farm_id, hv.GOAT_POX_FIRST)
    ppr_rows = await deferrals(ppr_first)
    pox_rows = await deferrals(pox_first)
    assert pox_rows[(doe, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    assert ppr_rows[(doe, PPR)].reason == "PPR_PREGNANCY_DAY_UNKNOWN"
    assert ppr_rows[(unfit, PPR)].reason == "FITNESS"
    assert pox_rows[(unfit, GOAT_POX)].reason == "FITNESS"
    for task in (ppr_first, pox_first):
        assert not {doe, unfit} & {animal for animal, _c in await coverage(task)}


async def test_a_foundation_doe_with_no_service_is_listed_and_an_estimated_service_defers_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B44 (R5, R8; RF-6): a FOUNDATION doe entered with no service, scan
    or kidding is not 'possibly pregnant' under the register's definition, so
    the first goat pox round lists her undeferred; with an estimated service
    recorded first she is deferred LIVE_VACCINE_POSSIBLE_PREGNANCY."""
    headers, farm_id = await hv.farm(client)
    plain = await hv.adult(client, headers, "FD-PLAIN")
    served = await hv.adult(client, headers, "FD-SERVED")
    await hv.stocked(farm_id, D(2027, 1, 10))
    await hrd.service(farm_id, served, D(2027, 2, 20))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    (pox_first,) = await hv.rounds(farm_id, hv.GOAT_POX_FIRST)
    rows = await deferrals(pox_first)
    assert plain in await hv.listed(pox_first) and (plain, GOAT_POX) not in rows
    assert rows[(served, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"


# ---------------------------------------------------------------------------
# HV-B38: June to September
# ---------------------------------------------------------------------------
async def test_a_juvenile_only_goat_is_held_from_june_to_september_and_asked_in_october(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B38 (R17, I16): on a 15 July 2028 first round a 9-month doeling
    whose only PPR and Goat Pox doses came at 4 months is held by the one
    deferral rule (JUVENILE_SECOND_DOSE_SEASON, owed from 10 October: no dose
    in June to September), while a never-vaccinated adult is listed and
    asked; the owed round of 15 October lists the doeling."""
    headers, farm_id = await hv.farm(client)
    doeling = await goat(client, headers, "JV-DOE", sex="F", born=D(2027, 10, 15))
    adult = await hv.adult(client, headers, "JV-ADULT")
    await hv.stocked(farm_id, D(2028, 1, 10))
    for programme in (PPR, GOAT_POX):
        await dose(farm_id, doeling, programme, D(2028, 2, 15))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2028, 7, 15))
    for key, programme in ((hv.PPR_FIRST, PPR), (hv.GOAT_POX_FIRST, GOAT_POX)):
        task = await _first(farm_id, key, D(2028, 7, 15))
        assert task is not None
        rows = await deferrals(task)
        held = rows[(doeling, programme)]
        assert held.reason == "JUVENILE_SECOND_DOSE_SEASON"
        assert held.give_from == D(2028, 10, 10)
        assert adult in await hv.listed(task) and (adult, programme) not in rows
    await hrd.sweep(monkeypatch, farm_id, D(2028, 10, 15))
    assert doeling in await hrd.listed_for(farm_id, D(2028, 10, 15), PPR)
    assert doeling in await hrd.listed_for(farm_id, D(2028, 10, 15), GOAT_POX)


# ---------------------------------------------------------------------------
# HV-B39: skipping
# ---------------------------------------------------------------------------
async def test_a_skipped_first_round_is_put_off_to_the_next_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B39 (R18): the 15 March first rounds SKIPPED by the owner: the
    1 April first rounds list their goats again; a 1 April round left open
    keeps its deferred doe's rows."""
    headers, farm_id = await hv.farm(client)
    goats = [await hv.adult(client, headers, f"SKP-{n}") for n in range(2)]
    doe = await hv.adult(client, headers, "SKP-DOE")
    await hv.stocked(farm_id, D(2027, 3, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    for key in (hv.PPR_FIRST, hv.GOAT_POX_FIRST):
        march = await _first(farm_id, key, D(2027, 3, 15))
        assert march is not None
        await hv.skip(march)
    await hrd.set_bucket(doe, "BREEDING", moved_on=D(2027, 3, 20))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await _first(farm_id, hv.GOAT_POX_FIRST, D(2027, 4, 1))
    assert april is not None
    assert set(goats) | {doe} <= await hv.listed(april)
    assert (await deferrals(april))[(doe, GOAT_POX)].reason == "LIVE_VACCINE_POSSIBLE_PREGNANCY"
    april_ppr = await _first(farm_id, hv.PPR_FIRST, D(2027, 4, 1))
    assert april_ppr is not None and set(goats) <= await hv.listed(april_ppr)


# ---------------------------------------------------------------------------
# HV-B25: the go-live gap report names the first rounds
# ---------------------------------------------------------------------------
async def test_the_gap_report_names_the_next_first_round_or_the_15_december_round(
    client: httpx.AsyncClient,
) -> None:
    """HV-B25 (R4, R5, R16): a new farm on 10 March 2027 waits for the
    15 March first rounds; on 2 February for the 15th; on 20 November for
    the 15 December series rounds; with series rows, on 10 December for
    15 December; ET's next round is 1 May, the May ET round."""
    script = runpy.run_path(str(SCRIPT), run_name="report_vaccination_gaps_hv01")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "_PPR_TITLE_TEMPLATE" not in source and "_ppr_occurrence" not in source

    headers, farm_id = await hv.farm(client)
    await hv.adult(client, headers, "GR-1")
    wanted = (PPR, GOAT_POX, hv.ET)

    async def nexts(day: date) -> dict[str, tuple[date, str]]:
        async with get_sessionmaker()() as db:
            found = await script["next_herd_rounds"](db, farm_id, day, wanted)
        return {name: (entry.on, entry.title_key) for name, entry in found.items()}

    assert (await nexts(D(2027, 3, 10)))[PPR] == (D(2027, 3, 15), hv.PPR_FIRST)
    assert (await nexts(D(2027, 3, 10)))[GOAT_POX] == (D(2027, 3, 15), hv.GOAT_POX_FIRST)
    assert (await nexts(D(2027, 2, 2)))[PPR] == (D(2027, 2, 15), hv.PPR_FIRST)
    assert (await nexts(D(2027, 11, 20)))[PPR] == (D(2027, 12, 15), hv.PPR_KEY)
    assert (await nexts(D(2027, 3, 10)))[hv.ET] == (D(2027, 5, 1), hv.ET_KEY)
    await hv.seed_series_row(farm_id, PPR, D(2026, 12, 15))
    await hv.seed_series_row(farm_id, GOAT_POX, D(2026, 12, 15))
    assert (await nexts(D(2027, 3, 10)))[PPR] == (D(2027, 12, 15), hv.PPR_KEY)
    assert (await nexts(D(2027, 12, 10)))[GOAT_POX] == (D(2027, 12, 15), hv.GOAT_POX_KEY)


async def test_the_gap_report_names_the_15_december_round_for_a_goat_a_first_round_lists(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-B25 per goat: no later first round lists a goat an earlier one
    (not skipped) lists, so a goat the vet excluded from the 15 March first
    PPR round has the 15 December round as its next herd round, while a
    goat recorded after it has the 1 April first round; the 1 April sweep
    bears both lines out."""
    script = runpy.run_path(str(SCRIPT), run_name="report_vaccination_gaps_hv01_goat")
    headers, farm_id = await hv.farm(client)
    held = await hv.adult(client, headers, "GR-HELD")
    on_round = await hv.adult(client, headers, "GR-ON")
    await hv.stocked(farm_id, D(2027, 3, 10))
    await hrd.sweep(monkeypatch, farm_id, D(2027, 3, 15))
    march = await _first(farm_id, hv.PPR_FIRST, D(2027, 3, 15))
    assert march is not None and {held, on_round} <= await hv.listed(march)
    excluded = await hrd.exclude(client, headers, march.id, [held], "Sick on the day, vet to see")
    assert excluded.status_code == 200, excluded.text
    late = await hv.adult(client, headers, "GR-LATE", recorded=D(2027, 3, 20))

    (gaps,) = await script["report"](
        get_sessionmaker(), farm_ids=[farm_id], as_of=D(2027, 3, 20), emit=lambda _line: None
    )
    nexts = {
        item.animal_id: (item.next_round.on, item.next_round.title_key)
        for item in gaps.missed
        if item.programme == PPR and item.next_round is not None
    }
    assert nexts == {held: (D(2027, 12, 15), hv.PPR_KEY), late: (D(2027, 4, 1), hv.PPR_FIRST)}

    await hrd.sweep(monkeypatch, farm_id, D(2027, 4, 1))
    april = await _first(farm_id, hv.PPR_FIRST, D(2027, 4, 1))
    assert april is not None
    assert await hv.listed(april) == {late}
