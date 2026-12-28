"""dated-repeats-and-young-stock-guards, verification round 1 repair.

The approved repair plan's matrix (RT-01..RT-41), for the four blocking
issues and their neighbours:

* Issue 1 (owner research item R37, building R2): a Bakrid sale male's last
  FMD dose before his 60 days without FMD. FMD goes first only in the week
  before the hold (Bakrid - 67 to Bakrid - 61): his FMD stops waiting for a
  clostridial ask dosed in that week, his ET, ET + TT, tetanus or Black
  Quarter dose waits 7 days after his FMD dose or after the day his FMD is
  still due and possible before the hold (one pair of predicates,
  vaccine_deferrals.clostridial_first_reaches and fmd_first_holds), and a
  lot-only 'Owed FMD doses' list on each pre-hold day (cadence
  _pre_hold_fmd_festival) asks an owed FMD dose whose give_from falls after
  the last regular FMD session before the hold.
* Issue 2 (R35, R38): the kids' second-dose round lists a kid only 28 days
  or more after its latest live PPR or goat pox dose, either one; a split
  handling is warned (live_doses_near), never refused.
* Issue 3 (R39): the second-dose season is judged by the dose on its dose
  day (vaccine_deferrals.juvenile_second_dose) on the herd (not a round a
  person declared), kids', booster, owed and record lists.
* Issue 4 (R40): the FMD-clostridial warning reads the record's own
  programmes by the evidence rule, on its dose day, in both orders.

Tests that place no Bakrid calendar see no FMD-first hold and no pre-hold
list (conftest keeps the loader's and the cadence's Bakrid reads off).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import date, timedelta
from functools import partial
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db import get_sessionmaker
from app.models import DeferralReason, HealthEvent, HealthRound, Task
from app.services import cadence as cadence_module
from app.services import vaccine_deferrals as rule
from app.services.bakrid_guard import (
    bakrid_catch_up_day,
    festival_hold_bakrid,
    no_fmd_from,
    no_vaccine_from,
)
from app.services.health_rounds import ensure_round_snapshot, load_deferral_facts
from app.services.vaccine_course import next_vaccination_session
from app.services.vaccine_deferrals import (
    DEFERRAL_RULES,
    HERD_TYPE_LISTS,
    SPACING_LISTS,
    DeferralFacts,
    ListedAsk,
    ListKind,
    LiveCourseDose,
    Mark,
    clostridial_first_reaches,
    deferral_for,
    fmd_first_from,
    fmd_first_holds,
    juvenile_second_dose,
    lot_festival,
)
from app.services.young_stock import et_pull_forward
from app.simulation import market as _market

from . import herd_round_deferrals_helpers as hrd
from .dated_repeats_helpers import (
    BOOSTER,
    ET,
    FOUR_MONTH,
    SECOND_DOSE,
    TT,
    coverage,
    credit,
    deferrals,
    dose,
    farm,
    goat,
    sweep,
    targets,
    young_round,
    young_stock_only,
)
from .type_helpers import Headers

D = date
FMD = "FMD"
PPR = "PPR"
GOAT_POX = "Goat Pox"
BQ = "Black Quarter"
PRE_KIDDING = "ET + TT pre-kidding"
SPACING = DeferralReason.FMD_CLOSTRIDIAL_SPACING
SEASON = DeferralReason.JUVENILE_SECOND_DOSE_SEASON
F27 = D(2027, 5, 17)
F28 = D(2028, 5, 5)
F29 = D(2029, 4, 24)
F30 = D(2030, 4, 14)


# ---------------------------------------------------------------------------
# Pure-rule fixtures
# ---------------------------------------------------------------------------
def lot_male(festival: date = F28, **values: Any) -> DeferralFacts:
    """A Bakrid sale male of ``festival``'s lot (the qurbani lot built by
    hand, as the rule's own tests do)."""
    base: dict[str, Any] = {
        "animal_id": 1,
        "tag": "A27",
        "sex": "M",
        "dob": D(2027, 3, 1),
        "current_bucket": "MALE_KIDS",
        "qurbani_lots": frozenset({festival}),
    }
    base.update(values)
    return DeferralFacts(**base)


def fmd_ask(due: date, kind: str = "round") -> ListedAsk:
    return ListedAsk(due, kind, 9, "fmd_vaccination_round")


def et_ask(due: date, kind: str = "round") -> ListedAsk:
    return ListedAsk(due, kind, 8, "young_stock_booster_round")


def detail(found: rule.Deferral | None) -> dict[str, Any]:
    assert found is not None
    return dict(found.detail)


# ---------------------------------------------------------------------------
# RT-04: the pure rule, both sides of the spacing, one predicate
# ---------------------------------------------------------------------------
def test_rt04_a_lot_males_et_waits_for_his_fmd_in_the_week_before_the_hold() -> None:
    """RT-04 (a): on 1 Mar 2028 (Bakrid 5 May: FMD-first from 28 Feb, no FMD
    from 6 Mar) an FMD round asks him, due 1 Mar: his ET waits to 8 Mar on
    every spacing list, estimated, the detail naming the day his FMD is due,
    the last FMD day and the festival. His FMD does not wait for an ET ask
    dosed that day (the ask is skipped)."""
    day = D(2028, 3, 1)
    facts = lot_male(fmd_asks=(fmd_ask(day),), today=day)
    for kind in (ListKind.BOOSTER, ListKind.HERD, ListKind.OWED, ListKind.BATCH, ListKind.RECORD):
        found = deferral_for(facts, ET, day, kind)
        assert found is not None, kind
        assert (found.reason, found.give_from, found.estimated) == (SPACING, D(2028, 3, 8), True)
        assert detail(found) == {
            "variant": "fmd_first_due",
            "fmd_due": "2028-03-01",
            "fmd_by": "2028-03-05",
            "festival": "2028-05-05",
        }
    fmd = lot_male(clostridial_asks=(et_ask(day),), today=day)
    assert deferral_for(fmd, FMD, day, ListKind.HERD) is None
    # A goat outside the lot keeps ET first: FMD waits for the ET ask.
    other = DeferralFacts(animal_id=2, sex="M", clostridial_asks=(et_ask(day),), today=day)
    held = deferral_for(other, FMD, day, ListKind.HERD)
    assert held is not None and detail(held)["variant"] == "listed"
    assert held.give_from == D(2028, 3, 8)


def test_rt04_b_c_a_given_fmd_dose_holds_his_et_and_an_et_dose_still_holds_fmd() -> None:
    """RT-04 (b): an FMD dose on 2 Mar holds his ET to 9 Mar (fmd_first_dose,
    with the dose's day), from the week's start to the catch-up eve; on 9 Mar
    nothing. (c) A clostridial dose on 1 Mar still holds his FMD to 8 Mar
    (the 'dose' spacing is kept)."""
    facts = lot_male(fmd_dose_days=(D(2028, 3, 2),), today=D(2028, 3, 5))
    found = deferral_for(facts, ET, D(2028, 3, 5), ListKind.HERD)
    assert found is not None and found.give_from == D(2028, 3, 9)
    assert detail(found) == {
        "variant": "fmd_first_dose",
        "fmd_on": "2028-03-02",
        "festival": "2028-05-05",
    }
    assert deferral_for(facts, ET, D(2028, 3, 9), ListKind.HERD) is None
    dosed = lot_male(clostridial_dose_days=(D(2028, 3, 1),), today=D(2028, 3, 4))
    spaced = deferral_for(dosed, FMD, D(2028, 3, 4), ListKind.HERD)
    assert spaced is not None and detail(spaced)["variant"] == "dose"
    assert spaced.give_from == D(2028, 3, 8)


def test_rt04_d_e_the_month_later_spacing_never_pushes_his_fmd_past_the_hold() -> None:
    """RT-04 (d): 2029 (Bakrid 24 April, no FMD from 23 Feb). An ET dose on
    1 Feb would move a kid's FMD on the 10 Feb booster list to 1 March: for a
    lot male that is past his hold, so the 7-day spacing applies, and at 9
    days it holds nothing. A goat outside the lot keeps 'month_dose'. (e) A
    month hold owed from 10 Mar 2028 (past his 6 Mar hold) is not applied."""
    day = D(2029, 2, 10)
    lot = lot_male(F29, dob=D(2027, 9, 1), clostridial_dose_days=(D(2029, 2, 1),), today=day)
    assert deferral_for(lot, FMD, day, ListKind.BOOSTER) is None
    other = DeferralFacts(animal_id=2, sex="F", clostridial_dose_days=(D(2029, 2, 1),), today=day)
    month = deferral_for(other, FMD, day, ListKind.BOOSTER)
    assert month is not None and detail(month)["variant"] == "month_dose"
    assert month.give_from == D(2029, 3, 1)
    held = lot_male(
        fmd_spacing_hold=D(2028, 3, 10), fmd_spacing_hold_from=D(2028, 2, 1), today=D(2028, 3, 2)
    )
    assert deferral_for(held, FMD, D(2028, 3, 2), ListKind.HERD) is None
    other_held = DeferralFacts(
        animal_id=2, fmd_spacing_hold=D(2028, 3, 10), fmd_spacing_hold_from=D(2028, 2, 1)
    )
    kept = deferral_for(other_held, FMD, D(2028, 3, 2), ListKind.HERD)
    assert kept is not None and detail(kept)["variant"] == "month_hold"


def test_rt04_f_g_h_his_fmd_must_be_needed_and_possible_before_the_hold() -> None:
    """RT-04 (f): an FMD ask due 8 Mar 2028 (on or after his 6 Mar hold) holds
    nothing. (g) His owed FMD dose (owed from 4 Mar) holds his ET to 11 Mar.
    (h) A fever mark on 2 Mar holds his FMD to 16 Mar (past the hold): his FMD
    is no longer possible, so his ET is not held. (i) The same facts with no
    lot: his ET is never deferred by FMD."""
    day = D(2028, 3, 4)
    late = lot_male(fmd_asks=(fmd_ask(D(2028, 3, 8), "duty"),), today=day)
    assert deferral_for(late, ET, day, ListKind.BOOSTER) is None
    owed = lot_male(fmd_owed=True, fmd_owed_from=D(2028, 3, 4), today=D(2028, 3, 1))
    found = deferral_for(owed, ET, D(2028, 3, 1), ListKind.OWED)
    assert found is not None and found.give_from == D(2028, 3, 11)
    assert detail(found)["fmd_due"] == "2028-03-04"
    owed_now = lot_male(fmd_owed=True, today=D(2028, 3, 1))
    now = deferral_for(owed_now, ET, D(2028, 3, 1), ListKind.OWED)
    assert now is not None and now.give_from == D(2028, 3, 8)
    fever = lot_male(
        fmd_asks=(fmd_ask(D(2028, 3, 1)),),
        marks=(Mark(D(2028, 3, 2), frozenset({"FEVER"})),),
        today=D(2028, 3, 2),
    )
    # The fever holds every vaccine; judge ET as the fever had ended for ET
    # alone would not: the spacing row itself is what must be absent.
    found_all = rule.all_deferrals(fever, ET, D(2028, 3, 2), ListKind.BOOSTER)
    assert SPACING not in {deferral.reason for deferral in found_all}
    unlotted = DeferralFacts(
        animal_id=1, sex="M", fmd_asks=(fmd_ask(D(2028, 3, 1)),), today=D(2028, 3, 1)
    )
    assert deferral_for(unlotted, ET, D(2028, 3, 1), ListKind.BOOSTER) is None


def test_rt04_his_fmd_is_possible_only_from_its_other_holds_last_day() -> None:
    """RT-04 (e = fmd_feasible_from): a kids' month hold on his FMD owed from
    4 Mar 2028 (before his 6 Mar hold) makes his FMD possible only from 4 Mar,
    so an FMD round asking it on 1 Mar holds his ET to 11 Mar, not 8 Mar."""
    day = D(2028, 3, 1)
    facts = lot_male(
        fmd_asks=(fmd_ask(day),),
        fmd_spacing_hold=D(2028, 3, 4),
        fmd_spacing_hold_from=D(2028, 2, 10),
        today=day,
    )
    found = deferral_for(facts, ET, day, ListKind.BOOSTER)
    assert found is not None and found.give_from == D(2028, 3, 11)
    assert detail(found)["fmd_due"] == "2028-03-04"


def test_rt04_j_before_the_fmd_first_week_the_order_is_todays() -> None:
    """RT-04 (j): the lot male inside the festival hold but before his
    FMD-first week (6 Dec 2027, 27 Feb 2028): his ET is never deferred by
    FMD, and his FMD keeps waiting for an ET ask that leaves an FMD day
    before the hold ('listed' to the ask + 7)."""
    for day in (D(2027, 12, 6), D(2028, 2, 27)):
        assert festival_hold_bakrid(day) == F28
        facts = lot_male(fmd_asks=(fmd_ask(day),), clostridial_asks=(et_ask(day),), today=day)
        assert deferral_for(facts, ET, day, ListKind.BOOSTER) is None, day
        held = deferral_for(facts, FMD, day, ListKind.HERD)
        assert held is not None and detail(held)["variant"] == "listed", day
        assert held.give_from == day + timedelta(days=7)


def test_rt04_k_l_m_which_doses_and_lists_fmd_first_holds() -> None:
    """RT-04 (k): a tetanus-only record is never held (a wound or castration
    tetanus); tetanus on any other list, ET and the pre-kidding ET + TT on a
    record are. (l) A goat's own duty and a triggered list are never held,
    and his FMD keeps waiting for his own ET duty ('listed', kind duty). (m)
    An unnamed vaccine takes the later of both sides."""
    day = D(2028, 3, 1)
    facts = lot_male(fmd_asks=(fmd_ask(day),), today=day)
    assert deferral_for(facts, TT, day, ListKind.RECORD) is None
    for programme in (ET, PRE_KIDDING, BQ):
        assert deferral_for(facts, programme, day, ListKind.RECORD) is not None, programme
    for kind in (ListKind.OWED, ListKind.HERD, ListKind.BATCH):
        assert deferral_for(facts, TT, day, kind) is not None, kind
    for kind in (ListKind.DUTY, ListKind.TRIGGERED):
        assert deferral_for(facts, ET, day, kind) is None, kind
        assert not fmd_first_holds(ET, kind)
    duty = lot_male(clostridial_asks=(et_ask(day, "duty"),), today=day)
    listed = deferral_for(duty, FMD, day, ListKind.HERD)
    assert listed is not None and detail(listed)["variant"] == "listed"
    assert (detail(listed)["kind"], listed.give_from) == ("duty", D(2028, 3, 8))
    both = lot_male(fmd_asks=(fmd_ask(day),), clostridial_dose_days=(D(2028, 2, 27),), today=day)
    unnamed = deferral_for(both, None, day, ListKind.HERD)
    assert unnamed is not None and unnamed.reason == SPACING
    # FMD side: the 27 Feb dose holds FMD to 5 Mar; the ET side then waits to
    # 5 Mar + 7: the later one.
    assert unnamed.give_from == D(2028, 3, 12)
    assert detail(unnamed)["variant"] == "fmd_first_due"


def test_rt04_n_the_spacing_rows_selector_and_predicates() -> None:
    """RT-04 (n): FMD_CLOSTRIDIAL_SPACING applies to FMD, an unnamed vaccine,
    ET, ET + TT pre-kidding, tetanus and Black Quarter, never to PPR, goat
    pox or anthrax; the one pair of predicates both sides read."""
    (row,) = [found for found in DEFERRAL_RULES if found.reason == SPACING]
    for programme in (FMD, None, ET, PRE_KIDDING, TT, BQ):
        assert row.vaccines.applies(programme), programme
    for programme in (PPR, GOAT_POX, "Anthrax"):
        assert not row.vaccines.applies(programme), programme
    assert row.lists == SPACING_LISTS
    deadline = no_fmd_from(F28)
    assert clostridial_first_reaches(deadline, D(2028, 2, 27))
    assert not clostridial_first_reaches(deadline, fmd_first_from(F28))
    assert fmd_first_from(F28) == D(2028, 2, 28)
    assert lot_festival(lot_male(), D(2028, 3, 1)) == F28
    assert lot_festival(lot_male(), D(2027, 12, 4)) is None


