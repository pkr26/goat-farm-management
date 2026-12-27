"""health-fu-05: the go-live safety net, and the repair and report riders.

D1 (P1): the gap report's section 2 (first doses due this month or next,
and the round that asks) named a round that asks for a dose another round
held back on purpose, with no warning. A kids' round that excluded an
animal leaves _asking_round to fall through to any other PENDING round that
still lists it (a herd round, for a kid in its last catch-up month or a
grower on a pre-fix herd round), and section 2 printed that round with no
excluded_from=, so the crew would dose the animal before the vet decided.

D2 (P1) is documentation: go-live step 1 told the owner to exclude an animal
from each kids' round over one claimed seller's dose. An exclusion is per
round and animal, not per vaccine, so that silently dropped the round's
other vaccines. Step 1 now says to record the others first; the round panel
warns before the exclusion is sent (frontend test).

The riders (P2) tighten the go-live repair and report: the ET + HS legacy
title, the departed hand-added count after pass 2, the manual-round note,
SQLAlchemyError, an under-age dose in today's window, the dose date in
--verbose, excluded_series=, the section-4 header, the stop message, and
the docs.

The farm date is pinned to 2026-11-25 (the November catch-up window starts
on 2026-03-06, December's on 2026-04-05; on 2026-07-04 and 2026-08-03 before
hfu-08's 240-day catch-up).
"""

import asyncio
import re
import runpy
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.db import get_sessionmaker
from app.models import Animal, Farm, Task
from app.utils import utcnow

from .conftest import owner_with_farm
from .test_cadence import (
    age_farm_creation,
    freeze_business_date,
    herd_rounds,
    make_animal,
    run_ensure,
)
from .test_hfu_05_independent import (
    _coverage,
    _dose,
    _exclude_by_hand,
    _freeze,
    _line,
    _purchase,
    _task,
)
from .test_hfu_05_independent import _head_round as _head_keyed_round
from .test_hfu_05_independent import _load as _load_repair
from .test_hfu_05_independent import _run as _run_repair
from .test_repair_prefix_herd_rounds import _head_round as _legacy_round
from .test_young_stock_course import ET, FIRST_DOSE, components_of, make_kid, seed_dose
from .type_helpers import Headers, json_int

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS = REPO_ROOT / "docs"
SCRIPTS = REPO_ROOT / "backend" / "scripts"
GAP_SCRIPT = SCRIPTS / "report_vaccination_gaps.py"
REPAIR_SCRIPT = SCRIPTS / "repair_round_quarantine_targets.py"

FARM_DAY = date(2026, 11, 25)
NOV = date(2026, 11, 1)
HS = "Haemorrhagic Septicaemia (HS)"
TITLE = " title_updated=True"


def _load_gaps() -> dict[str, Any]:
    return runpy.run_path(str(GAP_SCRIPT), run_name="health_fu_05_gap_report")


async def _report(
    script: dict[str, Any], farm_id: int, *, as_of: date = FARM_DAY
) -> tuple[Any, list[str]]:
    printed: list[str] = []
    emit: Callable[[str], None] = printed.append
    (gaps,) = await script["report"](get_sessionmaker(), farm_ids=[farm_id], as_of=as_of, emit=emit)
    return gaps, printed


async def _farm(client: httpx.AsyncClient) -> tuple[Headers, int]:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await age_farm_creation(farm_id, date(2025, 1, 1))
    return headers, farm_id


def _section(printed: list[str], title: str) -> list[str]:
    start = next(index for index, line in enumerate(printed) if line.startswith(f"  {title}: "))
    rows: list[str] = []
    for line in printed[start + 1 :]:
        if not line.startswith("    "):
            break
        rows.append(line.strip())
    return rows


def _squash(value: str) -> str:
    return " ".join(value.split())


def _markdown_section(path: Path, heading: str) -> str:
    source = path.read_text(encoding="utf-8")
    level = heading.split(" ", 1)[0]
    match = re.search(
        rf"^{re.escape(heading)}\n(.*?)(?=^#{{1,{len(level)}}} |\Z)", source, re.M | re.S
    )
    assert match is not None, f"{path.name}: no {heading!r}"
    return match.group(1)


def _go_live() -> str:
    return _squash(
        _markdown_section(DOCS / "field-workflows.md", "## Going live with health records")
    )


