"""quarantine-v2 round A, repair 2: the pure planner rows of verification round 2.

Three defects the round-2 reviewer and tester found in the catch-up planner
(services/quarantine_plan), each pinned here without a database:

* an owed quarantine drench is booked for the next calendar day once
  (INV7): her own untouched booking keeps its day on every later run, due on
  that day and overdue once missed, never moved on by a sweep on its own day;
* H06-PARTIAL (R24 (1)): an ET follow-up gives a goat the ET dose a
  one-vaccine ET + TT record left out, her dose 1 or her booster
  (``et_follow_up_item``); a booster another step gives her is never doubled
  by the R26 pull-forward of the scheduled day-25 booster;
* I11 before INV4: a guard on the walk's way (her quiet period) makes an FMD
  item EXCUSED (owed after release) even while an overdue ET-containing ask
  of hers holds FMD; with no guard ahead it stays OWED, undated.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.models import Bucket, DeferralReason
from app.services.quarantine_plan import (
    DEWORMING,
    ET,
    ET_BOOSTER,
    FMD,
    FMD_BOOSTER,
    PPR,
    BatchPlanFacts,
    GoatPlanFacts,
    PlanState,
    RowFacts,
    et_follow_up_item,
    goat_dose_plan,
)
from app.services.vaccine_deferrals import BucketMoveFact, DeferralFacts, ListedAsk, Service

from .herd_round_deferrals_helpers import place_bakrid_calendar

QUARANTINE = Bucket.QUARANTINE.value
BOUGHT = date(2027, 3, 1)


def day(number: int, bought: date = BOUGHT) -> date:
    """Protocol day ``number`` of a batch bought on ``bought`` (no anchor)."""
    return bought + timedelta(days=number - 1)


def _facts(business: int, bought: date = BOUGHT, **values: object) -> DeferralFacts:
    """A male of 12 months in his batch's quarantine on day ``business``."""
    base: dict[str, object] = {
        "animal_id": 1,
        "tag": "G1",
        "sex": "M",
        "dob": date(2026, 3, 1),
        "current_bucket": QUARANTINE,
        "purchase_on": bought,
        "quarantine_batch_id": 7,
        "cohort_release_day": day(45, bought),
        "bucket_moves": (BucketMoveFact(bought, None, QUARANTINE),),
        "today": day(business, bought),
    }
    base.update(values)
    return DeferralFacts(**base)  # type: ignore[arg-type]


def _batch(business: int, bought: date = BOUGHT) -> BatchPlanFacts:
    return BatchPlanFacts(bought, bought, False, day(business, bought))


# ---------------------------------------------------------------------------
# INV7: the owed drench's day is reckoned once
# ---------------------------------------------------------------------------
def _owing_goat(business: int, **values: object) -> GoatPlanFacts:
    """Her drench owed from day 4 (a voided day-4 drench), no step listing
    her, ET dose 1 given on day 4, her booster on the scheduled day-25 step,
    and the day-11 steps' owed-drench rows (undated)."""
    owed = DeferralReason.QUARANTINE_DRENCH_SPACING
    row = (RowFacts(owed.value, None, day(11)),)
    base: dict[str, object] = {
        "animal_id": 1,
        "tag": "G1",
        "facts": _facts(business, drench_owed_from=day(4), clostridial_dose_days=(day(4),)),
        "doses": {ET: (day(4),)},
        "covered": frozenset({ET_BOOSTER}),
        "rows": {PPR: row, FMD: row},
    }
    base.update(values)
    return GoatPlanFacts(**base)  # type: ignore[arg-type]


def test_r2_a_new_owed_drench_is_booked_for_the_next_calendar_day() -> None:
    """No booking yet, business day 12: the drench is booked for day 13."""
    plan = goat_dose_plan(_owing_goat(12), _batch(12))
    assert (plan[DEWORMING].state, plan[DEWORMING].planned_on, plan[DEWORMING].reason) == (
        PlanState.OWED,
        day(13),
        "DRENCH_OWED",
    )


def test_r2_her_drench_booking_stays_due_on_its_own_day() -> None:
    """Her untouched booking is due day 13 and the sweep runs on day 13: the
    plan keeps day 13 (before repair 2 it planned day 14, so the booking was
    never due on the day the crew opened it)."""
    plan = goat_dose_plan(_owing_goat(13, drench_booked=day(13)), _batch(13))
    assert (plan[DEWORMING].planned_on, plan[DEWORMING].reason) == (day(13), "DRENCH_OWED")


def test_r2_a_missed_drench_booking_keeps_its_day_and_shows_overdue() -> None:
    """Missed on day 13, the sweep on day 15 keeps it on day 13 (overdue,
    still recordable), and her vaccines still wait for the drench (undated)."""
    plan = goat_dose_plan(_owing_goat(15, drench_booked=day(13)), _batch(15))
    assert plan[DEWORMING].planned_on == day(13)
    for item in (PPR, FMD):
        owed = plan[item]
        assert (owed.state, owed.planned_on, owed.reason) == (
            PlanState.OWED,
            None,
            DeferralReason.QUARANTINE_DRENCH_SPACING.value,
        ), item


