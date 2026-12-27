"""hfu-08 verification round 1: a vet or protocol next-due date never
lengthens a whole-herd round's credit past the reach rule.

Register Q1 (decided 18 December 2026; research spec hfu-08, the
herd-vaccines entry): a round snapshotted on day S credits an animal's
latest dose only if its due date (the vet's or protocol next-due date, else
the dose plus repeat_months) reaches the programme's next whole-herd round
less 28 days. Dated repeats count while their date is more than 28 days
after S "once the kid-course cluster's dated-repeat duty puts these dates on
the monthly booster round ... Until that duty exists, the reach test applies
to the date." No duty asks a dated repeat on its date yet (the
booster-and-repeat round is dated-repeats-and-young-stock-guards'), so the
only round that asks such an animal is the programme's next whole-herd
round. The round-1 build credited a dated repeat on 'date more than 28 days
after S' alone: a vet date between S + 29 and the next round less 28 days
was credited and asked by nobody (an ET dose of 1 August 2025 with the vet's
1 August 2026 went unasked until 1 May 2027).

The repaired rule (services/health_rounds.dated_repeat_credited): a dated
repeat counts once its date reaches dated_repeat_floor(S, T) =
max(T, S + 29 days), T the reach threshold; or, for a dose from the 28 days
before S whose own repeat reaches T, while its date is more than 28 days
after S. Verification round 2: a dose dated on S itself is the round's own
dose and counts whatever its date, which is how a dose given while a round
is open covers it (credit_open_rounds judges it as of its own day; see
test_hfu_08_own_dose_and_juvenile_dates.py). These tests hold the rule in
the SQL twin and the pure twin on every boundary, as a property over many
histories, and through every credit entry point: the snapshot,
credit_open_rounds, a void of an open and of a closed round, and a release
into an open round.

Every business date is pinned: snapshots by an explicit day and
snapshot_at, voids through tests/business_day.pin_business_day, and every
dose has a fixed date.
"""

from __future__ import annotations

from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import and_, exists, select

from app.db import get_sessionmaker
from app.models import (
    HealthRound,
    HealthRoundCoverage,
    HealthRoundExclusion,
    HealthRoundTarget,
    Task,
)
from app.services.health import SEEDED_PROGRAMMES, DoseRecord, ProgrammeEvidence
from app.services.health_rounds import (
    PRECREDIT_REACH_TOLERANCE_DAYS,
    add_released_animals_to_open_rounds,
    herd_window_credit,
    reach_threshold,
)
from app.utils import add_months

from .business_day import farm_morning, pin_business_day
from .conftest import owner_with_farm
from .test_cadence import make_animal
from .test_health_event_void import (
    catch_up_rounds,
    catch_up_sets,
    close_round,
    declared_round,
    preview,
    round_targets,
    unasked_lines,
    vaccine,
    voided_ok,
)
from .test_hfu_02_release_rounds import (
    ET_HS_TITLE,
    PPR_TITLE,
    counts,
    coverage,
    herd_round,
    targets,
)
from .test_hfu_08_independent import (
    ADULT_DOB,
    FMD_TITLE,
    GOAT_POX_TITLE,
    History,
    Round,
    animal_for,
    et,
    fmd,
    g,
    ppr,
    pure_credits,
)
from .test_young_stock_course import make_kid, seed_dose
from .type_helpers import Headers, JsonObject, json_int, json_object

D = date
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
FMD_KEY = "fmd_vaccination_round"
ET_HS_KEY = "et_hs_premonsoon_round"
SPEC = {programme.name: programme for programme in SEEDED_PROGRAMMES}