def test_rt04_the_market_ready_exemption_reads_lot_festival() -> None:
    """MARKET_READY_FMD's exemption and FMD-first read one lot test: a lot
    male ready for sale in the festival hold is never market-held."""
    day = D(2028, 3, 1)
    facts = lot_male(market_ready_days=frozenset({day}), today=day)
    assert deferral_for(facts, FMD, day, ListKind.HERD) is None
    unlotted = DeferralFacts(
        animal_id=1, sex="M", current_bucket="MALE_KIDS", market_ready_days=frozenset({day})
    )
    held = deferral_for(unlotted, FMD, day, ListKind.HERD)
    assert held is not None and held.reason == DeferralReason.MARKET_READY_FMD


# ---------------------------------------------------------------------------
# RT-08: the calendar arithmetic for every Bakrid 2027-2035, and a day either way
# ---------------------------------------------------------------------------
PRE_HOLD_DAYS: dict[date, tuple[tuple[date, date], ...]] = {
    D(2027, 5, 17): ((D(2027, 3, 16), D(2027, 3, 17)),),
    D(2028, 5, 5): ((D(2028, 3, 2), D(2028, 3, 5)),),
    D(2029, 4, 24): ((D(2029, 2, 16), D(2029, 2, 22)),),
    D(2030, 4, 14): ((D(2030, 1, 16), D(2030, 1, 31)), (D(2030, 2, 10), D(2030, 2, 12))),
    D(2031, 4, 3): ((D(2031, 1, 16), D(2031, 2, 1)),),
    D(2032, 3, 22): ((D(2032, 1, 16), D(2032, 1, 21)),),
    D(2033, 3, 11): ((D(2033, 1, 2), D(2033, 1, 9)),),
    D(2034, 2, 28): ((D(2033, 12, 16), D(2033, 12, 29)),),
    D(2035, 2, 17): ((D(2034, 12, 16), D(2034, 12, 18)),),
}


def days_between(start: date, end: date) -> Iterator[date]:
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def shifted_calendar(monkeypatch: pytest.MonkeyPatch, festival: date, shift: int) -> date:
    """Place the embedded calendar with ``festival`` moved ``shift`` days."""
    moved = festival + timedelta(days=shift)
    calendar = dict(_market.BAKRID_DATES_BY_YEAR)
    calendar[festival.year] = ((moved.month, moved.day),)
    monkeypatch.setattr(_market, "BAKRID_DATES_BY_YEAR", calendar)
    return moved


def pre_hold_days(festival: date) -> list[date]:
    deadline = no_fmd_from(festival)
    return [
        day
        for day in days_between(deadline - timedelta(days=70), deadline - timedelta(days=1))
        if cadence_module._pre_hold_fmd_festival(day) == festival
    ]


def test_rt08_the_pre_hold_days_of_every_bakrid_2027_to_2035() -> None:
    """RT-08: the pre-hold FMD days are exactly the plan's for each Bakrid of
    the embedded calendar (2030's two spans: the February worm check's
    drench comes first, so the days from the 1st to the 9th are not)."""
    with pytest.MonkeyPatch.context() as patch:
        # A placed copy of the embedded calendar (conftest reads the real
        # object as 'no calendar').
        patch.setattr(_market, "BAKRID_DATES_BY_YEAR", dict(_market.BAKRID_DATES_BY_YEAR))
        for festival, spans in PRE_HOLD_DAYS.items():
            expected = [day for start, end in spans for day in days_between(start, end)]
            assert pre_hold_days(festival) == expected, festival


@pytest.mark.parametrize("shift", [-1, 0, 1])
def test_rt08_every_give_from_has_a_pre_hold_listing_day_and_the_bounds_hold(
    monkeypatch: pytest.MonkeyPatch, shift: int
) -> None:
    """RT-08 (a)-(e), for every Bakrid 2027-2035 and the date a day either
    way: the festival hold covers the FMD-first week to the catch-up eve; the
    two holds are 32 days apart; every owed FMD give_from after the last
    regular FMD session before the hold has a pre-hold day on or after it and
    before the hold; a clostridial dose held by FMD-first (owed by D + 6, or
    D + 13 with a 14-day gap) is asked by a 1st or 15th before the 28-day
    hold; the 2028 pull-forward month is March, and 1 Mar 2028 is in its
    FMD-first week."""
    for festival in PRE_HOLD_DAYS:
        moved = shifted_calendar(monkeypatch, festival, shift)
        deadline = no_fmd_from(moved)
        for day in days_between(
            fmd_first_from(moved), bakrid_catch_up_day(moved) - timedelta(days=1)
        ):
            assert festival_hold_bakrid(day) == moved, (moved, day)
        assert (no_vaccine_from(moved) - deadline).days == 32
        last_regular = deadline - timedelta(days=1)
        while not cadence_module._regular_fmd_session(last_regular):
            last_regular -= timedelta(days=1)
        listing = pre_hold_days(moved)
        for give_from in days_between(
            last_regular + timedelta(days=1), deadline - timedelta(days=1)
        ):
            assert any(give_from <= day < deadline for day in listing), (moved, give_from)
        assert next_vaccination_session(deadline + timedelta(days=6)) < no_vaccine_from(moved)
        assert next_vaccination_session(deadline + timedelta(days=13)) < no_vaccine_from(moved)
    moved = shifted_calendar(monkeypatch, F28, shift)
    pulled = et_pull_forward(D(2028, 3, 1))
    assert pulled is not None and pulled.festival == moved
    assert fmd_first_from(moved) <= D(2028, 3, 1) < no_fmd_from(moved)


def test_rt08_no_calendar_means_no_pre_hold_day() -> None:
    """Tests that place no Bakrid calendar see no pre-hold day (conftest
    keeps the cadence's guarded_bakrid off)."""
    for day in days_between(D(2028, 3, 2), D(2028, 3, 5)):
        assert cadence_module._pre_hold_fmd_festival(day) is None


# ---------------------------------------------------------------------------
# RT-19, RT-18: the season by the dose, on its dose day (pure)
# ---------------------------------------------------------------------------
def juvenile_kid(*doses: LiveCourseDose, **values: Any) -> DeferralFacts:
    base: dict[str, Any] = {"animal_id": 3, "sex": "M", "dob": D(2026, 10, 5)}
    base.update(values)
    return DeferralFacts(live_course_doses=tuple(doses), **base)


JUVENILE_PPR = LiveCourseDose(PPR, D(2027, 2, 5), True)


def test_rt19_a_juvenile_primed_goats_second_dose_waits_out_june_to_september() -> None:
    """RT-19: a goat whose every valid PPR dose dated before the dose day was
    juvenile is held from June to September on the herd, kids', booster,
    owed and record lists, owed from 10 October that year; not in May or
    October."""
    facts = juvenile_kid(JUVENILE_PPR)
    for kind in (ListKind.HERD, ListKind.KIDS, ListKind.BOOSTER, ListKind.OWED, ListKind.RECORD):
        for month in (6, 7, 8, 9):
            found = deferral_for(facts, PPR, D(2027, month, 12), kind)
            assert found is not None, (kind, month)
            assert (found.reason, found.give_from) == (SEASON, D(2027, 10, 10))
            assert detail(found) == {"variant": "season"}
        for month in (5, 10):
            assert deferral_for(facts, PPR, D(2027, month, 12), kind) is None, (kind, month)


def test_rt19_what_the_season_never_holds() -> None:
    """RT-19: a round a person declared, an adult dose on record, no dose
    (a first dose), an unknown birth date (never juvenile), a dose dated
    after the day judged, a same-day duplicate (no earlier dose), and the
    goat pox of a goat with juvenile PPR only."""
    day = D(2027, 7, 12)
    declared = juvenile_kid(JUVENILE_PPR, owner_declared_list=True)
    assert deferral_for(declared, PPR, day, ListKind.HERD) is None
    # The declared flag means a person's herd round only.
    assert deferral_for(declared, PPR, day, ListKind.KIDS) is not None
    adult = juvenile_kid(JUVENILE_PPR, LiveCourseDose(PPR, D(2027, 5, 1), False))
    assert deferral_for(adult, PPR, day, ListKind.HERD) is None
    assert deferral_for(juvenile_kid(), PPR, day, ListKind.HERD) is None
    unknown = juvenile_kid(LiveCourseDose(PPR, D(2027, 2, 5), False), dob=None)
    assert deferral_for(unknown, PPR, day, ListKind.HERD) is None
    later = juvenile_kid(LiveCourseDose(PPR, D(2027, 7, 20), True))
    assert deferral_for(later, PPR, day, ListKind.HERD) is None
    same_day = juvenile_kid(LiveCourseDose(PPR, day, True))
    assert deferral_for(same_day, PPR, day, ListKind.HERD) is None
    assert deferral_for(juvenile_kid(JUVENILE_PPR), GOAT_POX, day, ListKind.HERD) is None


def test_rt19_an_unnamed_vaccine_is_held_when_either_live_vaccine_qualifies() -> None:
    day = D(2027, 8, 12)
    assert juvenile_second_dose(juvenile_kid(JUVENILE_PPR), None, day)
    found = deferral_for(juvenile_kid(JUVENILE_PPR), None, day, ListKind.RECORD)
    assert found is not None and found.reason == SEASON
    adult_only = juvenile_kid(LiveCourseDose(GOAT_POX, D(2027, 5, 1), False))
    assert not juvenile_second_dose(adult_only, None, day)
    assert deferral_for(adult_only, None, day, ListKind.RECORD) is None


def test_rt19_the_season_rows_selector_and_lists() -> None:
    (row,) = [found for found in DEFERRAL_RULES if found.reason == SEASON]
    assert row.lists == HERD_TYPE_LISTS
    for programme in (PPR, GOAT_POX, None):
        assert row.vaccines.applies(programme), programme
    for programme in (FMD, ET):
        assert not row.vaccines.applies(programme), programme
    assert row.docs_owed_from == "10 October"


def test_rt18_batch_outbreak_triggered_and_duty_lists_are_never_season_held() -> None:
    """RT-18 (pure): a bought kid's quarantine PPR (BATCH), an outbreak or
    triggered list and a goat's own duty are never held by the season rule
    (quarantine timing stays quarantine-v2's)."""
    facts = juvenile_kid(JUVENILE_PPR)
    for kind in (ListKind.BATCH, ListKind.OUTBREAK, ListKind.TRIGGERED, ListKind.DUTY):
        assert deferral_for(facts, PPR, D(2027, 7, 12), kind) is None, kind


# ---------------------------------------------------------------------------
# DB fixtures (issue 1)
# ---------------------------------------------------------------------------
async def a27(client: httpx.AsyncClient, headers: Headers, farm_id: int, tag: str = "A27") -> int:
    """RT-01's lot male (the reviewer's case): an early A-window 2027 male
    (DOB 1 Mar 2027, the 2028 lot), ET course 1 May / 1 Jun 2027 and protocol
    repeats 1 Sep 2027 and 1 Jan 2028 (next 1 May 2028, pulled into March),
    FMD 1 Jul and 10 Aug 2027, PPR and goat pox 1 Jul and 10 Oct 2027."""
    lot = await goat(client, headers, tag, sex="M", born=D(2027, 3, 1))
    for day in (D(2027, 5, 1), D(2027, 6, 1), D(2027, 9, 1), D(2028, 1, 1)):
        await dose(farm_id, lot, ET, day)
    for name in FOUR_MONTH:
        await dose(farm_id, lot, name, D(2027, 7, 1))
    await dose(farm_id, lot, FMD, D(2027, 8, 10))
    for name in (PPR, GOAT_POX):
        await dose(farm_id, lot, name, D(2027, 10, 10))
    return lot


async def own_duty(farm_id: int, animal_id: int, title: str, due: date) -> int:
    """A goat's own PENDING vaccine duty (its programmes parse from its title)."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            animal_id=animal_id,
            title=title,
            title_key="repair1_own_duty",
            title_args={"due_date": due.isoformat()},
            due_date=due,
            category="VACCINE",
            status="PENDING",
            auto_generated=True,
        )
        db.add(task)
        await db.commit()
        return task.id


def row_of(rows: dict[tuple[int, str], Any], animal_id: int, programme: str) -> tuple[Any, ...]:
    row = rows[(animal_id, programme)]
    return (row.reason, row.give_from, dict(row.detail or {}))


async def record_one(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    programme: str,
    on: date,
    **extra: object,
) -> httpx.Response:
    """A one-animal VACCINE record of ``programme`` dated ``on``."""
    return await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": animal_id,
            "type": "VACCINE",
            "disease_target": programme,
            "schedule_template_name": programme,
            "date": on.isoformat(),
            **extra,
        },
        headers=headers,
    )


async def check_reasons(
    client: httpx.AsyncClient,
    headers: Headers,
    animal_id: int,
    on: date,
    programme: str,
    *,
    task_id: int | None = None,
) -> list[dict[str, Any]]:
    """The one-animal pre-save check's deferrals for a ``programme`` dose."""
    body: dict[str, Any] = {
        "animal_id": animal_id,
        "date": on.isoformat(),
        "type": "VACCINE",
        "schedule_template_name": programme,
        "disease_target": programme,
    }
    if task_id is not None:
        body["task_id"] = task_id
    response = await client.post(
        "/api/health/events/vaccine-deferral-check", json=body, headers=headers
    )
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    assert found["applies"] is True, found
    return list(found["deferrals"])


def reasons_of(deferrals_out: list[dict[str, Any]]) -> list[str]:
    return [str(row["reason"]) for row in deferrals_out]


async def owed_round_of(farm_id: int, session: date, components: list[str]) -> Task:
    found = [
        task
        for task in await hrd.owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == session.isoformat()
        and (task.title_args or {}).get("components") == components
    ]
    assert len(found) == 1, found
    return found[0]


# ---------------------------------------------------------------------------
# RT-01, RT-33: the reviewer's 2028 case
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("shift", [-1, 0, 1])
async def test_rt01_the_2028_lot_keeps_its_1_march_fmd_and_its_et_follows_a_week_later(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, shift: int
) -> None:
    """RT-01 (R2, R37; register CAL-BAKRID, CAL-FMD). Bakrid 5 May 2028 (and
    a day either way): no FMD from 6 Mar, FMD-first from 28 Feb. The 1 Mar
    herd FMD round asks A27's FMD with no row; the March ET booster and repeat
    round's pulled-forward ET waits for it (fmd_first_due, to 8 Mar,
    estimated). His FMD recorded on 2 Mar is saved; no pre-hold list lists
    him; the 15 Mar session lists his ET and its record is saved: FMD by
    5 Mar, ET from FMD + 7 and before the 28-day hold."""
    young_stock_only(monkeypatch)
    festival = shifted_calendar(monkeypatch, F28, shift)
    deadline = no_fmd_from(festival)
    headers, farm_id = await farm(client)
    lot = await a27(client, headers, farm_id)
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    assert lot in await targets(await hrd.task_of(herd_id))
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    assert await deferrals(await hrd.task_of(herd_id)) == {}, "his FMD waits for nothing"
    march = await young_round(farm_id, BOOSTER, [ET], D(2028, 3, 1))
    assert march is not None and lot in await targets(march)
    rows = await deferrals(march)
    assert set(rows) == {(lot, ET)}
    assert row_of(rows, lot, ET) == (
        SPACING.value,
        D(2028, 3, 8),
        {
            "variant": "fmd_first_due",
            "fmd_due": "2028-03-01",
            "fmd_by": (deadline - timedelta(days=1)).isoformat(),
            "festival": festival.isoformat(),
        },
    )
    assert rows[(lot, ET)].give_from_estimated
    hrd.pin_routes(monkeypatch, D(2028, 3, 2))
    recorded = await record_one(client, headers, lot, FMD, D(2028, 3, 2))
    assert recorded.status_code == 201, recorded.text
    assert (lot, FMD) in await coverage(await hrd.task_of(herd_id))
    for day in days_between(D(2028, 3, 3), deadline - timedelta(days=1)):
        await sweep(monkeypatch, farm_id, day)
        assert lot not in await hrd.listed_for(farm_id, day, FMD), day
    await sweep(monkeypatch, farm_id, D(2028, 3, 15))
    assert await hrd.listed_for(farm_id, D(2028, 3, 15), ET) == {lot}
    assert lot not in await hrd.listed_for(farm_id, D(2028, 3, 15), FMD)
    owed = await owed_round_of(farm_id, D(2028, 3, 15), [ET])
    hrd.pin_routes(monkeypatch, D(2028, 3, 15))
    given = await client.post(
        "/api/health/events",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "task_id": owed.id,
            "expected_animal_ids": [lot],
            "date": "2028-03-15",
        },
        headers=headers,
    )
    assert given.status_code == 201, given.text
    assert D(2028, 3, 15) >= D(2028, 3, 2) + timedelta(days=7)
    assert D(2028, 3, 15) < no_vaccine_from(festival)


