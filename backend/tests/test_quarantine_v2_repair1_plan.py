"""quarantine-v2 round A, repair 1: the pure planner and the one rule.

The repair plan's matrix rows that need no database (RA-07 (a)-(e) pure,
RA-14, RA-15, RA-16 (b)-(c), RA-41). The catch-up planner
(services/quarantine_plan) judges every candidate handling day D with the one
deferral rule itself, on the goat's facts projected to D (``project``: today
= D; a pending ask or drench step due on or after D stays listed, one due in
[business day, D) counts as given on its due day), so every booking is one the
rule lists on its own day (INV4). A stored row with no give_from is only the
day the walk starts from (INV9); an owed quarantine drench is booked for the
next calendar day, and an owner's skip of it leaves her gap vaccines to the
vet (INV7). A quarantine tetanus follow-up is never an FMD-spacing ask (INV5).
"""

from __future__ import annotations

from datetime import date, timedelta

from app.models import Bucket, DeferralReason
from app.services.quarantine_plan import (
    DEWORMING,
    ET,
    ET_BOOSTER,
    FMD,
    GOAT_POX,
    PPR,
    BatchPlanFacts,
    GoatPlanFacts,
    PlanState,
    RowFacts,
    _walk,
    goat_dose_plan,
    project,
)
from app.services.quarantine_steps import FMD_SPACING_EXEMPT_STEP_KEYS
from app.services.vaccine_deferrals import (
    BucketMoveFact,
    DeferralFacts,
    ListedAsk,
    ListKind,
    all_deferrals,
    counted_clostridial_asks,
    overdue_clostridial_asks,
)

QUARANTINE = Bucket.QUARANTINE.value
BOUGHT = date(2027, 3, 1)


def day(number: int) -> date:
    """Protocol day ``number`` of a batch bought on BOUGHT (no anchor)."""
    return BOUGHT + timedelta(days=number - 1)


def _facts(business: int, **values: object) -> DeferralFacts:
    """A male of 12 months in his batch's quarantine on day ``business``."""
    base: dict[str, object] = {
        "animal_id": 1,
        "tag": "G1",
        "sex": "M",
        "dob": date(2026, 3, 1),
        "current_bucket": QUARANTINE,
        "purchase_on": BOUGHT,
        "quarantine_batch_id": 7,
        "cohort_release_day": day(45),
        "bucket_moves": (BucketMoveFact(BOUGHT, None, QUARANTINE),),
        "today": day(business),
    }
    base.update(values)
    return DeferralFacts(**base)  # type: ignore[arg-type]


def _batch(business: int) -> BatchPlanFacts:
    return BatchPlanFacts(BOUGHT, BOUGHT, False, day(business))


def _owed_row(reason: DeferralReason, deferred: int, give_from: int | None) -> tuple[RowFacts]:
    return (RowFacts(reason.value, day(give_from) if give_from else None, day(deferred)),)


# ---------------------------------------------------------------------------
# RA-07: the drench item (INV7; R7, R10, R25 (2), R38 (2))
# ---------------------------------------------------------------------------
def _owing_goat(business: int, **values: object) -> GoatPlanFacts:
    """Her drench owed from day 4 (no step lists her), ET dose 1 given on day
    4, and the day-11 PPR, goat pox and FMD steps' owed-drench rows (no
    give_from, deferred on day 11)."""
    owed = DeferralReason.QUARANTINE_DRENCH_SPACING
    base: dict[str, object] = {
        "animal_id": 1,
        "tag": "G1",
        "facts": _facts(business, drench_owed_from=day(4), clostridial_dose_days=(day(4),)),
        "doses": {ET: (day(4),)},
        "covered": frozenset({ET_BOOSTER}),
        "rows": {
            PPR: _owed_row(owed, 11, None),
            GOAT_POX: _owed_row(owed, 11, None),
            FMD: _owed_row(owed, 11, None),
        },
    }
    base.update(values)
    return GoatPlanFacts(**base)  # type: ignore[arg-type]