# ---------------------------------------------------------------------------
# T04: the boundary rows, set-based rule == pure twin == register
# ---------------------------------------------------------------------------
# The 1 March 2026 FMD round: next round 1 September, T = 4 August 2026, so
# the floor is 4 August (later than 1 March + 29 days). Every history starts
# with an earlier dose, so its latest dose is a completed course's repeat.
# dated-repeats-and-young-stock-guards re-baseline (the seam, register Q1 and
# KNOWN-GAP): the booster and repeat round asks a completed FMD or ET
# course's vet date on its date, so a whole-herd round credits it while the
# date is more than 28 days after S (the rows marked 'seam'); PPR and Goat Pox
# keep the floor.
MARCH_FMD = (
    History(
        "old-vet-a-day-short-of-the-reach",
        (fmd(D(2025, 3, 1)), fmd(D(2025, 10, 1), D(2026, 8, 3))),
        1,  # seam
    ),
    History(
        "old-vet-on-the-reach-day", (fmd(D(2025, 3, 1)), fmd(D(2025, 10, 1), D(2026, 8, 4))), 1
    ),
    # A dose from the 28 days before the round whose own repeat (10 August)
    # reaches: credited while its date is more than 28 days after S.
    History(
        "recent-vet-28-days-after", (fmd(D(2025, 3, 1)), fmd(D(2026, 2, 10), D(2026, 3, 29))), None
    ),
    History(
        "recent-vet-29-days-after", (fmd(D(2025, 3, 1)), fmd(D(2026, 2, 10), D(2026, 3, 30))), 1
    ),
    # 1 February is S - 28 but its repeat (1 August) does not reach.
    History(
        "recent-dose-not-reaching", (fmd(D(2025, 3, 1)), fmd(D(2026, 2, 1), D(2026, 3, 30))), 1
    ),  # seam
    History(
        "recent-dose-on-the-reach-day",
        (fmd(D(2025, 3, 1)), fmd(D(2026, 2, 4), D(2026, 3, 30))),
        1,
    ),
    # The critic's row: a recent dose that does not reach, whose vet date
    # reaches the floor, is credited.
    History(
        "recent-not-reaching-vet-reaches",
        (fmd(D(2025, 9, 1)), fmd(D(2026, 2, 2), D(2026, 8, 10))),
        1,
    ),
    # Verification round 2: a dose given on the round's own day (the vet
    # restarting a lapsed course that morning, the booster 14, 21, 28 or 29
    # days on) is the round's own dose, credited whatever its date; a dose of
    # the day before is judged as a dated repeat (asked while its date is
    # within 28 days of S).
    History("own-day-vet-14-days", (fmd(D(2024, 3, 1)), fmd(D(2026, 3, 1), D(2026, 3, 15))), 1),
    History("own-day-vet-21-days", (fmd(D(2024, 3, 1)), fmd(D(2026, 3, 1), D(2026, 3, 22))), 1),
    History("own-day-vet-28-days", (fmd(D(2024, 3, 1)), fmd(D(2026, 3, 1), D(2026, 3, 29))), 1),
    History("own-day-vet-29-days", (fmd(D(2024, 3, 1)), fmd(D(2026, 3, 1), D(2026, 3, 30))), 1),
    History(
        "day-before-vet-21-days", (fmd(D(2024, 3, 1)), fmd(D(2026, 2, 28), D(2026, 3, 21))), None
    ),
    History("day-before-vet-29-days", (fmd(D(2024, 3, 1)), fmd(D(2026, 2, 28), D(2026, 3, 30))), 1),
    # A dose on the round's day merged with one 4 days before whose date has
    # passed: the newer is the round's own dose, so the round counts it.
    History(
        "own-day-near-pair-older-date-passed",
        (fmd(D(2024, 3, 1)), fmd(D(2026, 2, 25), D(2026, 2, 27)), fmd(D(2026, 3, 1))),
        2,
    ),
)
# The 1 September 2026 FMD round: T = 1 February 2027 (the tester's case).
SEPTEMBER_FMD = (
    History("sept-vet-1-october", (fmd(D(2026, 3, 1)), fmd(D(2026, 4, 1), D(2026, 10, 1))), 1),
    History(
        "sept-vet-on-the-reach-day", (fmd(D(2026, 3, 1)), fmd(D(2026, 4, 1), D(2027, 2, 1))), 1
    ),
)
# The 1 May 2026 ET + HS round: T = 3 April 2027 (the floor too).
MAY_ET = (
    History("may-recent-20-april", (et(D(2025, 9, 1)), et(D(2026, 4, 20), D(2026, 8, 20))), 1),
    History("may-old-vet-29-may", (et(D(2025, 9, 1)), et(D(2025, 11, 20), D(2026, 5, 29))), None),
    History("may-old-vet-30-may", (et(D(2025, 9, 1)), et(D(2025, 11, 20), D(2026, 5, 30))), 1),
    History("may-old-vet-a-day-short", (et(D(2025, 9, 1)), et(D(2025, 11, 20), D(2027, 4, 2))), 1),
    History(
        "may-old-vet-on-the-reach-day",
        (et(D(2025, 9, 1)), et(D(2025, 11, 20), D(2027, 4, 3))),
        1,
    ),
    # 3 April is S - 28 and reaches; 2 April is neither recent nor reaching.
    History("may-recent-3-april", (et(D(2025, 9, 1)), et(D(2026, 4, 3), D(2026, 11, 3))), 1),
    History("may-2-april-not-recent", (et(D(2025, 9, 1)), et(D(2026, 4, 2), D(2026, 11, 2))), 1),
    # The tester's case: the vet's yearly date of 1 August 2026 (seam: asked
    # on 1 August by the booster and repeat round).
    History("may-vet-1-august-2026", (et(D(2025, 7, 1)), et(D(2025, 8, 1), D(2026, 8, 1))), 1),
    # Verification round 2: the round's own day, and the day before.
    History(
        "may-own-day-vet-21-days",
        (et(D(2025, 3, 1)), et(D(2025, 3, 29)), et(D(2026, 5, 1), D(2026, 5, 22))),
        2,
    ),
    History(
        "may-day-before-vet-21-days",
        (et(D(2025, 3, 1)), et(D(2025, 3, 29)), et(D(2026, 4, 30), D(2026, 5, 21))),
        None,
    ),
)
# The 15 December 2026 PPR round: T = 17 November 2027 (the floor too).
DECEMBER_PPR = (
    # A PPR-EP camp dose recorded with the slip's yearly date is given again;
    # recorded with no date (as the docs say) it is credited.
    History("ppr-camp-slip-yearly-date", (ppr(D(2026, 11, 1), D(2027, 11, 1)),), None),
    History("ppr-camp-no-date", (ppr(D(2026, 11, 1)),), 0),
    History("ppr-old-vet-29-days-after", (ppr(D(2025, 12, 1), D(2027, 1, 13)),), None),
    History("ppr-old-vet-on-the-reach-day", (ppr(D(2025, 12, 1), D(2027, 11, 17)),), 0),
    History("ppr-recent-vet-6-months", (ppr(D(2026, 12, 1), D(2027, 6, 1)),), 0),
)
# The 1 November 2026 Goat Pox round of the current cadence: it looks to the
# coming 15 December (T = 17 November 2026), so the floor is 1 November + 29
# days, 30 November.
NOVEMBER_GOAT_POX = (
    History("pox-old-vet-20-november", (g("Goat Pox", D(2025, 6, 1), D(2026, 11, 20)),), None),
    History("pox-old-vet-30-november", (g("Goat Pox", D(2025, 6, 1), D(2026, 11, 30)),), 0),
)
# A manual FMD round on 15 February 2026: T = 1 February 2026 (the 1 March
# round less 28 days), so the floor is 15 February + 29 days, 16 March.
MANUAL_FMD = (
    History("feb-vet-a-day-after", (fmd(D(2025, 3, 1)), fmd(D(2025, 8, 16), D(2026, 2, 16))), None),
    History("feb-vet-29-days-after", (fmd(D(2025, 3, 1)), fmd(D(2025, 8, 16), D(2026, 3, 16))), 1),
)
# T13: HS has no whole-herd series on a farm that has not enabled it, so a
# round on 1 June 2026 looks one repeat interval on (T = 4 May 2027).
MANUAL_HS = (
    History(
        "hs-old-vet-mid-year", (g(HS, D(2025, 4, 1)), g(HS, D(2025, 5, 1), D(2026, 7, 15))), None
    ),
    History(
        "hs-old-vet-on-the-reach-day",
        (g(HS, D(2025, 4, 1)), g(HS, D(2025, 5, 1), D(2027, 5, 4))),
        1,
    ),
)

