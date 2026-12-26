"""hfu-08 verification round 2: the round's own dose, and a juvenile dose's date.

Two defects of the round-1 repair, both fixed in the herd credit's twins
(services/health_rounds.herd_window_credit and _recent_dose_conditions):

* A dose given while a herd round is open, with a vet-set booster or repeat
  date 28 days or less after it (the farm vet restarting a lapsed FMD or ET
  course while the March or May round is open), did not close that round's
  ask. credit_open_rounds judges such a dose as of its own day, and the
  dated-repeat rule asked any date within 28 days of that day, so the round
  went on listing a goat dosed that week; a second dose days later counts for
  nothing (doses less than 14 days apart are one dose, register H07-VALUES).
  Now a latest dose dated on the day the round judges is the round's own dose
  and counts whatever its date: through credit_open_rounds, a void's
  re-credit of an open round, and on the day a round is declared (a dose
  given that morning counts whether it was recorded before or after the
  round was declared). A dose from before that day is judged as before.
* A kid's PPR or Goat Pox dose given under 6 months, with the vet's 7-month
  second-dose date on it, was re-dosed by a round before 7 months: the
  dated-repeat floor ran before the juvenile rule (register Q1, Q6: "second
  PPR + pox at 7 months for a first dose under 6 months"). Now the juvenile
  rule alone decides a juvenile dose: it counts while the animal is under 7
  months and the vet's date, if any, is after the round.

Every business date is pinned: snapshots by an explicit day and snapshot_at,
records and voids through tests/business_day.pin_business_day.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx
import pytest

from app.services.health import SEEDED_PROGRAMMES, DoseRecord, ProgrammeEvidence
from app.services.health_rounds import (
    JUVENILE_CREDIT_MAX_AGE_MONTHS,
    JUVENILE_DOSE_MAX_AGE_MONTHS,
    herd_window_credit,
    reach_threshold,
)
from app.utils import add_months

from .business_day import farm_morning, pin_business_day
from .conftest import owner_with_farm
from .test_health_event_void import (
    catch_up_rounds,
    catch_up_sets,
    close_round,
    declared_round,
    preview,
    unasked_lines,
    vaccine,
    voided_ok,
)
from .test_hfu_02_release_rounds import (
    ET_HS_TITLE,
    PPR_TITLE,
    coverage,
    herd_round,
    targets,
    task_row,
)
from .test_hfu_08_dated_repeat_repair import asking_rounds, breeding_buck
from .test_hfu_08_independent import (
    FMD_TITLE,
    GOAT_POX_TITLE,
    History,
    Round,
    anchor_credits,
    animal_for,
    g,
    ppr,
    pure_credits,
)
from .test_young_stock_course import seed_dose
from .type_helpers import JsonObject, json_object

D = date
ET = "Enterotoxaemia (ET)"
FMD_KEY = "fmd_vaccination_round"
ET_HS_KEY = "et_hs_premonsoon_round"
PPR_KEY = "ppr_vaccination_round"
SPEC = {programme.name: programme for programme in SEEDED_PROGRAMMES}


def restart(day: date, gap: int) -> dict[str, Any]:
    """The farm vet's next-due date ``gap`` days after a restart dose of
    ``day`` (the record route asks the vet's word below 21 days, hfu-16)."""
    extra: dict[str, Any] = {
        "next_due_date": (day + timedelta(days=gap)).isoformat(),
        "next_due_authority": "Farm vet: course restarted",
    }
    if gap < 21:
        extra["next_due_short_acknowledged"] = True
    return extra


def void_outcome(body: JsonObject) -> tuple[object, object]:
    return catch_up_sets(body), unasked_lines(body)


# ---------------------------------------------------------------------------
# A dose given while the round is open: any booster or repeat date
# ---------------------------------------------------------------------------
OPEN_ROUNDS: dict[str, tuple[str, str, date, date]] = {
    "FMD": (FMD_KEY, FMD_TITLE, D(2026, 3, 1), D(2026, 3, 5)),
    ET: (ET_HS_KEY, ET_HS_TITLE, D(2026, 5, 1), D(2026, 5, 6)),
}


@pytest.mark.parametrize("programme", ["FMD", ET], ids=["march-fmd", "may-et"])
async def test_a_dose_given_while_the_round_is_open_covers_it_with_a_short_booster_date(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, programme: str
) -> None:
    """Four breeding bucks whose FMD (ET) course of March 2024 has lapsed
    are listed by the open 1 March (1 May) 2026 round. Days later the farm
    vet restarts each course on its own, through the health form, with the
    booster 14, 21, 28 or 29 days on (14 with the vet's word, hfu-16). Each
    dose is the round's own (credit_open_rounds judges it as of its day), so
    the round covers every buck and no open round still asks him for it."""
    key, title, round_day, dose_day = OPEN_ROUNDS[programme]
    pin_business_day(monkeypatch, dose_day)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    bucks: dict[int, int] = {}
    for gap in (14, 21, 28, 29):
        buck = await breeding_buck(client, headers, f"RESTART-{gap}")
        await seed_dose(farm_id, buck, programme, D(2024, 3, 1))
        await seed_dose(farm_id, buck, programme, D(2024, 3, 29))
        bucks[gap] = buck
    task_id = await declared_round(
        farm_id,
        title=title,
        title_key=key,
        on=round_day,
        title_args={
            "year": round_day.year,
            "month": "March" if programme == "FMD" else "May",
            "due_date": round_day.isoformat(),
        },
    )
    assert set(bucks.values()) <= set(await targets(task_id))
    declared = await coverage(task_id)
    assert all((buck, programme) not in declared for buck in bucks.values())
    doses = {
        gap: await vaccine(
            client,
            headers,
            buck,
            dose_day,
            target=programme,
            template=programme,
            **restart(dose_day, gap),
        )
        for gap, buck in bucks.items()
    }
    covered = await coverage(task_id)
    assert {gap: covered.get((buck, programme)) for gap, buck in bucks.items()} == doses
    for buck in bucks.values():
        assert await asking_rounds(farm_id, buck, programme) == []


async def test_a_dose_given_on_the_rounds_day_counts_whether_recorded_before_or_after(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two breeding bucks with a lapsed FMD course; on 1 March 2026 the vet
    restarts both, with the booster 21 days on. One dose is recorded before
    the March round is declared that day (its snapshot judges it), the other
    after (credit_open_rounds judges it): the round covers both, and the
    void's herd rule for a closed round (herd_anchor_credit, anchored on the
    day the round took them in) counts both too."""
    round_day = D(2026, 3, 1)
    pin_business_day(monkeypatch, round_day)
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    first_buck = await breeding_buck(client, headers, "RECORDED-BEFORE")
    second_buck = await breeding_buck(client, headers, "RECORDED-AFTER")
    for buck in (first_buck, second_buck):
        await seed_dose(farm_id, buck, "FMD", D(2024, 3, 1))
        await seed_dose(farm_id, buck, "FMD", D(2024, 3, 29))
    before = await vaccine(
        client,
        headers,
        first_buck,
        round_day,
        target="FMD",
        template="FMD",
        **restart(round_day, 21),
    )
    march = await declared_round(
        farm_id,
        title=FMD_TITLE,
        title_key=FMD_KEY,
        on=round_day,
        title_args={"year": 2026, "month": "March", "due_date": "2026-03-01"},
    )
    assert {first_buck, second_buck} <= set(await targets(march))
    after = await vaccine(
        client,
        headers,
        second_buck,
        round_day,
        target="FMD",
        template="FMD",
        **restart(round_day, 21),
    )
    covered = await coverage(march)
    assert covered.get((first_buck, "FMD")) == before
    assert covered.get((second_buck, "FMD")) == after
    assert await anchor_credits(farm_id, "FMD", [first_buck, second_buck], round_day) == {
        first_buck: before,
        second_buck: after,
    }


@pytest.mark.parametrize("closed", [False, True], ids=["open-round", "closed-round"])
@pytest.mark.parametrize("gap", [14, 21, 28])
async def test_voiding_a_duplicate_leaves_the_vets_restart_dose_covering_the_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, gap: int, closed: bool
) -> None:
    """A breeding buck with a lapsed FMD course is listed by the 1 March 2026
    round. A dose entered for him on 5 March covers it; on 6 March the farm
    vet restarts his course, with the booster ``gap`` days on. The 5 March
    entry was for another goat and is voided on 10 March.

    * Open round: the void's re-credit (health_void._recredit_open_rounds,
      credit_open_rounds' rule as of each dose's day) finds the vet's dose,
      the round's own, and the round stays covered by it.
    * Closed round: the void's herd rule (herd_anchor_credit, the pure twin)
      counts the vet's dose, given after the round took him in, so the void
      issues no catch-up.

    Either way the void and its preview report nothing to ask again."""
    pin_business_day(monkeypatch, D(2026, 3, 10))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await breeding_buck(client, headers, "RESTARTED-BUCK")
    await seed_dose(farm_id, buck, "FMD", D(2024, 3, 1))
    await seed_dose(farm_id, buck, "FMD", D(2024, 3, 29))
    # A goat the round still asks, so it stays open until it is closed.
    herd = await breeding_buck(client, headers, "HERD-BUCK")
    march = await declared_round(
        farm_id,
        title=FMD_TITLE,
        title_key=FMD_KEY,
        on=D(2026, 3, 1),
        title_args={"year": 2026, "month": "March", "due_date": "2026-03-01"},
    )
    assert {buck, herd} <= set(await targets(march))
    duplicate = await vaccine(client, headers, buck, D(2026, 3, 5), target="FMD", template="FMD")
    assert (await coverage(march))[(buck, "FMD")] == duplicate
    vet_dose = await vaccine(
        client,
        headers,
        buck,
        D(2026, 3, 6),
        target="FMD",
        template="FMD",
        product="Restart vial",
        **restart(D(2026, 3, 6), gap),
    )
    assert (await coverage(march))[(buck, "FMD")] == duplicate
    if closed:
        await close_round(march)
    assert (await task_row(march)).status == ("DONE" if closed else "PENDING")
    previewed = await preview(client, headers, duplicate)
    assert previewed.status_code == 200, previewed.text
    body = await voided_ok(client, headers, duplicate, reason="Entered on the wrong goat")
    assert void_outcome(json_object(previewed.json())) == void_outcome(body) == ([], [])
    assert await catch_up_rounds(farm_id) == []
    if not closed:
        assert (await coverage(march)).get((buck, "FMD")) == vet_dose
    assert await asking_rounds(farm_id, buck, "FMD") == []


# ---------------------------------------------------------------------------
# A juvenile dose's vet date: the juvenile rule decides
# ---------------------------------------------------------------------------
# Kids born 1 January 2026: 4 months on 1 May, 6 months on 1 July, 7 months
# on 1 August. A PPR round declared on 1 June looks to 15 December (T = 17
# November 2026), so the dated-repeat floor would ask any date before then.
JUNE_PPR = (
    History("kid-vet-7-months", (ppr(D(2026, 5, 1), D(2026, 8, 1)),), 0, born=D(2026, 1, 1)),
    History("kid-no-vet", (ppr(D(2026, 5, 1)),), 0, born=D(2026, 1, 1)),
    History("kid-vet-a-day-after", (ppr(D(2026, 5, 1), D(2026, 6, 2)),), 0, born=D(2026, 1, 1)),
    # The vet's own date has come or passed: the vet-ordered dose is due.
    History("kid-vet-on-the-day", (ppr(D(2026, 5, 1), D(2026, 6, 1)),), None, born=D(2026, 1, 1)),
    History("kid-vet-passed", (ppr(D(2026, 5, 1), D(2026, 5, 25)),), None, born=D(2026, 1, 1)),
    # An adult with the same doses is judged by the dated-repeat floor.
    History("adult-vet-1-august", (ppr(D(2026, 5, 1), D(2026, 8, 1)),), None),
)
# 1 August 2026: the kid born 1 January is 7 months old, so the juvenile
# rule asks its second dose whatever the vet's date; one born a day later is
# not yet 7 months.
AUGUST_PPR = (
    History(
        "kid-7-months-vet-ahead", (ppr(D(2026, 5, 1), D(2026, 9, 1)),), None, born=D(2026, 1, 1)
    ),
    History("kid-7-months-no-vet", (ppr(D(2026, 5, 1)),), None, born=D(2026, 1, 1)),
    History("kid-day-short-vet-ahead", (ppr(D(2026, 5, 2), D(2026, 8, 2)),), 0, born=D(2026, 1, 2)),
    History(
        "kid-day-short-vet-passed", (ppr(D(2026, 5, 2), D(2026, 7, 30)),), None, born=D(2026, 1, 2)
    ),
)
# 15 December 2026: an early-B kid born 1 June 2026, dosed at 4 months on
# 1 October with the vet's 7-month date (1 January 2027), is 6.5 months old.
DECEMBER_PPR = (
    History(
        "early-b-kid-vet-7-months", (ppr(D(2026, 10, 1), D(2027, 1, 1)),), 0, born=D(2026, 6, 1)
    ),
    History("early-b-kid-no-vet", (ppr(D(2026, 10, 1)),), 0, born=D(2026, 6, 1)),
    History(
        "kid-past-7-months-vet-ahead",
        (ppr(D(2026, 9, 1), D(2027, 1, 15)),),
        None,
        born=D(2026, 5, 1),
    ),
)
# 1 November 2026 Goat Pox round (current cadence; floor 30 November): a kid
# born 15 April 2026, dosed at 4 months on 20 August, with the vet's 7-month
# date of 15 November.
NOVEMBER_GOAT_POX = (
    History(
        "pox-kid-vet-7-months",
        (g("Goat Pox", D(2026, 8, 20), D(2026, 11, 15)),),
        0,
        born=D(2026, 4, 15),
    ),
    History(
        "pox-kid-vet-passed",
        (g("Goat Pox", D(2026, 8, 20), D(2026, 10, 25)),),
        None,
        born=D(2026, 4, 15),
    ),
)

JUVENILE_ROWS: dict[str, tuple[Round, tuple[History, ...]]] = {
    "june-ppr": (
        Round("PPR", PPR_TITLE, PPR_KEY, D(2026, 6, 1), {"year": 2026, "due_date": "2026-06-01"}),
        JUNE_PPR,
    ),
    "august-ppr": (
        Round("PPR", PPR_TITLE, PPR_KEY, D(2026, 8, 1), {"year": 2026, "due_date": "2026-08-01"}),
        AUGUST_PPR,
    ),
    "december-ppr": (
        Round("PPR", PPR_TITLE, PPR_KEY, D(2026, 12, 15), {"year": 2026, "due_date": "2026-12-15"}),
        DECEMBER_PPR,
    ),
    "november-goat-pox": (
        Round(
            "Goat Pox",
            GOAT_POX_TITLE,
            "goat_pox_round",
            D(2026, 11, 1),
            {"year": 2026, "month": "November", "due_date": "2026-11-01"},
        ),
        NOVEMBER_GOAT_POX,
    ),
}


@pytest.mark.parametrize("round_name", sorted(JUVENILE_ROWS))
async def test_a_juvenile_dose_with_a_vet_date_follows_the_juvenile_rule(
    client: httpx.AsyncClient, round_name: str
) -> None:
    """The SQL rule (precredit_recent_coverage), its pure twin
    (herd_window_credit over the schedule's evidence loader, with the kid's
    birth date) and the register agree on every row, and the round lists
    every animal."""
    round_spec, histories = JUVENILE_ROWS[round_name]
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    animals: dict[str, int] = {}
    dose_ids: dict[str, list[int]] = {}
    for index, history in enumerate(histories):
        animal_id = await animal_for(client, headers, history, index)
        animals[history.label] = animal_id
        dose_ids[history.label] = [
            await seed_dose(farm_id, animal_id, given.template, given.on, next_due=given.vet)
            for given in history.doses
        ]
    task_id = await herd_round(
        farm_id,
        title_key=round_spec.title_key,
        title=round_spec.title,
        snapshot_day=round_spec.day,
        snapshot_at=farm_morning(round_spec.day),
        title_args=round_spec.title_args,
    )
    assert set(animals.values()) <= set(await targets(task_id))
    sql = await coverage(task_id)
    pure = await pure_credits(farm_id, round_spec.programme, list(animals.values()), round_spec.day)
    wrong: list[str] = []
    for history in histories:
        animal_id = animals[history.label]
        expected = None if history.credited is None else dose_ids[history.label][history.credited]
        got_sql = sql.get((animal_id, round_spec.programme))
        got_pure = pure[animal_id]
        if (got_sql, got_pure) != (expected, expected):
            wrong.append(f"{history.label}: expected {expected}, sql {got_sql}, pure {got_pure}")
    assert not wrong, "\n".join(wrong)


JUVENILE_BIRTHS = (D(2026, 1, 1), D(2026, 1, 31), D(2026, 3, 31), D(2026, 6, 15), D(2026, 8, 31))


def test_a_juvenile_dose_is_judged_by_the_juvenile_rule_alone() -> None:
    """The pure twin over kids born on a month's first and last days: a
    lone PPR or Goat Pox dose from 3 months 23 days to the day before 6
    months, rounds every third day from that dose to 10 months of age, and
    vet dates around the dose's booster spacings, the round, 7 months and
    the reach threshold. The dose is credited on its own day (the round's
    own dose); otherwise exactly while the kid is under 7 months and the
    vet's date, if any, is after the round."""
    wrong: list[str] = []
    checked = 0
    for name in ("PPR", "Goat Pox"):
        spec = SPEC[name]
        assert spec.juvenile_revaccination and not spec.booster_weeks
        for born in JUVENILE_BIRTHS:
            six = add_months(born, JUVENILE_DOSE_MAX_AGE_MONTHS)
            seven = add_months(born, JUVENILE_CREDIT_MAX_AGE_MONTHS)
            doses_on = (
                add_months(born, 4) - timedelta(days=7),
                add_months(born, 4),
                add_months(born, 5),
                six - timedelta(days=1),
            )
            for dose_on in doses_on:
                day = dose_on
                while day <= add_months(born, 10):
                    threshold = reach_threshold(name, day, spec.repeat_months)
                    assert threshold is not None
                    vets: set[date | None] = {None}
                    vets.update(
                        dose_on + timedelta(days=offset) for offset in (14, 21, 28, 60, 400)
                    )
                    vets.update(day + timedelta(days=offset) for offset in (-1, 0, 1, 28, 29))
                    vets.update(seven + timedelta(days=offset) for offset in (-1, 0, 1))
                    vets.update(threshold + timedelta(days=offset) for offset in (-1, 0))
                    for vet in vets:
                        if vet is not None and vet <= dose_on:
                            continue
                        doses = (DoseRecord(7, dose_on, vet, "Farm vet" if vet else None),)
                        got = herd_window_credit(
                            spec, ProgrammeEvidence(doses, doses[0]), day, dob=born
                        )
                        checked += 1
                        if day == dose_on:
                            expected = True
                        elif day >= seven:
                            expected = False
                        else:
                            expected = vet is None or vet > day
                        if (got == 7) is not expected:
                            wrong.append(
                                f"{name} born {born} dose {dose_on} S={day} vet={vet}: "
                                f"credited {got == 7}"
                            )
                    day += timedelta(days=3)
    assert checked > 10_000
    assert not wrong, wrong[:10]