def test_ra_07a_an_owed_drench_is_booked_tomorrow_and_her_vaccines_wait_for_it() -> None:
    """RA-07 (a): her drench owed from day 4, no step covering her, business
    day 12: the drench is booked for day 13 (DRENCH_OWED); her PPR waits for
    it with no date (QUARANTINE_DRENCH_SPACING), as do goat pox and FMD."""
    plan = goat_dose_plan(_owing_goat(12), _batch(12))
    drench = plan[DEWORMING]
    assert (drench.state, drench.planned_on, drench.reason) == (
        PlanState.OWED,
        day(13),
        "DRENCH_OWED",
    )
    for item in (PPR, GOAT_POX, FMD):
        owed = plan[item]
        assert (owed.state, owed.planned_on, owed.reason) == (
            PlanState.OWED,
            None,
            DeferralReason.QUARANTINE_DRENCH_SPACING.value,
        ), item


def test_ra_07b_an_owner_skipped_drench_leaves_her_vaccines_to_the_vet() -> None:
    """RA-07 (b): the owner skipped her drench catch-up: the drench is owed
    (OWNER_SKIPPED) with no booking, and PPR, goat pox and FMD, which wait for
    it, are UNPLANNABLE (the existing vet duty, R25 (2))."""
    plan = goat_dose_plan(_owing_goat(12, skipped=frozenset({DEWORMING})), _batch(12))
    assert (plan[DEWORMING].state, plan[DEWORMING].planned_on, plan[DEWORMING].reason) == (
        PlanState.OWED,
        None,
        "OWNER_SKIPPED",
    )
    for item in (PPR, GOAT_POX, FMD):
        assert (plan[item].state, plan[item].planned_on, plan[item].reason) == (
            PlanState.OWED,
            None,
            "UNPLANNABLE",
        ), item


def test_ra_07c_a_given_drench_is_done() -> None:
    """RA-07 (c): her protocol drench given: DONE, and nothing waits."""
    goat = _owing_goat(
        12,
        drench_done=True,
        facts=_facts(
            12,
            drench_owed_from=day(4),
            drench_owed_until=day(4),
            drench_days=(day(4),),
            clostridial_dose_days=(day(4),),
        ),
        rows={},
    )
    plan = goat_dose_plan(goat, _batch(12))
    assert plan[DEWORMING].state == PlanState.DONE


def test_ra_07d_an_owner_skipped_late_drench_is_never_booked_again() -> None:
    """RA-07 (d): a kid reaching 2 months on day 22 whose late drench the
    owner skipped: OWNER_SKIPPED, never booked again by the R7 branch."""
    goat = _owing_goat(
        12,
        drench_from=day(22),
        skipped=frozenset({DEWORMING}),
        facts=_facts(12, clostridial_dose_days=(day(4),)),
        rows={},
    )
    plan = goat_dose_plan(goat, _batch(12))
    assert (plan[DEWORMING].state, plan[DEWORMING].planned_on, plan[DEWORMING].reason) == (
        PlanState.OWED,
        None,
        "OWNER_SKIPPED",
    )


def test_ra_07e_an_owed_drench_on_day_44_is_booked_on_day_45() -> None:
    """RA-07 (e): owed on business day 44: booked on the next calendar day,
    day 45 (no handling-day walk)."""
    plan = goat_dose_plan(_owing_goat(44), _batch(44))
    assert (plan[DEWORMING].state, plan[DEWORMING].planned_on) == (PlanState.OWED, day(45))


def test_ra_07_an_owed_drench_past_the_horizon_is_unplannable() -> None:
    """INV7: past the plan's horizon (day 45 + 60) no booking: UNPLANNABLE."""
    plan = goat_dose_plan(_owing_goat(105), _batch(105))
    assert (plan[DEWORMING].state, plan[DEWORMING].planned_on, plan[DEWORMING].reason) == (
        PlanState.OWED,
        None,
        "UNPLANNABLE",
    )