DATED_REPEAT_ROWS: dict[str, tuple[Round, tuple[History, ...]]] = {
    "march-fmd": (
        Round(
            "FMD",
            FMD_TITLE,
            FMD_KEY,
            D(2026, 3, 1),
            {"year": 2026, "month": "March", "due_date": "2026-03-01"},
        ),
        MARCH_FMD,
    ),
    "september-fmd": (
        Round(
            "FMD",
            FMD_TITLE,
            FMD_KEY,
            D(2026, 9, 1),
            {"year": 2026, "month": "September", "due_date": "2026-09-01"},
        ),
        SEPTEMBER_FMD,
    ),
    "may-et": (
        Round(
            ET,
            ET_HS_TITLE,
            ET_HS_KEY,
            D(2026, 5, 1),
            {"year": 2026, "month": "May", "due_date": "2026-05-01"},
        ),
        MAY_ET,
    ),
    "december-ppr": (
        Round(
            "PPR",
            PPR_TITLE,
            "ppr_vaccination_round",
            D(2026, 12, 15),
            {"year": 2026, "due_date": "2026-12-15"},
        ),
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
    "manual-fmd-15-february": (
        Round(
            "FMD",
            FMD_TITLE,
            FMD_KEY,
            D(2026, 2, 15),
            {"year": 2026, "month": "February", "due_date": "2026-02-15"},
        ),
        MANUAL_FMD,
    ),
    "manual-hs-1-june": (
        Round(
            HS,
            "HS vaccination round ({year}) — listed animals only",
            "hs_vaccination_round",
            D(2026, 6, 1),
            {"year": 2026, "month": "June", "due_date": "2026-06-01"},
        ),
        MANUAL_HS,
    ),
}


@pytest.mark.parametrize("round_name", sorted(DATED_REPEAT_ROWS))
async def test_a_dated_repeat_is_credited_only_from_the_floor_or_as_a_recent_reaching_dose(
    client: httpx.AsyncClient, round_name: str
) -> None:
    """T04 (and T13 for HS): the SQL rule (precredit_recent_coverage), its
    pure twin (herd_window_credit over the schedule's evidence loader, as a
    void judges a closed round) and the register agree on every row."""
    round_spec, histories = DATED_REPEAT_ROWS[round_name]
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


# ---------------------------------------------------------------------------
# T05: the rule as a property of the pure twin over many histories
# ---------------------------------------------------------------------------
PROPERTY_DAYS = sorted(
    {
        date(year, month, day)
        for year in (2026, 2027)
        for month in range(1, 13)
        for day in (1, 10, 20)
    }
    | {date(2026, 12, 15), date(2027, 12, 15), date(2028, 2, 29)}
)
PROPERTY_LAGS = (0, 1, 7, 13, 14, 20, 27, 28, 29, 40, 60, 90, 120, 180, 200, 365, 700)


def test_a_credited_dated_repeat_always_has_a_round_that_asks_it_in_time() -> None:
    """T05 (invariants I1, I2): for FMD, ET, PPR and Goat Pox, rounds on the
    1st, 10th and 20th of every month of 2026-2027 (and 15 December and a
    leap day), an animal whose latest dose is ``lag`` days before S and
    whose course began 400 days before it, and a vet date on that dose
    (none, a sweep of offsets, and each boundary around S + 28 and T):

    * P0 (verification round 2): a dose dated on S itself is the round's own
      dose and is credited whatever its date (credit_open_rounds judges a
      dose given while a round is open as of its own day);
    * P1: a credited dated repeat dated before S has its date more than 28
      days after S;
    * P2: a credited dose from before the 28 days preceding S carries a date
      on or after T (the next whole-herd round less 28 days, the only round
      that will ask it);
    * P3: a credited date short of T belongs to a dose from the 28 days
      before S whose own repeat reaches T;
    * P4: an undated credit reaches T;
    * P5: a date on or after max(T, S + 29) is always credited, and an
      undated dose that reaches T is always credited (the rule asks no more
      than it must).

    dated-repeats-and-young-stock-guards re-baseline (the seam): for FMD and
    ET (a completed course, as here) the booster and repeat round asks a
    vet's date on its date, so P2 and P3 hold for PPR and Goat Pox only, and
    P6: an FMD or ET vet date is credited exactly while it is more than 28
    days after S.
    """
    from app.services.health_rounds import dated_repeat_floor

    tolerance = timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)
    violations: dict[str, list[str]] = {}
    checked = 0

    def fail(rule: str, detail: str) -> None:
        examples = violations.setdefault(rule, [])
        if len(examples) < 3:
            examples.append(detail)

    for name in ("FMD", ET, "PPR", "Goat Pox"):
        spec = SPEC[name]
        repeat = int(spec.repeat_months or 0)
        for day in PROPERTY_DAYS:
            threshold = reach_threshold(name, day, spec.repeat_months)
            assert threshold is not None
            floor = dated_repeat_floor(day, threshold)
            for lag in PROPERTY_LAGS:
                latest = day - timedelta(days=lag)
                older = latest - timedelta(days=400)
                vets: set[date | None] = {None}
                vets.update(latest + timedelta(days=offset) for offset in range(1, 1200, 9))
                vets.update(day + timedelta(days=offset) for offset in (27, 28, 29, 30))
                vets.update(threshold + timedelta(days=offset) for offset in (-2, -1, 0, 1))
                for vet in vets:
                    if vet is not None and vet <= latest:
                        continue
                    doses = (
                        DoseRecord(2, latest, vet, "Farm vet" if vet else None),
                        DoseRecord(1, older, None, None),
                    )
                    got = herd_window_credit(spec, ProgrammeEvidence(doses, doses[-1]), day)
                    checked += 1
                    reaches = add_months(latest, repeat) >= threshold
                    recent = latest >= day - tolerance
                    where = f"{name} S={day} T={threshold} dose={latest} vet={vet}"
                    if lag == 0:
                        if got != 2:
                            fail("P0", where)
                        continue
                    if (
                        name in ("FMD", ET)
                        and vet is not None
                        and (got is not None) != (vet > day + tolerance)
                    ):
                        fail("P6", where)
                    if got is None:
                        if vet is not None and vet >= floor:
                            fail("P5 dated", where)
                        if vet is None and reaches:
                            fail("P5 undated", where)
                        continue
                    if vet is None:
                        if not reaches:
                            fail("P4", where)
                        continue
                    if not vet > day + tolerance:
                        fail("P1", where)
                    if name in ("FMD", ET):
                        continue
                    if not recent and vet < threshold:
                        fail("P2", where)
                    if vet < threshold and not (recent and reaches):
                        fail("P3", where)
    assert checked > 500_000
    assert not violations, violations