def test_r2_a_later_drench_booking_is_brought_to_tomorrow() -> None:
    """A planner drench booking of hers dated after tomorrow (an
    under-2-month booking on handling day 18, her age since corrected so her
    drench is owed now) is not a day the owed-drench rule chose: the plan
    brings it to tomorrow, day 13."""
    plan = goat_dose_plan(_owing_goat(12, drench_booked=day(18)), _batch(12))
    assert (plan[DEWORMING].planned_on, plan[DEWORMING].reason) == (day(13), "DRENCH_OWED")


def test_r2_a_booking_past_the_horizon_is_still_unplannable() -> None:
    """INV7's horizon is unchanged: no booking past day 45 + 60."""
    plan = goat_dose_plan(_owing_goat(105), _batch(105))
    assert (plan[DEWORMING].planned_on, plan[DEWORMING].reason) == (None, "UNPLANNABLE")


# ---------------------------------------------------------------------------
# H06-PARTIAL: the ET follow-up is the only duty of the dose it gives
# ---------------------------------------------------------------------------
def test_r2_an_et_follow_up_gives_dose_1_or_the_booster_by_her_first_et_dose() -> None:
    """et_follow_up_item: with no ET dose since arrival, her dose 1; with her
    first ET dose 14 or more days before the follow-up's dose day, her
    booster (a tetanus-only booster day); closer, her dose 1 (a dose that
    close would join it)."""
    assert et_follow_up_item((), day(5)) == ET
    assert et_follow_up_item((day(4),), day(26)) == ET_BOOSTER
    assert et_follow_up_item((day(4),), day(18)) == ET_BOOSTER
    assert et_follow_up_item((day(4),), day(17)) == ET
    assert et_follow_up_item((day(10), day(4)), day(18)) == ET_BOOSTER


def test_r2_a_booster_follow_up_covers_her_booster_and_no_catch_up_is_planned() -> None:
    """After a tetanus-only day-25 booster, the ET follow-up (due day 26)
    lists her for her booster, which the facts loader now reads as cover of
    her booster (et_follow_up_item; before repair 2 it read it as her dose 1,
    so the plan booked an ET + TT booster catch-up for day 25 itself: the
    tester's API row): the plan reads it COVERED and books nothing."""
    goat = GoatPlanFacts(
        animal_id=1,
        tag="G1",
        facts=_facts(
            25,
            drench_owed_from=day(4),
            drench_owed_until=day(4),
            drench_days=(day(4),),
            clostridial_dose_days=(day(4), day(25)),
        ),
        doses={ET: (day(4),), FMD: (day(11),)},
        drench_done=True,
        covered=frozenset({ET_BOOSTER, FMD_BOOSTER}),
        covered_off_schedule=frozenset({ET_BOOSTER}),
    )
    plan = goat_dose_plan(goat, _batch(25))
    assert (plan[ET].state, plan[ET_BOOSTER].state) == (PlanState.DONE, PlanState.COVERED)
    assert all(item.planned_on is None for item in plan.values()), plan


# A Qurbani-age male of a batch bought 26 March 2027: day 25 (19 April) is
# Bakrid (17 May) - 28, inside the Bakrid guard, and the batch is released
# on day 45 (9 May), before Bakrid + 6.
BAKRID_BOUGHT = date(2027, 3, 26)
BAKRID = date(2027, 5, 17)


def _bakrid_male(**values: object) -> GoatPlanFacts:
    facts = _facts(
        12,
        BAKRID_BOUGHT,
        dob=date(2026, 1, 1),
        qurbani_lots=frozenset({BAKRID}),
        drench_owed_from=day(4, BAKRID_BOUGHT),
        drench_owed_until=day(4, BAKRID_BOUGHT),
        drench_days=(day(4, BAKRID_BOUGHT),),
        clostridial_dose_days=(day(4, BAKRID_BOUGHT),),
    )
    base: dict[str, object] = {
        "animal_id": 1,
        "tag": "Q1",
        "facts": facts,
        "doses": {ET: (day(4, BAKRID_BOUGHT),)},
        "drench_done": True,
        "covered": frozenset({ET_BOOSTER}),
    }
    base.update(values)
    return GoatPlanFacts(**base)  # type: ignore[arg-type]