# ---------------------------------------------------------------------------
# RA-14 and RA-15: two-sided spacing by the rule itself (INV4, INV5)
# ---------------------------------------------------------------------------
def test_ra_14a_fmd_keeps_a_week_from_a_booked_et_booster_either_side() -> None:
    """RA-14 (a): an ET booster catch-up for her due day 32, FMD owed from
    day 30, business day 12: not day 30 (the booster is 2 days later), not
    day 32 (the booster's own day), but day 39."""
    booster = ListedAsk(day(32), "batch", 99, "quarantine_catch_up_et_booster")
    goat = GoatPlanFacts(animal_id=1, tag="G1", facts=_facts(12), pending_clostridial=(booster,))
    assert _walk(goat, _batch(12), FMD, day(30)).day == day(39)


def test_ra_14b_ppr_keeps_a_week_before_a_pending_drench() -> None:
    """RA-14 (b): a pending drench step listing her due day 24, PPR owed from
    day 18: not day 18 (the drench is 6 days later), not 25 or 30 (within 6
    days after it), but day 32."""
    goat = GoatPlanFacts(animal_id=1, tag="G1", facts=_facts(12), pending_drench=(day(24),))
    assert _walk(goat, _batch(12), PPR, day(18)).day == day(32)


def test_ra_14c_seven_days_before_a_drench_is_allowed() -> None:
    """RA-14 (c): the drench due day 25 instead: PPR on day 18, 7 days before."""
    goat = GoatPlanFacts(animal_id=1, tag="G1", facts=_facts(12), pending_drench=(day(25),))
    assert _walk(goat, _batch(12), PPR, day(18)).day == day(18)


def test_ra_15_given_clostridial_doses_and_her_own_duty_space_fmd_not_a_tt_follow_up() -> None:
    """RA-15, business day 16: a Black Quarter dose given on day 13 and a
    tetanus dose on day 15 (day 18 within 6 days of both); day 25 the ET day;
    her own pending pre-kidding ET + TT duty due day 28 (days 30 and 32
    within 6 days after it); a pending quarantine tetanus follow-up due day
    33 is no FMD ask (INV5). FMD owed from day 18 is booked on day 39."""
    duty = ListedAsk(day(28), "duty", 50, "pre_kidding_vaccine")
    tt_follow_up = ListedAsk(day(33), "batch", 51, "quarantine_tt_follow_up")
    goat = GoatPlanFacts(
        animal_id=1,
        tag="D1",
        facts=_facts(16, sex="F", clostridial_dose_days=(day(13), day(15))),
        pending_clostridial=(duty, tt_follow_up),
    )
    assert _walk(goat, _batch(16), FMD, day(18)).day == day(39)


def test_ra_14_a_booking_the_walk_makes_feeds_the_next_items_spacing() -> None:
    """INV4: the plan's own ET bookings (dose 1 on day 18 for a goat with
    none, its booster 14 days later on day 32) hold the FMD booked after them
    in the same run (PLAN_ORDER): FMD never within 6 days either side of a
    booked ET dose, nor on the ET day: not 18 (her ET day), 25 (the batch's
    ET day), 30 or 32 (her booster on day 32), so day 39."""
    goat = GoatPlanFacts(
        animal_id=1,
        tag="G1",
        facts=_facts(12, drench_owed_from=day(4), drench_owed_until=day(4), drench_days=(day(4),)),
        drench_done=True,
        covered=frozenset({PPR, GOAT_POX}),
        rows={
            ET: _owed_row(DeferralReason.FITNESS, 4, 18),
            FMD: _owed_row(DeferralReason.FITNESS, 11, 18),
        },
    )
    plan = goat_dose_plan(goat, _batch(12))
    assert plan[ET].planned_on == day(18)
    assert plan[ET_BOOSTER].planned_on == day(32)
    assert plan[FMD].planned_on == day(39)