async def test_rt01_with_no_fmd_given_the_hold_owes_it_and_his_et_is_still_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-01, the variant with no FMD by 5 Mar: the herd round asks him every
    day to the eve (no pre-hold list doubles it); on 6 Mar BAKRID_FMD holds
    it there, owed on the catch-up day (12 May); the 15 Mar session lists his
    ET."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await a27(client, headers, farm_id)
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    for day in days_between(D(2028, 3, 2), D(2028, 3, 5)):
        await sweep(monkeypatch, farm_id, day)
        assert lot not in await hrd.listed_for(farm_id, day, FMD), day
    await sweep(monkeypatch, farm_id, D(2028, 3, 6))
    rows = await deferrals(await hrd.task_of(herd_id))
    assert (rows[(lot, FMD)].reason, rows[(lot, FMD)].give_from) == (
        DeferralReason.BAKRID_FMD.value,
        D(2028, 5, 12),
    )
    await sweep(monkeypatch, farm_id, D(2028, 3, 15))
    assert await hrd.listed_for(farm_id, D(2028, 3, 15), ET) == {lot}


async def test_rt33_a_protocol_et_due_on_1_march_waits_for_his_fmd_and_a_credited_male_is_asked(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-33 (the documented residual R43 d): a 2028 lot male whose protocol
    ET falls due on 1 Mar 2028 (last ET 1 Nov 2027) while the 1 Mar herd
    round asks his FMD: his ET waits to 8 Mar and the 15 Mar session asks it,
    4.5 months after his last dose. The control, whose FMD the herd round
    credits (a dose on 10 Feb 2028, reaching the September round), is asked
    his ET on 1 Mar."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    males: list[int] = []
    for tag in ("LATE-ET", "CREDITED"):
        male = await goat(client, headers, tag, sex="M", born=D(2027, 3, 1))
        for day in (D(2027, 7, 1), D(2027, 8, 1), D(2027, 11, 1)):
            await dose(farm_id, male, ET, day)
        for name in FOUR_MONTH:
            await dose(farm_id, male, name, D(2027, 7, 1))
        await dose(farm_id, male, FMD, D(2027, 8, 10))
        males.append(male)
    late, credited = males
    await dose(farm_id, credited, FMD, D(2028, 2, 10))
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    herd = await hrd.task_of(herd_id)
    assert (credited, FMD) in await coverage(herd), "the herd round credits his February FMD"
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    march = await young_round(farm_id, BOOSTER, [ET], D(2028, 3, 1))
    assert march is not None and {late, credited} <= await targets(march)
    rows = await deferrals(march)
    assert row_of(rows, late, ET)[:2] == (SPACING.value, D(2028, 3, 8))
    assert (credited, ET) not in rows
    await sweep(monkeypatch, farm_id, D(2028, 3, 15))
    assert late in await hrd.listed_for(farm_id, D(2028, 3, 15), ET)


# ---------------------------------------------------------------------------
# RT-02: 2027, ET first on 1 Mar, FMD by 17 Mar
# ---------------------------------------------------------------------------
async def l27(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, tag: str, born: date
) -> int:
    """RT-02's history: ET 15 Mar, 15 Apr, 1 Jul and 1 Nov 2026 (the protocol
    repeat falls on 1 Mar 2027), FMD 1 Jun, 1 Jul and 1 Sep 2026, PPR and goat
    pox 1 Jun and 1 Sep 2026."""
    male = await goat(client, headers, tag, sex="M", born=born)
    for day in (D(2026, 3, 15), D(2026, 4, 15), D(2026, 7, 1), D(2026, 11, 1)):
        await dose(farm_id, male, ET, day)
    for day in (D(2026, 6, 1), D(2026, 7, 1), D(2026, 9, 1)):
        await dose(farm_id, male, FMD, day)
    for name in (PPR, GOAT_POX):
        for day in (D(2026, 6, 1), D(2026, 9, 1)):
            await dose(farm_id, male, name, day)
    return male


async def test_rt02_the_2027_lot_gets_et_first_and_its_fmd_by_17_march(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-02 (Bakrid 17 May 2027: FMD-first from 11 Mar, no FMD from 18 Mar).
    On 1 Mar the herd round's FMD waits for the March ET round's ask
    ('listed', to 8 Mar) and the ET is asked: no FMD-first row anywhere.
    (a) ET given 1 Mar: the 15 Mar session lists his FMD. (b) ET given
    9 Mar: his FMD waits to 16 Mar; the 16 Mar pre-hold list lists him. (c)
    ET given 10 Mar: the 17 Mar pre-hold list lists him. (d) No ET by 11 Mar:
    an ET record through the March round on 11 Mar is refused
    (fmd_first_due, owed from 18 Mar) and the 11 Mar sweep writes that row;
    exactly one open list asks his ET by 1 Apr. The control (30 months on
    Bakrid, outside the lot) keeps today's outcomes and gets no pre-hold
    list."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    a = await l27(client, headers, farm_id, "L27A", D(2026, 1, 15))
    b = await l27(client, headers, farm_id, "L27B", D(2026, 1, 15))
    c = await l27(client, headers, farm_id, "L27C", D(2026, 1, 15))
    d = await l27(client, headers, farm_id, "L27D", D(2026, 1, 15))
    control = await l27(client, headers, farm_id, "OLD", D(2024, 11, 1))
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2027, 3, 1))
    await sweep(monkeypatch, farm_id, D(2027, 3, 1))
    herd = await hrd.task_of(herd_id)
    march = await young_round(farm_id, BOOSTER, [ET], D(2027, 3, 1))
    assert march is not None and {a, b, c, d, control} <= await targets(march)
    assert await deferrals(march) == {}, "ET first: no FMD-first row on 1 Mar"
    rows = await deferrals(herd)
    for male in (a, b, c, d, control):
        reason, give_from, found = row_of(rows, male, FMD)
        assert (reason, give_from, found["variant"]) == (SPACING.value, D(2027, 3, 8), "listed")
    await dose(farm_id, a, ET, D(2027, 3, 1))
    await credit(farm_id, [a], D(2027, 3, 1))
    await dose(farm_id, b, ET, D(2027, 3, 9))
    await credit(farm_id, [b], D(2027, 3, 9))
    await dose(farm_id, c, ET, D(2027, 3, 10))
    await credit(farm_id, [c], D(2027, 3, 10))
    hrd.pin_routes(monkeypatch, D(2027, 3, 11))
    body = hrd.pen_record(
        march.id,
        [d, control],
        D(2027, 3, 11),
        bucket="MALE_KIDS",
        disease_target=ET,
        schedule_template_name=ET,
    )
    refused = await client.post("/api/health/events", json=body, headers=headers)
    assert hrd.deferred_refusal(refused) == {d: SPACING.value}, refused.text
    check = await check_reasons(client, headers, d, D(2027, 3, 11), ET, task_id=march.id)
    (spaced,) = [row for row in check if row["reason"] == SPACING.value]
    assert spaced["give_from"] == "2027-03-18"
    assert spaced["detail"]["variant"] == "fmd_first_due"
    assert spaced["detail"]["fmd_due"] == "2027-03-11"
    assert not [
        row
        for row in await check_reasons(client, headers, control, D(2027, 3, 11), ET)
        if row["reason"] == SPACING.value
    ]
    # The control's ET record that day is saved (no FMD-first outside the lot).
    alone = hrd.pen_record(
        march.id,
        [control],
        D(2027, 3, 11),
        bucket="MALE_KIDS",
        disease_target=ET,
        schedule_template_name=ET,
    )
    saved = await client.post("/api/health/events", json=alone, headers=headers)
    assert saved.status_code == 201, saved.text
    await sweep(monkeypatch, farm_id, D(2027, 3, 11))
    rows = await deferrals(march)
    assert row_of(rows, d, ET)[:2] == (SPACING.value, D(2027, 3, 18))
    await sweep(monkeypatch, farm_id, D(2027, 3, 15))
    listed = await hrd.listed_for(farm_id, D(2027, 3, 15), FMD)
    # The control's FMD waits a week after his 11 Mar ET, as every goat's.
    assert {a, d} <= listed and not {b, c, control} & listed
    await sweep(monkeypatch, farm_id, D(2027, 3, 16))
    assert await hrd.listed_for(farm_id, D(2027, 3, 16), FMD) == {b}
    await sweep(monkeypatch, farm_id, D(2027, 3, 17))
    assert await hrd.listed_for(farm_id, D(2027, 3, 17), FMD) == {c}
    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    asking_et = await rounds_asking(farm_id, d, ET)
    assert len(asking_et) == 1, asking_et


async def rounds_asking(farm_id: int, animal_id: int, component: str) -> list[int]:
    """The open herd-level rounds that still ask ``animal_id`` for
    ``component`` (listed, not excluded, neither covered nor deferred)."""
    from app.models import HealthRoundExclusion, HealthRoundTarget

    async with get_sessionmaker()() as db:
        open_rounds = (
            await db.execute(
                select(Task.id, HealthRound.required_components)
                .join(HealthRound, HealthRound.task_id == Task.id)
                .join(
                    HealthRoundTarget,
                    (HealthRoundTarget.task_id == Task.id)
                    & (HealthRoundTarget.animal_id == animal_id),
                )
                .where(Task.farm_id == farm_id, Task.status == "PENDING")
            )
        ).all()
        found: list[int] = []
        for task_id, components in open_rounds:
            if component not in components:
                continue
            excluded = await db.get(HealthRoundExclusion, (task_id, animal_id))
            if excluded is not None:
                continue
            task = await db.get(Task, task_id)
            assert task is not None
            if (animal_id, component) in await coverage(task):
                continue
            if (animal_id, component) in await deferrals(task):
                continue
            found.append(int(task_id))
        return found


# ---------------------------------------------------------------------------
# RT-03: 2029, the 10 Feb FMD stays; an ET on 9 Feb gives FMD by 22 Feb
# ---------------------------------------------------------------------------
async def l29(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, tag: str, sex: str, et_on: date
) -> int:
    """RT-03's history (the 2029 lot when male): ET course 1 Nov / 1 Dec 2027,
    repeats 1 Mar, 1 Jul and 1 Oct 2028; FMD 1 Jan, 29 Jan and 5 Aug 2028 (the
    vet's next due 5 Feb 2029: the February FMD booster and repeat round asks
    it on the 10th); PPR and goat pox 1 Jan and 1 Apr 2028; ET on ``et_on``."""
    animal_id = await goat(client, headers, tag, sex=sex, born=D(2027, 9, 1))
    for day in (D(2027, 11, 1), D(2027, 12, 1), D(2028, 3, 1), D(2028, 7, 1), D(2028, 10, 1)):
        await dose(farm_id, animal_id, ET, day)
    await dose(farm_id, animal_id, FMD, D(2028, 1, 1))
    await dose(farm_id, animal_id, FMD, D(2028, 1, 29))
    await dose(farm_id, animal_id, FMD, D(2028, 8, 5), next_due=D(2029, 2, 5))
    for name in (PPR, GOAT_POX):
        for day in (D(2028, 1, 1), D(2028, 4, 1)):
            await dose(farm_id, animal_id, name, day)
    await dose(farm_id, animal_id, ET, et_on)
    return animal_id