# ---------------------------------------------------------------------------
# T06: the helpers on their boundaries
# ---------------------------------------------------------------------------
def test_the_dated_repeat_floor_and_rule_on_their_boundaries() -> None:
    from app.services.health_rounds import dated_repeat_credited, dated_repeat_floor

    # The reach threshold beyond S + 29: the floor is the threshold.
    assert dated_repeat_floor(D(2026, 5, 1), D(2027, 4, 3)) == D(2027, 4, 3)
    # A threshold before S + 29 (a manual round days before a series date,
    # or the November Goat Pox round looking to 15 December): S + 29.
    assert dated_repeat_floor(D(2026, 2, 15), D(2026, 2, 1)) == D(2026, 3, 16)
    assert dated_repeat_floor(D(2026, 11, 1), D(2026, 11, 17)) == D(2026, 11, 30)
    # Across a leap day.
    assert dated_repeat_floor(D(2028, 1, 31), D(2028, 1, 1)) == D(2028, 2, 29)

    day, threshold = D(2026, 3, 1), D(2026, 8, 4)
    recent = day - timedelta(days=28)

    def credited(*, vet: date, first: date, reaches: bool) -> bool:
        return dated_repeat_credited(
            vet=vet, first=first, reaches=reaches, day=day, threshold=threshold
        )

    # A dose from the 28 days before S whose repeat reaches: from S + 29.
    assert credited(vet=day + timedelta(days=29), first=recent, reaches=True)
    assert not credited(vet=day + timedelta(days=28), first=recent, reaches=True)
    # One day older: only the floor counts.
    assert not credited(
        vet=threshold - timedelta(days=1), first=recent - timedelta(days=1), reaches=True
    )
    assert credited(vet=threshold, first=recent - timedelta(days=1), reaches=True)
    # A recent dose that does not reach: only the floor counts.
    assert not credited(vet=threshold - timedelta(days=1), first=recent, reaches=False)
    assert credited(vet=threshold, first=recent, reaches=False)
    # dated-repeats-and-young-stock-guards (the seam): asked on its date by
    # the booster and repeat round, a date counts from S + 29, whatever the
    # dose's age or reach.
    for first, reaches in ((recent, True), (recent - timedelta(days=200), False)):
        assert dated_repeat_credited(
            vet=day + timedelta(days=29),
            first=first,
            reaches=reaches,
            day=day,
            threshold=threshold,
            asked_on_date=True,
        )
        assert not dated_repeat_credited(
            vet=day + timedelta(days=28),
            first=first,
            reaches=reaches,
            day=day,
            threshold=threshold,
            asked_on_date=True,
        )


