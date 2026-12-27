"""herd-vaccines-01-cadence, verification round 1: skipping a farm's first PPR
or goat pox round never undoes a person's decision about one goat.

A person's skip acts on a whole list: it puts off what the list still asked,
so the next 1st or 15th session's first round lists its goats again (R18,
I21). A person's 'Not eligible' or 'No dose owed' is a fact about one goat,
and so is the newest list that took her in: both outlive any list's status.
The first rounds hold a goat (health_rounds.first_round_hold_clause, I19)
when her latest first-round listing of the programme (by added_at, then task
id) is on a round nobody skipped, or when a person's decision about her dose
still stands: a waiver of hers on a herd vaccine list declaring the vaccine,
with no coverage of it there, after which no such list took her in (the owed
rule's waiver, _waiver_conditions, I22). The owner's add by hand is the newer
word (I24): the round she is added to then holds her, or puts her off when it
is skipped. A list that takes her in after a decision asks again (RI12, I25):
the 15 December round, a round the farm declares, the owner's add by hand, a
kids' round; a farm's first round never does. The gap report reads the same
rule (_on_first_round, I20).

Matrix ids: HV-R1-02 to HV-R1-13 and HV-R1-17 to HV-R1-33. HV-R1-01 is the
independent tester's test, left in its own file
(test_herd_vaccines_01_cadence_independent.py); HV-R1-14 and HV-R1-15 are in
test_herd_vaccines_01_docs.py (with test_mutation_domains.py), HV-R1-16 is
test_round_asks_census.py.

Every skip here is a person's, through POST /api/tasks/{id}/skip (I23),
except HV-R1-11, which checks that the shared helper's skip is a person's
too. The reasons follow the register: a goat pox decision for a lasting
contraindication (a severe reaction to her last dose), 'No dose owed' for a
goat leaving the farm, and a doe that may be in kid modelled only through a
recorded pregnancy (CAL-GOAT-POX, Q17, Q2).

Every business date is pinned (herd_round_deferrals_helpers.pin_day /
pin_routes). SQLAlchemy warnings are errors here. The gap report's
pre-existing cartesian-product warning (first_doses_due) is ignored only
around the report call (_report_next): a test's own filterwarnings mark
cannot override this module's under pytest 9, whose module mark is applied
last and so matches first.
"""

from __future__ import annotations

import contextlib
import inspect
import itertools
import runpy
import warnings
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import SAWarning

from app.db import get_sessionmaker
from app.models import (
    Animal,
    Farm,
    HealthRoundCoverage,
    HealthRoundExclusion,
    Task,
    TaskCategory,
    TaskStatus,
)
from app.services import health_rounds
from app.services.health_rounds import _owed_sources, owed_doses

from . import herd_round_deferrals_helpers as hrd
from . import herd_vaccines_01_helpers as hv
from .dated_repeats_helpers import FIRST_DOSE, close, coverage, credit, deferrals, dose
from .test_breeding_unrecorded_service import recorded
from .test_tasks_extended import worker_headers
from .type_helpers import Headers, json_int

pytestmark = pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")

D = date
PPR = hv.PPR
GOAT_POX = hv.GOAT_POX
FIRST: dict[str, str] = {PPR: hv.PPR_FIRST, GOAT_POX: hv.GOAT_POX_FIRST}
SERIES: dict[str, str] = {PPR: hv.PPR_KEY, GOAT_POX: hv.GOAT_POX_KEY}
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "report_vaccination_gaps.py"
PREVIEW = "/api/health/events/preview"
STOCKED = D(2027, 3, 10)
MARCH_15 = D(2027, 3, 15)
APRIL_1 = D(2027, 4, 1)
APRIL_15 = D(2027, 4, 15)
# A lasting contraindication to the vaccine (the research review's reason).
POX_REACTION = "Vet: severe reaction to her last goat pox dose"
REACTION = "Vet: severe reaction to the last dose of this vaccine"
# 'No dose owed' for a goat leaving the farm, never for an undocumented dose.
LEAVING = "Sold: leaves the farm this week"
# Service 1 December 2026: expected kidding 30 April 2027 (+ 150 days); + 14.
KIDDING_PLUS_14 = D(2027, 5, 14)

type NextLines = dict[int, tuple[tuple[date, str] | None, int | None]]


# ---------------------------------------------------------------------------
# Local helpers (none shared, so this file runs on the tree before the repair)
# ---------------------------------------------------------------------------
async def _first(farm_id: int, key: str, session: date) -> Task | None:
    """The farm's first round of ``key`` for ``session``, if issued."""
    found = [
        task
        for task in await hv.rounds(farm_id, key)
        if task.title_args.get("session") == session.isoformat()
    ]
    assert len(found) <= 1, found
    return found[0] if found else None


async def _listed(farm_id: int, programme: str, session: date) -> set[int] | None:
    """Who the first round of ``programme`` for ``session`` lists (None: no round)."""
    task = await _first(farm_id, FIRST[programme], session)
    return None if task is None else await hv.listed(task)