async def test_rt03_the_2029_lot_keeps_its_10_february_fmd(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-03 (Bakrid 24 April 2029: no FMD from 23 Feb, FMD-first from
    16 Feb). An ET on 1 Feb never moves the 10 Feb FMD of L29 (the
    month-later spacing would land past his hold): no row, and his FMD
    record that day is saved. An ET on 9 Feb holds L29-LATE's FMD a week
    ('dose', to 16 Feb, not 'month_dose'): the 15 Feb session does not list
    him, the 16 Feb pre-hold list does. A female outside the lot keeps
    'month_dose' (to 1 March)."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    on_time = await l29(client, headers, farm_id, "L29", "M", D(2029, 2, 1))
    late = await l29(client, headers, farm_id, "L29-LATE", "M", D(2029, 2, 9))
    control = await l29(client, headers, farm_id, "DOE29", "F", D(2029, 2, 1))
    await sweep(monkeypatch, farm_id, D(2029, 2, 10))
    february = await young_round(farm_id, BOOSTER, [FMD], D(2029, 2, 1))
    assert february is not None
    assert {on_time, late, control} <= await targets(february)
    rows = await deferrals(february)
    assert (on_time, FMD) not in rows
    reason, give_from, found = row_of(rows, late, FMD)
    assert (reason, give_from, found["variant"]) == (SPACING.value, D(2029, 2, 16), "dose")
    reason, give_from, found = row_of(rows, control, FMD)
    assert (reason, give_from, found["variant"]) == (SPACING.value, D(2029, 3, 1), "month_dose")
    hrd.pin_routes(monkeypatch, D(2029, 2, 10))
    saved = await record_one(client, headers, on_time, FMD, D(2029, 2, 10))
    assert saved.status_code == 201, saved.text
    await sweep(monkeypatch, farm_id, D(2029, 2, 15))
    assert late not in await hrd.listed_for(farm_id, D(2029, 2, 15), FMD)
    await sweep(monkeypatch, farm_id, D(2029, 2, 16))
    assert await hrd.listed_for(farm_id, D(2029, 2, 16), FMD) == {late}
    (pre_hold,) = [
        task
        for task in await hrd.owed_rounds(farm_id)
        if (task.title_args or {}).get("session") == "2029-02-16"
    ]
    assert pre_hold.title_args["festival"] == "2029-04-24"
    assert pre_hold.title_args["fmd_by"] == "2029-02-22"


# ---------------------------------------------------------------------------
# RT-05: the rows do not depend on the order the rounds were issued
# ---------------------------------------------------------------------------
async def test_rt05_a_the_young_stock_rounds_issued_first_give_the_same_rows(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-05 (a): RT-01 with the kids' rounds issued first (a 1 Mar 2028
    sweep), then the herd FMD round declared and the day swept again: the
    same rows (none on the herd round; the ET waits to 8 Mar)."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await a27(client, headers, farm_id)
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    march = await young_round(farm_id, BOOSTER, [ET], D(2028, 3, 1))
    assert march is not None and lot in await targets(march)
    assert await deferrals(march) == {}
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    assert await deferrals(await hrd.task_of(herd_id)) == {}
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    assert await deferrals(await hrd.task_of(herd_id)) == {}
    rows = await deferrals(march)
    assert row_of(rows, lot, ET) == (
        SPACING.value,
        D(2028, 3, 8),
        {
            "variant": "fmd_first_due",
            "fmd_due": "2028-03-01",
            "fmd_by": "2028-03-05",
            "festival": "2028-05-05",
        },
    )


@pytest.mark.parametrize("herd_first", [True, False])
async def test_rt05_b_a_wound_tetanus_gives_the_same_rows_in_either_round_order(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, herd_first: bool
) -> None:
    """RT-05 (b): lot male B with a wound tetanus on 27 Feb 2028 (unlinked),
    the 1 Mar herd FMD round and the March ET pull-forward round, issued in
    either order: the herd round holds his FMD to 5 Mar ('dose'), the ET
    round holds his ET to 12 Mar (fmd_first_due, his FMD due 5 Mar), and the
    5 Mar pre-hold list lists his FMD."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    lot = await a27(client, headers, farm_id, tag="B28")
    await dose(farm_id, lot, TT, D(2028, 2, 27))
    if herd_first:
        herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
        await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    else:
        await sweep(monkeypatch, farm_id, D(2028, 3, 1))
        herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
        await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    herd_rows = await deferrals(await hrd.task_of(herd_id))
    reason, give_from, found = row_of(herd_rows, lot, FMD)
    assert (reason, give_from, found["variant"]) == (SPACING.value, D(2028, 3, 5), "dose")
    march = await young_round(farm_id, BOOSTER, [ET], D(2028, 3, 1))
    assert march is not None
    assert row_of(await deferrals(march), lot, ET) == (
        SPACING.value,
        D(2028, 3, 12),
        {
            "variant": "fmd_first_due",
            "fmd_due": "2028-03-05",
            "fmd_by": "2028-03-05",
            "festival": "2028-05-05",
        },
    )
    for day in days_between(D(2028, 3, 2), D(2028, 3, 4)):
        await sweep(monkeypatch, farm_id, day)
        assert lot not in await hrd.listed_for(farm_id, day, FMD), day
    await sweep(monkeypatch, farm_id, D(2028, 3, 5))
    assert await hrd.listed_for(farm_id, D(2028, 3, 5), FMD) == {lot}


# ---------------------------------------------------------------------------
# RT-06: the one-animal record, on the RECORD list
# ---------------------------------------------------------------------------
async def test_rt06_one_animal_records_in_the_fmd_first_week(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-06. The 1 Mar 2028 herd FMD round asks both lot males. Goat A: the
    pre-save check on 2 Mar holds his ET (fmd_first_due); his FMD record that
    day is saved; from it his ET waits a week (fmd_first_dose, to 9 Mar): a
    record on 5 Mar is refused, then saved naming him; on 9 Mar nothing
    holds it. Goat B: an ET given anyway on 2 Mar is saved with its reason,
    and then his FMD that day is refused for the spacing ('dose', to 9 Mar):
    the named residual R43 (a)."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    goat_a = await a27(client, headers, farm_id, tag="A28")
    goat_b = await a27(client, headers, farm_id, tag="B28")
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    assert {goat_a, goat_b} <= await targets(await hrd.task_of(herd_id))
    hrd.pin_routes(monkeypatch, D(2028, 3, 2))
    (held,) = [
        row
        for row in await check_reasons(client, headers, goat_a, D(2028, 3, 2), ET)
        if row["reason"] == SPACING.value
    ]
    assert held["detail"]["variant"] == "fmd_first_due"
    assert held["give_from"] == "2028-03-09"
    fmd = await record_one(client, headers, goat_a, FMD, D(2028, 3, 2))
    assert fmd.status_code == 201, fmd.text
    hrd.pin_routes(monkeypatch, D(2028, 3, 5))
    (after,) = [
        row
        for row in await check_reasons(client, headers, goat_a, D(2028, 3, 5), ET)
        if row["reason"] == SPACING.value
    ]
    assert (after["detail"]["variant"], after["detail"]["fmd_on"], after["give_from"]) == (
        "fmd_first_dose",
        "2028-03-02",
        "2028-03-09",
    )
    refused = await record_one(client, headers, goat_a, ET, D(2028, 3, 5))
    assert hrd.deferred_refusal(refused) == {goat_a: SPACING.value}, refused.text
    named = await record_one(
        client, headers, goat_a, ET, D(2028, 3, 5), vaccine_deferral_given_ids=[goat_a]
    )
    assert named.status_code == 201, named.text
    assert [row["deferral_reasons"] for row in named.json()] == [[SPACING.value]]
    hrd.pin_routes(monkeypatch, D(2028, 3, 9))
    assert SPACING.value not in reasons_of(
        await check_reasons(client, headers, goat_a, D(2028, 3, 9), ET)
    )
    hrd.pin_routes(monkeypatch, D(2028, 3, 2))
    given = await hrd.post_vaccine_answering(
        client,
        headers,
        {
            "scope": "animal",
            "animal_id": goat_b,
            "type": "VACCINE",
            "disease_target": ET,
            "schedule_template_name": ET,
            "date": "2028-03-02",
        },
        given_anyway={goat_b: {SPACING.value}},
    )
    assert given.status_code == 201, given.text
    blocked = await record_one(client, headers, goat_b, FMD, D(2028, 3, 2))
    assert hrd.deferred_refusal(blocked) == {goat_b: SPACING.value}, blocked.text
    (spaced,) = [
        row
        for row in await check_reasons(client, headers, goat_b, D(2028, 3, 2), FMD)
        if row["reason"] == SPACING.value
    ]
    assert (spaced["detail"]["variant"], spaced["give_from"]) == ("dose", "2028-03-09")


# ---------------------------------------------------------------------------
# RT-07: the owed sessions in the FMD-first week (2027)
# ---------------------------------------------------------------------------
async def test_rt07_an_owed_et_waits_for_the_owed_fmd_and_one_list_asks_each(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-07. The 2027 lot male L27 has a fever mark on 1 Mar 2027: the 1 Mar
    herd round leaves out his FMD and the March ET round his ET, both owed
    from 15 Mar. On 15 Mar (in his FMD-first week) the [FMD] owed round lists
    him and no ET owed round does (his owed FMD holds it), so no owed round
    is issued and closed in one sweep. By 1 Apr exactly one open list asks
    his ET (the April booster and repeat round), and the 1 Apr session skips
    him. One recorded ET credits it."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    male = await l27(client, headers, farm_id, "L27", D(2026, 1, 15))
    await hrd.mark(farm_id, male, D(2027, 3, 1), ["FEVER"])
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2027, 3, 1))
    await sweep(monkeypatch, farm_id, D(2027, 3, 1))
    assert row_of(await deferrals(await hrd.task_of(herd_id)), male, FMD)[:2] == (
        DeferralReason.FITNESS.value,
        D(2027, 3, 15),
    )
    march = await young_round(farm_id, BOOSTER, [ET], D(2027, 3, 1))
    assert march is not None
    assert row_of(await deferrals(march), male, ET)[:2] == (
        DeferralReason.FITNESS.value,
        D(2027, 3, 15),
    )
    await sweep(monkeypatch, farm_id, D(2027, 3, 15))
    assert male in await hrd.listed_for(farm_id, D(2027, 3, 15), FMD)
    assert male not in await hrd.listed_for(farm_id, D(2027, 3, 15), ET)
    for task in await hrd.owed_rounds(farm_id):
        assert (await hrd.task_of(task.id)).status == "PENDING", task.title_args
    fmd_owed = await owed_round_of(farm_id, D(2027, 3, 15), [FMD])
    await dose(farm_id, male, FMD, D(2027, 3, 15))
    await credit(farm_id, [male], D(2027, 3, 15))
    assert (male, FMD) in await coverage(fmd_owed)
    await sweep(monkeypatch, farm_id, D(2027, 3, 16))
    await sweep(monkeypatch, farm_id, D(2027, 4, 1))
    asking = await rounds_asking(farm_id, male, ET)
    april = await young_round(farm_id, BOOSTER, [ET], D(2027, 4, 1))
    assert april is not None and asking == [april.id]
    assert male not in await hrd.listed_for(farm_id, D(2027, 4, 1), ET)
    await dose(farm_id, male, ET, D(2027, 4, 2))
    await credit(farm_id, [male], D(2027, 4, 2))
    assert await rounds_asking(farm_id, male, ET) == []


# ---------------------------------------------------------------------------
# RT-29: the session gap closed by the pre-hold lists
# ---------------------------------------------------------------------------
async def test_rt29_every_owed_fmd_with_a_legal_day_is_asked_before_the_2028_hold(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-29 (a)-(f), 2028 lot males with the 1 Mar herd FMD round. ET given
    24, 25 and 27 Feb (a February list worked late) hold their FMD to 2, 3
    and 5 Mar; a wound tetanus on 26 Feb to 4 Mar; a fever mark on 20 Feb to
    5 Mar: the pre-hold list of each day lists each, so every FMD comes by
    5 Mar. (f) An ET given on 28 Feb holds FMD to 6 Mar, the first day of the
    hold: no list asks it before the hold, and from 6 Mar the hold owes it on
    the catch-up day (the named residual R43 (a))."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    expected: dict[int, date] = {}
    for tag, given, programme in (
        ("ET24", D(2028, 2, 24), ET),
        ("ET25", D(2028, 2, 25), ET),
        ("ET27", D(2028, 2, 27), ET),
        ("TT26", D(2028, 2, 26), TT),
    ):
        male = await a27(client, headers, farm_id, tag=tag)
        await dose(farm_id, male, programme, given)
        expected[male] = given + timedelta(days=7)
    fever = await a27(client, headers, farm_id, tag="FEVER")
    await hrd.mark(farm_id, fever, D(2028, 2, 20), ["FEVER"])
    expected[fever] = D(2028, 3, 5)
    lost = await a27(client, headers, farm_id, tag="ET28")
    await dose(farm_id, lost, ET, D(2028, 2, 28))
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    rows = await deferrals(await hrd.task_of(herd_id))
    for male, owed_from in expected.items():
        assert rows[(male, FMD)].give_from == owed_from, male
    assert rows[(lost, FMD)].give_from == D(2028, 3, 6)
    await sweep(monkeypatch, farm_id, D(2028, 3, 1))
    listed_on: dict[int, date] = {}
    for day in days_between(D(2028, 3, 2), D(2028, 3, 5)):
        await sweep(monkeypatch, farm_id, day)
        for male in await hrd.listed_for(farm_id, day, FMD):
            listed_on.setdefault(male, day)
    assert listed_on == expected
    hrd.pin_routes(monkeypatch, D(2028, 3, 6))
    reasons = reasons_of(await check_reasons(client, headers, lost, D(2028, 3, 6), FMD))
    assert reasons[0] == DeferralReason.BAKRID_FMD.value


async def test_rt29_g_the_2030_pre_hold_list_takes_an_fmd_held_by_a_4_february_et(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-29 (g): 2030 (Bakrid 14 April: no FMD from 13 Feb). A lot male
    with an ET on 4 Feb and his FMD on the 10 Feb booster and repeat round:
    'dose' to 11 Feb (the month-later spacing would pass his hold), listed on
    the 11 Feb pre-hold list."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    male = await goat(client, headers, "L30", sex="M", born=D(2029, 1, 1))
    for day in (D(2029, 3, 1), D(2029, 3, 29), D(2029, 7, 1), D(2029, 11, 1)):
        await dose(farm_id, male, ET, day)
    await dose(farm_id, male, FMD, D(2029, 5, 1))
    await dose(farm_id, male, FMD, D(2029, 5, 29))
    await dose(farm_id, male, FMD, D(2029, 8, 5), next_due=D(2030, 2, 5))
    for name in (PPR, GOAT_POX):
        await dose(farm_id, male, name, D(2029, 5, 1))
        await dose(farm_id, male, name, D(2029, 8, 5))
    await dose(farm_id, male, ET, D(2030, 2, 4))
    await sweep(monkeypatch, farm_id, D(2030, 2, 10))
    february = await young_round(farm_id, BOOSTER, [FMD], D(2030, 2, 1))
    assert february is not None and male in await targets(february)
    reason, give_from, found = row_of(await deferrals(february), male, FMD)
    assert (reason, give_from, found["variant"]) == (SPACING.value, D(2030, 2, 11), "dose")
    await sweep(monkeypatch, farm_id, D(2030, 2, 11))
    assert await hrd.listed_for(farm_id, D(2030, 2, 11), FMD) == {male}


# ---------------------------------------------------------------------------
# RT-30, RT-31: what counts as needed and possible; own duties and tetanus
# ---------------------------------------------------------------------------
async def test_rt30_an_abandoned_fmd_duty_holds_his_et_only_in_the_fmd_first_week(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-30 (c): an abandoned PENDING own FMD duty of a 2028 lot male (due
    10 Dec 2027) is an FMD need while it stays pending: in January his ET is
    not held (before the week); on 28 Feb it is held to 6 Mar (his FMD due
    then); on 6 Mar (the hold) it is not. (a) An own FMD duty due 8 Mar (on
    or after the hold) holds nothing on 4 Mar."""
    headers, farm_id = await farm(client)
    hrd.place_bakrid_calendar(monkeypatch)
    lot = await a27(client, headers, farm_id, tag="DUTY28")
    await own_duty(farm_id, lot, "FMD vaccine: DUTY28", D(2027, 12, 10))
    late = await a27(client, headers, farm_id, tag="LATE28")
    await own_duty(farm_id, late, "FMD vaccine: LATE28", D(2028, 3, 8))
    for day, held_to in (
        (D(2028, 1, 10), None),
        (D(2028, 2, 28), "2028-03-06"),
        (D(2028, 3, 6), None),
    ):
        hrd.pin_routes(monkeypatch, day)
        spaced = [
            row
            for row in await check_reasons(client, headers, lot, day, ET)
            if row["reason"] == SPACING.value
        ]
        assert [row["give_from"] for row in spaced] == ([held_to] if held_to else []), day
    hrd.pin_routes(monkeypatch, D(2028, 3, 4))
    assert SPACING.value not in reasons_of(
        await check_reasons(client, headers, late, D(2028, 3, 4), ET)
    )


async def test_rt31_his_own_et_duty_and_a_wound_tetanus_are_never_held(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-31. (a) C28's own PENDING ET + TT duty due 1 Mar 2028 holds his FMD
    on the 1 Mar herd round ('listed', kind duty, to 8 Mar: FMD and ET are
    never asked in one handling) and the duty's record is saved (residual
    R43 b). (b) A tetanus-only record of a lot male the herd round asks is
    saved on 2 Mar with no spacing reason; his FMD then waits to 9 Mar
    (residual R43 c). (d) An unlinked 'ET + TT' vial record is refused for
    its ET."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    with_duty = await a27(client, headers, farm_id, tag="C28")
    duty_id = await own_duty(farm_id, with_duty, "ET + TT vaccine: C28", D(2028, 3, 1))
    wound = await a27(client, headers, farm_id, tag="W28")
    vial = await a27(client, headers, farm_id, tag="V28")
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
    rows = await deferrals(await hrd.task_of(herd_id))
    reason, give_from, found = row_of(rows, with_duty, FMD)
    assert (reason, give_from, found["variant"], found["kind"]) == (
        SPACING.value,
        D(2028, 3, 8),
        "listed",
        "duty",
    )
    assert (wound, FMD) not in rows and (vial, FMD) not in rows
    hrd.pin_routes(monkeypatch, D(2028, 3, 1))
    duty_record = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": with_duty,
            "type": "VACCINE",
            "disease_target": f"{ET}, {TT}",
            "product_name": "ET + TT",
            "task_id": duty_id,
            "date": "2028-03-01",
        },
        headers=headers,
    )
    assert duty_record.status_code == 201, duty_record.text
    hrd.pin_routes(monkeypatch, D(2028, 3, 2))
    assert SPACING.value not in reasons_of(
        await check_reasons(client, headers, wound, D(2028, 3, 2), TT)
    )
    tetanus = await record_one(client, headers, wound, TT, D(2028, 3, 2))
    assert tetanus.status_code == 201, tetanus.text
    (spaced,) = [
        row
        for row in await check_reasons(client, headers, wound, D(2028, 3, 2), FMD)
        if row["reason"] == SPACING.value
    ]
    assert (spaced["detail"]["variant"], spaced["give_from"]) == ("dose", "2028-03-09")
    refused = await client.post(
        "/api/health/events",
        json={
            "scope": "animal",
            "animal_id": vial,
            "type": "VACCINE",
            "product_name": "ET + TT",
            "date": "2028-03-02",
        },
        headers=headers,
    )
    assert hrd.deferred_refusal(refused) == {vial: SPACING.value}, refused.text