# ---------------------------------------------------------------------------
# The other credit entry points
# ---------------------------------------------------------------------------
async def breeding_buck(client: httpx.AsyncClient, headers: Headers, tag: str) -> int:
    """An adult breeding buck (no Qurbani lot: a kept sire)."""
    return json_int(
        (await make_animal(client, headers, tag, sex="M", estimated_dob=ADULT_DOB))["id"]
    )


MAY_ROUND_DAY = D(2026, 5, 1)


async def may_round(farm_id: int, on: date = MAY_ROUND_DAY) -> int:
    return await herd_round(
        farm_id,
        title_key=ET_HS_KEY,
        title=ET_HS_TITLE,
        snapshot_day=on,
        snapshot_at=farm_morning(on),
        title_args={"year": on.year, "month": "May", "due_date": on.isoformat()},
    )


async def test_a_dose_given_while_the_round_is_open_covers_it_with_its_vet_date(
    client: httpx.AsyncClient,
) -> None:
    """T07 (invariant I3): a breeding buck's ET course ended in March 2025,
    so the 1 May 2026 ET + HS round asks him. His ET dose of 10 May 2026,
    recorded on its own with the vet's 6-month date (10 November 2026), is
    the dose the round asked for: credit_open_rounds judges it as of its own
    day, when it is the round's own dose, so the round covers him (any date
    the vet sets: test_hfu_08_own_dose_and_juvenile_dates.py)."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await breeding_buck(client, headers, "BREEDING-BUCK")
    await seed_dose(farm_id, buck, ET, D(2025, 3, 1))
    await seed_dose(farm_id, buck, ET, D(2025, 3, 29))
    may = await may_round(farm_id)
    assert (buck, ET) not in await coverage(may)
    dose = await vaccine(
        client,
        headers,
        buck,
        D(2026, 5, 10),
        target=ET,
        template=ET,
        next_due_date="2026-11-10",
        next_due_authority="Farm vet: 6-month repeat",
    )
    assert (await coverage(may)).get((buck, ET)) == dose


async def test_a_dose_recorded_through_another_open_round_covers_the_first(
    client: httpx.AsyncClient,
) -> None:
    """T08 (I3): as above, the dose recorded through a second open ET round
    that lists him: the first round covers him through credit_open_rounds."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    buck = await breeding_buck(client, headers, "BREEDING-BUCK")
    await seed_dose(farm_id, buck, ET, D(2025, 3, 1))
    await seed_dose(farm_id, buck, ET, D(2025, 3, 29))
    may = await may_round(farm_id)
    second = await may_round(farm_id, D(2026, 5, 8))
    assert buck in await targets(second)
    assert (buck, ET) not in await coverage(second)
    reviewed = await client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "MALE_KIDS", "task_id": second, "round_component": ET},
        headers=headers,
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["target_animal_ids"] == [buck]
    recorded = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "expected_animal_ids": [buck],
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "product_name": "Round dose",
            "task_id": second,
            "date": "2026-05-10",
            "next_due_date": "2026-11-10",
            "next_due_authority": "Farm vet: 6-month repeat",
            "et_repeat_acknowledged": True,
        },
        headers=headers,
    )
    assert recorded.status_code == 201, recorded.text
    (event,) = recorded.json()
    dose = json_int(event["id"])
    assert (await coverage(second)).get((buck, ET)) == dose
    assert (await coverage(may)).get((buck, ET)) == dose