def test_r2_the_bakrid_pull_forward_still_moves_the_scheduled_booster(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R26 unchanged: his booster covered by the scheduled day-25 step only,
    which falls in the Bakrid guard: pulled to day 18 (14 days after dose 1)."""
    place_bakrid_calendar(monkeypatch)
    plan = goat_dose_plan(_bakrid_male(), _batch(12, BAKRID_BOUGHT))
    booster = plan[ET_BOOSTER]
    assert (booster.state, booster.planned_on, booster.reason) == (
        PlanState.OWED,
        day(18, BAKRID_BOUGHT),
        "BAKRID",
    )


def test_r2_a_booster_another_step_gives_him_is_never_pulled_forward_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """His booster is on another step (the ET follow-up of a tetanus-only
    record of his pulled-forward catch-up, or a catch-up something was
    recorded on): that step is the booster's duty, so the pull-forward books
    no second booster catch-up for the same day (with the Bakrid calendar
    placed, where the control above is pulled forward)."""
    place_bakrid_calendar(monkeypatch)
    plan = goat_dose_plan(
        _bakrid_male(covered_off_schedule=frozenset({ET_BOOSTER})), _batch(12, BAKRID_BOUGHT)
    )
    booster = plan[ET_BOOSTER]
    assert (booster.state, booster.planned_on) == (PlanState.COVERED, None)


# ---------------------------------------------------------------------------
# I11 before INV4: a guard ahead excuses FMD; an overdue ask alone holds it
# ---------------------------------------------------------------------------
def _pregnant_doe(business: int, **values: object) -> GoatPlanFacts:
    """A doe bought in kid, kidding expected on day 53 (quiet from day 40,
    EKD - 13), drenched and given ET dose 1 on day 4, whose own pre-kidding
    ET + TT duty was due day 13 and is still unrecorded; FMD owed from day
    20 (left out of the day-11 FMD step for it)."""
    service = Service(day(53) - timedelta(days=150), day(53), estimated=True)
    duty = ListedAsk(day(13), "duty", 50, "pre_kidding_vaccine")
    facts = _facts(
        business,
        sex="F",
        services=(service,),
        drench_owed_from=day(4),
        drench_owed_until=day(4),
        drench_days=(day(4),),
        clostridial_dose_days=(day(4),),
        clostridial_asks=(duty,),
    )
    base: dict[str, object] = {
        "animal_id": 1,
        "tag": "D1",
        "facts": facts,
        "doses": {ET: (day(4),)},
        "drench_done": True,
        "covered": frozenset({ET_BOOSTER}),
        "rows": {FMD: (RowFacts(DeferralReason.FMD_CLOSTRIDIAL_SPACING.value, day(20), day(11)),)},
        "pending_clostridial": (duty,),
    }
    base.update(values)
    return GoatPlanFacts(**base)  # type: ignore[arg-type]


def test_r2_from_her_quiet_period_her_fmd_is_excused_while_her_duty_is_overdue() -> None:
    """RA-13D: business day 41, her pre-kidding duty overdue since day 13:
    the first handling day left, day 53, is in her quiet period, so her FMD
    dose 1 is EXCUSED (QUIET_PERIOD: owed after release, never a release
    block), not OWED behind the overdue ask."""
    plan = goat_dose_plan(_pregnant_doe(41), _batch(41))
    fmd = plan[FMD]
    assert (fmd.state, fmd.planned_on, fmd.reason) == (
        PlanState.EXCUSED,
        None,
        DeferralReason.QUIET_PERIOD.value,
    )
    assert FMD_BOOSTER not in plan


def test_r2_a_guard_ahead_excuses_fmd_as_of_the_latest_plan_run() -> None:
    """Business day 14, the duty one day overdue: every handling day before
    her quiet period is held by the overdue ask, so as the facts stand the
    walk meets the guard (day 53) first: EXCUSED, with no booking. Recording
    the duty re-plans her (RA-13D's API row books FMD then)."""
    plan = goat_dose_plan(_pregnant_doe(14), _batch(14))
    assert (plan[FMD].state, plan[FMD].planned_on, plan[FMD].reason) == (
        PlanState.EXCUSED,
        None,
        DeferralReason.QUIET_PERIOD.value,
    )


def test_r2_with_no_guard_ahead_an_overdue_ask_still_holds_fmd_undated() -> None:
    """INV4 unchanged: the same overdue ask on a goat with no guard ahead (no
    pregnancy) keeps FMD OWED, undated, FMD_CLOSTRIDIAL_SPACING."""
    goat = _pregnant_doe(14)
    open_doe = GoatPlanFacts(
        animal_id=goat.animal_id,
        tag=goat.tag,
        facts=_facts(
            14,
            sex="F",
            drench_owed_from=day(4),
            drench_owed_until=day(4),
            drench_days=(day(4),),
            clostridial_dose_days=(day(4),),
            clostridial_asks=goat.pending_clostridial,
        ),
        doses=goat.doses,
        drench_done=True,
        covered=goat.covered,
        rows=goat.rows,
        pending_clostridial=goat.pending_clostridial,
    )
    plan = goat_dose_plan(open_doe, _batch(14))
    assert (plan[FMD].state, plan[FMD].planned_on, plan[FMD].reason) == (
        PlanState.OWED,
        None,
        DeferralReason.FMD_CLOSTRIDIAL_SPACING.value,
    )