# ---------------------------------------------------------------------------
# Issue 2: the second dose's floor over both live vaccines (R35, R38)
# ---------------------------------------------------------------------------
async def et_and_fmd_courses(farm_id: int, animal_id: int, born: date, fmd_first: date) -> None:
    """A kid's ET course (the booster dated a year on by the vet) and FMD
    course (the booster dated six months on), so neither puts it on another
    list while a second-dose test runs."""
    await dose(farm_id, animal_id, ET, born + timedelta(days=61))
    await dose(
        farm_id, animal_id, ET, born + timedelta(days=89), next_due=born + timedelta(days=454)
    )
    await dose(farm_id, animal_id, FMD, fmd_first)
    await dose(
        farm_id,
        animal_id,
        FMD,
        fmd_first + timedelta(days=28),
        next_due=fmd_first + timedelta(days=211),
    )


async def second_dose_step() -> tuple[Any, dict[str, Any]]:
    from app.services.young_stock import course_steps, load_course, with_early_courses

    async with get_sessionmaker()() as db:
        course = await with_early_courses(db, 0, await load_course(db))
    (step,) = [step for step in course_steps(course) if step.kind == "second_dose"]
    return step, {programme.name: programme for programme in step.programmes}


async def test_rt11_the_mirror_reads_the_same_floor_on_next_months_round_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-11: next_month_round_takes for SPLIT (PPR 8 Aug, goat pox 7 Oct
    2027): on 15 Oct next month's round (1 Nov) is under 28 days after its
    goat pox, so it would not take it (False); on 15 Nov December's would
    (True)."""
    from app.models import Animal
    from app.services.young_stock import (
        course_steps,
        load_course,
        next_month_round_takes,
        with_early_courses,
    )

    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    split = await goat(client, headers, "SPLIT", sex="F", born=D(2027, 4, 8))
    await et_and_fmd_courses(farm_id, split, D(2027, 4, 8), D(2027, 8, 8))
    await dose(farm_id, split, PPR, D(2027, 8, 8))
    await dose(farm_id, split, GOAT_POX, D(2027, 10, 7))
    async with get_sessionmaker()() as db:
        course = await with_early_courses(db, farm_id, await load_course(db))
        (step,) = [step for step in course_steps(course) if step.kind == "second_dose"]
        (ppr,) = [programme for programme in step.programmes if programme.name == PPR]
        found: dict[date, int | None] = {}
        for snapshot in (D(2027, 10, 15), D(2027, 11, 15)):
            found[snapshot] = (
                await db.execute(
                    select(Animal.id).where(
                        Animal.id == split, next_month_round_takes(step, ppr, snapshot)
                    )
                )
            ).scalar_one_or_none()
    assert found == {D(2027, 10, 15): None, D(2027, 11, 15): split}


async def test_rt12_a_hand_added_target_is_never_asked_a_live_dose_within_28_days(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-12. A November 2027 second-dose round another due kid made exist.
    (a) SPLIT added by hand: its goat pox of 7 Oct is credited (25 days old),
    its PPR asked. (b) A kid whose PPR was given 10 days before the add: PPR
    credited, goat pox asked. The void twin reads the same conditions: on
    1 Nov the 7 Oct dose is admitted (within the floor), on 5 Nov (29 days,
    juvenile) it is not."""
    from app.services.health_rounds import round_cohort_for_task
    from app.services.young_stock import course_credited_dose_ids

    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    due = await goat(client, headers, "DUE", sex="F", born=D(2027, 4, 2))
    await et_and_fmd_courses(farm_id, due, D(2027, 4, 2), D(2027, 8, 2))
    await dose(farm_id, due, PPR, D(2027, 8, 2))
    await dose(farm_id, due, GOAT_POX, D(2027, 8, 2))
    split = await goat(client, headers, "SPLIT", sex="F", born=D(2027, 4, 8))
    await et_and_fmd_courses(farm_id, split, D(2027, 4, 8), D(2027, 8, 8))
    await dose(farm_id, split, PPR, D(2027, 8, 8))
    pox = await dose(farm_id, split, GOAT_POX, D(2027, 10, 7))
    recent = await goat(client, headers, "RECENT", sex="F", born=D(2027, 4, 8))
    await et_and_fmd_courses(farm_id, recent, D(2027, 4, 8), D(2027, 8, 8))
    await dose(farm_id, recent, PPR, D(2027, 8, 8))
    await dose(farm_id, recent, GOAT_POX, D(2027, 8, 8))
    await dose(farm_id, recent, PPR, D(2027, 10, 22))
    await sweep(monkeypatch, farm_id, D(2027, 11, 1))
    november = await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 11, 1))
    assert november is not None
    listed = await targets(november)
    assert due in listed and not {split, recent} & listed
    hrd.pin_routes(monkeypatch, D(2027, 11, 1))
    added = await client.post(
        f"/api/health/rounds/{november.id}/targets",
        json={"animal_ids": [split, recent], "reason": "Missed the November list"},
        headers=headers,
    )
    assert added.status_code in (200, 201), added.text
    covered = await coverage(november)
    assert covered.get((split, GOAT_POX)) == pox
    assert (split, PPR) not in covered
    assert (recent, PPR) in covered and (recent, GOAT_POX) not in covered
    async with get_sessionmaker()() as db:
        task = await db.get(Task, november.id)
        round_ = await db.get(HealthRound, november.id)
        assert task is not None and round_ is not None
        cohort = await round_cohort_for_task(db, task)
        assert cohort.young_stock is not None
        step = cohort.young_stock.step
        on_first = await course_credited_dose_ids(
            db, round_, step, GOAT_POX, D(2027, 11, 1), category="VACCINE", event_ids=[pox]
        )
        on_fifth = await course_credited_dose_ids(
            db, round_, step, GOAT_POX, D(2027, 11, 5), category="VACCINE", event_ids=[pox]
        )
    assert (on_first, on_fifth) == ({pox}, set())


async def test_rt36_a_kid_in_its_last_catch_up_month_leaves_the_dose_to_a_herd_round(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-36: a kid in the last catch-up month of the second-dose step (its
    7-month date 235 days before the month's 1st) with a goat pox dose 20
    days before that 1st: that month's and the next month's second-dose
    rounds never list it (the floor, then the catch-up's end), so its dose is
    a herd round's to ask (the juvenile credit ends at 7 months: hfu-08)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    month = D(2028, 4, 1)
    seven_months = month - timedelta(days=235)
    from app.utils import add_months

    born = add_months(seven_months, -7)
    kid = await goat(client, headers, "LAST", sex="F", born=born)
    await et_and_fmd_courses(farm_id, kid, born, add_months(born, 4))
    await dose(farm_id, kid, PPR, add_months(born, 4))
    await dose(farm_id, kid, GOAT_POX, month - timedelta(days=20))
    await sweep(monkeypatch, farm_id, month)
    assert kid not in await targets(await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], month))
    await sweep(monkeypatch, farm_id, D(2028, 5, 1))
    assert kid not in await targets(
        await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2028, 5, 1))
    )
    from .test_hfu_02_release_rounds import herd_round

    hrd.pin_day(monkeypatch, D(2028, 6, 1))
    ppr_id = await herd_round(
        farm_id,
        title_key="ppr_vaccination_round",
        title="PPR annual vaccination round ({year})",
        snapshot_day=D(2028, 6, 1),
        title_args={"year": 2028, "due_date": "2028-06-01"},
    )
    ppr_round = await hrd.task_of(ppr_id)
    assert kid in await targets(ppr_round)
    assert (kid, PPR) not in await coverage(ppr_round)


# ---------------------------------------------------------------------------
# RT-35: the live-dose warning on both entry points (R38)
# ---------------------------------------------------------------------------
async def test_rt35_a_split_handling_is_warned_never_refused(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-35. (a) Kid K's PPR recorded on 1 Nov 2027, then a goat pox pen
    review and record on 12 Nov: live_doses_near names the PPR, and the
    record is saved and credits the round. (d) A goat given PPR and goat pox
    the same day has no warning. The one-animal check warns of a live dose
    10 days away (RT-40), never of one on the same day."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 20))
    kid = await goat(client, headers, "K", sex="F", born=D(2026, 3, 1))
    same = await goat(client, headers, "SAME", sex="F", born=D(2026, 3, 1))
    await dose(farm_id, kid, PPR, D(2026, 12, 10))
    await dose(farm_id, same, PPR, D(2026, 12, 20))
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FEMALE_KIDS",
            "vaccine": {"date": "2026-12-20", "schedule_template_name": GOAT_POX},
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert review.json()["live_doses_near"] == [
        {"animal_id": kid, "animal_tag": "K", "date": "2026-12-10", "programme": PPR}
    ]
    check = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": kid, "on": "2026-12-20", "schedule_template_name": GOAT_POX},
        headers=headers,
    )
    assert check.status_code == 200, check.text
    assert check.json()["gives_et"] is False
    assert check.json()["live_doses_near"] == [
        {"animal_id": kid, "animal_tag": "K", "date": "2026-12-10", "programme": PPR}
    ]
    none = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": same, "on": "2026-12-20", "schedule_template_name": GOAT_POX},
        headers=headers,
    )
    assert none.json()["live_doses_near"] == []
    saved = await record_one(client, headers, kid, GOAT_POX, D(2026, 12, 20))
    assert saved.status_code == 201, saved.text


async def test_rt35_b_c_the_november_round_warns_of_a_late_entered_goat_pox(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-35 (b): SPLIT's 7 Oct goat pox entered after the 1 Nov snapshot (a
    hand-added target): the round's PPR review lists that goat pox in
    live_doses_near and still asks the PPR (the documented residual)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    due = await goat(client, headers, "DUE", sex="F", born=D(2027, 4, 2))
    await et_and_fmd_courses(farm_id, due, D(2027, 4, 2), D(2027, 8, 2))
    await dose(farm_id, due, PPR, D(2027, 8, 2))
    await dose(farm_id, due, GOAT_POX, D(2027, 8, 2))
    split = await goat(client, headers, "SPLIT", sex="F", born=D(2027, 4, 8))
    await et_and_fmd_courses(farm_id, split, D(2027, 4, 8), D(2027, 8, 8))
    await dose(farm_id, split, PPR, D(2027, 8, 8))
    await sweep(monkeypatch, farm_id, D(2027, 11, 1))
    november = await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 11, 1))
    assert november is not None and split in await targets(november)
    await dose(farm_id, split, GOAT_POX, D(2027, 10, 7))
    hrd.pin_routes(monkeypatch, D(2027, 11, 1))
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FEMALE_KIDS",
            "task_id": november.id,
            "round_component": PPR,
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    assert split in review.json()["target_animal_ids"]
    assert {
        "animal_id": split,
        "animal_tag": "SPLIT",
        "date": "2027-10-07",
        "programme": GOAT_POX,
    } in review.json()["live_doses_near"]


# ---------------------------------------------------------------------------
# Issue 3: the season by the dose, on its dose day (R39)
# ---------------------------------------------------------------------------
async def may_kids(client: httpx.AsyncClient, headers: Headers, farm_id: int) -> tuple[int, int]:
    """RT-14's kids: MAY-KID (male, DOB 5 Oct 2026; PPR, goat pox and FMD at
    4 months, 5 Feb 2027; FMD 5 Mar) and MAY-KID2 (female, a juvenile PPR
    dose and no goat pox). Both are on May 2027's second-dose round."""
    kid = await goat(client, headers, "MAY-KID", sex="M", born=D(2026, 10, 5))
    sister = await goat(client, headers, "MAY-KID2", sex="F", born=D(2026, 10, 5))
    for animal_id in (kid, sister):
        await et_and_fmd_courses(farm_id, animal_id, D(2026, 10, 5), D(2027, 2, 5))
        await dose(farm_id, animal_id, PPR, D(2027, 2, 5))
    await dose(farm_id, kid, GOAT_POX, D(2027, 2, 5))
    return kid, sister


async def test_rt14_an_open_may_round_holds_the_second_dose_from_june_to_10_october(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-14. On 3 Jun 2027 the sweep holds the open May list's second doses
    (MAY-KID's PPR and goat pox, MAY-KID2's PPR) by JUVENILE_SECOND_DOSE_SEASON,
    owed from 10 Oct; MAY-KID2's first goat pox is still asked and the round
    stays open. The check says so on the May list, the pen review leaves
    both out of PPR, and a PPR record through the list is refused unless the
    kid is named. By 15 Oct exactly one open list asks each held dose (the
    10 Oct second-dose round) and one dose credits it."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    kid, sister = await may_kids(client, headers, farm_id)
    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 5, 1))
    assert may is not None and {kid, sister} <= await targets(may)
    hrd.pin_routes(monkeypatch, D(2027, 6, 3))
    await sweep(monkeypatch, farm_id, D(2027, 6, 3))
    rows = await deferrals(may)
    assert {key: row_of(rows, *key) for key in rows} == {
        (kid, PPR): (SEASON.value, D(2027, 10, 10), {"variant": "season"}),
        (kid, GOAT_POX): (SEASON.value, D(2027, 10, 10), {"variant": "season"}),
        (sister, PPR): (SEASON.value, D(2027, 10, 10), {"variant": "season"}),
    }
    assert (await hrd.task_of(may.id)).status == "PENDING"
    assert SEASON.value in reasons_of(
        await check_reasons(client, headers, kid, D(2027, 6, 3), PPR, task_id=may.id)
    )
    for bucket, animal_id in (("MALE_KIDS", kid), ("FEMALE_KIDS", sister)):
        review = await client.post(
            "/api/health/events/preview",
            json={
                "scope": "bucket",
                "bucket": bucket,
                "task_id": may.id,
                "round_component": PPR,
                "event_date": "2027-06-03",
                "allow_partial": True,
            },
            headers=headers,
        )
        assert review.status_code == 200, review.text
        assert animal_id not in review.json()["target_animal_ids"]
    body = hrd.pen_record(
        may.id,
        [kid],
        D(2027, 6, 3),
        bucket="MALE_KIDS",
        disease_target=PPR,
        schedule_template_name=PPR,
    )
    refused = await client.post("/api/health/events", json=body, headers=headers)
    assert hrd.deferred_refusal(refused) == {kid: SEASON.value}, refused.text
    named = await client.post(
        "/api/health/events",
        json={**body, "vaccine_deferral_given_ids": [kid]},
        headers=headers,
    )
    assert named.status_code == 201, named.text
    for day in (D(2027, 10, 1), D(2027, 10, 10), D(2027, 10, 15)):
        await sweep(monkeypatch, farm_id, day)
    october = await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 10, 1))
    assert october is not None
    assert await rounds_asking(farm_id, sister, PPR) == [october.id]
    assert await rounds_asking(farm_id, kid, GOAT_POX) == [october.id]
    assert sister not in await hrd.listed_for(farm_id, D(2027, 10, 15), PPR)
    await dose(farm_id, sister, PPR, D(2027, 10, 16))
    await credit(farm_id, [sister], D(2027, 10, 16))
    assert await rounds_asking(farm_id, sister, PPR) == []