def void_outcome(body: JsonObject) -> tuple[object, object]:
    return catch_up_sets(body), unasked_lines(body)


async def test_voiding_the_recent_dose_leaves_the_open_round_asking_when_the_older_date_falls_short(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T09 (I5, the SQL twin through health_void._recredit_open_rounds): the
    open round re-credits by the repaired rule.

    * FMD: a course of 1 March 2025 and 1 October 2025 (the vet's 20 March
      2026), then 15 February 2026. The 1 March 2026 round credits the
      15 February dose; voided, the older dose's 20 March is within 28 days
      of the round, so the round asks again.
    * ET: 1 July 2025, 1 August 2025 (the vet's 20 May 2026), then
      20 April 2026. The 1 May 2026 round credits 20 April; voided, 20 May
      2026 is within 28 days of the round, so the round asks again.

    dated-repeats-and-young-stock-guards re-baseline (the seam): an FMD or ET
    vet date more than 28 days after the round is the booster and repeat
    round's to ask, so the dates sit within the 28 days here.

    The void (business day 10 May 2026, both rounds open) reports nothing:
    an open round asks, and its preview says the same."""
    pin_business_day(monkeypatch, D(2026, 5, 10))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    goat = json_int((await make_animal(client, headers, "VOID-FMD", estimated_dob=ADULT_DOB))["id"])
    doe = json_int((await make_animal(client, headers, "VOID-ET", estimated_dob=ADULT_DOB))["id"])
    await seed_dose(farm_id, goat, "FMD", D(2025, 3, 1))
    await seed_dose(farm_id, goat, "FMD", D(2025, 10, 1), next_due=D(2026, 3, 20))
    fmd_last = await seed_dose(farm_id, goat, "FMD", D(2026, 2, 15))
    await seed_dose(farm_id, doe, ET, D(2025, 7, 1))
    await seed_dose(farm_id, doe, ET, D(2025, 8, 1), next_due=D(2026, 5, 20))
    et_last = await seed_dose(farm_id, doe, ET, D(2026, 4, 20))
    march = await declared_round(
        farm_id,
        title=FMD_TITLE,
        title_key=FMD_KEY,
        on=D(2026, 3, 1),
        title_args={"year": 2026, "month": "March", "due_date": "2026-03-01"},
    )
    may = await declared_round(
        farm_id,
        title=ET_HS_TITLE,
        title_key=ET_HS_KEY,
        on=D(2026, 5, 1),
        title_args={"year": 2026, "month": "May", "due_date": "2026-05-01"},
    )
    assert (await coverage(march))[(goat, "FMD")] == fmd_last
    assert (await coverage(may))[(doe, ET)] == et_last
    for task_id, animal_id, component, dose in (
        (march, goat, "FMD", fmd_last),
        (may, doe, ET, et_last),
    ):
        before = (await counts(task_id))[3]
        previewed = await preview(client, headers, dose)
        assert previewed.status_code == 200, previewed.text
        body = await voided_ok(client, headers, dose, reason="Entered on the wrong goat")
        assert void_outcome(json_object(previewed.json())) == void_outcome(body) == ([], [])
        assert (animal_id, component) not in await coverage(task_id)
        assert (await counts(task_id))[3] == before + 1
        assert task_id in {
            asked for asked, _due in await asking_rounds(farm_id, animal_id, component)
        }


async def asking_rounds(farm_id: int, animal_id: int, component: str) -> list[tuple[int, date]]:
    """The PENDING rounds (task id, due date) that still ask ``animal_id``
    for ``component`` (test_hfu_08_independent.rounds_asking, by task)."""
    async with get_sessionmaker()() as db:
        rows = await db.execute(
            select(Task.id, Task.due_date, HealthRound.required_components)
            .join(HealthRound, HealthRound.task_id == Task.id)
            .join(
                HealthRoundTarget,
                and_(
                    HealthRoundTarget.task_id == Task.id, HealthRoundTarget.animal_id == animal_id
                ),
            )
            .where(
                Task.farm_id == farm_id,
                Task.status == "PENDING",
                ~exists().where(
                    HealthRoundCoverage.task_id == Task.id,
                    HealthRoundCoverage.animal_id == animal_id,
                    HealthRoundCoverage.component == component,
                ),
                ~exists().where(
                    HealthRoundExclusion.task_id == Task.id,
                    HealthRoundExclusion.animal_id == animal_id,
                ),
            )
        )
        return [
            (int(task_id), due)
            for task_id, due, components in rows.all()
            if component in list(components)
        ]


async def test_voiding_a_closed_rounds_credit_asks_again_when_the_older_date_falls_short(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T10 (I4, I5: the pure twin through the void's herd rule,
    herd_anchor_credit). The FMD history of T09, the 1 March 2026 round
    closed with the 15 February dose credited. The 15 February dose is
    voided on 10 March 2026, before the vet's 20 March 2026, so her schedule
    still shows FMD DONE and only the closed round's herd rule decides: the
    older dose's 20 March is within 28 days of the round (dated-repeats-and-
    young-stock-guards' seam credits only a date more than 28 days on), so
    the void issues a catch-up asking her for FMD by the herd rule, and its
    preview names it."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    goat = json_int(
        (await make_animal(client, headers, "VOID-CLOSED", estimated_dob=ADULT_DOB))["id"]
    )
    await seed_dose(farm_id, goat, "FMD", D(2025, 3, 1))
    await seed_dose(farm_id, goat, "FMD", D(2025, 10, 1), next_due=D(2026, 3, 20))
    last = await seed_dose(farm_id, goat, "FMD", D(2026, 2, 15))
    pin_business_day(monkeypatch, D(2026, 3, 1))
    march = await declared_round(
        farm_id,
        title=FMD_TITLE,
        title_key=FMD_KEY,
        on=D(2026, 3, 1),
        title_args={"year": 2026, "month": "March", "due_date": "2026-03-01"},
    )
    assert (await coverage(march))[(goat, "FMD")] == last
    await close_round(march)
    pin_business_day(monkeypatch, D(2026, 3, 10))
    schedule = await client.get(f"/api/health/schedule/{goat}", headers=headers)
    assert schedule.status_code == 200, schedule.text
    (row,) = [row for row in schedule.json()["rows"] if row["template_name"] == "FMD"]
    assert row["status"] == "DONE"
    previewed = await preview(client, headers, last)
    assert previewed.status_code == 200, previewed.text
    body = await voided_ok(client, headers, last, reason="Entered on the wrong goat")
    asked = [(["FMD"], ["FMD"], [goat])]
    assert catch_up_sets(json_object(previewed.json())) == asked
    assert catch_up_sets(body) == asked
    (catch_up,) = await catch_up_rounds(farm_id)
    assert await round_targets(catch_up.id) == [goat]
    assert (goat, "FMD") not in await coverage(catch_up.id)


async def test_a_release_asks_an_animal_whose_protocol_date_falls_short_of_the_next_round(
    client: httpx.AsyncClient,
) -> None:
    """T11 (I5, the release path, as of the release day 20 May 2026, into
    the open 1 May 2026 ET + HS round):

    * A: no day-20 quarantine dose; an ET course whose latest dose is 40
      days before the release, with a next-due date of 10 June 2026, within
      the 28 days after the release (dated-repeats-and-young-stock-guards
      re-baseline: the seam credits an ET vet date more than 28 days on, the
      booster and repeat round's to ask): listed and asked for ET;
    * B: an ET dose 15 days before the release (its repeat reaches the next
      May round) with a date more than 28 days after the release: covered.
    """
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "HERD-ADULT", estimated_dob=ADULT_DOB)
    may = await may_round(farm_id)
    release_day = D(2026, 5, 20)
    a = json_int((await make_animal(client, headers, "RELEASED-A", estimated_dob=ADULT_DOB))["id"])
    b = json_int((await make_animal(client, headers, "RELEASED-B", estimated_dob=ADULT_DOB))["id"])
    await seed_dose(farm_id, a, ET, D(2026, 3, 10))
    await seed_dose(farm_id, a, ET, release_day - timedelta(days=40), next_due=D(2026, 6, 10))
    await seed_dose(farm_id, b, ET, D(2025, 3, 1))
    await seed_dose(farm_id, b, ET, D(2025, 3, 29))
    b_dose = await seed_dose(
        farm_id, b, ET, release_day - timedelta(days=15), next_due=D(2026, 11, 5)
    )
    assert a not in await targets(may) and b not in await targets(may)
    async with get_sessionmaker()() as db:
        await add_released_animals_to_open_rounds(db, farm_id, 0, [a, b], release_day, None)
        await db.commit()
    listed = await targets(may)
    assert a in listed and b in listed
    credits = await coverage(may)
    assert (a, ET) not in credits
    assert credits.get((b, ET)) == b_dose
    assert (may, D(2026, 5, 1)) in await asking_rounds(farm_id, a, ET)


# ---------------------------------------------------------------------------
# T26: the pages state the repaired rule with the code's own dates
# ---------------------------------------------------------------------------
def test_the_pages_state_the_dated_repeat_floor_with_the_codes_dates() -> None:
    """The sign-off sheet's Q1 worked example and the domain model's are the
    code's: the ET floor of a 1 May round is the next 1 May round less 28
    days, and the vet's 1 August date falls short of it. Neither page keeps
    the round-1 sentence that a round asks a dated repeat from 28 days
    before its date, nor a Bakrid example for a dated ET dose."""
    from app.services.health_rounds import dated_repeat_floor

    from .test_clinical_signoff_doc import DOCS, day_month, decision_fields, squash

    current = decision_fields("Q1")["Current behaviour"]
    domain = squash((DOCS / "domain.md").read_text(encoding="utf-8"))
    for text, may, vet in (
        (current, D(2026, 5, 1), D(2026, 8, 1)),
        (domain, D(2025, 5, 1), D(2025, 8, 1)),
    ):
        threshold = reach_threshold(ET, may, SPEC[ET].repeat_months)
        assert threshold is not None
        floor = dated_repeat_floor(may, threshold)
        assert floor == threshold > vet
        next_round = threshold + timedelta(days=PRECREDIT_REACH_TOLERANCE_DAYS)
        phrase = (
            f"{day_month(vet)} {vet.year} falls short of {day_month(floor)} {floor.year} "
            f"(the {day_month(next_round)} {next_round.year} round less "
            f"{PRECREDIT_REACH_TOLERANCE_DAYS} days)"
        )
        assert phrase in text, phrase
    for text in (current, domain):
        assert "from 28 days before that date the round asks for the dose" not in text
        assert "males held for Bakrid" not in text


# ---------------------------------------------------------------------------
# T27: every series date the credit looks to is a round the cadence issues
# ---------------------------------------------------------------------------
# The cadence rounds that do not follow WHOLE_HERD_SERIES yet, and the series
# dates no cadence round issues yet. herd-vaccines-01-cadence re-baseline:
# it moved Goat Pox from 1 November to 15 December with PPR and replaced the
# anniversary PPR round (register Q1, CAL-GOAT-POX), which empties both.
INTERIM_CADENCE_ROUNDS: set[tuple[str, tuple[int, int]]] = set()
INTERIM_SERIES_DATES: set[tuple[str, tuple[int, int]]] = set()


def test_the_series_dates_are_the_cadences_whole_herd_vaccine_rounds() -> None:
    """T27 (credit without an asker): a herd round credits a dose only while
    it covers the animal until the programme's next series date, so each
    series date of a programme a farm runs (not a conditional one, which no
    farm enables yet) must be a whole-herd round the cadence issues, and each
    calendar vaccine round a series date, apart from the interim set above.
    herd-vaccines-01-cadence re-baseline: a round's day is its series day
    (calendar_round_day: the 15th for the December rounds), and there is no
    anniversary PPR round any more."""
    from app.models import TaskCategory
    from app.services.cadence import _CALENDAR_ROUNDS, calendar_round_day
    from app.services.health import template_names_for_task
    from app.services.herd_series import WHOLE_HERD_SERIES

    issued = {
        (name, (month, calendar_round_day(_key, month)))
        for month, category, _key, title in _CALENDAR_ROUNDS
        if category == TaskCategory.VACCINE
        for name in template_names_for_task(title, category.value)
    }
    series = {
        (name, when)
        for name, herd in WHOLE_HERD_SERIES.items()
        if not herd.conditional
        for when in herd.dates
    }
    conditional = {name for name, herd in WHOLE_HERD_SERIES.items() if herd.conditional}
    assert {item for item in issued if item[0] not in conditional} - series == (
        INTERIM_CADENCE_ROUNDS
    )
    assert series - issued == INTERIM_SERIES_DATES


# ---------------------------------------------------------------------------
# T28: the juvenile rule on the void path (herd_anchor_credit with the dob)
# ---------------------------------------------------------------------------
async def test_a_void_judges_a_juvenile_ppr_dose_by_the_animals_age(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T28 (I4): a kid born 1 April 2026 had PPR at 4.5 months (15 August).
    The 15 December 2026 round does not credit that juvenile dose (she is
    over 7 months) and asks her; her round dose is recorded and the round
    closes. Voiding that dose leaves the juvenile one: the closed round's
    herd rule (herd_anchor_credit with her birth date) does not count it on
    15 December, so the void issues a catch-up asking her for PPR, though her
    schedule page still shows PPR done."""
    pin_business_day(monkeypatch, D(2026, 12, 15))
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    await make_animal(client, headers, "HERD-ADULT", estimated_dob=ADULT_DOB)
    kid = json_int(
        (await make_kid(client, headers, "JUVENILE-PPR", sex="F", born=D(2026, 4, 1)))["id"]
    )
    await seed_dose(farm_id, kid, "PPR", D(2026, 8, 15))
    december = await declared_round(
        farm_id,
        title=PPR_TITLE,
        title_key="ppr_vaccination_round",
        on=D(2026, 12, 15),
        title_args={"year": 2026, "due_date": "2026-12-15"},
    )
    assert kid in await targets(december)
    assert (kid, "PPR") not in await coverage(december)
    dose = await vaccine(client, headers, kid, D(2026, 12, 15), target="PPR", template="PPR")
    assert (await coverage(december)).get((kid, "PPR")) == dose
    for animal in await targets(december):
        if (animal, "PPR") not in await coverage(december):
            await vaccine(client, headers, animal, D(2026, 12, 15), target="PPR", template="PPR")
    await close_round(december)
    pin_business_day(monkeypatch, D(2026, 12, 18))
    body = await voided_ok(client, headers, dose, reason="Entered on the wrong goat")
    assert catch_up_sets(body) == [(["PPR"], ["PPR"], [kid])]
    schedule = await client.get(f"/api/health/schedule/{kid}", headers=headers)
    assert schedule.status_code == 200, schedule.text
    (row,) = [row for row in schedule.json()["rows"] if row["template_name"] == "PPR"]
    assert row["status"] == "DONE"