def test_project_counts_dues_before_the_day_as_given_and_keeps_the_rest_listed() -> None:
    """project(): today = D; a pending or booked ask due in [business day, D)
    is a dose on its due day, one due on or after D (or overdue before the
    business day) stays an ask; drench steps likewise."""
    overdue = ListedAsk(day(5), "batch", 1, "quarantine_et_follow_up")
    passed = ListedAsk(day(20), "batch", 2, "quarantine_catch_up_et")
    coming = ListedAsk(day(31), "batch", 3, "quarantine_et_booster")
    goat = GoatPlanFacts(
        animal_id=1,
        tag="G1",
        facts=_facts(12, clostridial_dose_days=(day(4),), drench_days=(day(4),)),
        pending_clostridial=(overdue, passed, coming),
        pending_drench=(day(18), day(33)),
    )
    seen = project(goat, day(30), business_day=day(12), booked_clostridial=(day(26),))
    assert seen.today == day(30)
    assert {ask.due for ask in seen.clostridial_asks} == {day(5), day(31)}
    assert set(seen.clostridial_dose_days) == {day(4), day(20), day(26)}
    assert set(seen.listed_drench_dues) == {day(33)}
    assert set(seen.drench_days) == {day(4), day(18)}
    # The owed drench is never projected away.
    owed = project(
        GoatPlanFacts(animal_id=1, tag="G1", facts=_facts(12, drench_owed_from=day(4))),
        day(30),
        business_day=day(12),
        booked_drench=(day(13),),
    )
    assert owed.drench_owed_from == day(4) and owed.drench_owed_until is None


# ---------------------------------------------------------------------------
# INV9: a stored row with no give_from is a starting day, not a verdict
# ---------------------------------------------------------------------------
def test_inv9_an_undated_hold_row_is_rejudged_once_the_hold_is_gone() -> None:
    """A DISEASE_HOLD row with no give_from, deferred on day 11, the hold
    lifted by business day 15: PPR and FMD are booked on day 18, the first
    handling day after the row's day (R25, R37)."""
    hold = DeferralReason.DISEASE_HOLD
    goat = GoatPlanFacts(
        animal_id=1,
        tag="G1",
        facts=_facts(
            15,
            drench_owed_from=day(4),
            drench_owed_until=day(4),
            drench_days=(day(4),),
            clostridial_dose_days=(day(4),),
        ),
        doses={ET: (day(4),)},
        drench_done=True,
        covered=frozenset({ET_BOOSTER}),
        rows={PPR: _owed_row(hold, 11, None), FMD: _owed_row(hold, 11, None)},
    )
    plan = goat_dose_plan(goat, _batch(15))
    assert plan[PPR].planned_on == day(18)
    assert plan[FMD].planned_on == day(18)


def test_inv9_a_held_goat_waits_while_the_hold_stands() -> None:
    """The same goat still held today (held_now): she waits, undated."""
    hold = DeferralReason.DISEASE_HOLD
    goat = GoatPlanFacts(
        animal_id=1,
        tag="G1",
        facts=_facts(
            15,
            held_now=True,
            drench_owed_from=day(4),
            drench_owed_until=day(4),
            drench_days=(day(4),),
        ),
        drench_done=True,
        rows={PPR: _owed_row(hold, 11, None)},
    )
    plan = goat_dose_plan(goat, _batch(15))
    assert (plan[PPR].state, plan[PPR].planned_on, plan[PPR].reason) == (
        PlanState.OWED,
        None,
        hold.value,
    )


# ---------------------------------------------------------------------------
# RA-16 (b)-(c): the FMD reading of the one rule (INV5)
# ---------------------------------------------------------------------------
def test_ra_16b_an_et_follow_up_holds_fmd_rolling_while_it_stays_open() -> None:
    """RA-16 (b): her ET follow-up due day 5, still pending, judged on day 11
    defers FMD to day 18 and on day 18 to day 25 (variant 'listed')."""
    ask = ListedAsk(day(5), "batch", 9, "quarantine_et_follow_up")
    for judged, owed in ((11, 18), (18, 25)):
        facts = _facts(judged, clostridial_asks=(ask,))
        [found] = [
            deferral
            for deferral in all_deferrals(facts, FMD, day(judged), ListKind.BATCH)
            if deferral.reason == DeferralReason.FMD_CLOSTRIDIAL_SPACING
        ]
        assert (found.give_from, found.detail["variant"]) == (day(owed), "listed"), judged
    assert [ask.due for ask in overdue_clostridial_asks(facts, day(18), ListKind.BATCH)] == [day(5)]