async def declare(
    farm_id: int, title: str, title_key: str | None, day: date, title_args: dict[str, Any]
) -> int:
    """A PENDING VACCINE herd round declared and snapshotted on ``day``."""
    async with get_sessionmaker()() as db:
        task = Task(
            farm_id=farm_id,
            title=title,
            title_key=title_key,
            title_args=title_args,
            due_date=day,
            category="VACCINE",
            status="PENDING",
            auto_generated=title_key is not None,
        )
        db.add(task)
        await db.flush()
        await ensure_round_snapshot(db, task, snapshot_day=day)
        await db.commit()
        return task.id


async def ppr_herd_round(monkeypatch: pytest.MonkeyPatch, farm_id: int, day: date) -> int:
    hrd.pin_day(monkeypatch, day)
    return await declare(
        farm_id,
        f"PPR annual vaccination round ({day.year})",
        "ppr_vaccination_round",
        day,
        {"year": day.year, "due_date": day.isoformat()},
    )


async def test_rt15_the_cadence_herd_ppr_round_holds_a_juvenile_primed_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-15. A cadence PPR herd round declared 1 Aug 2027 holds JUV-F and
    JUV-M (DOB 15 Dec 2026, PPR 15 Apr 2027 at 4 months: every PPR dose
    juvenile, the herd credit's juvenile reach long over), owed from 10 Oct,
    and asks ADULT (due) and KID42 (a first dose, never held). The same round
    on 1 May holds nobody by the season. By 15 Oct exactly one open list asks
    each held dose (the 10 Oct second-dose round). (KID42's 4-month date is
    the kids' August round's, which the herd round leaves her to: her PPR is
    judged by the pre-save check.)"""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    juveniles = []
    for tag, sex in (("JUV-F", "F"), ("JUV-M", "M")):
        animal_id = await goat(client, headers, tag, sex=sex, born=D(2026, 12, 15))
        await et_and_fmd_courses(farm_id, animal_id, D(2026, 12, 15), D(2027, 4, 15))
        await dose(farm_id, animal_id, PPR, D(2027, 4, 15))
        await dose(farm_id, animal_id, GOAT_POX, D(2027, 4, 15))
        juveniles.append(animal_id)
    adult = await goat(client, headers, "ADULT", sex="F", born=D(2022, 1, 1), bucket="FOUNDATION")
    await dose(farm_id, adult, PPR, D(2024, 1, 1))
    kid42 = await goat(client, headers, "KID42", sex="F", born=D(2027, 3, 25))
    control_id = await ppr_herd_round(monkeypatch, farm_id, D(2027, 5, 1))
    assert not [
        row
        for row in (await deferrals(await hrd.task_of(control_id))).values()
        if row.reason == SEASON.value
    ]
    august_id = await ppr_herd_round(monkeypatch, farm_id, D(2027, 8, 1))
    august = await hrd.task_of(august_id)
    listed = await targets(august)
    assert set(juveniles) | {adult} <= listed
    rows = await deferrals(august)
    for animal_id in juveniles:
        assert row_of(rows, animal_id, PPR)[:2] == (SEASON.value, D(2027, 10, 10))
    assert (adult, PPR) not in rows and (kid42, PPR) not in rows
    # KID42's PPR is a first dose (the kids' August round's): never held.
    hrd.pin_routes(monkeypatch, D(2027, 8, 1))
    assert SEASON.value not in reasons_of(
        await check_reasons(client, headers, kid42, D(2027, 8, 1), PPR)
    )
    for day in (D(2027, 10, 1), D(2027, 10, 10), D(2027, 10, 15)):
        await sweep(monkeypatch, farm_id, day)
    october = await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 10, 1))
    assert october is not None
    for animal_id in juveniles:
        assert await rounds_asking(farm_id, animal_id, PPR) == [october.id]


async def test_rt34_a_round_a_person_declares_is_never_held_by_the_season(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-34 (research must-fix 3): an owner-declared PPR herd round (no title
    key) started 5 Jul 2027 for a PPR outbreak in the mandal lists the
    juvenile-primed goats and holds none of them by the season; the pen
    record through it is saved with no goat named."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2027, 7, 5))
    kids = []
    for tag, sex in (("OUT-F", "F"), ("OUT-M", "M")):
        # Past 7 months on 5 Jul: the herd credit no longer reaches their
        # juvenile PPR (hfu-08), so the declared round asks it.
        animal_id = await goat(client, headers, tag, sex=sex, born=D(2026, 11, 1))
        await et_and_fmd_courses(farm_id, animal_id, D(2026, 11, 1), D(2027, 3, 1))
        await dose(farm_id, animal_id, PPR, D(2027, 3, 1))
        kids.append(animal_id)
    declared_id = await declare(
        farm_id,
        "PPR vaccination (outbreak in the mandal)",
        None,
        D(2027, 7, 5),
        {"due_date": "2027-07-05"},
    )
    declared = await hrd.task_of(declared_id)
    assert set(kids) <= await targets(declared)
    assert not [row for row in (await deferrals(declared)).values() if row.reason == SEASON.value]
    for bucket, animal_id in (("FEMALE_KIDS", kids[0]), ("MALE_KIDS", kids[1])):
        saved = await client.post(
            "/api/health/events",
            json=hrd.pen_record(
                declared_id,
                [animal_id],
                D(2027, 7, 5),
                bucket=bucket,
                disease_target=PPR,
                schedule_template_name=PPR,
            ),
            headers=headers,
        )
        assert saved.status_code == 201, saved.text


async def test_rt16_a_voided_second_dose_is_not_asked_in_june(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-16 (restated): a kid's second PPR recorded on 30 May 2027 through
    the May second-dose round (closed by it), voided on 5 Jun with
    ask_again. hfu-09's void issues no catch-up round for it (the schedule's
    3-yearly PPR is not due: catch_up_pair_standing), so no list asks it in
    June; a June dose of it is held by the season, owed from 10 Oct; and the
    kids' October round, which reads the course, asks it again."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    kid = await goat(client, headers, "VOID-KID", sex="M", born=D(2026, 10, 5))
    await et_and_fmd_courses(farm_id, kid, D(2026, 10, 5), D(2027, 2, 5))
    for name in (PPR, GOAT_POX):
        await dose(farm_id, kid, name, D(2027, 2, 5))
    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    may = await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 5, 1))
    assert may is not None and kid in await targets(may)
    hrd.pin_routes(monkeypatch, D(2027, 5, 30))
    events: dict[str, int] = {}
    for name in (GOAT_POX, PPR):
        recorded = await client.post(
            "/api/health/events",
            json=hrd.pen_record(
                may.id,
                [kid],
                D(2027, 5, 30),
                bucket="MALE_KIDS",
                disease_target=name,
                schedule_template_name=name,
            ),
            headers=headers,
        )
        assert recorded.status_code == 201, recorded.text
        (saved,) = recorded.json()
        events[name] = int(saved["id"])
    assert (await hrd.task_of(may.id)).status != "PENDING", "the May list is done"
    hrd.pin_routes(monkeypatch, D(2027, 6, 5))
    voided = await client.post(
        f"/api/health/events/{events[PPR]}/void",
        json={"reason": "Recorded for the wrong kid", "scope": "event", "ask_again": True},
        headers=headers | {"Idempotency-Key": "repair1-void-1"},
    )
    assert voided.status_code == 200, voided.text
    await sweep(monkeypatch, farm_id, D(2027, 6, 5))
    assert await rounds_asking(farm_id, kid, PPR) == []
    (held,) = [
        row
        for row in await check_reasons(client, headers, kid, D(2027, 6, 5), PPR)
        if row["reason"] == SEASON.value
    ]
    assert held["give_from"] == "2027-10-10"
    await sweep(monkeypatch, farm_id, D(2027, 10, 10))
    october = await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 10, 1))
    assert october is not None and await rounds_asking(farm_id, kid, PPR) == [october.id]


async def test_rt17_records_of_a_juvenile_primed_kid_in_the_monsoon(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-17. (a) An unlinked one-animal PPR record on 3 Jul 2027 for a
    juvenile-primed male kid: the check lists the season, the record is
    refused, then saved naming him (deferral_reasons). (b) An unlinked goat
    pox record for a kid with no goat pox (a first dose) is not held. (c) A
    pen record of the DVO team's ring doses on 12 Aug is saved naming the
    held kids."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2027, 7, 3))
    kid = await goat(client, headers, "RING", sex="M", born=D(2026, 12, 15))
    await et_and_fmd_courses(farm_id, kid, D(2026, 12, 15), D(2027, 4, 15))
    await dose(farm_id, kid, PPR, D(2027, 4, 15))
    assert SEASON.value in reasons_of(await check_reasons(client, headers, kid, D(2027, 7, 3), PPR))
    refused = await record_one(client, headers, kid, PPR, D(2027, 7, 3))
    assert hrd.deferred_refusal(refused) == {kid: SEASON.value}, refused.text
    named = await record_one(
        client, headers, kid, PPR, D(2027, 7, 3), vaccine_deferral_given_ids=[kid]
    )
    assert named.status_code == 201, named.text
    assert [row["deferral_reasons"] for row in named.json()] == [[SEASON.value]]
    assert SEASON.value not in reasons_of(
        await check_reasons(client, headers, kid, D(2027, 7, 3), GOAT_POX)
    )
    hrd.pin_routes(monkeypatch, D(2027, 8, 12))
    pen_kid = await goat(client, headers, "RING2", sex="M", born=D(2026, 12, 15))
    await et_and_fmd_courses(farm_id, pen_kid, D(2026, 12, 15), D(2027, 4, 15))
    await dose(farm_id, pen_kid, PPR, D(2027, 4, 15))
    ring = await hrd.post_vaccine_answering(
        client,
        headers,
        {
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "type": "VACCINE",
            "disease_target": PPR,
            "schedule_template_name": PPR,
            "expected_animal_ids": sorted([kid, pen_kid]),
            "date": "2027-08-12",
        },
        given_anyway={kid: {SEASON.value}, pen_kid: {SEASON.value}},
    )
    assert ring.status_code == 201, ring.text


async def test_rt19_the_loader_reads_juvenile_by_the_record_date_as_the_course_does(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-19 (loader): a PPR dose recorded at 5.9 months and given (dosed_on)
    at 6.1 months is juvenile, as the course's SQL reads it (by the record's
    date); a dose below the valid window does not count; a male's doses are
    read too; outside June to September nothing is read."""
    headers, farm_id = await farm(client)
    kid = await goat(client, headers, "EDGE", sex="M", born=D(2027, 1, 1))
    async with get_sessionmaker()() as db:
        db.add(
            HealthEvent(
                farm_id=farm_id,
                animal_id=kid,
                date=D(2027, 6, 28),
                dosed_on=D(2027, 7, 3),
                type="VACCINE",
                disease_target=PPR,
                schedule_template_name=PPR,
            )
        )
        db.add(
            HealthEvent(
                farm_id=farm_id,
                animal_id=kid,
                date=D(2027, 2, 1),
                type="VACCINE",
                disease_target=GOAT_POX,
                schedule_template_name=GOAT_POX,
            )
        )
        await db.commit()
        facts = await load_deferral_facts(
            db, farm_id, [kid], [D(2027, 8, 1)], [PPR], today=D(2027, 8, 1), kind=ListKind.HERD
        )
        quiet = await load_deferral_facts(
            db, farm_id, [kid], [D(2027, 5, 1)], [PPR], today=D(2027, 5, 1), kind=ListKind.HERD
        )
    assert facts[kid].live_course_doses == (LiveCourseDose(PPR, D(2027, 6, 28), True),)
    assert quiet[kid].live_course_doses == ()


async def test_rt20_first_doses_in_july_and_august_and_late_may_second_doses_are_given(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-20 (Q6: A kids keep their July-August PPR and goat pox; R42): the
    1 Jul and 10 Aug 2027 4-month rounds hold no first dose by the season,
    and a second dose recorded through an open May second-dose round on
    25 and 31 May is saved (the register's months; the label's month before
    the monsoon is owner item R42)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    july = await goat(client, headers, "JUL4", sex="F", born=D(2027, 3, 1))
    august = await goat(client, headers, "AUG4", sex="F", born=D(2027, 4, 5))
    for animal_id, born in ((july, D(2027, 3, 1)), (august, D(2027, 4, 5))):
        await dose(farm_id, animal_id, ET, born + timedelta(days=61))
        await dose(
            farm_id, animal_id, ET, born + timedelta(days=89), next_due=born + timedelta(days=454)
        )
    for day, kid in ((D(2027, 7, 1), july), (D(2027, 8, 10), august)):
        await sweep(monkeypatch, farm_id, day)
        four = await young_round(farm_id, "young_stock_first_dose_round", FOUR_MONTH, day)
        assert four is not None and kid in await targets(four), day
        assert not [row for row in (await deferrals(four)).values() if row.reason == SEASON.value]
    may_farm_headers, may_farm = await hrd.farm_other(client)
    kid, sister = await may_kids(client, may_farm_headers, may_farm)
    await sweep(monkeypatch, may_farm, D(2027, 5, 1))
    may = await young_round(may_farm, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 5, 1))
    assert may is not None
    for day, animal_id, bucket in (
        (D(2027, 5, 25), kid, "MALE_KIDS"),
        (D(2027, 5, 31), sister, "FEMALE_KIDS"),
    ):
        hrd.pin_routes(monkeypatch, day)
        saved = await client.post(
            "/api/health/events",
            json=hrd.pen_record(
                may.id,
                [animal_id],
                day,
                bucket=bucket,
                disease_target=PPR,
                schedule_template_name=PPR,
            ),
            headers=may_farm_headers,
        )
        assert saved.status_code == 201, saved.text


async def test_rt37_a_season_held_male_ready_for_market_is_asked_at_the_october_session(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-37 (R44): MAY-KID's doses are season-held from June; by October he
    is ready for market (male kids' pen, 12 months, 24 kg): the 10 Oct
    second-dose round leaves him out (market-ready), and the 15 Oct owed
    session asks his PPR and goat pox (a wasted dose, never a missed one)."""
    young_stock_only(monkeypatch)
    headers, farm_id = await farm(client)
    kid, _sister = await may_kids(client, headers, farm_id)
    await sweep(monkeypatch, farm_id, D(2027, 5, 1))
    await sweep(monkeypatch, farm_id, D(2027, 6, 3))
    await hrd.weigh(farm_id, kid, D(2027, 9, 20), 26.0)
    for day in (D(2027, 10, 1), D(2027, 10, 10), D(2027, 10, 15)):
        await sweep(monkeypatch, farm_id, day)
    october = await young_round(farm_id, SECOND_DOSE, [PPR, GOAT_POX], D(2027, 10, 1))
    assert kid not in await targets(october)
    assert kid in await hrd.listed_for(farm_id, D(2027, 10, 15), PPR)
    assert kid in await hrd.listed_for(farm_id, D(2027, 10, 15), GOAT_POX)


# ---------------------------------------------------------------------------
# Issue 4: the spacing warnings, by the record's own programmes on its dose day
# ---------------------------------------------------------------------------
async def et_check(
    client: httpx.AsyncClient, headers: Headers, animal_id: int, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        "/api/health/events/et-repeat-check",
        params={"animal_id": animal_id, **params},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def pen_review(client: httpx.AsyncClient, headers: Headers, **body: Any) -> dict[str, Any]:
    response = await client.post(
        "/api/health/events/preview",
        json={"scope": "bucket", "bucket": "FEMALE_KIDS", **body},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def test_rt22_black_quarter_owed_tetanus_pre_kidding_and_a_vial_under_tetanus(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-22. (a) A one-animal Black Quarter record 3 days after an FMD dose
    warns. (b) The pen review of an owed round asking [Tetanus (TT)] for a
    goat with FMD 2 days before warns. (c) The doe's pre-kidding ET + TT duty
    record 4 days after FMD warns. (d) An 'ET + TT' vial under Tetanus (TT):
    gives_et false (the record route's ET rule) and the FMD dose is listed."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 20))
    goat_a = await goat(client, headers, "BQ", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, goat_a, FMD, D(2026, 12, 17))
    near = [{"animal_id": goat_a, "animal_tag": "BQ", "date": "2026-12-17"}]
    bq = await et_check(client, headers, goat_a, on="2026-12-20", schedule_template_name=BQ)
    assert (bq["gives_et"], bq["fmd_doses_near"]) == (False, near)
    vial = await et_check(
        client,
        headers,
        goat_a,
        on="2026-12-20",
        schedule_template_name=TT,
        product_name="ET + TT",
    )
    assert (vial["gives_et"], vial["fmd_doses_near"]) == (False, near)
    owed_id = await hrd.declared_round(farm_id, [TT], D(2026, 12, 19), [goat_a])
    async with get_sessionmaker()() as db:
        task = await db.get(Task, owed_id)
        assert task is not None
        task.title_key = "owed_vaccine_dose_session"
        task.title_args = {
            "session": "2026-12-19",
            "components": [TT],
            "animal_ids": [goat_a],
            "part": 1,
            "parts": 1,
            "due_date": "2026-12-19",
        }
        await db.commit()
    owed = await pen_review(
        client, headers, task_id=owed_id, round_component=TT, event_date="2026-12-19"
    )
    assert owed["fmd_doses_near"] == near
    doe = await goat(client, headers, "PREK", sex="F", born=D(2024, 1, 1), bucket="FOUNDATION")
    await dose(farm_id, doe, FMD, D(2026, 12, 16))
    duty_id = await own_duty(farm_id, doe, "ET + TT pre-kidding: PREK", D(2026, 12, 20))
    pre = await et_check(
        client, headers, doe, on="2026-12-20", task_id=duty_id, product_name="ET + TT"
    )
    assert pre["fmd_doses_near"] == [{"animal_id": doe, "animal_tag": "PREK", "date": "2026-12-16"}]


async def test_rt23_an_fmd_record_shows_a_clostridial_dose_just_after_it(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-23 (REQ-27 either order). A goat with an ET dose on 20 Dec 2026: an
    FMD record dated 17 Dec lists it (clostridial_doses_after, with its
    programme) on the one-animal check, an old client's pen review and a
    template review; the record is saved, never refused for it. An FMD record
    dated 23 Dec gets the deferral rule's refusal instead, and no warning;
    a PPR record dated 17 Dec gets none."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 23))
    animal_id = await goat(client, headers, "ETAFTER", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, animal_id, ET, D(2026, 12, 20))
    after = [
        {"animal_id": animal_id, "animal_tag": "ETAFTER", "date": "2026-12-20", "programme": ET}
    ]
    check = await et_check(client, headers, animal_id, on="2026-12-17", schedule_template_name=FMD)
    assert (check["gives_et"], check["clostridial_doses_after"]) == (False, after)
    old_client = await pen_review(
        client,
        headers,
        repeat_check={"type": "VACCINE", "product_name": "FMD vaccine", "date": "2026-12-17"},
    )
    assert old_client["clostridial_doses_after"] == after
    template = await pen_review(
        client, headers, vaccine={"date": "2026-12-17", "schedule_template_name": FMD}
    )
    assert template["clostridial_doses_after"] == after
    saved = await record_one(client, headers, animal_id, FMD, D(2026, 12, 17))
    assert saved.status_code == 201, saved.text
    later = await et_check(client, headers, animal_id, on="2026-12-23", schedule_template_name=FMD)
    assert later["clostridial_doses_after"] == []
    refused = await record_one(client, headers, animal_id, FMD, D(2026, 12, 23))
    assert hrd.deferred_refusal(refused) == {animal_id: SPACING.value}, refused.text
    ppr = await et_check(client, headers, animal_id, on="2026-12-17", schedule_template_name=PPR)
    assert (ppr["fmd_doses_near"], ppr["clostridial_doses_after"]) == ([], [])


async def test_rt38_the_warnings_are_judged_on_the_records_dose_day(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-38 (today pinned to 23 Dec 2026; FMD on 14 Dec, ET on 20 Dec). (a)
    Old-client pen reviews dated 18 Dec: a TT product lists the 14 Dec FMD,
    an ET product keeps its ET mark (the 20 Dec dose) and lists the FMD, an
    FMD product lists the ET in clostridial_doses_after. (b) The same with
    vaccine {date 18 Dec, dosed_on 21 Dec}: judged on 21 Dec (FMD 7 days
    away: none; no clostridial dose after 21 Dec). (d) The one-animal check
    for TT on 18 Dec with dosed_on 21 Dec is judged on 21 Dec, without
    dosed_on on 18 Dec."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 23))
    animal_id = await goat(client, headers, "DOSEDAY", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, animal_id, FMD, D(2026, 12, 14))
    await dose(farm_id, animal_id, ET, D(2026, 12, 20))
    fmd_14 = [{"animal_id": animal_id, "animal_tag": "DOSEDAY", "date": "2026-12-14"}]
    et_20 = [
        {"animal_id": animal_id, "animal_tag": "DOSEDAY", "date": "2026-12-20", "programme": ET}
    ]
    for product, fmd_near, after in (
        ("Tetanus toxoid (TT)", fmd_14, []),
        ("Raksha ET", fmd_14, []),
        ("FMD vaccine", [], et_20),
    ):
        review = await pen_review(
            client,
            headers,
            repeat_check={"type": "VACCINE", "product_name": product, "date": "2026-12-18"},
        )
        assert (review["fmd_doses_near"], review["clostridial_doses_after"]) == (fmd_near, after)
        if product == "Raksha ET":
            assert [row["date"] for row in review["recent_et_doses"]] == ["2026-12-20"]
        dosed = await pen_review(
            client,
            headers,
            vaccine={"date": "2026-12-18", "dosed_on": "2026-12-21", "product_name": product},
        )
        assert (dosed["fmd_doses_near"], dosed["clostridial_doses_after"]) == ([], []), product
    with_dose_day = await et_check(
        client,
        headers,
        animal_id,
        on="2026-12-18",
        dosed_on="2026-12-21",
        schedule_template_name=TT,
    )
    assert with_dose_day["fmd_doses_near"] == []
    without = await et_check(client, headers, animal_id, on="2026-12-18", schedule_template_name=TT)
    assert without["fmd_doses_near"] == fmd_14


async def test_rt38_c_a_herd_rounds_review_reads_its_dosed_on(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-38 (c): a linked herd FMD round's review dated 18 Dec with dosed_on
    21 Dec is judged on 21 Dec (no clostridial dose after it); without
    dosed_on on 18 Dec (the 20 Dec ET)."""
    headers, farm_id = await farm(client)
    animal_id = await goat(
        client, headers, "HERDDAY", sex="F", born=D(2025, 1, 1), bucket="FOUNDATION"
    )
    await dose(farm_id, animal_id, ET, D(2026, 12, 20))
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2026, 12, 15))
    hrd.pin_routes(monkeypatch, D(2026, 12, 23))
    base = {
        "scope": "bucket",
        "bucket": "FOUNDATION",
        "task_id": herd_id,
        "round_component": FMD,
        "event_date": "2026-12-18",
    }
    plain = await client.post("/api/health/events/preview", json=base, headers=headers)
    assert plain.status_code == 200, plain.text
    assert [row["date"] for row in plain.json()["clostridial_doses_after"]] == ["2026-12-20"]
    dosed = await client.post(
        "/api/health/events/preview", json={**base, "dosed_on": "2026-12-21"}, headers=headers
    )
    assert dosed.status_code == 200, dosed.text
    assert dosed.json()["clostridial_doses_after"] == []


async def test_rt39_template_only_and_batch_reviews_read_their_own_record(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-39. Unlinked reviews for a goat with FMD on 17 Dec: (a) a bucket
    review naming only the Tetanus template (no repeat_check) lists the FMD;
    (b) an FMD template review for a goat with ET on 20 Dec lists the ET;
    (e) a template-only ET review lists the recent ET dose and the protocol
    date, as the record route would refuse and stamp (the one-animal check's
    own date)."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 20))
    fmd_goat = await goat(client, headers, "FMD17", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, fmd_goat, FMD, D(2026, 12, 17))
    tetanus = await pen_review(
        client, headers, vaccine={"date": "2026-12-20", "schedule_template_name": TT}
    )
    assert tetanus["fmd_doses_near"] == [
        {"animal_id": fmd_goat, "animal_tag": "FMD17", "date": "2026-12-17"}
    ]
    male = await goat(client, headers, "FIN", sex="M", born=D(2026, 6, 1))
    await dose(farm_id, male, ET, D(2026, 8, 1))
    await dose(farm_id, male, ET, D(2026, 12, 10))
    # FIN2's first ET dose of 15 Nov: this record completes his course, so the
    # record route dates his next one by the farm protocol.
    second = await goat(client, headers, "FIN2", sex="M", born=D(2026, 9, 1))
    await dose(farm_id, second, ET, D(2026, 11, 15))
    et_review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "MALE_KIDS",
            "vaccine": {"date": "2026-12-20", "schedule_template_name": ET},
        },
        headers=headers,
    )
    assert et_review.status_code == 200, et_review.text
    body = et_review.json()
    assert [row["animal_id"] for row in body["recent_et_doses"]] == [male]
    one = await et_check(client, headers, second, on="2026-12-20", schedule_template_name=ET)
    assert one["protocol_next_due"] is not None
    assert body["protocol_next_dues"] == [one["protocol_next_due"]]
    hrd.pin_routes(monkeypatch, D(2026, 12, 23))
    et_goat = await goat(client, headers, "ET20", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, et_goat, ET, D(2026, 12, 20))
    fmd_review = await pen_review(
        client, headers, vaccine={"date": "2026-12-17", "schedule_template_name": FMD}
    )
    assert {
        "animal_id": et_goat,
        "animal_tag": "ET20",
        "date": "2026-12-20",
        "programme": ET,
    } in fmd_review["clostridial_doses_after"]