def _step(flat: str, number: int) -> str:
    start = flat.index(f"{number}. **")
    end = flat.index(f"{number + 1}. **", start)
    return flat[start:end]


async def _four_month_round(farm_id: int) -> int:
    (task,) = [
        task
        for task in await herd_rounds(farm_id, FIRST_DOSE)
        if components_of(task) == ["FMD", "PPR", "Goat Pox"]
    ]
    return task.id


async def _exclude(
    client: httpx.AsyncClient, headers: Headers, task_id: int, animal_id: int, reason: str
) -> None:
    excluded = await client.post(
        f"/api/health/rounds/{task_id}/exclusions",
        json={"animal_ids": [animal_id], "reason": reason},
        headers=headers,
    )
    assert excluded.status_code == 200, excluded.text


# ---------------------------------------------------------------------------
# D1: a section-2 line names the round that held the dose back.
# ---------------------------------------------------------------------------
async def test_a_vet_hold_on_the_kids_round_shows_on_the_herd_rounds_that_still_ask(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The reviewer's probe. KID-LAST, born 2025-11-06, is in the last month
    of its catch-up (4-month date 2026-03-06, in November's window only;
    hfu-08 re-baseline: born 2026-03-05 before the 240-day catch-up), so
    every round that would ask it does: November's 4-month kids' round and
    the PPR and Goat Pox herd rounds. Excluded from the kids' round with
    'Weak, vet to see', its PPR and Goat Pox lines still name the herd rounds
    that ask, and now also the hold, so nobody doses it before the vet has
    seen it.

    herd-vaccines-01-cadence re-baseline: the PPR and Goat Pox herd rounds
    come on 15 December (no November Goat Pox round, no anniversary PPR
    round), so the probe moves one month on: the report and the sweep run on
    15 Dec 2026 and the kid is born 2025-12-06 (4-month date 2026-04-06, in
    December's window only), so December's 4-month kids' round and the
    15 December rounds ask it."""
    script = _load_gaps()
    headers, farm_id = await _farm(client)
    farm_day, month = date(2026, 12, 15), date(2026, 12, 1)
    kid = json_int(
        (await make_kid(client, headers, "KID-LAST", sex="F", born=date(2025, 12, 6)))["id"]
    )
    await make_animal(client, headers, "DOE", date_of_birth="2023-01-15")
    freeze_business_date(monkeypatch, farm_day)
    await run_ensure(farm_id)
    four_month = await _four_month_round(farm_id)
    (ppr_round,) = await herd_rounds(farm_id, "ppr_vaccination_round")
    (pox_round,) = await herd_rounds(farm_id, "goat_pox_round")
    await _exclude(client, headers, four_month, kid, "Weak, vet to see")

    gaps, printed = await _report(script, farm_id, as_of=farm_day)

    due = {item.programme: item for item in gaps.first_doses if item.animal_id == kid}
    assert (due["Goat Pox"].asked_by, due["PPR"].asked_by) == (pox_round.id, ppr_round.id)
    for programme in ("PPR", "Goat Pox"):
        assert due[programme].excluded == script["ExcludedFrom"](
            four_month, month, FIRST_DOSE, "Weak, vet to see", programme
        )
    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    hold = (
        'excluded_from="December 2026" excluded_series=young_stock_first_dose_round '
        'excluded_reason="Weak, vet to see"'
    )
    assert (
        'tag="KID-LAST" bucket=FEMALE_KIDS programme="Goat Pox" first_dose=2026-04-06 '
        f'age_months=12 round="December 2026" series=goat_pox_round {hold}'
    ) in rows
    assert (
        'tag="KID-LAST" bucket=FEMALE_KIDS programme="PPR" first_dose=2026-04-06 '
        f'age_months=12 round="December 2026" series=ppr_vaccination_round {hold}'
    ) in rows

    # main() counts the section-2 lines and says what to do with them.
    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return [gaps]

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", str(farm_id)]) == 0
    err = _squash(capsys.readouterr().err)
    flagged = sum(
        1
        for section in (gaps.missed, gaps.first_doses, gaps.boosters)
        for item in section
        if item.excluded is not None
    )
    assert flagged >= 2
    assert f"{flagged} line(s) with excluded_from=" in err
    assert (
        "On a line with round= (not round=none), that round still asks: ask the vet before "
        "the crew works it, and if the hold stands, exclude the animal from that round too "
        "with the same reason"
    ) in err


async def test_with_no_exclusion_a_section_two_line_names_no_hold(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kid born 2026-03-05 (the probe's kid before hfu-08: in November's
    window, no longer its last catch-up month), not excluded: the kids'
    round asks it, and no line of section 2 carries excluded_from=."""
    script = _load_gaps()
    headers, farm_id = await _farm(client)
    kid = json_int(
        (await make_kid(client, headers, "KID-LAST", sex="F", born=date(2026, 3, 5)))["id"]
    )
    # herd-round-deferrals-and-spacing re-baseline: her ET course is on record,
    # so no kids' ET round asks her ET while the 4-month round asks her FMD
    # (the one deferral rule holds FMD 7 days after an ET ask, CAL-FMD).
    # dated-repeats-and-young-stock-guards re-baseline: the course's second
    # dose carries the vet's yearly date. Without it she is a young female the
    # farm protocol repeats ET for 4 months on (1 October, register
    # KNOWN-GAP), November's booster-and-repeat round asks that ET, and a kid
    # listed for ET in a month gets its FMD the next month (Q6), so the
    # 4-month round would not ask her FMD.
    await seed_dose(farm_id, kid, ET, date(2026, 5, 4))
    await seed_dose(farm_id, kid, ET, date(2026, 6, 1), next_due=date(2027, 6, 1))
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    four_month = await _four_month_round(farm_id)

    gaps, printed = await _report(script, farm_id)

    due = {item.programme: item for item in gaps.first_doses if item.animal_id == kid}
    assert {due[name].asked_by for name in ("FMD", "PPR", "Goat Pox")} == {four_month}
    assert all(item.excluded is None for item in gaps.first_doses)
    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    assert rows
    assert not [row for row in rows if "excluded_from=" in row]
    assert (
        'tag="KID-LAST" bucket=FEMALE_KIDS programme="Goat Pox" first_dose=2026-07-05 '
        'age_months=8 round="November 2026"'
    ) in rows


async def test_a_grower_held_back_from_the_kids_round_over_a_sellers_dose_is_flagged_everywhere(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Path 1. A pre-fix November 2026 Goat Pox round (HEAD's shape: every
    animal listed) lists a grower born 2026-06-25 (4-month date 2026-10-25,
    in November's and December's windows), which the repair's age gate does
    not reach. November's 4-month kids' round lists him for FMD, PPR and Goat
    Pox. The seller says he gave PPR and Goat Pox but has no card, so the
    owner excludes him from the kids' round. His Goat Pox line names the
    pre-fix herd round that still asks, his PPR line December's kids' round
    that will: both carry the hold."""
    script = _load_gaps()
    headers, farm_id = await _farm(client)
    grower = json_int(
        (await make_kid(client, headers, "G-17", sex="M", born=date(2026, 6, 25)))["id"]
    )
    doe = json_int((await make_animal(client, headers, "DOE-17", date_of_birth="2023-02-01"))["id"])
    pre_fix = await _head_keyed_round(farm_id, "Goat Pox", [grower, doe], due=NOV)
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    assert [task.id for task in await herd_rounds(farm_id, "goat_pox_round")] == [pre_fix]
    four_month = await _four_month_round(farm_id)
    reason = "Given by the seller on 2026-09-10 (PPR and Goat Pox), no card"
    await _exclude(client, headers, four_month, grower, reason)

    gaps, printed = await _report(script, farm_id)

    due = {item.programme: item for item in gaps.first_doses if item.animal_id == grower}
    assert (due["Goat Pox"].asked_by, due["Goat Pox"].series) == (pre_fix, "goat_pox_round")
    assert (due["PPR"].asked_by, due["PPR"].round_month) == (None, date(2026, 12, 1))
    rows: dict[str, str] = {}
    for row in _section(printed, script["SECTION_FIRST_DOSES"]):
        found = re.match(r'tag="G-17" .*? programme="([^"]+)"', row)
        if found is not None:
            rows[found.group(1)] = row
    hold = (
        'excluded_from="November 2026" excluded_series=young_stock_first_dose_round '
        f'excluded_reason="{reason}"'
    )
    assert rows["Goat Pox"].endswith(f'round="November 2026" series=goat_pox_round {hold}')
    assert rows["PPR"].endswith(f'round="December 2026" {hold}')
    assert rows["FMD"].endswith(f'round="December 2026" {hold}')


async def test_the_repairs_own_exclusion_is_no_hold_on_a_first_dose_line(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deviation guard. The go-live repair's age gate left a kid born
    2026-07-01 out of a pre-fix September FMD round (still open for an
    undosed doe): too young then, its first doses are the kids' rounds'.
    November's 4-month kids' round asks it for FMD, which is right, so its
    FMD line names no hold: the note's 'exclude the animal from that round
    too' must never reach an age-gated kid's kids' round. A vet's hold
    recorded on that herd round is named as usual."""
    repair = _load_repair()
    script = _load_gaps()
    headers, farm_id = await _farm(client)
    owner_id = await _owner_id(farm_id)
    gated = json_int(
        (await make_kid(client, headers, "KID-GATED", sex="F", born=date(2026, 7, 1)))["id"]
    )
    held = json_int(
        (await make_kid(client, headers, "KID-HELD", sex="F", born=date(2026, 7, 1)))["id"]
    )
    # herd-round-deferrals-and-spacing re-baseline: their ET courses are on
    # record, so no kids' ET round asks their ET while the 4-month round asks
    # their FMD (the one deferral rule holds FMD 7 days after an ET ask).
    for kid in (gated, held):
        await seed_dose(farm_id, kid, ET, date(2026, 8, 30))
        await seed_dose(farm_id, kid, ET, date(2026, 9, 27))
    doe = json_int(
        (await make_animal(client, headers, "DOE-SEPT", date_of_birth="2022-05-01"))["id"]
    )
    september = await _head_keyed_round(farm_id, "FMD", [gated, held, doe], due=date(2026, 9, 1))
    reason = repair["AGE_GATE_REASON"]
    assert reason.endswith(script["REPAIR_REASON_SUFFIX"])
    assert repair["EXCLUSION_REASON"].endswith(script["REPAIR_REASON_SUFFIX"])
    await _exclude_by_hand(farm_id, september, gated, reason, owner_id)
    await _exclude_by_hand(farm_id, september, held, "Weak, vet to see", owner_id)
    freeze_business_date(monkeypatch, FARM_DAY)
    await run_ensure(farm_id)
    four_month = await _four_month_round(farm_id)

    gaps, printed = await _report(script, farm_id)

    due = {
        (item.animal_id, item.programme): item
        for item in gaps.first_doses
        if item.programme == "FMD"
    }
    assert due[(gated, "FMD")].asked_by == four_month
    assert due[(gated, "FMD")].excluded is None
    assert due[(held, "FMD")].excluded == script["ExcludedFrom"](
        september, date(2026, 9, 1), "fmd_vaccination_round", "Weak, vet to see", "FMD"
    )
    rows = _section(printed, script["SECTION_FIRST_DOSES"])
    assert (
        'tag="KID-GATED" bucket=FEMALE_KIDS programme="FMD" first_dose=2026-11-01 '
        'age_months=4 round="November 2026"'
    ) in rows
    assert not [row for row in rows if "KID-GATED" in row and "excluded_from=" in row]
    assert (
        'tag="KID-HELD" bucket=FEMALE_KIDS programme="FMD" first_dose=2026-11-01 '
        'age_months=4 round="November 2026" excluded_from="September 2026" '
        'excluded_series=fmd_vaccination_round excluded_reason="Weak, vet to see"'
    ) in rows


# ---------------------------------------------------------------------------
# D2 and the step-3 riders: the go-live checklist.
# ---------------------------------------------------------------------------
def test_step_one_excludes_from_every_round_that_asks_and_keeps_the_other_vaccines() -> None:
    """hfu-08 re-baseline (register Q2: record documented doses with their real
    dates; undocumented claims are vaccinated, not excluded). Step 1 had the
    owner exclude an animal from each round that listed it over a seller's
    claimed dose with no card, after giving the round's other vaccines; it
    now has the crew give it every dose its rounds list it for, so no step-1
    exclusion can drop a round's other vaccines."""
    step = _step(_go_live(), 1)
    for sentence in (
        "A seller's dose with no card or no reliable date is not recorded, and the animal is "
        "vaccinated, not excluded: give it each dose its rounds list it for, as for a goat "
        "never vaccinated",
        "a grower in the 4-month kids' round (FMD, PPR and Goat Pox) whose seller says he gave "
        "PPR but has no card gets all three vaccines through the round.",
    ):
        assert sentence in step, sentence
    for gone in (
        "exclude the animal from each kids' round that lists it",
        "exclude the animal from each round that lists it for that vaccine",
        "then exclude it with a reason naming only the claimed vaccine",
    ):
        assert gone not in step, gone


def test_step_three_explains_a_hold_on_a_line_with_a_round() -> None:
    step = _step(_go_live(), 3)
    first_doses = step[
        step.index("**First doses due this month or next, and the round that asks**") : step.index(
            "**Booster rounds this month or next**"
        )
    ]
    assert (
        "On a line with `excluded_from=`, the round in `round=` still asks: ask the vet before "
        "the crew works it, and if the hold stands, exclude the animal from that round too, "
        "with the same reason"
    ) in first_doses
    # R15: the excluding round's series has its own key.
    assert "`excluded_series=`" in step
    assert "its month, its `series=` and `excluded_reason=`" not in step
    # R17: the adult rule above already covers adults.
    assert "it is an adult," not in step
    # R19: the repair's own exclusions are not a vet's hold.
    assert (
        "An `excluded_reason=` ending “repair, approved by the farm owner)” was recorded by "
        "the go-live repair (step 2), not by the vet"
    ) in step


def test_step_two_dry_run_lists_the_animals() -> None:
    step = _step(_go_live(), 2)
    commands = re.findall(r"repair_round_quarantine_targets\.py((?: --[\w-]+(?: \d+)?)*)", step)
    assert len(commands) == 2, step
    dry_runs = [flags for flags in commands if "--apply" not in flags]
    assert dry_runs == [" --farm-id 7 --verbose"], commands


# ---------------------------------------------------------------------------
# R15, R16, R18: the report's keys, header and stop message.
# ---------------------------------------------------------------------------
def test_the_excluded_series_key_and_the_adult_doses_header() -> None:
    script = _load_gaps()
    next_round = script["NextHerdRound"](date(2027, 11, 1), "goat_pox_round")
    excluded = script["ExcludedFrom"](11, NOV, "goat_pox_round", "Late pregnancy", "Goat Pox")
    past = script["PastBooster"](
        2,
        "P",
        "MALE_KIDS",
        "Goat Pox",
        date(2026, 4, 10),
        date(2026, 5, 5),
        10,
        False,
        next_round,
        excluded,
    )
    doe_fmd = script["PastBooster"](
        3, "D", "FOUNDATION", "FMD", date(2026, 3, 2), date(2026, 3, 27), 46, True, next_round
    )
    doe_et = script["PastBooster"](
        3, "D", "FOUNDATION", ET, date(2026, 3, 2), date(2026, 3, 27), 46, True, next_round
    )
    gaps = script["FarmGaps"](7, FARM_DAY, (), (), (), (past, doe_fmd, doe_et))

    printed = script["lines"](gaps)

    assert "  4. Single doses past the booster rounds: 3 (adult doses: 2)" in printed
    row, adults = _section(printed, script["SECTION_PAST_BOOSTERS"])
    # The closing line still counts the adults (one doe), by vaccine.
    assert adults.startswith(f"adults: 1 (FMD: 1, {ET}: 1), not listed")
    assert row.endswith(
        'next_herd_round=2027-11-01 series=goat_pox_round excluded_from="November 2026" '
        'excluded_series=goat_pox_round excluded_reason="Late pregnancy"'
    )
    assert row.count(" series=") == 1


async def test_a_failure_after_the_farm_listing_says_no_farm_was_reported(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """R18: the farm listing finished and the first farm's read failed."""
    script = _load_gaps()
    _headers, farm_id = await _farm(client)

    async def failing(*_args: Any, **_kwargs: Any) -> Any:
        raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))

    monkeypatch.setitem(script["report"].__globals__, "farm_gaps", failing)

    assert await asyncio.to_thread(script["main"], ["--farm-id", str(farm_id)]) == 2

    err = capsys.readouterr().err
    assert "Vaccination gap report stopped before the first farm's report:" in err
    assert "nothing was written" in err
    assert "did not start" not in err
    assert "Traceback" not in err


@pytest.mark.parametrize("script_path", [GAP_SCRIPT, REPAIR_SCRIPT], ids=["gaps", "repair"])
def test_a_pool_timeout_ends_in_one_line(
    script_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R7: an SQLAlchemy error outside DBAPIError (a pool timeout) is one
    line and exit code 2, like a connection failure."""
    script = runpy.run_path(str(script_path), run_name="health_fu_05_timeout")

    async def timing_out(**_kwargs: Any) -> Any:
        raise PoolTimeoutError("QueuePool limit of size 5 overflow 10 reached")

    monkeypatch.setitem(script["main"].__globals__, "_run", timing_out)
    assert script["main"](["--farm-id", "7"]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1, err
    assert "did not start: QueuePool limit" in err


# ---------------------------------------------------------------------------
# Repair riders.
# ---------------------------------------------------------------------------
async def test_a_legacy_et_hs_round_says_which_kids_the_kids_rounds_take(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R4: the kids' rounds give ET, not HS, so an unkeyed ET + HS round's
    new title names ET as the vaccine young kids get there, as the keyed
    template does. An unkeyed FMD round keeps the general wording."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = json_int((await make_animal(client, headers, "FU05-ETHS"))["id"])
    et_hs = await _legacy_round(
        farm_id, "ET + HS pre-monsoon round (2026) — all animals", [doe], due=date(2026, 5, 1)
    )
    fmd = await _legacy_round(
        farm_id,
        "FMD vaccination round (September 2026) — all animals; close via a bucket/batch "
        "vaccine health event",
        [doe],
        due=date(2026, 9, 1),
    )
    _freeze(monkeypatch, script, date(2026, 12, 10))

    _totals, lines = await _run_repair(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, et_hs, suffix=TITLE), _line(farm_id, fmd, suffix=TITLE)]
    assert (await _task(et_hs)).title == (
        "ET + HS pre-monsoon round (2026) — listed animals only "
        "(kids too young for ET get it in the kids' rounds)"
    )
    assert (await _task(fmd)).title == (
        "FMD vaccination round (September 2026) — listed animals only (young kids get it in "
        "the kids' rounds); close via a bucket/batch vaccine health event"
    )


async def test_a_departed_hand_added_animal_the_repair_credits_is_not_reported(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R5, the reviewer's probe: an unkeyed PPR round due 2026-03-01; a doe
    added by hand with a reason was dosed on 2026-04-02 and then sold. The
    repair credits her dose (given since the round fell due), so she is no
    longer an open target to exclude: neither the dry-run nor --apply reports
    departed_added_by_hand, and the owner is not told to exclude her."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    owner_id = await _owner_id(farm_id)
    undosed = json_int((await make_animal(client, headers, "FU05-UNDOSED"))["id"])
    sold = json_int((await make_animal(client, headers, "FU05-SOLD"))["id"])
    event = await _dose(farm_id, sold, "PPR", date(2026, 4, 2))
    task_id = await _legacy_round(
        farm_id,
        "PPR annual vaccination round (2026) — all animals",
        [undosed, sold],
        due=date(2026, 3, 1),
        added_by_hand={sold: owner_id},
    )
    async with get_sessionmaker()() as db:
        await db.execute(
            update(Animal)
            .where(Animal.id == sold)
            .values(status="SOLD", status_date=date(2026, 6, 1))
        )
        await db.commit()
    _freeze(monkeypatch, script, date(2026, 12, 10))

    for apply in (False, True):
        lines: list[str] = []
        totals = await script["repair"](
            get_sessionmaker(), apply=apply, farm_ids=[farm_id], emit=lines.append, verbose=True
        )
        assert lines[0] == _line(farm_id, task_id, credited=1, suffix=TITLE), lines
        assert not [line for line in lines if "departed_added_by_hand" in line], lines
        assert totals.rounds_departed_added_by_hand == 0
    assert await _coverage(task_id) == [(sold, "PPR", event)]


async def test_an_under_age_dose_in_todays_window_is_not_credited(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R8: a kid born 2026-03-20 had PPR on 2026-06-01, before the course
    counts a PPR dose (7 days before its 4-month date since health-07:
    2026-07-13). On 2026-11-28 today's 18-month window reaches the dose, but
    it is no valid dose: the pre-fix PPR round keeps asking the kid, now old
    enough, for one. A doe dosed the same day is credited."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    kid = json_int(
        (await make_kid(client, headers, "FU05-KID", sex="F", born=date(2026, 3, 20)))["id"]
    )
    doe = json_int((await make_animal(client, headers, "FU05-DOE"))["id"])
    await _dose(farm_id, kid, "PPR", date(2026, 6, 1))
    doe_dose = await _dose(farm_id, doe, "PPR", date(2026, 6, 1))
    task_id = await _head_keyed_round(farm_id, "PPR", [kid, doe], due=date(2026, 6, 15))
    _freeze(monkeypatch, script, date(2026, 11, 28))

    _totals, lines = await _run_repair(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, credited=1, suffix=TITLE)]
    assert await _coverage(task_id) == [(doe, "PPR", doe_dose)]
    assert (await _task(task_id)).status == "PENDING"
    progress = await client.get(f"/api/health/rounds/{task_id}", headers=headers)
    assert progress.status_code == 200, progress.text
    assert progress.json()["remaining_units"] == 1


async def test_an_under_age_dose_does_not_prime_a_lone_dose_in_todays_window(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R8, the priming half: a kid born 2026-05-01 had FMD at six weeks
    (2026-06-12, no valid dose) and its first valid FMD on 2026-09-20. For
    the course that is a lone priming dose whose booster came on 2026-10-18,
    so the open FMD round's dose is that booster. Today's 3-month window
    reaches the valid dose; the under-age one must not count as its primer."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    kid = json_int(
        (await make_kid(client, headers, "FU05-PRIME", sex="M", born=date(2026, 5, 1)))["id"]
    )
    await _dose(farm_id, kid, "FMD", date(2026, 6, 12))
    await _dose(farm_id, kid, "FMD", date(2026, 9, 20))
    task_id = await _head_keyed_round(farm_id, "FMD", [kid], due=date(2026, 9, 1))
    _freeze(monkeypatch, script, date(2026, 11, 28))

    _totals, lines = await _run_repair(script, [farm_id], apply=True)

    assert lines == [_line(farm_id, task_id, suffix=TITLE)]
    assert await _coverage(task_id) == []


async def test_verbose_shows_each_credited_doses_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R9: the owner can check each credit against the animal's record."""
    script = _load_repair()
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    doe = json_int((await make_animal(client, headers, "FU05-V-DOE"))["id"])
    dosed = json_int((await make_animal(client, headers, "FU05-V-DOSED"))["id"])
    for name in (ET, HS):
        await _dose(farm_id, dosed, name, date(2025, 11, 2))
        await _dose(farm_id, dosed, name, date(2026, 10, 30))
    task_id = await _head_keyed_round(farm_id, "ET+HS", [doe, dosed], due=date(2026, 5, 1))
    _freeze(monkeypatch, script, date(2026, 11, 28))
    lines: list[str] = []

    await script["repair"](
        get_sessionmaker(), apply=False, farm_ids=[farm_id], emit=lines.append, verbose=True
    )

    assert lines[0] == _line(farm_id, task_id, credited=2, suffix=TITLE)
    assert f"  credited: FU05-V-DOSED ({ET}, 2026-10-30), FU05-V-DOSED ({HS}, 2026-10-30)" in lines


def test_the_manual_round_note_says_what_was_recorded(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """R6: only the arrivals are left for the owner; the other passes ran."""
    script = _load_repair()

    def fake_run(coroutine: Any) -> object:
        coroutine.close()
        return script["RepairTotals"](rounds_scanned=2, rounds_manual=2)

    monkeypatch.setitem(script["main"].__globals__, "asyncio", SimpleNamespace(run=fake_run))
    assert script["main"](["--farm-id", "7"]) == 0
    err = _squash(capsys.readouterr().err)
    assert (
        "2 round(s) need a manual decision about their purchase-batch arrivals, which were left "
        "listed; the other changes on their lines were recorded (--apply) or would be (dry-run)."
    ) in err
    assert "were left unchanged" not in err


async def _owner_id(farm_id: int) -> int:
    async with get_sessionmaker()() as db:
        farm = await db.get(Farm, farm_id)
        assert farm is not None
        return farm.owner_id


# ---------------------------------------------------------------------------
# Doc riders.
# ---------------------------------------------------------------------------
def test_the_age_gate_wording_says_known_or_estimated_birth_date() -> None:
    """R11: the age gate reads the date of birth, else the estimated one."""
    for path in (
        DOCS / "clinical-signoff.md",
        REPO_ROOT / "backend" / "app" / "services" / "young_stock.py",
        REPO_ROOT / "backend" / "app" / "services" / "health_rounds.py",
        GAP_SCRIPT,
    ):
        flat = _squash(path.read_text(encoding="utf-8"))
        assert not re.search(r"\ba known birth date\b", flat), path.name
        assert "known or estimated birth date" in flat, path.name


def test_the_deployment_notes_carry_the_manual_round_and_stuck_batch_advice() -> None:
    notes = _squash(_markdown_section(DOCS / "deployment.md", "## Upgrade notes"))
    # R10: the age gate's kids on a manual ET + HS round.
    assert (
        "Arrival kids under 4 months were left out of the ET + HS round by the age gate: they "
        "get ET from the kids' rounds and HS at the next May round"
    ) in notes
    assert "### Batches in quarantine with no release duty" in notes


def test_the_signoff_sheet_and_domain_model_describe_the_repair_and_report() -> None:
    signoff = _squash((DOCS / "clinical-signoff.md").read_text(encoding="utf-8"))
    assert (
        "Q1's credit window, credit_open_rounds' rule for each dose given on or after a "
        "round's due date, and the Q5 and Q6 age gates; open rounds also get the fixed code's "
        "title."
    ) in signoff
    domain = _squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    assert "lists both kinds of gap" not in domain
    for phrase in (
        "first doses no round will ask",
        "first doses due this or next month, with the round that asks",
        "boosters due, with the round that asks",
        "lone doses past the booster rounds",
        "kids too young for ET get it in the kids' rounds",
    ):
        assert phrase in domain, phrase


_STUCK_BATCH_HEADING = "### Batches in quarantine with no release duty"


async def test_the_stuck_batch_query_lists_only_a_batch_with_no_pending_release(
    client: httpx.AsyncClient,
) -> None:
    """R20: the read-only go-live check in docs/deployment.md, run as written.
    A batch whose release duty was closed by hand in the database (only
    legacy data or a hand edit can do it) is listed; a batch whose release is
    still pending is not."""
    section = _markdown_section(DOCS / "deployment.md", _STUCK_BATCH_HEADING)
    blocks = re.findall(r"```sql\n(.*?)```", section, re.S)
    assert len(blocks) == 1, section
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    stuck, stuck_animals = await _purchase(client, headers, date(2026, 11, 20), count=2)
    pending, _pending_animals = await _purchase(client, headers, date(2026, 11, 21), count=1)
    async with get_sessionmaker()() as db:
        released = await db.execute(
            update(Task)
            .where(
                Task.farm_id == farm_id,
                Task.purchase_batch_id == stuck,
                Task.category == "BUCKET_MOVE",
                Task.auto_generated.is_(True),
            )
            .values(status="SKIPPED", skipped_at=utcnow(), skip_reason="Closed by hand")
        )
        assert released.rowcount == 1  # type: ignore[attr-defined]
        await db.commit()
    async with get_sessionmaker()() as db:
        tags = sorted(
            (await db.execute(select(Animal.tag_number).where(Animal.id.in_(stuck_animals))))
            .scalars()
            .all()
        )
        await db.execute(text("SET TRANSACTION READ ONLY"))
        rows = (await db.execute(text(blocks[0]))).mappings().all()
        await db.rollback()
    mine = [dict(row) for row in rows if row["farm_id"] == farm_id]
    assert [row["purchase_batch_id"] for row in mine] == [stuck]
    assert mine[0]["goats_in_quarantine"] == 2
    assert mine[0]["tags"] == ", ".join(tags)
    assert pending not in {row["purchase_batch_id"] for row in mine}