def test_ra_16_a_tetanus_follow_up_is_never_an_fmd_ask() -> None:
    """INV5: the quarantine tetanus follow-up (it may stay open to release,
    R24 (4)) is no ask; a given tetanus dose still holds FMD 7 days."""
    assert frozenset({"quarantine_tt_follow_up"}) == FMD_SPACING_EXEMPT_STEP_KEYS
    ask = ListedAsk(day(5), "batch", 10, "quarantine_tt_follow_up")
    facts = _facts(11, clostridial_asks=(ask,))
    assert counted_clostridial_asks(facts, day(11), ListKind.BATCH) == []
    assert all_deferrals(facts, FMD, day(11), ListKind.BATCH) == []
    dosed = _facts(11, clostridial_asks=(ask,), clostridial_dose_days=(day(8),))
    [found] = all_deferrals(dosed, FMD, day(11), ListKind.BATCH)
    assert (found.reason, found.give_from, found.detail["variant"]) == (
        DeferralReason.FMD_CLOSTRIDIAL_SPACING,
        day(15),
        "dose",
    )


def test_ra_16c_a_herd_tetanus_ask_keeps_its_month_hold_on_a_kids_list() -> None:
    """RA-16 (c): the exemption is the quarantine tetanus follow-up only: a
    herd round's tetanus ask still holds a kid's FMD on a kids' list
    (variant month_listed), unchanged."""
    judged = date(2027, 5, 12)
    kid = DeferralFacts(
        animal_id=2,
        tag="K2",
        sex="F",
        dob=date(2027, 1, 10),
        current_bucket=Bucket.FEMALE_KIDS.value,
        clostridial_asks=(ListedAsk(date(2027, 5, 14), "round", 77, "tetanus_round"),),
        today=judged,
    )
    [found] = all_deferrals(kid, FMD, judged, ListKind.KIDS)
    assert (found.reason, found.detail["variant"]) == (
        DeferralReason.FMD_CLOSTRIDIAL_SPACING,
        "month_listed",
    )


# ---------------------------------------------------------------------------
# RA-41: the planner mirrors R37's FMD-first week
# ---------------------------------------------------------------------------
def test_ra_41_a_bakrid_male_gets_fmd_on_a_day_of_his_fmd_first_week() -> None:
    """RA-41 (R37): a Qurbani-age male of a batch bought 1 February 2027
    (released 17 March, before Bakrid on 17 May): his day-39 handling day, 11
    March, is in his FMD-first week (Bakrid - 67 to - 61), and an ET ask of
    his is due 14 March, after which no FMD day is left before 18 March
    (Bakrid - 60). The rule lets FMD go first on 11 March, so the planner
    books it there; it is never moved into the BAKRID_FMD window."""
    bought = date(2027, 2, 1)

    def on(number: int) -> date:
        return bought + timedelta(days=number - 1)

    bakrid = date(2027, 5, 17)
    ask = ListedAsk(on(42), "batch", 5, "quarantine_catch_up_et_booster")
    facts = DeferralFacts(
        animal_id=3,
        tag="Q3",
        sex="M",
        dob=date(2026, 1, 1),
        current_bucket=QUARANTINE,
        purchase_on=bought,
        quarantine_batch_id=8,
        cohort_release_day=on(45),
        bucket_moves=(BucketMoveFact(bought, None, QUARANTINE),),
        qurbani_lots=frozenset({bakrid}),
        drench_days=(on(4),),
        drench_owed_from=on(4),
        drench_owed_until=on(4),
        today=on(39),
    )
    goat = GoatPlanFacts(animal_id=3, tag="Q3", facts=facts, pending_clostridial=(ask,))
    batch = BatchPlanFacts(bought, bought, False, on(39))
    assert on(39) == date(2027, 3, 11)
    assert _walk(goat, batch, FMD, on(39)).day == on(39)
    # From the next handling day the Bakrid guard holds his FMD: excused.
    walked = _walk(goat, batch, FMD, on(40))
    assert (walked.day, walked.excused) == (None, DeferralReason.BAKRID_FMD)