async def test_rt40_each_warning_family_is_computed_on_its_own(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-40: a one-animal record whose target names both FMD and ET, for a
    goat with FMD 3 days before and ET 3 days after, returns both families;
    PPR and goat pox records 10 days after a live dose list it with its
    programme; a lone FMD record returns empty lists."""
    headers, farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 23))
    both = await goat(client, headers, "BOTH", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, both, FMD, D(2026, 12, 17))
    await dose(farm_id, both, ET, D(2026, 12, 23))
    combined = await et_check(
        client, headers, both, on="2026-12-20", disease_target="FMD, Enterotoxaemia (ET)"
    )
    assert [row["date"] for row in combined["fmd_doses_near"]] == ["2026-12-17"]
    assert [row["date"] for row in combined["clostridial_doses_after"]] == ["2026-12-23"]
    live = await goat(client, headers, "LIVE", sex="F", born=D(2025, 1, 1))
    await dose(farm_id, live, GOAT_POX, D(2026, 12, 10))
    for programme in (PPR, GOAT_POX):
        found = await et_check(
            client, headers, live, on="2026-12-20", schedule_template_name=programme
        )
        assert found["live_doses_near"] == [
            {"animal_id": live, "animal_tag": "LIVE", "date": "2026-12-10", "programme": GOAT_POX}
        ]
    pen = await pen_review(
        client, headers, vaccine={"date": "2026-12-20", "schedule_template_name": PPR}
    )
    assert {
        "animal_id": live,
        "animal_tag": "LIVE",
        "date": "2026-12-10",
        "programme": GOAT_POX,
    } in pen["live_doses_near"]
    lone = await goat(client, headers, "LONE", sex="F", born=D(2025, 1, 1))
    alone = await et_check(client, headers, lone, on="2026-12-20", schedule_template_name=FMD)
    assert (
        alone["fmd_doses_near"],
        alone["clostridial_doses_after"],
        alone["live_doses_near"],
    ) == (
        [],
        [],
        [],
    )


async def test_rt26_old_clients_get_the_new_lists_empty(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-26: old-client calls of POST /events/preview and GET
    /events/et-repeat-check with no new parameters answer 200, the new lists
    defaulted to []; the schemas default them."""
    from app.schemas.health import EtRepeatCheckOut, HealthBulkTargetPreviewOut

    headers, _farm_id = await farm(client)
    hrd.pin_routes(monkeypatch, D(2026, 12, 20))
    animal_id = await goat(client, headers, "OLD", sex="F", born=D(2025, 1, 1))
    check = await et_check(client, headers, animal_id, on="2026-12-20", schedule_template_name=ET)
    assert (check["clostridial_doses_after"], check["live_doses_near"]) == ([], [])
    review = await pen_review(
        client,
        headers,
        repeat_check={"type": "VACCINE", "product_name": "Raksha ET", "date": "2026-12-20"},
    )
    assert (review["clostridial_doses_after"], review["live_doses_near"]) == ([], [])
    for model in (EtRepeatCheckOut, HealthBulkTargetPreviewOut):
        schema = model.model_json_schema()
        for name in ("clostridial_doses_after", "live_doses_near"):
            assert schema["properties"][name]["default"] == [], (model, name)
            assert name not in schema.get("required", []), (model, name)


async def test_rt28_a_tetanus_dose_or_ask_still_holds_fmd_for_any_goat(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-28 (T59, the deferral side, outside any lot): a Tetanus-linked TT
    dose 3 days before the 1 Mar 2027 herd FMD round, an unlinked
    'Enterotoxaemia + Tetanus (ET + TT)' text record 2 days before, and a
    pending TT duty due that month each hold the goat's FMD at least 7 days
    after the dose or ask."""
    headers, farm_id = await farm(client)
    tt = await goat(client, headers, "TT3", sex="F", born=D(2024, 1, 1), bucket="FOUNDATION")
    text = await goat(client, headers, "TEXT2", sex="F", born=D(2024, 1, 1), bucket="FOUNDATION")
    duty = await goat(client, headers, "DUTYTT", sex="F", born=D(2024, 1, 1), bucket="FOUNDATION")
    await dose(farm_id, tt, TT, D(2027, 2, 26))
    async with get_sessionmaker()() as db:
        db.add(
            HealthEvent(
                farm_id=farm_id,
                animal_id=text,
                date=D(2027, 2, 27),
                type="VACCINE",
                product_name="Enterotoxaemia + Tetanus (ET + TT)",
            )
        )
        await db.commit()
    await own_duty(farm_id, duty, "ET + TT vaccine: DUTYTT", D(2027, 3, 3))
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2027, 3, 1))
    rows = await deferrals(await hrd.task_of(herd_id))
    assert row_of(rows, tt, FMD)[:2] == (SPACING.value, D(2027, 3, 5))
    assert row_of(rows, text, FMD)[:2] == (SPACING.value, D(2027, 3, 6))
    assert row_of(rows, duty, FMD)[:2] == (SPACING.value, D(2027, 3, 10))


async def test_rt41_a_10th_list_after_the_drench_warns_older_goats_and_holds_nobody(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-41 (owner item R41, H08-GAP): on an FMD list given on the 10th, a
    goat drenched on the 5th (5 days before) shows the drench-vaccine gap in
    its review, and nothing is held for it; one drenched on the 3rd (7 days)
    shows none."""
    headers, farm_id = await farm(client)
    older = await goat(client, headers, "BREED", sex="F", born=D(2024, 1, 1), bucket="FOUNDATION")
    kidpen = await goat(client, headers, "KIDPEN", sex="F", born=D(2025, 1, 1), bucket="FOUNDATION")
    for animal_id, drenched in ((older, D(2026, 12, 5)), (kidpen, D(2026, 12, 3))):
        async with get_sessionmaker()() as db:
            db.add(
                HealthEvent(
                    farm_id=farm_id,
                    animal_id=animal_id,
                    date=drenched,
                    type="DEWORMING",
                    product_name="Fenbendazole",
                    schedule_template_name="Deworming",
                )
            )
            await db.commit()
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2026, 12, 10))
    hrd.pin_routes(monkeypatch, D(2026, 12, 10))
    review = await client.post(
        "/api/health/events/preview",
        json={
            "scope": "bucket",
            "bucket": "FOUNDATION",
            "task_id": herd_id,
            "round_component": FMD,
        },
        headers=headers,
    )
    assert review.status_code == 200, review.text
    body = review.json()
    assert set(body["target_animal_ids"]) == {older, kidpen}
    assert [row["animal_id"] for row in body["drench_vaccine_gaps"]] == [older]
    assert body["deferred"] == []