async def _skip_by_route(client: httpx.AsyncClient, headers: Headers, task: Task) -> int:
    """A person skips the round through the duty route; returns who skipped it."""
    resp = await client.post(
        f"/api/tasks/{task.id}/skip", json={"reason": "No vaccine in stock"}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    row = await hrd.task_of(task.id)
    assert row.status == TaskStatus.SKIPPED.value
    assert row.skipped_by_id is not None
    return row.skipped_by_id


async def _decide(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    animal_id: int,
    kind: str,
    reason: str,
) -> None:
    """A person leaves the goat out of the round as ``kind``."""
    resp = await hrd.exclude(client, headers, task_id, [animal_id], reason, exclusion_kind=kind)
    assert resp.status_code == 200, resp.text


async def _add(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_id: int, reason: str
) -> None:
    """The owner adds the goat to the round by hand."""
    resp = await client.post(
        f"/api/health/rounds/{task_id}/targets",
        json={"animal_ids": [animal_id], "reason": reason},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text


async def _to_dose(
    client: httpx.AsyncClient,
    headers: Headers,
    task_id: int,
    component: str,
    on: date,
    bucket: str = "FOUNDATION",
) -> set[int]:
    """What the crew is told to dose in ``bucket``: the round's pen review (a
    400, nobody left to dose there, is the empty set)."""
    resp = await client.post(
        PREVIEW,
        json={
            "scope": "bucket",
            "bucket": bucket,
            "task_id": task_id,
            "round_component": component,
            "event_date": on.isoformat(),
        },
        headers=headers,
    )
    if resp.status_code == 400:
        return set()
    assert resp.status_code == 200, resp.text
    return {json_int(item) for item in resp.json()["target_animal_ids"]}


async def _bucket(animal_id: int) -> str:
    async with get_sessionmaker()() as db:
        return str(
            (
                await db.execute(select(Animal.current_bucket).where(Animal.id == animal_id))
            ).scalar_one()
        )


async def _report_next(
    script: dict[str, Any], farm_id: int, as_of: date, programme: str
) -> NextLines:
    """{animal: ((next round's day, title key) or None, the excluding round's
    task id or None)} of the gap report's missed lines of ``programme``."""
    with warnings.catch_warnings():
        # The report's pre-existing cartesian product (first_doses_due).
        warnings.simplefilter("ignore", SAWarning)
        (gaps,) = await script["report"](
            get_sessionmaker(), farm_ids=[farm_id], as_of=as_of, emit=lambda _line: None
        )
    return {
        item.animal_id: (
            (item.next_round.on, item.next_round.title_key) if item.next_round else None,
            item.excluded.task_id if item.excluded else None,
        )
        for item in gaps.missed
        if item.programme == programme
    }


def _pin_breeding(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    """pin_routes, and the breeding route and service's own clock."""
    hrd.pin_routes(monkeypatch, day)

    def frozen(*_args: object, **_kwargs: object) -> date:
        return day

    for module in ("app.api.breeding", "app.services.breeding"):
        with contextlib.suppress(AttributeError):
            monkeypatch.setattr(f"{module}.today", frozen)


async def _herd(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tags: list[str],
    *,
    sex: str = "F",
) -> tuple[Headers, int, list[int]]:
    """A farm whose adults were recorded on 10 March 2027, swept on the
    15 March session (its first PPR and goat pox rounds), the routes pinned
    to that day; the kids' rounds are off."""
    headers, farm_id = await hv.farm(client)
    ids = [await hv.adult(client, headers, tag, sex=sex) for tag in tags]
    await hv.stocked(farm_id, STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, MARCH_15)
    hrd.pin_routes(monkeypatch, MARCH_15)
    return headers, farm_id, ids


async def _march_round(farm_id: int, programme: str, animal_ids: list[int]) -> Task:
    """The 15 March first round of ``programme``, listing these goats."""
    task = await _first(farm_id, FIRST[programme], MARCH_15)
    assert task is not None, programme
    assert set(animal_ids) <= await hv.listed(task)
    return task


# ---------------------------------------------------------------------------
# The reported case and its class (I19, I21, I22)
# ---------------------------------------------------------------------------
async def test_a_goat_pox_decision_outlives_the_skip_and_ppr_is_put_off(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-02 (I19, I22, CAL-GOAT-POX): the vet leaves doe D out of the
    15 March goat pox first round only; both first rounds are then skipped.
    On 1 April the goat pox round asks only the other doe and its pen review
    leaves D out, while the PPR round lists both does (her decision was about
    goat pox only), and no owed list comes."""
    headers, farm_id, (doe, other) = await _herd(client, monkeypatch, ["R02-DOE", "R02-OTHER"])
    pox = await _march_round(farm_id, GOAT_POX, [doe, other])
    ppr = await _march_round(farm_id, PPR, [doe, other])
    await _decide(client, headers, pox.id, doe, "NOT_ELIGIBLE", POX_REACTION)
    await _skip_by_route(client, headers, pox)
    await _skip_by_route(client, headers, ppr)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    april_pox = await _first(farm_id, hv.GOAT_POX_FIRST, APRIL_1)
    april_ppr = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert april_pox is not None and april_ppr is not None
    assert await hv.listed(april_pox) == {other}
    assert doe not in await _to_dose(client, headers, april_pox.id, GOAT_POX, APRIL_1)
    assert await hv.listed(april_ppr) == {doe, other}
    assert hrd.owed_listing(await hrd.owed_rounds(farm_id), APRIL_1) == {}


@pytest.mark.parametrize("programme", [PPR, GOAT_POX])
async def test_a_decision_on_another_list_holds_her_after_the_skip(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, programme: str
) -> None:
    """HV-R1-03 (I19, RI12, I25): males G and O are on the 15 March first
    round. A round the farm declares for the same vaccine takes G in after it,
    and the vet leaves him out there as 'Not eligible'. The first round is
    skipped: on 1 April the first round of that vaccine lists only O, and the
    other vaccine's first round comes on no 1 April (its 15 March round is
    still open and holds both)."""
    headers, farm_id, (goat, other) = await _herd(client, monkeypatch, ["R03-G", "R03-O"], sex="M")
    first = await _march_round(farm_id, programme, [goat, other])
    declared = await hrd.declared_round(
        farm_id, [programme], MARCH_15, [goat], title=f"{programme} (owner's list)"
    )
    await _decide(client, headers, declared, goat, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, first)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    assert await _listed(farm_id, programme, APRIL_1) == {other}
    other_programme = GOAT_POX if programme == PPR else PPR
    assert await _first(farm_id, FIRST[other_programme], APRIL_1) is None


@pytest.mark.parametrize("programme", [PPR, GOAT_POX])
async def test_no_first_round_comes_when_only_held_goats_are_uncovered(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, programme: str
) -> None:
    """HV-R1-04 (I8, I19, I20): on the 15 March first round V is 'Not
    eligible' and W 'No dose owed'; P, undecided, has a dose of the vaccine
    recorded on 25 March after the owner's skip. The 1 April probe finds only
    held goats uncovered and issues no first round of that vaccine."""
    headers, farm_id, (vetted, waived, plain) = await _herd(
        client, monkeypatch, ["R04-V", "R04-W", "R04-P"], sex="M"
    )
    first = await _march_round(farm_id, programme, [vetted, waived, plain])
    await _decide(client, headers, first.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _decide(client, headers, first.id, waived, "NO_DOSE_OWED", LEAVING)
    await _skip_by_route(client, headers, first)
    await dose(farm_id, plain, programme, D(2027, 3, 25))
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    assert await _first(farm_id, FIRST[programme], APRIL_1) is None


async def test_consecutive_skips_keep_the_decision_and_put_off_the_rest(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-05 (I19, I21, I5): on R1 (15 March) V is 'Not eligible' and M
    'Not found' (OTHER); P is undecided. R1 is skipped: R2 (1 April) lists M
    and P, and its panel counts no possible addition (V is held, not put
    off). R2 is skipped too: R3 (15 April) lists M and P again."""
    headers, farm_id, (vetted, missing, plain) = await _herd(
        client, monkeypatch, ["R05-V", "R05-M", "R05-P"]
    )
    r1 = await _march_round(farm_id, PPR, [vetted, missing, plain])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _decide(client, headers, r1.id, missing, "OTHER", "Not found in the pen")
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert r2 is not None
    assert await hv.listed(r2) == {missing, plain}
    panel = await client.get(f"/api/health/rounds/{r2.id}", headers=headers)
    assert panel.status_code == 200, panel.text
    assert panel.json()["available_additions"] == 0
    await _skip_by_route(client, headers, r2)
    await hrd.sweep(monkeypatch, farm_id, APRIL_15)
    assert await _listed(farm_id, PPR, APRIL_15) == {missing, plain}


async def test_the_gap_report_agrees_with_the_sweep_after_a_skip(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-06 (I20): after the 15 March first PPR round is skipped, with V
    'Not eligible', W 'No dose owed', M 'Not found' and P undecided, the gap
    report of 20 March names the 15 December round for V and W and the
    1 April first round for M and P, and the 1 April sweep lists exactly M
    and P."""
    script = runpy.run_path(str(SCRIPT), run_name="report_vaccination_gaps_hv_r1_06")
    headers, farm_id, (vetted, waived, missing, plain) = await _herd(
        client, monkeypatch, ["R06-V", "R06-W", "R06-M", "R06-P"]
    )
    r1 = await _march_round(farm_id, PPR, [vetted, waived, missing, plain])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _decide(client, headers, r1.id, waived, "NO_DOSE_OWED", LEAVING)
    await _decide(client, headers, r1.id, missing, "OTHER", "Not found in the pen")
    await _skip_by_route(client, headers, r1)
    nexts = await _report_next(script, farm_id, D(2027, 3, 20), PPR)
    assert {animal: line[0] for animal, line in nexts.items()} == {
        vetted: (D(2027, 12, 15), hv.PPR_KEY),
        waived: (D(2027, 12, 15), hv.PPR_KEY),
        missing: (APRIL_1, hv.PPR_FIRST),
        plain: (APRIL_1, hv.PPR_FIRST),
    }, nexts
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    assert await _listed(farm_id, PPR, APRIL_1) == {missing, plain}


async def test_a_covered_goats_decision_is_not_about_her_dose(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-07 (I22, boundary): C's PPR dose of 10 January 2027 is credited
    on the 15 March first round, and she is then marked 'Not eligible' there:
    a decision about a vaccine she was covered for is not about her dose.
    After the skip the 1 April round lists her, credits her again, and its
    pen review does not ask her."""
    headers, farm_id = await hv.farm(client)
    covered = await hv.adult(client, headers, "R07-C")
    await hv.adult(client, headers, "R07-P")
    await hv.stocked(farm_id, D(2027, 1, 5))
    await dose(farm_id, covered, PPR, D(2027, 1, 10))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, MARCH_15)
    hrd.pin_routes(monkeypatch, MARCH_15)
    r1 = await _march_round(farm_id, PPR, [covered])
    assert (covered, PPR) in await coverage(r1)
    await _decide(client, headers, r1.id, covered, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert r2 is not None and covered in await hv.listed(r2)
    assert (covered, PPR) in await coverage(r2)
    assert covered not in await _to_dose(client, headers, r2.id, PPR, APRIL_1)


async def test_the_15_december_round_asks_a_goat_a_decision_held_off_first_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-08 (RI12, I25, regression): male V is 'Not eligible' on the
    skipped 15 March first round. The 15 December 2027 PPR round takes him in
    again (a list that takes her in after a decision asks again), with no PPR
    deferral row for him."""
    headers, farm_id, (vetted, _plain) = await _herd(
        client, monkeypatch, ["R08-V", "R08-P"], sex="M"
    )
    r1 = await _march_round(farm_id, PPR, [vetted])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (december,) = await hv.rounds(farm_id, hv.PPR_KEY)
    assert vetted in await hv.listed(december)
    assert (vetted, PPR) not in await deferrals(december)


async def test_the_owner_can_still_add_a_held_goat_by_hand(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-09 (I24): after the skip of R1, where V was 'Not eligible', the
    1 April first round does not list her; the owner adds her by hand, and
    the 1 April FOUNDATION pen review asks her PPR."""
    headers, farm_id, (vetted, _plain) = await _herd(client, monkeypatch, ["R09-V", "R09-P"])
    r1 = await _march_round(farm_id, PPR, [vetted])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    april = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert april is not None and vetted not in await hv.listed(april)
    await _add(client, headers, april.id, vetted, "Vet re-examined her: give PPR")
    assert vetted in await _to_dose(client, headers, april.id, PPR, APRIL_1)


async def _december_left_out(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tag: str
) -> tuple[Headers, int, int, Task]:
    """Calendar rounds only: the 15 December 2027 PPR round, with the male
    ``tag`` left out as not found (OTHER)."""
    headers, farm_id = await hv.farm(client)
    missing = await hv.adult(client, headers, tag, sex="M")
    await hv.adult(client, headers, f"{tag}-OTHER", sex="M")
    await hv.stocked(farm_id, D(2027, 12, 1))
    hv.calendar_only(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    hrd.pin_routes(monkeypatch, D(2027, 12, 15))
    (december,) = await hv.rounds(farm_id, hv.PPR_KEY)
    assert missing in await hv.listed(december)
    await _decide(client, headers, december.id, missing, "OTHER", "Not found in the pen")
    return headers, farm_id, missing, december


async def _owed_ppr_in_january(monkeypatch: pytest.MonkeyPatch, farm_id: int) -> list[set[int]]:
    """Who the owed lists of 1 and 15 January 2028 ask for PPR."""
    asked: list[set[int]] = []
    for session in (D(2028, 1, 1), D(2028, 1, 15)):
        await hrd.sweep(monkeypatch, farm_id, session)
        asked.append(await hrd.listed_for(farm_id, session, PPR))
    return asked


async def test_a_persons_skip_of_the_15_december_round_owes_none_of_its_left_out_doses(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-10 (R18): the owner skips the 15 December 2027 PPR round by the
    route, with M left out of it as not found: no owed list of 1 or
    15 January 2028 asks M for PPR."""
    headers, farm_id, missing, december = await _december_left_out(client, monkeypatch, "R10-M")
    await _skip_by_route(client, headers, december)
    asked = await _owed_ppr_in_january(monkeypatch, farm_id)
    assert all(missing not in session for session in asked), asked


async def test_the_helper_skip_is_a_persons_skip(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-11 (I23): as HV-R1-10, skipped with the shared helper: the helper
    records the farm owner as the one who skipped (a skip with no
    skipped_by_id is the system's, which keeps owing), so no owed list of
    1 or 15 January 2028 asks M."""
    _headers, farm_id, missing, december = await _december_left_out(client, monkeypatch, "R11-M")
    await hv.skip(december)
    asked = await _owed_ppr_in_january(monkeypatch, farm_id)
    assert all(missing not in session for session in asked), asked
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        owner_id = farm.owner_id
    assert (await hrd.task_of(december.id)).skipped_by_id == owner_id


async def test_no_owed_list_asks_a_goat_waived_on_a_skipped_first_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-12 (R18, RI12, owed-rule regression): V is 'Not eligible' on the
    15 March first round, which the owner skips: no owed list of 1 or
    15 April asks V for PPR."""
    headers, farm_id, (vetted, _plain) = await _herd(
        client, monkeypatch, ["R12-V", "R12-P"], sex="M"
    )
    r1 = await _march_round(farm_id, PPR, [vetted])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    for session in (APRIL_1, APRIL_15):
        await hrd.sweep(monkeypatch, farm_id, session)
        assert vetted not in await hrd.listed_for(farm_id, session, PPR), session


def test_the_gap_report_reads_the_cohorts_own_hold() -> None:
    """HV-R1-13 (I20, one rule): the gap report's first-round override is the
    cohort's own hold (health_rounds.first_round_hold_clause), never a copy
    comparing a round's status, and the cohort's first_round_clause reads the
    same function."""
    hold = getattr(health_rounds, "first_round_hold_clause", None)
    assert hold is not None, "health_rounds.first_round_hold_clause"
    script = runpy.run_path(str(SCRIPT), run_name="report_vaccination_gaps_hv_r1_13")
    assert script.get("first_round_hold_clause") is hold
    on_first_round = inspect.getsource(script["_on_first_round"])
    assert "first_round_hold_clause" in on_first_round
    assert "SKIPPED" not in on_first_round
    assert "first_round_hold_clause" in inspect.getsource(health_rounds.first_round_clause)


# ---------------------------------------------------------------------------
# The latest word decides (I24)
# ---------------------------------------------------------------------------
async def test_a_goat_added_by_hand_is_put_off_with_the_round_she_was_added_to(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-17 (I24, I21, I20): V is 'Not eligible' on R1 (15 March), which
    is skipped; R2 (1 April) does not list her. The owner adds her to R2 by
    hand (its pen review asks her) and R2 is skipped: the 10 April gap report
    names the 15 April first round for her, and R3 (15 April) lists V and P
    and asks her."""
    script = runpy.run_path(str(SCRIPT), run_name="report_vaccination_gaps_hv_r1_17")
    headers, farm_id, (vetted, plain) = await _herd(client, monkeypatch, ["R17-V", "R17-P"])
    r1 = await _march_round(farm_id, PPR, [vetted, plain])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", "Vet: sick, not now")
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert r2 is not None and vetted not in await hv.listed(r2)
    await _add(client, headers, r2.id, vetted, "Vet re-examined her: give PPR")
    assert vetted in await _to_dose(client, headers, r2.id, PPR, APRIL_1)
    await _skip_by_route(client, headers, r2)
    nexts = await _report_next(script, farm_id, D(2027, 4, 10), PPR)
    assert nexts[vetted][0] == (APRIL_15, hv.PPR_FIRST), nexts
    await hrd.sweep(monkeypatch, farm_id, APRIL_15)
    hrd.pin_routes(monkeypatch, APRIL_15)
    r3 = await _first(farm_id, hv.PPR_FIRST, APRIL_15)
    assert r3 is not None and await hv.listed(r3) == {vetted, plain}
    assert vetted in await _to_dose(client, headers, r3.id, PPR, APRIL_15)


async def test_a_hand_add_after_another_lists_decision_is_put_off_with_its_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-18 (I24, I25): G is 'Not eligible' on a round the farm declared
    for PPR (taken in after R1), and R1 is skipped; R2 (1 April) does not list
    G. The owner adds G to R2 by hand and R2 is skipped: R3 (15 April) lists
    G and O."""
    headers, farm_id, (goat, other) = await _herd(client, monkeypatch, ["R18-G", "R18-O"])
    r1 = await _march_round(farm_id, PPR, [goat, other])
    declared = await hrd.declared_round(
        farm_id, [PPR], MARCH_15, [goat], title="PPR (owner's list)"
    )
    await _decide(client, headers, declared, goat, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert r2 is not None and goat not in await hv.listed(r2)
    await _add(client, headers, r2.id, goat, "Vet re-examined her: give PPR")
    await _skip_by_route(client, headers, r2)
    await hrd.sweep(monkeypatch, farm_id, APRIL_15)
    assert await _listed(farm_id, PPR, APRIL_15) == {goat, other}


async def test_a_goat_added_to_a_later_round_after_a_closed_one_is_put_off_with_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-19 (I24, I5; the approved R5's gap): on R1 V is 'Not eligible'
    and P is dosed, so R1 closes (never skipped). L is recorded on 20 March,
    and R2 (1 April) lists L only. The owner adds V to R2 by hand and R2 is
    skipped: R3 (15 April) lists V and L (P stays with the closed R1)."""
    headers, farm_id, (vetted, plain) = await _herd(client, monkeypatch, ["R19-V", "R19-P"])
    r1 = await _march_round(farm_id, PPR, [vetted, plain])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await dose(farm_id, plain, PPR, MARCH_15)
    await credit(farm_id, [plain], MARCH_15)
    await close(r1)
    assert (await hrd.task_of(r1.id)).status == TaskStatus.DONE.value
    late = await hv.adult(client, headers, "R19-LATE", recorded=D(2027, 3, 20))
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert r2 is not None and await hv.listed(r2) == {late}
    await _add(client, headers, r2.id, vetted, "Vet re-examined her: give PPR")
    await _skip_by_route(client, headers, r2)
    await hrd.sweep(monkeypatch, farm_id, APRIL_15)
    assert await _listed(farm_id, PPR, APRIL_15) == {vetted, late}


async def test_a_goat_pox_hand_add_survives_consecutive_skips(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-20 (I24, I21, CAL-GOAT-POX): doe D is 'Not eligible' on the goat
    pox R1, which is skipped; the owner adds her to R2 by hand after the vet
    re-examines her, and R2 is skipped. R3 (15 April) lists D and P; it is
    skipped as well, and the 1 May first round lists D and P again."""
    headers, farm_id, (doe, plain) = await _herd(client, monkeypatch, ["R20-DOE", "R20-P"])
    r1 = await _march_round(farm_id, GOAT_POX, [doe, plain])
    await _decide(client, headers, r1.id, doe, "NOT_ELIGIBLE", POX_REACTION)
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.GOAT_POX_FIRST, APRIL_1)
    assert r2 is not None and doe not in await hv.listed(r2)
    await _add(client, headers, r2.id, doe, "Vet re-examined her: give goat pox")
    await _skip_by_route(client, headers, r2)
    await hrd.sweep(monkeypatch, farm_id, APRIL_15)
    hrd.pin_routes(monkeypatch, APRIL_15)
    r3 = await _first(farm_id, hv.GOAT_POX_FIRST, APRIL_15)
    assert r3 is not None and await hv.listed(r3) == {doe, plain}
    await _skip_by_route(client, headers, r3)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    assert await _listed(farm_id, GOAT_POX, D(2027, 5, 1)) == {doe, plain}


async def test_a_decision_on_the_round_she_was_added_to_holds_her_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-21 (I19, I24, guard): as HV-R1-17, but the vet marks V 'Not
    eligible' on R2 after the owner's add and before R2 is skipped: R3
    (15 April) lists only P."""
    headers, farm_id, (vetted, plain) = await _herd(client, monkeypatch, ["R21-V", "R21-P"])
    r1 = await _march_round(farm_id, PPR, [vetted, plain])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", "Vet: sick, not now")
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert r2 is not None and vetted not in await hv.listed(r2)
    await _add(client, headers, r2.id, vetted, "Vet re-examined her: give PPR")
    await _decide(client, headers, r2.id, vetted, "NOT_ELIGIBLE", "Vet: still sick on the day")
    await _skip_by_route(client, headers, r2)
    await hrd.sweep(monkeypatch, farm_id, APRIL_15)
    assert await _listed(farm_id, PPR, APRIL_15) == {plain}


async def test_a_goat_added_to_an_open_later_round_is_not_listed_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-22 (I5, I24, regression): V, held off R2 by her decision on the
    skipped R1, is added to R2 by hand, and R2 stays open. L is recorded on
    5 April: the 15 April first round lists only L."""
    headers, farm_id, (vetted, _plain) = await _herd(client, monkeypatch, ["R22-V", "R22-P"])
    r1 = await _march_round(farm_id, PPR, [vetted])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert r2 is not None and vetted not in await hv.listed(r2)
    await _add(client, headers, r2.id, vetted, "Vet re-examined her: give PPR")
    late = await hv.adult(client, headers, "R22-LATE", recorded=D(2027, 4, 5))
    await hrd.sweep(monkeypatch, farm_id, APRIL_15)
    assert await _listed(farm_id, PPR, APRIL_15) == {late}


# ---------------------------------------------------------------------------
# A standing decision, wherever it was recorded (I19, I22, I25)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("programme", [PPR, GOAT_POX])
async def test_a_decision_on_a_farm_declared_round_holds_her_off_the_first_rounds(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, programme: str
) -> None:
    """HV-R1-23 (I19, I25, I20): the farm is stocked on 1 March 2027 and the
    owner declares a vet-visit round of the vaccine on 8 March, listing a doe
    and two males: the doe is 'Not eligible', the males are dosed, and the
    round is closed. No first round comes on 15 March (only the doe is
    uncovered, and her decision stands). Male L, recorded on 20 March, is on
    the 1 April first round and the doe is not; the 5 April gap report names
    the 15 December round for her, with the declared round as her excluding
    round; and the 15 December round takes her in."""
    script = runpy.run_path(str(SCRIPT), run_name=f"report_vaccination_gaps_hv_r1_23_{programme}")
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "R23-DOE")
    one = await hv.adult(client, headers, "R23-ONE", sex="M")
    two = await hv.adult(client, headers, "R23-TWO", sex="M")
    await hv.stocked(farm_id, D(2027, 3, 1))
    hv.no_young_stock_rounds(monkeypatch)
    hrd.pin_routes(monkeypatch, D(2027, 3, 8))
    declared = await hrd.declared_round(
        farm_id, [programme], D(2027, 3, 8), [doe, one, two], title=f"{programme} (vet visit)"
    )
    await _decide(client, headers, declared, doe, "NOT_ELIGIBLE", REACTION)
    for male in (one, two):
        await dose(farm_id, male, programme, D(2027, 3, 8))
    await hv.set_status(await hrd.task_of(declared), TaskStatus.DONE.value)
    await hrd.sweep(monkeypatch, farm_id, MARCH_15)
    assert await _first(farm_id, FIRST[programme], MARCH_15) is None
    late = await hv.adult(client, headers, "R23-LATE", sex="M", recorded=D(2027, 3, 20))
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    listed = await _listed(farm_id, programme, APRIL_1)
    assert listed is not None and late in listed and doe not in listed, listed
    nexts = await _report_next(script, farm_id, D(2027, 4, 5), programme)
    assert nexts[doe] == ((D(2027, 12, 15), SERIES[programme]), declared), nexts
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    (december,) = await hv.rounds(farm_id, SERIES[programme])
    assert doe in await hv.listed(december)


async def test_a_not_found_on_another_list_holds_nobody(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-24 (I22, guard): G is left out as not found (OTHER) on a round
    the farm declared for PPR after R1 took him in, and R1 is skipped: OTHER
    is no decision about his dose, so the 1 April round lists G and O."""
    headers, farm_id, (goat, other) = await _herd(client, monkeypatch, ["R24-G", "R24-O"], sex="M")
    r1 = await _march_round(farm_id, PPR, [goat, other])
    declared = await hrd.declared_round(
        farm_id, [PPR], MARCH_15, [goat], title="PPR (owner's list)"
    )
    await _decide(client, headers, declared, goat, "OTHER", "Not found in the pen")
    await _skip_by_route(client, headers, r1)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    assert await _listed(farm_id, PPR, APRIL_1) == {goat, other}


async def test_a_decision_recorded_after_the_skip_holds_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-25 (I19, I25, risk pin): R1 lists G and O and is skipped on
    15 March. On 20 March a round the farm declares for PPR lists G and the
    vet marks him 'Not eligible' there (the vet's latest word): the 1 April
    round lists only O."""
    headers, farm_id, (goat, other) = await _herd(client, monkeypatch, ["R25-G", "R25-O"], sex="M")
    r1 = await _march_round(farm_id, PPR, [goat, other])
    await _skip_by_route(client, headers, r1)
    hrd.pin_routes(monkeypatch, D(2027, 3, 20))
    declared = await hrd.declared_round(
        farm_id, [PPR], D(2027, 3, 20), [goat], title="PPR (vet visit)"
    )
    await _decide(client, headers, declared, goat, "NOT_ELIGIBLE", REACTION)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    assert await _listed(farm_id, PPR, APRIL_1) == {other}


async def test_a_list_that_takes_her_in_after_the_skip_asks_her_again(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-26 (I25, RI12; the outbreak override): male V is 'Not eligible'
    on the skipped R1. On 25 March the owner declares a PPR duty for an
    outbreak in the mandal and starts it: its targets include V, and his
    pen's review asks him."""
    headers, farm_id, (vetted, _plain) = await _herd(
        client, monkeypatch, ["R26-V", "R26-P"], sex="M"
    )
    r1 = await _march_round(farm_id, PPR, [vetted])
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    outbreak = D(2027, 3, 25)
    hrd.pin_routes(monkeypatch, outbreak)
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title="PPR vaccination — outbreak in the mandal",
            due_date=outbreak,
            category=TaskCategory.VACCINE.value,
            status=TaskStatus.PENDING.value,
            auto_generated=False,
        )
        db.add(task)
        await db.commit()
        task_id = task.id
    started = await client.post(f"/api/health/rounds/{task_id}/start", headers=headers)
    assert started.status_code == 200, started.text
    assert vetted in {json_int(item["animal_id"]) for item in started.json()["targets"]}
    assert vetted in await _to_dose(client, headers, task_id, PPR, outbreak, await _bucket(vetted))


async def test_the_vets_decision_holds_through_a_managers_skip(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-27 (I19, I23, R18; other roles): the farm's vet leaves doe D out
    of the goat pox R1 as 'Not eligible' and the Farm Manager skips R1 by the
    route: the skip is the manager's, and the 1 April goat pox round lists
    only the other doe."""
    headers, farm_id = await hv.farm(client)
    vet, _vet_id = await worker_headers(client, headers, "VET", "vet-hold@farm.in")
    manager, manager_id = await worker_headers(client, headers, "MANAGER", "manager-hold@farm.in")
    doe = await hv.adult(client, headers, "R27-DOE")
    other = await hv.adult(client, headers, "R27-OTHER")
    await hv.stocked(farm_id, STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, MARCH_15)
    hrd.pin_routes(monkeypatch, MARCH_15)
    pox = await _march_round(farm_id, GOAT_POX, [doe, other])
    await _decide(client, vet, pox.id, doe, "NOT_ELIGIBLE", POX_REACTION)
    assert await _skip_by_route(client, manager, pox) == manager_id
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    assert await _listed(farm_id, GOAT_POX, APRIL_1) == {other}


async def test_the_panel_counts_the_put_off_goat_and_not_the_held_one(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-28 (I20, I21; the panel count): R1 lists V and P. L is recorded
    on 20 March, and R2 (1 April) lists only L, R1 being still open. Then V
    is marked 'Not eligible' on R1 and R1 is skipped: R2's panel counts one
    possible addition (P is put off; V is held)."""
    headers, farm_id, (vetted, plain) = await _herd(client, monkeypatch, ["R28-V", "R28-P"])
    r1 = await _march_round(farm_id, PPR, [vetted, plain])
    late = await hv.adult(client, headers, "R28-LATE", recorded=D(2027, 3, 20))
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    r2 = await _first(farm_id, hv.PPR_FIRST, APRIL_1)
    assert r2 is not None and await hv.listed(r2) == {late}
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    panel = await client.get(f"/api/health/rounds/{r2.id}", headers=headers)
    assert panel.status_code == 200, panel.text
    assert panel.json()["available_additions"] == 1


# ---------------------------------------------------------------------------
# A possible pregnancy and a wrong age have their own records (research)
# ---------------------------------------------------------------------------
async def test_a_recorded_pregnancy_defers_both_first_rounds_through_a_skip(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-29 (CAL-GOAT-POX, Q17): on 14 March the owner records doe D's
    pregnancy from an estimated service on 1 December 2026 (expected kidding
    30 April). Both 15 March first rounds list and defer her and are skipped;
    both 1 April rounds list and defer her again, her pen's review leaves her
    out, and her PPR and goat pox are owed from 14 May 2027 (kidding + 14)."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "R29-DOE")
    await hv.adult(client, headers, "R29-BUCK", sex="M")
    await hv.stocked(farm_id, STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    _pin_breeding(monkeypatch, D(2027, 3, 14))
    await recorded(client, headers, doe, D(2026, 12, 1), D(2027, 3, 14))
    await hrd.sweep(monkeypatch, farm_id, MARCH_15)
    hrd.pin_routes(monkeypatch, MARCH_15)
    for programme in (PPR, GOAT_POX):
        march = await _march_round(farm_id, programme, [doe])
        assert (doe, programme) in await deferrals(march), programme
        await _skip_by_route(client, headers, march)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    pen = await _bucket(doe)
    for programme in (PPR, GOAT_POX):
        april = await _first(farm_id, FIRST[programme], APRIL_1)
        assert april is not None and doe in await hv.listed(april), programme
        assert (doe, programme) in await deferrals(april), programme
        assert doe not in await _to_dose(client, headers, april.id, programme, APRIL_1, pen)
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[doe])
    for programme in (PPR, GOAT_POX):
        assert owed[(doe, programme)].give_from == KIDDING_PLUS_14, owed


async def test_a_pregnancy_recorded_after_not_eligible_is_owed_once_she_is_added(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-30 (I24, CAL-GOAT-POX; the documented remedy): the vet leaves
    doe D out of both 15 March first rounds as 'Not eligible' because she is
    in kid; on 16 March the owner records her pregnancy (service 1 December
    2026) and both rounds are skipped. The 1 April rounds do not list her and
    nothing is owed (her decision stands). The owner then adds her to both
    1 April rounds by hand: the one deferral rule leaves her out, and her PPR
    and goat pox are owed from 14 May 2027 (kidding + 14)."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "R30-DOE")
    await hv.adult(client, headers, "R30-OTHER")
    await hv.stocked(farm_id, STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, MARCH_15)
    hrd.pin_routes(monkeypatch, MARCH_15)
    march = [await _march_round(farm_id, programme, [doe]) for programme in (PPR, GOAT_POX)]
    for task in march:
        await _decide(client, headers, task.id, doe, "NOT_ELIGIBLE", "Vet: in kid")
    _pin_breeding(monkeypatch, D(2027, 3, 16))
    await recorded(client, headers, doe, D(2026, 12, 1), D(2027, 3, 16))
    for task in march:
        await _skip_by_route(client, headers, task)
    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    hrd.pin_routes(monkeypatch, APRIL_1)
    april: list[Task] = []
    for programme in (PPR, GOAT_POX):
        listing = await _first(farm_id, FIRST[programme], APRIL_1)
        assert listing is not None and doe not in await hv.listed(listing), programme
        april.append(listing)
    async with get_sessionmaker()() as db:
        before = await owed_doses(db, farm_id, animal_ids=[doe])
    assert (doe, PPR) not in before and (doe, GOAT_POX) not in before, before
    for listing in april:
        await _add(
            client,
            headers,
            listing.id,
            doe,
            "Pregnancy now recorded: leave out, owe after kidding",
        )
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[doe])
    for programme in (PPR, GOAT_POX):
        assert owed[(doe, programme)].give_from == KIDDING_PLUS_14, owed


CHECK = "/api/health/events/vaccine-deferral-check"


async def _form_reasons(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, programme: str, on: date
) -> list[str]:
    """What her own record's vaccine form shows before the dose: the one
    deferral rule's reasons for this vaccine on ``on`` (empty: she may be
    dosed)."""
    resp = await client.post(
        CHECK,
        json={
            "type": "VACCINE",
            "animal_id": animal_id,
            "schedule_template_name": programme,
            "date": on.isoformat(),
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["applies"] is True, body
    return [str(item["reason"]) for item in body["deferrals"]]


async def _own_record(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, programme: str, on: date
) -> httpx.Response:
    """The vet's dose on the goat's own record (no list linked)."""
    return await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "schedule_template_name": programme,
            "disease_target": programme,
            "date": on.isoformat(),
        },
        headers=headers,
    )


async def _kid(
    client: httpx.AsyncClient,
    headers: Headers,
    monkeypatch: pytest.MonkeyPatch,
    record_id: int,
    on: date,
) -> None:
    """The crew records her kidding through the kidding form on ``on`` (the
    route moves the dam to RECOVERY with her kids)."""
    hrd.pin_routes(monkeypatch, on)

    def frozen(*_args: object, **_kwargs: object) -> date:
        return on

    for module in ("app.api.kidding", "app.services.kidding"):
        with contextlib.suppress(AttributeError):
            monkeypatch.setattr(f"{module}.today", frozen)
    resp = await client.post(
        "/api/kidding",
        json={
            "breeding_record_id": record_id,
            "date": on.isoformat(),
            "ease": "NORMAL",
            "kids": [{"sex": "F"}],
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text


async def test_a_held_doe_with_no_open_first_round_is_dosed_on_her_own_record_after_kidding(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R2-01 (verification round 2; the field guide's remedy when no first
    round is open: P2 step 3, P2 step 4, the gap report and go-live step 7;
    CAL-GOAT-POX, Q17). The vet leaves doe D out of both 15 March 2027 first
    rounds as 'Not eligible' (in kid); the male is dosed, so both rounds
    close. On 16 March the owner records her pregnancy (service 1 December
    2026, expected kidding 30 April). No first round opens on 1 or 15 April
    (she is held and nobody else is uncovered), and nothing owes her PPR or
    goat pox: the app has no list to add her to. The guide's remedy is the
    vet's dose on her own record from 14 days after she kids, given only when
    her record's vaccine form shows no reason the app leaves her out. That
    form's check names a reason on 15 April, and a record that day is refused
    (409 VACCINE_DEFERRED); she kids on 30 April (the kidding form, which
    moves her to RECOVERY); on 13 May (kidding + 13) the check still names
    one for each vaccine; on 14 May (kidding + 14) it names none, and her PPR
    and goat pox records are saved. The 15 December round lists her and
    credits both doses (the reach rule), so it does not ask her again."""
    headers, farm_id = await hv.farm(client)
    doe = await hv.adult(client, headers, "R2-01-DOE")
    male = await hv.adult(client, headers, "R2-01-MALE", sex="M")
    await hv.stocked(farm_id, STOCKED)
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, MARCH_15)
    hrd.pin_routes(monkeypatch, MARCH_15)
    for programme in (PPR, GOAT_POX):
        march = await _march_round(farm_id, programme, [doe, male])
        await _decide(client, headers, march.id, doe, "NOT_ELIGIBLE", "Vet: in kid")
        await dose(farm_id, male, programme, MARCH_15)
    for task in await credit(farm_id, [male], MARCH_15):
        await close(task)
    for programme in (PPR, GOAT_POX):
        march_round = await _first(farm_id, FIRST[programme], MARCH_15)
        assert march_round is not None, programme
        assert (await hrd.task_of(march_round.id)).status == TaskStatus.DONE.value, programme
    _pin_breeding(monkeypatch, D(2027, 3, 16))
    pregnancy = await recorded(client, headers, doe, D(2026, 12, 1), D(2027, 3, 16))
    record_id = json_int(pregnancy["id"])
    # No first round to add her to, and nothing owes her doses.
    for day in (APRIL_1, APRIL_15):
        await hrd.sweep(monkeypatch, farm_id, day)
        for programme in (PPR, GOAT_POX):
            assert await _first(farm_id, FIRST[programme], day) is None, (programme, day)
    async with get_sessionmaker()() as db:
        owed = await owed_doses(db, farm_id, animal_ids=[doe])
    assert (doe, PPR) not in owed and (doe, GOAT_POX) not in owed, owed
    # Before kidding + 14 her record's form names a reason, and a dose is refused.
    hrd.pin_routes(monkeypatch, APRIL_15)
    for programme in (PPR, GOAT_POX):
        assert await _form_reasons(client, headers, doe, programme, APRIL_15), programme
        refused = await _own_record(client, headers, doe, programme, APRIL_15)
        assert doe in hrd.deferred_refusal(refused), (programme, refused.text)
    await _kid(client, headers, monkeypatch, record_id, KIDDING_PLUS_14 - timedelta(days=14))
    assert await _bucket(doe) == "RECOVERY"
    hrd.pin_routes(monkeypatch, KIDDING_PLUS_14 - timedelta(days=1))
    for programme in (PPR, GOAT_POX):
        assert await _form_reasons(
            client, headers, doe, programme, KIDDING_PLUS_14 - timedelta(days=1)
        ), programme
    # From kidding + 14 the form names none, and the vet's doses are saved.
    hrd.pin_routes(monkeypatch, KIDDING_PLUS_14)
    for programme in (PPR, GOAT_POX):
        assert await _form_reasons(client, headers, doe, programme, KIDDING_PLUS_14) == [], (
            programme
        )
        saved = await _own_record(client, headers, doe, programme, KIDDING_PLUS_14)
        assert saved.status_code == 201, (programme, saved.text)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 12, 15))
    for programme in (PPR, GOAT_POX):
        (series,) = await hv.rounds(farm_id, SERIES[programme])
        assert doe in await hv.listed(series), programme
        assert (doe, programme) in await coverage(series), programme


async def test_a_corrected_birth_date_lets_the_kids_round_ask_her(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-31 (I25; too young): with the kids' rounds on, a goat recorded
    as an adult is on the 15 March first PPR round and left out as 'Not
    eligible', too young. Her birth date is corrected to 10 December 2026: the
    kids' rounds take her in after the decision, so they ask again, each at
    the right age. April's first-dose round lists her (her ET is overdue),
    and her PPR, due at 4 months on 10 April (past April's window, the 1st
    plus 7 days), is asked by May's first-dose round."""
    headers, farm_id = await hv.farm(client)
    kid = await hv.adult(client, headers, "R31-KID")
    await hv.adult(client, headers, "R31-ADULT")
    await hv.stocked(farm_id, STOCKED)
    await hrd.sweep(monkeypatch, farm_id, MARCH_15)
    hrd.pin_routes(monkeypatch, MARCH_15)
    r1 = await _march_round(farm_id, PPR, [kid])
    await _decide(
        client, headers, r1.id, kid, "NOT_ELIGIBLE", "Too young: milk teeth, about 3 months"
    )
    await hrd.set_animal(kid, date_of_birth=D(2026, 12, 10), estimated_dob=None)

    async def kids_rounds(month: str, *, asking_ppr: bool) -> set[int]:
        listed: set[int] = set()
        for task in await hv.rounds(farm_id, FIRST_DOSE):
            args = task.title_args
            if args.get("month") != month or args.get("year") != 2027:
                continue
            if asking_ppr and PPR not in args.get("components", []):
                continue
            listed |= await hv.listed(task)
        return listed

    await hrd.sweep(monkeypatch, farm_id, APRIL_1)
    assert kid in await kids_rounds("April", asking_ppr=False)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 5, 1))
    assert kid in await kids_rounds("May", asking_ppr=True)


async def test_the_gap_report_names_15_december_for_an_older_decision_with_no_excluded_line(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HV-R1-32 (I20): the farm is stocked on 10 January 2027; male V is 'Not
    eligible' on the 15 January first PPR round, which is skipped. The gap
    report names the 15 December round for him on 20 January (excluded from
    R1) and on 1 October 2027 (no excluded line: R1 is before the month's
    catch-up window, yet his decision still holds him)."""
    script = runpy.run_path(str(SCRIPT), run_name="report_vaccination_gaps_hv_r1_32")
    headers, farm_id = await hv.farm(client)
    vetted = await hv.adult(client, headers, "R32-V", sex="M")
    await hv.adult(client, headers, "R32-P", sex="M")
    await hv.stocked(farm_id, D(2027, 1, 10))
    hv.no_young_stock_rounds(monkeypatch)
    await hrd.sweep(monkeypatch, farm_id, D(2027, 1, 15))
    hrd.pin_routes(monkeypatch, D(2027, 1, 15))
    r1 = await _first(farm_id, hv.PPR_FIRST, D(2027, 1, 15))
    assert r1 is not None and vetted in await hv.listed(r1)
    await _decide(client, headers, r1.id, vetted, "NOT_ELIGIBLE", REACTION)
    await _skip_by_route(client, headers, r1)
    early = await _report_next(script, farm_id, D(2027, 1, 20), PPR)
    late = await _report_next(script, farm_id, D(2027, 10, 1), PPR)
    assert early[vetted] == ((D(2027, 12, 15), hv.PPR_KEY), r1.id), early
    assert late[vetted] == ((D(2027, 12, 15), hv.PPR_KEY), None), late


async def test_the_standing_decision_is_the_owed_waiver(client: httpx.AsyncClient) -> None:
    """HV-R1-33 (I22, one waiver test): for every exclusion kind, on a round
    declaring PPR (with or without PPR coverage for the goat there) or
    declaring FMD only, the goats the first rounds' standing decision holds
    for PPR are exactly the goats the owed rule's waiver ends PPR for: a 'Not
    eligible' or 'No dose owed' on a list declaring PPR she had no coverage
    of there."""
    standing_decision_clause = getattr(health_rounds, "standing_decision_clause", None)
    assert standing_decision_clause is not None, "health_rounds.standing_decision_clause"
    headers, farm_id = await hv.farm(client)
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        owner_id = farm.owner_id
    kinds = ("NOT_ELIGIBLE", "NO_DOSE_OWED", "OTHER", "LEFT_THE_HERD")
    expected: set[int] = set()
    cases = [
        (kind, declares, covered)
        for kind, declares, covered in itertools.product(kinds, (True, False), (True, False))
        if declares or not covered
    ]
    assert len(cases) == 12
    for index, (kind, declares, covered) in enumerate(cases):
        goat = await hv.adult(client, headers, f"R33-{index}", sex="M")
        task_id = await hrd.declared_round(
            farm_id,
            [PPR] if declares else ["FMD"],
            D(2027, 3, 8),
            [goat],
            title=f"Parity case {index}",
        )
        event_id = await dose(farm_id, goat, PPR, D(2027, 3, 8)) if covered else None
        async with get_sessionmaker()() as db:
            if event_id is not None:
                db.add(
                    HealthRoundCoverage(
                        task_id=task_id,
                        animal_id=goat,
                        component=PPR,
                        farm_id=farm_id,
                        health_event_id=event_id,
                    )
                )
                await db.flush()
            db.add(
                HealthRoundExclusion(
                    farm_id=farm_id,
                    task_id=task_id,
                    animal_id=goat,
                    reason=f"Parity case {index}",
                    recorded_by_id=owner_id,
                    exclusion_kind=kind,
                )
            )
            await db.commit()
        if kind in ("NOT_ELIGIBLE", "NO_DOSE_OWED") and declares and not covered:
            expected.add(goat)
    assert len(expected) == 2
    async with get_sessionmaker()() as db:
        standing = set(
            (
                await db.execute(
                    select(Animal.id).where(
                        Animal.farm_id == farm_id, standing_decision_clause(PPR)
                    )
                )
            ).scalars()
        )
        found = await _owed_sources(db, farm_id, animal_ids=None, programmes=[PPR])
        assert found is not None
        waived = {animal for animal, programme in found.waived_until if programme == PPR}
    assert standing == waived == expected, (standing, waived, expected)