# ---------------------------------------------------------------------------
# RT-32: a purchase batch of Bakrid sale males (BATCH lists)
# ---------------------------------------------------------------------------
async def bought_lot_batch(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, bought: date
) -> tuple[int, list[int], dict[str, Task]]:
    """A purchase batch of 3 males (protocol v2: ET + TT on days 4 and 25,
    FMD on days 11 and 39), its dates moved to ``bought`` (the route takes no
    future date) and the males 11 months old then (the 2028 lot)."""
    from sqlalchemy import update

    from app.models import Animal, PurchaseBatch
    from app.utils import add_months

    from .test_cadence import purchase_batch

    batch_id = await purchase_batch(client, headers, D(2026, 12, 1), count=3, sex="M")
    moved = (bought - D(2026, 12, 1)).days
    async with get_sessionmaker()() as db:
        await db.execute(
            update(PurchaseBatch).where(PurchaseBatch.id == batch_id).values(date=bought)
        )
        animals = list(
            (
                await db.execute(
                    select(Animal.id)
                    .where(Animal.purchase_batch_id == batch_id)
                    .order_by(Animal.id)
                )
            ).scalars()
        )
        await db.execute(
            update(Animal)
            .where(Animal.id.in_(animals))
            .values(purchase_date=bought, date_of_birth=None, estimated_dob=add_months(bought, -11))
        )
        tasks = list(
            (await db.execute(select(Task).where(Task.purchase_batch_id == batch_id))).scalars()
        )
        for task in tasks:
            task.due_date = task.due_date + timedelta(days=moved)
        await db.commit()
        duties = {task.title_key: task for task in tasks if task.title_key is not None}
    return batch_id, animals, duties


async def test_rt32_a_batch_of_sale_males_gets_its_fmd_booster_first_and_et_a_week_later(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-32 (b, c): a batch bought 22 Jan 2028 for the 2028 Bakrid (5 May)
    has its FMD booster on day 39 (29 Feb, inside the FMD-first week; day 1
    is the purchase day), their FMD dose 1 given on day 11. With its day-25
    ET + TT booster still PENDING on 28 Feb, that step holds the males' ET to
    7 Mar (their FMD due 29 Feb); on 29 Feb the FMD booster step holds
    nothing (the pending ET + TT step no longer holds their FMD): FMD first,
    no deadlock, never both in one handling. (a) A batch of 10 Dec 2027 (its
    ET + TT booster day outside the week) keeps today's outcomes: that step
    holds nothing.

    quarantine-v2 round A, repair 1 re-baseline (S1, S9): v1's day-20 ET +
    Tetanus and day-40 FMD duties became the day-25 ET + TT booster and the
    day-39 FMD booster (this test was
    test_rt32_a_batch_of_sale_males_gets_fmd_on_day_40_and_et_a_week_later)."""
    from app.services.health_rounds import batch_duty_deferrals

    from .quarantine_v2_legacy import seed_quarantine_drench
    from .test_young_stock_course import seed_dose

    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    batch_id, males, duties = await bought_lot_batch(client, headers, farm_id, D(2028, 1, 22))
    # The day-4 drench (S2) and FMD dose 1 on day 11 (1 Feb) are given.
    await seed_quarantine_drench(batch_id)
    for male in males:
        await seed_dose(farm_id, male, "FMD", D(2028, 2, 1))
    et_duty = duties["quarantine_et_booster"]
    fmd_duty = duties["quarantine_fmd_booster"]
    assert fmd_duty.due_date == D(2028, 2, 29)
    async with get_sessionmaker()() as db:
        et_held = await batch_duty_deferrals(
            db, et_duty, males, D(2028, 2, 28), today=D(2028, 2, 28)
        )
        fmd_held = await batch_duty_deferrals(
            db, fmd_duty, males, D(2028, 2, 29), today=D(2028, 2, 29)
        )
    assert set(et_held) == set(males)
    for items in et_held.values():
        found = dict(items)
        assert found[ET].reason == SPACING
        assert found[ET].give_from == D(2028, 3, 7)
        assert dict(found[ET].detail)["variant"] == "fmd_first_due"
    assert fmd_held == {}
    _early, early_males, early_duties = await bought_lot_batch(
        client, headers, farm_id, D(2027, 12, 10)
    )
    early_et = early_duties["quarantine_et_booster"]
    async with get_sessionmaker()() as db:
        early_held = await batch_duty_deferrals(
            db, early_et, early_males, early_et.due_date, today=early_et.due_date
        )
    assert early_held == {}


# ---------------------------------------------------------------------------
# RT-27: a fixed number of statements, farm-scoped reads
# ---------------------------------------------------------------------------
async def statements_of(call: Callable[[], Awaitable[Any]]) -> tuple[int, Any]:
    from sqlalchemy import event

    from app.db import get_engine

    seen: list[str] = []

    def capture(*args: object) -> None:
        seen.append(str(args[2]))

    engine = get_engine().sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = await call()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    return len(seen), result


async def lot_herd(
    client: httpx.AsyncClient, headers: Headers, farm_id: int, count: int, prefix: str
) -> list[int]:
    males = []
    for index in range(count):
        males.append(await a27(client, headers, farm_id, tag=f"{prefix}{index:02d}"))
    return males


async def test_rt27_the_new_reads_cost_the_same_statements_for_20_and_60_goats(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-27: with the calendar placed and lot males the 1 Mar 2028 herd FMD
    round asks, the facts for ET on 2 Mar (FMD-first: their FMD asks, their
    clostridial asks, their owed FMD), for FMD on 1 Mar, and the pre-hold
    day's lot-only owed listing on 3 Mar each cost the same statements for
    20 and for 60 males; the season facts on 1 Jul 2027 for 2 and for 6
    juvenile-primed kids too (every new read is set-based). A second farm
    with the same history is never read."""
    from app.services.health_rounds import list_owed_session_candidates

    from .conftest import owner_with_farm

    hrd.place_bakrid_calendar(monkeypatch)
    counts: dict[str, list[int]] = {"et": [], "fmd": [], "pre_hold": [], "season": []}
    other_headers, other_farm = await hrd.farm_other(client)
    other = await lot_herd(client, other_headers, other_farm, 2, "OTH")
    for size in (20, 60):
        headers = await owner_with_farm(
            client, email=f"herd{size}@farm.in", farm_name=f"Herd of {size}"
        )
        farm_id = int(headers["X-Farm-Id"])
        males = await lot_herd(client, headers, farm_id, size, f"L{size}-")
        await hrd.fmd_round(monkeypatch, farm_id, D(2028, 3, 1))
        async with get_sessionmaker()() as db:
            n, facts = await statements_of(
                partial(
                    load_deferral_facts,
                    db,
                    farm_id,
                    males,
                    [D(2028, 3, 2)],
                    [ET],
                    today=D(2028, 3, 2),
                    kind=ListKind.RECORD,
                )
            )
            counts["et"].append(n)
            assert all(facts[male].fmd_asks for male in males)
            assert not set(other) & set(facts)
            n, _ = await statements_of(
                partial(
                    load_deferral_facts,
                    db,
                    farm_id,
                    males,
                    [D(2028, 3, 1)],
                    [FMD],
                    today=D(2028, 3, 1),
                    kind=ListKind.HERD,
                )
            )
            counts["fmd"].append(n)
            n, _ = await statements_of(
                partial(
                    list_owed_session_candidates,
                    db,
                    farm_id,
                    D(2028, 3, 3),
                    group_filter=fmd_group,
                    lot_of=F28,
                )
            )
            counts["pre_hold"].append(n)
        kids = []
        for index in range(size // 10):
            kid = await goat(client, headers, f"J{size}-{index:02d}", sex="F", born=D(2026, 12, 15))
            await dose(farm_id, kid, PPR, D(2027, 4, 15))
            kids.append(kid)
        async with get_sessionmaker()() as db:
            n, season = await statements_of(
                partial(
                    load_deferral_facts,
                    db,
                    farm_id,
                    kids,
                    [D(2027, 7, 1)],
                    [PPR],
                    today=D(2027, 7, 1),
                    kind=ListKind.HERD,
                )
            )
            counts["season"].append(n)
            assert all(season[kid].live_course_doses for kid in kids)
    for name, (small, large) in counts.items():
        assert small == large, (name, counts)


def fmd_group(group: tuple[str, ...]) -> bool:
    return FMD in group


# ---------------------------------------------------------------------------
# RT-25: the documents say what repair 1 built
# ---------------------------------------------------------------------------
def test_rt25_the_docs_state_the_repair_as_built() -> None:
    """RT-25 (REQ-22): the field guide's Bakrid item is worded by the hold (in
    any pen but breeding, no month names; no ET before his FMD in the week
    before the 60 days; a wound tetanus never held; the pre-hold FMD list),
    the owed-list section names the pre-hold days, the give-from lines say
    'by the 8th' and the 7 and 5 days, no page says 'up to the 17th' or that a
    Bakrid male's ET within a week of his FMD is only a warning; the sign-off
    records R2 as built and R37 to R44 (R38 with its corrected evidence); the
    Bakrid guard names its new readers."""
    from pathlib import Path

    repo = Path(__file__).resolve().parents[2]
    docs = repo / "docs"

    def squash(text: str) -> str:
        return " ".join(text.split())

    guide = (docs / "field-workflows.md").read_text(encoding="utf-8")
    kids = guide.split("\n## Kids' vaccinations and parasite checks\n", 1)[1].split("\n## ", 1)[0]
    (item_10,) = [squash(line) for line in kids.splitlines() if line.startswith("10. ")]
    for phrase in (
        "in any pen but breeding",
        "from 67 days before Bakrid",
        "no ET, ET + TT or Black Quarter vaccine before his FMD",
        "A wound or castration tetanus is never held.",
        '"Owed FMD doses" list',
    ):
        assert phrase in item_10, phrase
    months = "January February March April May June July August September October November December"
    for month in months.split():
        assert month not in item_10, month
    owed = squash(guide.split("\n## Working an Owed doses list\n", 1)[1].split("\n## ", 1)[0])
    assert 'an "Owed FMD doses" list may come on any day' in owed
    assert "only Bakrid sale males whose FMD is owed" in owed
    domain = squash((docs / "domain.md").read_text(encoding="utf-8"))
    assert "asks what is due by the 8th" in domain
    assert "7 days after the kid pens' drench and 5 days after the other pens'" in domain
    signoff = squash((docs / "clinical-signoff.md").read_text(encoding="utf-8"))
    assert "ask what is due by the 8th (the window stays counted from the 1st)" in signoff
    assert "7 days after the kid pens' drench (the 3rd)" in signoff
    assert "5 days after the other pens' (the 5th)" in signoff
    assert "4th to 28th day after deworming" in signoff
    for page in sorted(docs.glob("*.md")):
        flat = squash(page.read_text(encoding="utf-8"))
        assert "up to the 17th" not in flat, page.name
        assert "by the 17th" not in flat, page.name
    recording = squash(kids.split("**Recording a kids' or repeat dose and its next date:**", 1)[1])
    assert "For any other goat an ET, tetanus or Black Quarter dose less than a week" in recording
    for item in ("R37", "R38", "R39", "R40", "R41", "R42", "R43", "R44"):
        assert f"- {item} (" in (docs / "clinical-signoff.md").read_text(encoding="utf-8"), item
    assert "the 2028 lot keeps its 1-5 March FMD" in signoff
    assert "an Ethiopian trial saw no seroconversion even to the pox vaccine given alone" in signoff
    guard = squash((repo / "backend" / "app" / "services" / "bakrid_guard.py").read_text())
    for reader in ("lot_festival", "fmd_first_from", "_pre_hold_fmd_festival"):
        assert f"``{reader}``" in guard, reader


# ---------------------------------------------------------------------------
# RT-09: outside the FMD-first week the order is today's
# ---------------------------------------------------------------------------
async def test_rt09_before_the_week_et_goes_first_and_the_pre_hold_list_takes_his_fmd(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RT-09 (new pins). The verifier's P9: in January 2028 a lot male's
    vet-dated ET repeat is asked in January (no FMD-first row) even while an
    FMD list asking him stays unworked. A 2028 lot male whose vet-dated ET
    repeat the February ET round asks, and whom the 27 Feb herd FMD round
    asks too (before his FMD-first week): his FMD waits for that ET
    ('listed', to 5 Mar) and his ET is not held; given that day, the ET keeps
    his FMD off the 2-4 Mar pre-hold lists and the 5 Mar one asks it."""
    young_stock_only(monkeypatch)
    hrd.place_bakrid_calendar(monkeypatch)
    headers, farm_id = await farm(client)
    january = await goat(client, headers, "JAN28", sex="M", born=D(2027, 3, 1))
    await dose(farm_id, january, ET, D(2027, 5, 1))
    await dose(farm_id, january, ET, D(2027, 6, 1), next_due=D(2028, 1, 5))
    await dose(farm_id, january, FMD, D(2027, 7, 1))
    await dose(farm_id, january, FMD, D(2027, 8, 1), next_due=D(2028, 1, 5))
    february = await goat(client, headers, "FEB28", sex="M", born=D(2027, 3, 1))
    await dose(farm_id, february, ET, D(2027, 5, 1))
    await dose(farm_id, february, ET, D(2027, 6, 1))
    await dose(farm_id, february, ET, D(2027, 9, 1), next_due=D(2028, 2, 5))
    await dose(farm_id, february, FMD, D(2027, 7, 1))
    await dose(farm_id, february, FMD, D(2027, 7, 29))
    await sweep(monkeypatch, farm_id, D(2028, 1, 1))
    january_et = await young_round(farm_id, BOOSTER, [ET], D(2028, 1, 1))
    january_fmd = await young_round(farm_id, BOOSTER, [FMD], D(2028, 1, 1))
    assert january_et is not None and january_fmd is not None
    assert january in await targets(january_et) and january in await targets(january_fmd)
    assert (january, ET) not in await deferrals(january_et)
    await sweep(monkeypatch, farm_id, D(2028, 2, 1))
    february_et = await young_round(farm_id, BOOSTER, [ET], D(2028, 2, 1))
    assert february_et is not None and february in await targets(february_et)
    herd_id = await hrd.fmd_round(monkeypatch, farm_id, D(2028, 2, 27))
    reason, give_from, found = row_of(await deferrals(await hrd.task_of(herd_id)), february, FMD)
    assert (reason, give_from, found["variant"]) == (SPACING.value, D(2028, 3, 5), "listed")
    hrd.pin_routes(monkeypatch, D(2028, 2, 27))
    assert SPACING.value not in reasons_of(
        await check_reasons(client, headers, february, D(2028, 2, 27), ET)
    )
    await dose(farm_id, february, ET, D(2028, 2, 27))
    await credit(farm_id, [february], D(2028, 2, 27))
    for day in days_between(D(2028, 3, 2), D(2028, 3, 4)):
        await sweep(monkeypatch, farm_id, day)
        assert february not in await hrd.listed_for(farm_id, day, FMD), day
    await sweep(monkeypatch, farm_id, D(2028, 3, 5))
    assert february in await hrd.listed_for(farm_id, D(2028, 3, 5), FMD)
