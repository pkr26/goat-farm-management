"""herd-round-deferrals-and-spacing: the one deferral rule, pure (no database).

The test matrix's T-RULE-* cases (register Q17, CAL-GOAT-POX, CAL-FMD,
CAL-BAKRID, Q2, Q14, H06-PARTIAL; principles audit pa-01): each reason's
boundaries, all nine list kinds, the precedence, the fitness classes and the
batch durations, an unnamed vaccine (programme None), facts dated after the
day judged, the asks that count only on the farm's today, and give_from
always after the day judged.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.models import Bucket, DeferralReason, FitnessSign
from app.seed import VACCINE_TEMPLATES
from app.services import vaccine_deferrals as rule
from app.services.health_rounds import DEFERRAL_RULES as REEXPORTED_RULES
from app.services.health_rounds import deferral_for as reexported_deferral_for
from app.services.vaccine_deferrals import (
    ALL_LISTS,
    DEFERRAL_ORDER,
    DEFERRAL_RULES,
    HERD_TYPE_LISTS,
    BucketMoveFact,
    ClostridialAsk,
    Deferral,
    DeferralFacts,
    HoldAction,
    ListKind,
    Mark,
    Service,
    deferral_for,
    fitness_defers,
    hold_spans,
)

FMD = "FMD"
PPR = "PPR"
ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
GOAT_POX = "Goat Pox"
ANTHRAX = "Anthrax"
TT = "Tetanus (TT)"
BQ = "Black Quarter"
PRE_KIDDING = "ET + TT pre-kidding"
KINDS = tuple(ListKind)
NOT_TRIGGERED = tuple(kind for kind in KINDS if kind != ListKind.TRIGGERED)
HERD_TYPES = (ListKind.HERD, ListKind.KIDS, ListKind.BOOSTER, ListKind.OWED, ListKind.RECORD)
OTHER_TYPES = (ListKind.BATCH, ListKind.DUTY, ListKind.OUTBREAK, ListKind.TRIGGERED)
R = DeferralReason


def d(year: int, month: int, day: int) -> date:
    return date(year, month, day)


def doe(**changes: object) -> DeferralFacts:
    """An adult doe in FOUNDATION, no history."""
    base = DeferralFacts(animal_id=1, tag="DOE", sex="F", dob=d(2023, 1, 1))
    return replace(base, **changes)  # type: ignore[arg-type]


def male(**changes: object) -> DeferralFacts:
    base = DeferralFacts(
        animal_id=2,
        tag="M",
        sex="M",
        dob=d(2026, 7, 1),
        current_bucket=Bucket.MALE_KIDS.value,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def reason(
    facts: DeferralFacts,
    programme: str | None,
    day: date,
    kind: ListKind = ListKind.HERD,
    **kwargs: date | None,
) -> DeferralReason | None:
    found = deferral_for(facts, programme, day, kind, **kwargs)
    return found.reason if found is not None else None


def give(
    facts: DeferralFacts,
    programme: str | None,
    day: date,
    kind: ListKind = ListKind.HERD,
    **kwargs: date | None,
) -> date | None:
    found = deferral_for(facts, programme, day, kind, **kwargs)
    assert found is not None, (programme, day, kind)
    return found.give_from


def served(service: date, *, ekd: date | None = None, **changes: object) -> Service:
    return Service(
        service_date=service,
        ekd=ekd or service + timedelta(days=150),
        **changes,  # type: ignore[arg-type]
    )


def test_the_rule_is_re_exported_by_health_rounds() -> None:
    assert reexported_deferral_for is deferral_for
    assert REEXPORTED_RULES is DEFERRAL_RULES


def test_the_programme_names_are_the_seeded_templates() -> None:
    seeded = {name for name, *_rest in VACCINE_TEMPLATES}
    for name in (
        rule.FMD,
        rule.PPR,
        rule.GOAT_POX,
        rule.ANTHRAX,
        rule.ET,
        rule.PRE_KIDDING_ET,
        rule.TETANUS,
        rule.BLACK_QUARTER,
        rule.HS,
        rule.CCPP,
        rule.JOHNES,
        *rule.NEVER_DEFERRED_PROGRAMMES,
    ):
        assert name in seeded, name


# ---------------------------------------------------------------------------
# T-RULE-HOLD (R25, pa-01)
# ---------------------------------------------------------------------------
def held(*actions: HoldAction, **changes: object) -> DeferralFacts:
    return doe(holds=hold_spans(actions), **changes)


PLACED_27 = HoldAction(1, "PLACED", d(2027, 2, 27), suspicion_on=d(2027, 2, 25), disease="PPR")
CLEARED_10 = HoldAction(1, "CLEARED", d(2027, 3, 10))


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("programme", [FMD, PPR, ET, None])
def test_a_hold_defers_every_vaccine_on_every_list_from_the_suspicion_day(
    kind: ListKind, programme: str | None
) -> None:
    """T-RULE-HOLD (approved matrix).

    matrix: HRDS-T-RULE-HOLD
    """
    facts = held(PLACED_27, CLEARED_10)
    assert deferral_for(facts, programme, d(2027, 2, 24), kind) is None
    for day in (d(2027, 2, 25), d(2027, 3, 9)):
        found = deferral_for(facts, programme, day, kind)
        assert found is not None and found.reason == R.DISEASE_HOLD
        assert found.give_from is None
        assert dict(found.detail) == {"disease": "PPR", "since": "2027-02-25"}
    assert deferral_for(facts, programme, d(2027, 3, 10), kind) is None


def test_a_voided_suspicion_starts_the_hold_on_the_day_it_was_keyed() -> None:
    facts = held(replace(PLACED_27, suspicion_on=None), CLEARED_10)
    assert reason(facts, FMD, d(2027, 2, 26)) is None
    assert reason(facts, FMD, d(2027, 2, 27)) == R.DISEASE_HOLD


def test_a_legacy_flag_with_no_placed_row_fails_closed_today_only() -> None:
    today = d(2027, 3, 1)
    facts = doe(held_now=True, held_now_disease="PPR", today=today)
    assert reason(facts, FMD, today) == R.DISEASE_HOLD
    assert reason(facts, FMD, today - timedelta(days=3)) is None


def test_a_later_versions_clearance_clears_the_whole_run() -> None:
    facts = held(
        HoldAction(1, "PLACED", d(2027, 3, 1), disease="PPR"),
        HoldAction(2, "PLACED", d(2027, 3, 5), disease="Goat pox"),
        HoldAction(2, "CLEARED", d(2027, 3, 12)),
    )
    found = deferral_for(facts, PPR, d(2027, 3, 11), ListKind.HERD)
    assert found is not None and found.reason == R.DISEASE_HOLD
    assert found.detail["since"] == "2027-03-01"
    assert reason(facts, PPR, d(2027, 3, 12)) is None


def test_a_hold_outranks_every_other_reason() -> None:
    hold = hold_spans((PLACED_27,))
    day = d(2027, 3, 20)
    quiet = doe(holds=hold, services=(served(d(2026, 10, 10), ekd=d(2027, 3, 10)),))
    assert reason(quiet, FMD, d(2027, 3, 5)) == R.DISEASE_HOLD
    lot = male(holds=hold, qurbani_lots=frozenset({d(2027, 5, 17)}))
    assert reason(lot, FMD, day) == R.DISEASE_HOLD
    ready = male(holds=hold, market_ready_days=frozenset({day}))
    assert reason(ready, FMD, day) == R.DISEASE_HOLD
    marked = doe(holds=hold, marks=(Mark(day, frozenset({"FEVER"})),))
    assert reason(marked, FMD, day) == R.DISEASE_HOLD
    # TRIGGERED lists (herd-vaccines-02's tetanus) are touched by the hold alone.
    assert reason(quiet, TT, d(2027, 3, 5), ListKind.TRIGGERED) == R.DISEASE_HOLD


# ---------------------------------------------------------------------------
# T-RULE-QUIET and T-RULE-QUIET-BOUND (R6)
# ---------------------------------------------------------------------------
SERVICE_A = served(d(2026, 10, 10), ekd=d(2027, 3, 10))


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("programme", [FMD, PPR, ET, None])
def test_the_quiet_period_runs_from_ekd_minus_13(kind: ListKind, programme: str | None) -> None:
    """T-RULE-QUIET (approved matrix).

    matrix: HRDS-T-RULE-QUIET
    """
    facts = doe(services=(SERVICE_A,))
    if kind == ListKind.TRIGGERED:
        for day in (d(2027, 2, 25), d(2027, 3, 9), d(2027, 3, 20)):
            assert deferral_for(facts, programme, day, kind) is None
        return
    assert reason(facts, programme, d(2027, 2, 24), kind) not in (R.QUIET_PERIOD,)
    for day in (d(2027, 2, 25), d(2027, 3, 9), d(2027, 3, 10)):
        found = deferral_for(facts, programme, day, kind)
        assert found is not None and found.reason == R.QUIET_PERIOD
        assert found.give_from == d(2027, 3, 24) and found.estimated
    # Past her date with no kidding recorded: quiet through EKD + 18 and owed
    # from EKD + 19 (dated-repeats-and-young-stock-guards re-baseline, plan
    # REQ-10 and R27: it was quiet to service + 213, owed on 12 May 2027).
    late = deferral_for(facts, programme, d(2027, 3, 20), kind)
    assert late is not None and late.reason == R.QUIET_PERIOD
    assert late.give_from == d(2027, 3, 29) and late.estimated
    last = deferral_for(facts, programme, d(2027, 3, 28), kind)
    assert last is not None and last.reason == R.QUIET_PERIOD
    assert reason(facts, programme, d(2027, 3, 29), kind) != R.QUIET_PERIOD


def test_ekd_minus_14_is_a_dosing_day() -> None:
    facts = doe(services=(SERVICE_A,))
    assert reason(facts, FMD, d(2027, 2, 24)) is None
    assert reason(facts, ET, d(2027, 2, 24)) is None


def test_kidding_and_abortion_keep_her_quiet_for_13_days_after() -> None:
    kidded = doe(services=(replace(SERVICE_A, kidded_on=d(2027, 3, 8)),), kiddings=(d(2027, 3, 8),))
    assert give(kidded, FMD, d(2027, 3, 21)) == d(2027, 3, 22)
    assert reason(kidded, FMD, d(2027, 3, 22)) is None
    aborted = doe(services=(replace(SERVICE_A, lost_on=d(2027, 3, 2)),), losses=(d(2027, 3, 2),))
    assert give(aborted, FMD, d(2027, 3, 15)) == d(2027, 3, 16)
    assert reason(aborted, FMD, d(2027, 3, 16)) is None


def test_a_pending_service_is_quiet_from_service_plus_137() -> None:
    facts = doe(services=(served(d(2026, 11, 1), pending=True),))
    assert reason(facts, FMD, d(2027, 3, 18)) == R.QUIET_PERIOD
    start = d(2026, 11, 1)
    assert reason(facts, ET, start + timedelta(days=136)) is None
    assert reason(facts, ET, start + timedelta(days=137)) == R.QUIET_PERIOD


def test_an_open_pregnancy_is_quiet_until_ekd_plus_18() -> None:
    """T-RULE-QUIET-BOUND (approved matrix).

    dated-repeats-and-young-stock-guards re-baseline (plan REQ-10, design G;
    owner research follow-up R27): an open service with no kidding or loss
    recorded was quiet to service + 213 (breeding-05's 200-day recording cap
    plus 13), about 45 days past any planned kidding. It is now quiet through
    EKD + 18 (her latest planned kidding, EKD + 5 from GOAT_PROFILE's
    145-155-day window, plus 13) and owed from EKD + 19. Her live vaccines
    keep the possible-pregnancy rule to service + 213, and a doe still in the
    kidding pen stays quiet there.

    matrix: HRDS-T-RULE-QUIET-BOUND
    """
    start = d(2026, 6, 1)
    ekd = start + timedelta(days=150)
    facts = doe(services=(served(start),))
    assert reason(facts, ET, ekd + timedelta(days=18)) == R.QUIET_PERIOD
    assert give(facts, ET, ekd + timedelta(days=1)) == ekd + timedelta(days=19)
    assert give(facts, ET, ekd) == ekd + timedelta(days=14)
    assert reason(facts, ET, ekd + timedelta(days=19)) is None
    assert reason(facts, FMD, ekd + timedelta(days=19)) is None
    # Goat pox (a live vaccine) still waits while she may be in kid.
    assert reason(facts, GOAT_POX, ekd + timedelta(days=19)) == (R.LIVE_VACCINE_POSSIBLE_PREGNANCY)
    assert reason(facts, GOAT_POX, start + timedelta(days=214)) is None
    # Overdue and still in the kidding pen, not kidded there: quiet.
    in_pen = doe(
        services=(served(start),),
        current_bucket=Bucket.DELIVERY.value,
        bucket_moves=(BucketMoveFact(ekd - timedelta(days=10), "PREGNANCY_LATE", "DELIVERY"),),
    )
    found = deferral_for(in_pen, ET, ekd + timedelta(days=30), ListKind.HERD)
    assert found is not None and found.reason == R.QUIET_PERIOD
    assert dict(found.detail).get("variant") == "kidding_pen"
    estimated = doe(services=(served(start, estimated=True),))
    found = deferral_for(estimated, ET, start + timedelta(days=137), ListKind.HERD)
    assert found is not None and found.reason == R.QUIET_PERIOD and found.estimated


def test_the_kidding_pen_is_quiet_only_for_a_doe_that_has_not_kidded_there() -> None:
    day = d(2027, 3, 1)
    in_pen = doe(
        dob=d(2026, 7, 1),
        current_bucket=Bucket.DELIVERY.value,
        created_on=d(2027, 2, 1),
    )
    found = deferral_for(in_pen, FMD, day, ListKind.HERD)
    assert found is not None and found.reason == R.QUIET_PERIOD and found.give_from is None
    near = doe(
        current_bucket=Bucket.DELIVERY.value,
        services=(
            served(day + timedelta(days=14) - timedelta(days=150), ekd=day + timedelta(days=14)),
        ),
    )
    assert reason(near, ET, day) is None
    kidded = doe(
        current_bucket=Bucket.DELIVERY.value,
        bucket_moves=(BucketMoveFact(d(2027, 1, 20), Bucket.PREGNANCY_LATE.value, "DELIVERY"),),
        kiddings=(day - timedelta(days=15),),
    )
    assert reason(kidded, ET, day) is None
    doeling = doe(dob=d(2026, 10, 1), current_bucket=Bucket.DELIVERY.value)
    assert reason(doeling, ET, day) is None
    assert reason(male(current_bucket=Bucket.DELIVERY.value), ET, day) is None


# ---------------------------------------------------------------------------
# T-RULE-EARLY (R5)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("programme", [FMD, ET, HS])
def test_early_pregnancy_defers_herd_type_lists_to_day_42(programme: str) -> None:
    """T-RULE-EARLY (approved matrix).

    matrix: HRDS-T-RULE-EARLY
    """
    facts = doe(services=(served(d(2027, 1, 30), pending=True),))
    for day in (d(2027, 3, 1), d(2027, 3, 12)):
        for kind in HERD_TYPES:
            found = deferral_for(facts, programme, day, kind)
            assert found is not None and found.reason == R.EARLY_PREGNANCY, kind
            assert found.give_from == d(2027, 3, 13)
        for kind in OTHER_TYPES:
            assert deferral_for(facts, programme, day, kind) is None, kind
    assert reason(facts, programme, d(2027, 3, 13)) is None
    later = doe(services=(served(d(2027, 2, 20), pending=True),))
    assert give(later, programme, d(2027, 3, 1)) == d(2027, 4, 3)


def test_an_unnamed_vaccine_in_early_pregnancy_is_judged_as_goat_pox_would_be() -> None:
    facts = doe(services=(served(d(2027, 1, 30), pending=True),))
    assert reason(facts, None, d(2027, 3, 1)) == R.LIVE_VACCINE_POSSIBLE_PREGNANCY


def test_failed_aborted_and_future_services_never_defer_as_early() -> None:
    day = d(2027, 3, 1)
    failed = doe(services=(served(d(2027, 2, 1), failed_on=d(2027, 2, 25)),))
    aborted = doe(
        services=(served(d(2027, 1, 20), lost_on=d(2027, 2, 10)),), losses=(d(2027, 2, 10),)
    )
    future = doe(services=(served(d(2027, 3, 2), pending=True),))
    for facts in (failed, aborted, future):
        assert reason(facts, FMD, day) is None
    # A scan dated after the day judged is not yet known that day.
    unknown_yet = doe(services=(served(d(2027, 2, 1), failed_on=d(2027, 3, 20)),))
    assert reason(unknown_yet, FMD, day) == R.EARLY_PREGNANCY


# ---------------------------------------------------------------------------
# T-RULE-PPR (R3, R4)
# ---------------------------------------------------------------------------
def gestation(day: date, days: int) -> Service:
    return served(day - timedelta(days=days))


def test_ppr_is_never_given_from_gestation_day_90() -> None:
    """T-RULE-PPR (approved matrix).

    matrix: HRDS-T-RULE-PPR
    """
    day = d(2027, 3, 1)
    at_89 = doe(services=(gestation(day, 89),))
    assert reason(at_89, PPR, day, ListKind.HERD) is None
    assert reason(at_89, PPR, day, ListKind.BATCH) is None
    at_90 = doe(services=(gestation(day, 90),))
    for kind in NOT_TRIGGERED:
        found = deferral_for(at_90, PPR, day, kind)
        assert found is not None and found.reason == R.PPR_LATE_PREGNANCY, kind
        assert found.estimated
    assert deferral_for(at_90, PPR, day, ListKind.TRIGGERED) is None


def test_ppr_history_decides_a_possibly_pregnant_doe() -> None:
    day = d(2027, 3, 1)
    breeding = doe(current_bucket=Bucket.BREEDING.value)
    adult = replace(breeding, adult_ppr_dose_days=(d(2025, 6, 1),))
    for kind in NOT_TRIGGERED:
        assert reason(adult, PPR, day, kind) == R.PPR_POSSIBLE_PREGNANCY
    # A dose under 6 months is no adult dose: the loader leaves it out.
    for herd_kind in HERD_TYPES:
        assert reason(breeding, PPR, day, herd_kind) == R.PPR_PREGNANCY_DAY_UNKNOWN
    for other in (ListKind.BATCH, ListKind.OUTBREAK, ListKind.DUTY):
        assert reason(breeding, PPR, day, other) is None
    # An adult dose dated after the day judged does not count.
    later = replace(breeding, adult_ppr_dose_days=(d(2027, 3, 2),))
    assert reason(later, PPR, day) == R.PPR_PREGNANCY_DAY_UNKNOWN


def test_a_never_vaccinated_doe_gets_ppr_on_days_42_to_89() -> None:
    day = d(2027, 3, 1)
    at_30 = doe(services=(gestation(day, 30),))
    for kind in HERD_TYPES:
        assert reason(at_30, PPR, day, kind) == R.EARLY_PREGNANCY
    assert reason(at_30, PPR, day, ListKind.BATCH) is None
    at_50 = doe(services=(gestation(day, 50),))
    assert reason(at_50, PPR, day) is None
    with_dose = replace(at_50, adult_ppr_dose_days=(d(2024, 1, 1),))
    assert reason(with_dose, PPR, day) == R.PPR_POSSIBLE_PREGNANCY


def test_a_bought_does_card_dose_counts_and_a_purchase_only_doe_waits_on_herd_lists() -> None:
    day = d(2027, 3, 1)
    bought = doe(purchase_on=d(2027, 1, 10), dob=None)
    assert reason(replace(bought, adult_ppr_dose_days=(d(2026, 11, 1),)), PPR, day) == (
        R.PPR_POSSIBLE_PREGNANCY
    )
    assert reason(bought, PPR, day, ListKind.OWED) == R.PPR_PREGNANCY_DAY_UNKNOWN
    assert reason(bought, PPR, day, ListKind.BATCH) is None


# ---------------------------------------------------------------------------
# T-RULE-POSSIBLE (R2, R13)
# ---------------------------------------------------------------------------
LIVE = (GOAT_POX, ANTHRAX, None)


@pytest.mark.parametrize("programme", LIVE)
def test_possible_pregnancy_by_pen_service_and_purchase(programme: str | None) -> None:
    """T-RULE-POSSIBLE (approved matrix).

    matrix: HRDS-T-RULE-POSSIBLE
    """
    day = d(2027, 3, 1)
    eight_months = d(2026, 7, 1)
    yes = [
        doe(dob=eight_months, current_bucket=Bucket.BREEDING.value),
        doe(dob=eight_months, current_bucket=Bucket.PREGNANCY_EARLY.value),
        doe(dob=eight_months, current_bucket=Bucket.PREGNANCY_LATE.value),
        doe(
            dob=eight_months,
            current_bucket=Bucket.RESTING.value,
            services=(served(d(2027, 2, 1), pending=True),),
        ),
        doe(dob=None, current_bucket=Bucket.BREEDING.value),
    ]
    no = [
        doe(dob=eight_months, current_bucket=Bucket.FOUNDATION.value),
        doe(dob=eight_months, current_bucket=Bucket.RESTING.value),
        doe(
            dob=eight_months,
            current_bucket=Bucket.RESTING.value,
            services=(served(d(2026, 12, 1), failed_on=d(2027, 1, 5)),),
            failed_scans=(d(2027, 1, 5),),
        ),
        doe(dob=d(2026, 10, 1), current_bucket=Bucket.BREEDING.value),
        male(current_bucket=Bucket.BREEDING.value),
    ]
    for kind in NOT_TRIGGERED:
        for facts in yes:
            assert reason(facts, programme, day, kind) == R.LIVE_VACCINE_POSSIBLE_PREGNANCY, (
                facts,
                kind,
            )
        for facts in no:
            assert reason(facts, programme, day, kind) is None, (facts, kind)
        assert reason(yes[0], programme, day, ListKind.TRIGGERED) is None


@pytest.mark.parametrize("programme", LIVE)
def test_a_bought_female_may_be_in_kid_for_213_days_until_an_open_scan(
    programme: str | None,
) -> None:
    bought = d(2027, 1, 1)
    facts = doe(dob=d(2025, 1, 1), purchase_on=bought)
    found = deferral_for(facts, programme, bought + timedelta(days=213), ListKind.HERD)
    assert found is not None and found.reason == R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    assert found.give_from == bought + timedelta(days=214) and found.estimated
    assert reason(facts, programme, bought + timedelta(days=214)) is None
    early_scan = replace(facts, failed_scans=(bought + timedelta(days=28),))
    assert reason(early_scan, programme, bought + timedelta(days=60)) == (
        R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    )
    open_scan = replace(facts, failed_scans=(bought + timedelta(days=29),))
    assert reason(open_scan, programme, bought + timedelta(days=60)) is None
    kidded = replace(facts, kiddings=(bought + timedelta(days=40),))
    assert reason(kidded, programme, bought + timedelta(days=55)) is None
    # quarantine-v2 round A, repair 1 re-baseline (S6, design 4 (f)): a doe
    # bought at 3 months or older may be in kid; one bought a day short of 3
    # months never is (the line was 6 months).
    young = doe(dob=d(2026, 10, 2), purchase_on=bought)
    assert reason(young, programme, d(2027, 5, 15)) is None
    of_age = doe(dob=d(2026, 10, 1), purchase_on=bought)
    assert reason(of_age, programme, d(2027, 5, 15)) == R.LIVE_VACCINE_POSSIBLE_PREGNANCY


@pytest.mark.parametrize("programme", LIVE)
def test_the_pen_is_read_on_the_day_judged(programme: str | None) -> None:
    today = d(2027, 3, 1)
    moved = doe(
        dob=d(2025, 1, 1),
        current_bucket=Bucket.BREEDING.value,
        bucket_moves=(BucketMoveFact(today, Bucket.FOUNDATION.value, Bucket.BREEDING.value),),
        today=today,
    )
    assert reason(moved, programme, today - timedelta(days=7)) is None
    assert reason(moved, programme, today) == R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    # Gestation day 50: past the early weeks, short of day 90.
    estimated = doe(services=(served(d(2027, 1, 10), estimated=True),))
    found = deferral_for(estimated, programme, today, ListKind.HERD)
    assert found is not None and found.reason == R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    assert found.estimated


# ---------------------------------------------------------------------------
# T-RULE-SPACING (R7)
# ---------------------------------------------------------------------------
SEP_1 = d(2027, 9, 1)


def spaced(**changes: object) -> DeferralFacts:
    return male(**{"dob": d(2026, 1, 1), "today": SEP_1, **changes})


def spacing_give(facts: DeferralFacts, kind: ListKind = ListKind.HERD) -> date | None:
    found = deferral_for(facts, FMD, SEP_1, kind)
    if found is None:
        return None
    assert found.reason == R.FMD_CLOSTRIDIAL_SPACING
    assert found.give_from is not None and found.give_from > SEP_1
    return found.give_from


@pytest.mark.parametrize("kind", [ListKind.HERD, ListKind.BATCH, ListKind.OWED, ListKind.RECORD])
def test_fmd_waits_7_days_after_a_clostridial_dose(kind: ListKind) -> None:
    """T-RULE-SPACING (approved matrix).

    matrix: HRDS-T-RULE-SPACING
    """
    assert spacing_give(spaced(clostridial_dose_days=(d(2027, 8, 26),)), kind) == d(2027, 9, 2)
    assert spacing_give(spaced(clostridial_dose_days=(d(2027, 8, 25),)), kind) is None
    assert spacing_give(spaced(clostridial_dose_days=(d(2027, 8, 28),)), kind) == d(2027, 9, 4)
    assert spacing_give(spaced(clostridial_dose_days=(d(2027, 8, 30),)), kind) == d(2027, 9, 6)
    assert spacing_give(spaced(clostridial_dose_days=(d(2027, 8, 31),)), kind) == d(2027, 9, 7)
    # Recorded 24 Aug, dosed 29 Aug: the dose day counts.
    assert spacing_give(spaced(clostridial_dose_days=(d(2027, 8, 29),)), kind) == d(2027, 9, 5)


def test_a_later_dose_is_ignored_for_an_earlier_record() -> None:
    facts = spaced(clostridial_dose_days=(d(2027, 9, 7),), today=d(2027, 9, 8))
    assert deferral_for(facts, FMD, SEP_1, ListKind.RECORD) is None


@pytest.mark.parametrize("kind", [ListKind.HERD, ListKind.BATCH, ListKind.OWED, ListKind.RECORD])
def test_fmd_waits_for_a_listed_clostridial_dose_on_the_farms_today(kind: ListKind) -> None:
    def ask(due: date, ask_kind: str = "duty") -> DeferralFacts:
        return spaced(clostridial_asks=(ClostridialAsk(due, ask_kind, 7, "pre_kidding_vaccine"),))

    assert spacing_give(ask(d(2027, 9, 7)), kind) == d(2027, 9, 14)
    assert spacing_give(ask(d(2027, 9, 8)), kind) is None
    for overdue in (d(2027, 8, 18), d(2027, 8, 17), d(2027, 7, 1)):
        assert spacing_give(ask(overdue), kind) == d(2027, 9, 8)
    assert spacing_give(ask(d(2027, 8, 1), "round"), kind) == d(2027, 9, 8)
    assert spacing_give(ask(d(2027, 6, 1), "round"), kind) is None
    assert spacing_give(ask(SEP_1, "own"), kind) == d(2027, 9, 8)
    found = deferral_for(ask(d(2027, 9, 7)), FMD, SEP_1, kind)
    assert found is not None and found.estimated and found.detail["variant"] == "listed"
    # A record dated 1 September entered on 5 September reads no ask.
    late = replace(ask(d(2027, 9, 7)), today=d(2027, 9, 5))
    assert deferral_for(late, FMD, SEP_1, kind) is None


def test_spacing_never_touches_a_goats_own_duty_a_triggered_list_or_a_clostridial_dose() -> None:
    facts = spaced(
        clostridial_dose_days=(d(2027, 8, 30),),
        clostridial_asks=(ClostridialAsk(SEP_1, "duty"),),
    )
    assert deferral_for(facts, FMD, SEP_1, ListKind.DUTY) is None
    assert deferral_for(facts, FMD, SEP_1, ListKind.TRIGGERED) is None
    for programme in (ET, TT, BQ, PRE_KIDDING):
        assert deferral_for(facts, programme, SEP_1, ListKind.HERD) is None


# ---------------------------------------------------------------------------
# T-RULE-MARKET (R10)
# ---------------------------------------------------------------------------
def ready(*days: date, **changes: object) -> DeferralFacts:
    return male(market_ready_days=frozenset(days), **changes)


@pytest.mark.parametrize("kind", [ListKind.HERD, ListKind.KIDS, ListKind.BOOSTER])
def test_a_market_ready_male_gets_his_fmd_60_days_after_the_round(kind: ListKind) -> None:
    """T-RULE-MARKET (approved matrix).

    matrix: HRDS-T-RULE-MARKET
    """
    # repair 1: the backfilled day is 2 Apr 2027, a day this male (born 1 Jul
    # 2026) is market-ready on (every fact set consistent); the values stay.
    mar_1, may_5, apr_2 = d(2027, 3, 1), d(2027, 5, 5), d(2027, 4, 2)
    facts = ready(mar_1, may_5, apr_2)
    assert give(facts, FMD, mar_1, kind, round_due=mar_1) == d(2027, 4, 30)
    assert give(facts, FMD, may_5, kind, round_due=mar_1) == d(2027, 7, 4)
    assert give(facts, FMD, apr_2, kind, round_due=d(2027, 3, 31)) == d(2027, 6, 1)
    assert reason(facts, FMD, mar_1, kind, round_due=mar_1) == R.MARKET_READY_FMD


def test_on_an_owed_list_he_waits_only_until_60_days_after_he_became_ready() -> None:
    """With no chain hold, an owed list holds him until 60 days after his
    first market-ready day of his current stay.

    repair 1: R10 as revised (CAL-BAKRID E): the chain's first hold binds
    every market list until its give_from (T-RULE-MARKET-CHAIN), so the
    pinned 'a chain hold doses him now' case is gone.

    matrix: HRDS-T-RULE-MARKET, HRDS-O-MARKET-OWED-SINCE
    """
    mar_15, may_9 = d(2027, 3, 15), d(2027, 5, 9)
    facts = ready(mar_15, may_9, market_ready_since=d(2027, 3, 10))
    found = deferral_for(facts, FMD, mar_15, ListKind.OWED)
    assert found is not None and found.give_from == may_9
    assert dict(found.detail) == {"variant": "since", "since": "2027-03-10"}
    assert deferral_for(facts, FMD, may_9, ListKind.OWED) is None


def test_the_festival_lot_and_other_lists_are_not_market_ready_lists() -> None:
    mar_1 = d(2027, 3, 1)
    lot = ready(mar_1, qurbani_lots=frozenset({d(2027, 5, 17)}))
    assert deferral_for(lot, FMD, mar_1, ListKind.HERD) is None
    catch_up = d(2027, 5, 24)
    lot_since_january = ready(
        catch_up,
        qurbani_lots=frozenset({d(2027, 5, 17)}),
        market_ready_since=d(2027, 1, 10),
    )
    assert deferral_for(lot_since_january, FMD, catch_up, ListKind.OWED) is None
    facts = ready(mar_1)
    for kind in (ListKind.BATCH, ListKind.RECORD, ListKind.DUTY):
        assert deferral_for(facts, FMD, mar_1, kind) is None
    assert deferral_for(facts, PPR, mar_1, ListKind.HERD) is None
    assert (
        deferral_for(doe(market_ready_days=frozenset({mar_1})), PPR, mar_1, ListKind.HERD) is None
    )
    # The dashboard rule decides the days: a male it does not count is dosed.
    assert deferral_for(male(), FMD, mar_1, ListKind.HERD) is None


# ---------------------------------------------------------------------------
# T-RULE-BAKRID (R11)
# ---------------------------------------------------------------------------
def test_the_qurbani_lot_is_held_from_bakrid_minus_60_and_minus_28_to_the_catch_up() -> None:
    """T-RULE-BAKRID (approved matrix).

    matrix: HRDS-T-RULE-BAKRID
    """
    lot = male(dob=d(2026, 1, 1), qurbani_lots=frozenset({d(2027, 5, 17)}))
    catch_up = d(2027, 5, 24)
    for kind in NOT_TRIGGERED:
        assert reason(lot, FMD, d(2027, 3, 17), kind) is None
        for day in (d(2027, 3, 18), d(2027, 5, 23)):
            found = deferral_for(lot, FMD, day, kind)
            assert found is not None and found.reason == R.BAKRID_FMD
            assert found.give_from == catch_up
        assert reason(lot, FMD, catch_up, kind) is None
        assert reason(lot, ET, d(2027, 4, 18), kind) is None
        found = deferral_for(lot, ET, d(2027, 4, 19), kind)
        assert found is not None and found.reason == R.BAKRID_VACCINE
        assert found.give_from == catch_up
        assert reason(lot, None, d(2027, 3, 17), kind) is None
        assert reason(lot, None, d(2027, 3, 18), kind) == R.BAKRID_FMD
        assert reason(lot, TT, d(2027, 4, 19), ListKind.TRIGGERED) is None
    assert reason(male(dob=d(2026, 1, 1)), FMD, d(2027, 3, 18)) is None


# ---------------------------------------------------------------------------
# T-RULE-FITNESS (R8)
# ---------------------------------------------------------------------------
SIGNS = tuple(sign.value for sign in FitnessSign)


@pytest.mark.parametrize("sign", SIGNS)
def test_a_killed_vaccine_waits_only_for_a_fever_or_a_sick_goat(sign: str) -> None:
    """T-RULE-FITNESS (approved matrix).

    matrix: HRDS-T-RULE-FITNESS
    """
    signs = frozenset({sign})
    for programme in (PPR, GOAT_POX, ANTHRAX, None, "Some unknown vaccine"):
        assert fitness_defers(programme, signs)
    for programme in (FMD, ET, PRE_KIDDING, TT, HS, "CCPP", BQ, "Johne's Disease"):
        assert fitness_defers(programme, signs) == (sign in ("FEVER", "ILL")), programme


def test_a_herd_mark_defers_for_14_days() -> None:
    facts = doe(marks=(Mark(d(2027, 1, 1), frozenset({"FAMACHA_4_5"})),))
    assert give(facts, PPR, d(2027, 1, 14)) == d(2027, 1, 15)
    assert reason(facts, PPR, d(2027, 1, 15)) is None
    assert reason(facts, FMD, d(2027, 1, 14)) is None


def test_a_batch_fever_mark_defers_for_7_days_and_other_signs_for_14() -> None:
    day_11 = d(2027, 3, 11)
    fever = doe(marks=(Mark(day_11, frozenset({"FEVER"})),))
    for programme in (PPR, FMD):
        assert give(fever, programme, d(2027, 3, 17), ListKind.BATCH) == d(2027, 3, 18)
        assert reason(fever, programme, d(2027, 3, 18), ListKind.BATCH) is None
    famacha = doe(marks=(Mark(day_11, frozenset({"FAMACHA_4_5"})),))
    assert give(famacha, PPR, d(2027, 3, 24), ListKind.BATCH) == d(2027, 3, 25)
    assert reason(famacha, PPR, d(2027, 3, 25), ListKind.BATCH) is None
    both = doe(marks=(Mark(day_11, frozenset({"FEVER", "FAMACHA_4_5"})),))
    assert give(both, PPR, d(2027, 3, 17), ListKind.BATCH) == d(2027, 3, 25)
    assert give(both, FMD, d(2027, 3, 17), ListKind.BATCH) == d(2027, 3, 18)
    # The same fever mark on a herd list lasts 14 days.
    assert give(fever, FMD, d(2027, 3, 17), ListKind.HERD) == d(2027, 3, 25)


def test_a_mark_dated_after_the_day_judged_is_ignored_and_triggered_lists_are_untouched() -> None:
    facts = doe(marks=(Mark(d(2027, 1, 10), frozenset({"FEVER"})),))
    assert reason(facts, PPR, d(2027, 1, 9)) is None
    assert reason(facts, TT, d(2027, 1, 10), ListKind.TRIGGERED) is None


# ---------------------------------------------------------------------------
# T-RULE-NONE (R1, MC5): an unnamed vaccine is judged as any vaccine could be
# ---------------------------------------------------------------------------
def test_an_unnamed_vaccine_meets_every_rule_but_market_ready() -> None:
    """T-RULE-NONE (approved matrix).

    matrix: HRDS-T-RULE-NONE
    """
    day = d(2027, 3, 18)
    lot = male(dob=d(2026, 1, 1), qurbani_lots=frozenset({d(2027, 5, 17)}))
    assert reason(lot, None, day, ListKind.RECORD) == R.BAKRID_FMD
    et_3_days = male(dob=d(2026, 1, 1), clostridial_dose_days=(day - timedelta(days=3),))
    assert reason(et_3_days, None, day, ListKind.RECORD) == R.FMD_CLOSTRIDIAL_SPACING
    breeding = doe(dob=d(2026, 7, 1), current_bucket=Bucket.BREEDING.value)
    assert reason(breeding, None, day, ListKind.RECORD) == R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    at_95 = doe(services=(gestation(day, 95),))
    assert reason(at_95, None, day, ListKind.RECORD) == R.PPR_LATE_PREGNANCY
    famacha = doe(marks=(Mark(day, frozenset({"FAMACHA_4_5"})),))
    assert reason(famacha, None, day, ListKind.RECORD) == R.FITNESS
    quiet = doe(services=(served(day - timedelta(days=140)),))
    assert reason(quiet, None, day, ListKind.RECORD) == R.QUIET_PERIOD
    hold = doe(holds=hold_spans((HoldAction(1, "PLACED", day, disease="PPR"),)))
    assert reason(hold, None, day, ListKind.RECORD) == R.DISEASE_HOLD
    market = male(market_ready_days=frozenset({day}))
    for kind in KINDS:
        assert reason(market, None, day, kind) is None


def test_drenches_and_treatments_are_never_deferred() -> None:
    day = d(2027, 3, 18)
    facts = doe(
        holds=hold_spans((HoldAction(1, "PLACED", day, disease="PPR"),)),
        services=(served(day - timedelta(days=140)),),
        marks=(Mark(day, frozenset({"FEVER"})),),
    )
    for kind in KINDS:
        assert deferral_for(facts, "Deworming", day, kind) is None
        assert deferral_for(facts, "Anti-coccidial drench", day, kind) is None


# ---------------------------------------------------------------------------
# T-RULE-ORDER and T-RULE-LISTS
# ---------------------------------------------------------------------------
def test_the_precedence() -> None:
    """T-RULE-ORDER (approved matrix).

    matrix: HRDS-T-RULE-ORDER
    """
    hold = hold_spans((HoldAction(1, "PLACED", d(2027, 3, 1), disease="PPR"),))
    quiet = doe(services=(served(d(2026, 10, 10), ekd=d(2027, 3, 10)),))
    assert reason(replace(quiet, holds=hold), FMD, d(2027, 3, 5)) == R.DISEASE_HOLD
    at_140 = doe(services=(served(d(2027, 3, 1) - timedelta(days=140)),))
    assert reason(at_140, PPR, d(2027, 3, 1)) == R.QUIET_PERIOD
    lot = male(
        dob=d(2026, 1, 1),
        qurbani_lots=frozenset({d(2027, 5, 17)}),
        market_ready_days=frozenset({d(2027, 3, 20)}),
    )
    assert reason(lot, FMD, d(2027, 3, 20)) == R.BAKRID_FMD
    day = d(2027, 6, 1)
    busy = male(
        market_ready_days=frozenset({day}),
        clostridial_dose_days=(day - timedelta(days=3),),
        marks=(Mark(day, frozenset({"FEVER"})),),
    )
    found = deferral_for(busy, FMD, day, ListKind.HERD, round_due=day)
    assert found is not None and found.reason == R.MARKET_READY_FMD
    assert found.give_from == day + timedelta(days=60)
    served_10 = doe(
        current_bucket=Bucket.BREEDING.value, services=(served(day - timedelta(days=10)),)
    )
    assert reason(served_10, GOAT_POX, day) == R.LIVE_VACCINE_POSSIBLE_PREGNANCY
    # quarantine-v2 round A, repair 1 re-baseline (S6): the two quarantine
    # reasons were appended to the enum (the database CHECKs widen) but
    # judge before FITNESS, so the rules follow DEFERRAL_ORDER and the enum
    # only as a set.
    assert [deferral.reason for deferral in DEFERRAL_RULES] == list(DEFERRAL_ORDER)
    assert set(DEFERRAL_ORDER) == set(DeferralReason)
    assert list(DEFERRAL_ORDER).index(R.QUARANTINE_DRENCH_SPACING) == (
        list(DEFERRAL_ORDER).index(R.FMD_CLOSTRIDIAL_SPACING) + 1
    )
    assert list(DEFERRAL_ORDER).index(R.RELEASED_TODAY) + 1 == list(DEFERRAL_ORDER).index(R.FITNESS)
    assert DEFERRAL_RULES[0].reason == R.DISEASE_HOLD


def test_each_rules_vaccines_and_lists() -> None:
    """T-RULE-LISTS (approved matrix).

    matrix: HRDS-T-RULE-LISTS
    """
    by_reason = {deferral.reason: deferral for deferral in DEFERRAL_RULES}
    not_triggered = ALL_LISTS - {ListKind.TRIGGERED}
    expected: dict[
        DeferralReason, tuple[frozenset[ListKind], list[str | None], list[str | None]]
    ] = {
        R.DISEASE_HOLD: (ALL_LISTS, [FMD, PPR, ET, GOAT_POX, None], []),
        R.QUIET_PERIOD: (not_triggered, [FMD, PPR, ET, None], []),
        R.FITNESS: (not_triggered, [FMD, PPR, ET, None], []),
        R.BAKRID_FMD: (not_triggered, [FMD, None], [PPR, ET]),
        R.BAKRID_VACCINE: (not_triggered, [PPR, ET, GOAT_POX], [FMD, None]),
        R.MARKET_READY_FMD: (
            frozenset({ListKind.HERD, ListKind.KIDS, ListKind.BOOSTER, ListKind.OWED}),
            [FMD],
            [None, PPR],
        ),
        R.PPR_LATE_PREGNANCY: (not_triggered, [PPR, None], [FMD, GOAT_POX]),
        R.PPR_POSSIBLE_PREGNANCY: (not_triggered, [PPR, None], [FMD, GOAT_POX]),
        R.LIVE_VACCINE_POSSIBLE_PREGNANCY: (not_triggered, [GOAT_POX, ANTHRAX, None], [PPR, FMD]),
        R.PPR_PREGNANCY_DAY_UNKNOWN: (HERD_TYPE_LISTS, [PPR, None], [FMD, GOAT_POX]),
        R.EARLY_PREGNANCY: (HERD_TYPE_LISTS, [FMD, PPR, ET, None], []),
        # dated-repeats-and-young-stock-guards repair 1 (R37): the spacing
        # also judges a Bakrid sale male's clostridial dose in the week before
        # his 60 days without FMD (FMD first).
        R.FMD_CLOSTRIDIAL_SPACING: (
            ALL_LISTS - {ListKind.DUTY, ListKind.TRIGGERED},
            [FMD, None, ET, PRE_KIDDING, TT, BQ],
            [PPR, GOAT_POX, ANTHRAX],
        ),
        # dated-repeats-and-young-stock-guards (register Q6, Q17; repair 1,
        # R39): a juvenile-primed goat's second PPR, Goat Pox or unnamed dose
        # waits out June to September on every herd-type list.
        R.JUVENILE_SECOND_DOSE_SEASON: (
            HERD_TYPE_LISTS,
            [PPR, GOAT_POX, None],
            [FMD, ET],
        ),
        # quarantine-v2 round A, repair 1 re-baseline (S6): the drench spacing
        # of a goat in batch quarantine (the vaccines a drench week holds) and
        # the release day (every vaccine), on every list but a triggered one.
        R.QUARANTINE_DRENCH_SPACING: (
            not_triggered,
            [PPR, GOAT_POX, FMD, "Haemorrhagic Septicaemia (HS)", "CCPP", None],
            [ET, TT, PRE_KIDDING],
        ),
        R.RELEASED_TODAY: (not_triggered, [FMD, PPR, ET, GOAT_POX, None], []),
    }
    assert set(expected) == set(by_reason)
    for deferral_reason, (lists, applies, skips) in expected.items():
        row = by_reason[deferral_reason]
        assert row.lists == lists, deferral_reason
        for programme in applies:
            assert row.vaccines.applies(programme), (deferral_reason, programme)
        for programme in skips:
            assert not row.vaccines.applies(programme), (deferral_reason, programme)
        assert row.docs_vaccines and row.docs_lists and row.docs_owed_from


# ---------------------------------------------------------------------------
# T-RULE-GIVE-FROM (R23)
# ---------------------------------------------------------------------------
def test_give_from_always_falls_after_the_day_judged(caplog: pytest.LogCaptureFixture) -> None:
    """T-RULE-GIVE-FROM (approved matrix).

    matrix: HRDS-T-RULE-GIVE-FROM, HRDS-T-RULE-GIVE-FROM-CHAIN
    """
    caplog.set_level(logging.WARNING, logger="goatfarm.vaccine_deferrals")
    start = d(2027, 1, 1)
    facts_list = [
        doe(services=(served(d(2026, 9, 1)),)),
        doe(services=(served(d(2026, 9, 1), pending=True),)),
        doe(services=(served(d(2026, 12, 20)),), current_bucket=Bucket.BREEDING.value),
        doe(kiddings=(d(2027, 1, 20),), losses=(d(2027, 2, 20),)),
        doe(purchase_on=d(2026, 12, 1), dob=None),
        doe(marks=(Mark(d(2027, 1, 10), frozenset({"FEVER"})),)),
        doe(marks=(Mark(d(2027, 2, 10), frozenset({"FAMACHA_4_5"})),)),
        male(
            clostridial_dose_days=(d(2027, 1, 25),),
            clostridial_asks=(
                ClostridialAsk(d(2026, 12, 12), "duty"),
                ClostridialAsk(d(2026, 11, 3), "duty"),
                ClostridialAsk(d(2027, 1, 1), "round"),
            ),
        ),
        male(
            market_ready_days=frozenset(start + timedelta(days=n) for n in range(150)),
            market_ready_since=d(2027, 1, 20),
        ),
        male(dob=d(2026, 1, 1), qurbani_lots=frozenset({d(2027, 5, 17)})),
        # repair 1 (T-RULE-GIVE-FROM-CHAIN): a chain-held male in the sale
        # stream for 150 days, held from start + 70, and a long-withdrawal one.
        male(
            market_ready_days=frozenset(start + timedelta(days=n) for n in range(150)),
            market_ready_since=d(2027, 1, 20),
            market_holds=((start + timedelta(days=10), start + timedelta(days=70)),),
        ),
        male(
            market_ready_days=frozenset(start + timedelta(days=n) for n in range(150)),
            market_ready_since=d(2027, 1, 20),
            withdrawals=((start, start + timedelta(days=200)),),
        ),
    ]
    programmes = [FMD, PPR, ET, GOAT_POX, ANTHRAX, TT, None]
    for offset in range(0, 240, 3):
        day = start + timedelta(days=offset)
        for facts in facts_list:
            facts = replace(facts, today=day)
            for kind in KINDS:
                for programme in programmes:
                    for round_due in (None, day - timedelta(days=60), day - timedelta(days=2)):
                        found = deferral_for(facts, programme, day, kind, round_due=round_due)
                        if found is not None and found.give_from is not None:
                            assert found.give_from > day, (facts, programme, day, kind)
    assert not [record for record in caplog.records if "raised" in record.getMessage()]


# ---------------------------------------------------------------------------
# Repair 1 (R10 as revised, RI3): one dated hold per FMD chain on every
# market list, the register's four conditions, the sale stream
# ---------------------------------------------------------------------------
MARKET_LISTS = (ListKind.OWED, ListKind.HERD, ListKind.KIDS, ListKind.BOOSTER)
NOT_MARKET_LISTS = (ListKind.BATCH, ListKind.RECORD, ListKind.DUTY)
CHAIN_DAYS = (
    d(2027, 2, 15),
    d(2027, 3, 2),
    d(2027, 3, 15),
    d(2027, 4, 15),
    d(2027, 4, 29),
    d(2027, 4, 30),
    d(2027, 5, 1),
    d(2027, 5, 20),
)


def chain_male(**changes: object) -> DeferralFacts:
    """A male in his current MALE_KIDS stay since 1 Dec 2026 (moved in that
    day at 20 months, born 1 Apr 2025, so 25 months on 17 May 2027: outside
    the 2027 Qurbani lot), 24 kg or more throughout: his sale-stream and
    market-ready days are CHAIN_DAYS and his first market-ready day of the
    stay is 1 Dec 2026 (every fact consistent)."""
    base = DeferralFacts(
        animal_id=3,
        tag="CHAIN",
        sex="M",
        dob=d(2025, 4, 1),
        current_bucket=Bucket.MALE_KIDS.value,
        bucket_moves=(
            BucketMoveFact(d(2026, 12, 1), Bucket.FOUNDATION.value, Bucket.MALE_KIDS.value),
        ),
        market_ready_days=frozenset(CHAIN_DAYS),
        market_ready_since=d(2026, 12, 1),
        market_holds=((d(2027, 3, 1), d(2027, 4, 30)),),
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def judge(facts: DeferralFacts, day: date, kind: ListKind) -> Deferral | None:
    return deferral_for(facts, FMD, day, kind, round_due=day)


def test_one_dated_hold_per_chain_binds_every_market_list() -> None:
    """(a) His chain's 1 Mar row (give_from 30 Apr) holds him on every market
    list from the day it is dated to 29 Apr, and every list doses him from
    30 Apr. Before it is dated an owed list judges his 'since' (1 Dec + 60
    = 30 Jan, passed) and a herd list starts a hold (15 Feb + 60). (b) The
    earliest dated give_from is the hold: later rows (re-listings) never
    extend it. (c) Kept as a sire, or moved out of MALE_KIDS: no hold. (d) A
    2027 Qurbani-lot male inside the festival hold is the Bakrid guard's.
    BATCH, RECORD and DUTY lists never read it.

    matrix: HRDS-T-RULE-MARKET-CHAIN
    """
    facts = chain_male()
    feb_15 = d(2027, 2, 15)
    assert judge(facts, feb_15, ListKind.OWED) is None
    herd = judge(facts, feb_15, ListKind.HERD)
    assert herd is not None and herd.give_from == d(2027, 4, 16)
    for kind in MARKET_LISTS:
        for day in (d(2027, 3, 2), d(2027, 3, 15), d(2027, 4, 29)):
            found = judge(facts, day, kind)
            assert found is not None, (kind, day)
            assert found.reason == R.MARKET_READY_FMD
            assert found.give_from == d(2027, 4, 30)
            assert dict(found.detail) == {"variant": "hold"}
        for day in (d(2027, 4, 30), d(2027, 5, 1), d(2027, 5, 20)):
            assert judge(facts, day, kind) is None, (kind, day)
    for kind in NOT_MARKET_LISTS:
        for day in CHAIN_DAYS:
            assert judge(facts, day, kind) is None, (kind, day)
    relisted = chain_male(
        market_holds=(
            (d(2027, 3, 1), d(2027, 4, 30)),
            (d(2027, 4, 1), d(2027, 5, 31)),
            (d(2027, 5, 1), d(2027, 6, 30)),
        )
    )
    for kind in MARKET_LISTS:
        found = judge(relisted, d(2027, 4, 15), kind)
        assert found is not None and found.give_from == d(2027, 4, 30), kind
        assert judge(relisted, d(2027, 5, 1), kind) is None
        assert judge(relisted, d(2027, 5, 20), kind) is None
    mar_15 = d(2027, 3, 15)
    not_mar_15 = frozenset(day for day in CHAIN_DAYS if day != mar_15)
    sire = chain_male(retain_as_sire=True, market_ready_days=not_mar_15)
    moved = chain_male(
        bucket_moves=(
            BucketMoveFact(d(2026, 12, 1), Bucket.FOUNDATION.value, Bucket.MALE_KIDS.value),
            BucketMoveFact(d(2027, 3, 10), Bucket.MALE_KIDS.value, Bucket.BREEDING.value),
        ),
        current_bucket=Bucket.BREEDING.value,
        market_ready_days=frozenset(day for day in CHAIN_DAYS if day < d(2027, 3, 10)),
    )
    for kind in MARKET_LISTS:
        assert judge(sire, mar_15, kind) is None, kind
        assert judge(moved, mar_15, kind) is None, kind
    lot = chain_male(dob=d(2026, 1, 1), qurbani_lots=frozenset({d(2027, 5, 17)}))
    for kind in MARKET_LISTS:
        found = judge(lot, mar_15, kind)
        assert found is None or found.reason != R.MARKET_READY_FMD, kind


def test_a_weigh_in_dip_never_lifts_a_hold_and_a_start_needs_the_four_conditions() -> None:
    """(a) A chain-held male whose 10 Mar weigh-in reads 23.8 kg (15 Mar is a
    sale-stream day, not a market-ready day) stays held to 30 Apr on every
    market list. (b) With no hold and his first market-ready day 10 Mar, a
    dip on 1 Apr keeps an owed list holding him to 9 May; a booster list
    starts no hold that day (a start needs 24 kg that day).

    matrix: HRDS-T-RULE-MARKET-DIP
    """
    mar_15 = d(2027, 3, 15)
    dipped = chain_male(market_ready_days=frozenset(day for day in CHAIN_DAYS if day != mar_15))
    for kind in MARKET_LISTS:
        found = judge(dipped, mar_15, kind)
        assert found is not None and found.give_from == d(2027, 4, 30), kind
    apr_1 = d(2027, 4, 1)
    fresh = ready(d(2027, 3, 10), d(2027, 3, 15), market_ready_since=d(2027, 3, 10))
    owed = judge(fresh, apr_1, ListKind.OWED)
    assert owed is not None and owed.give_from == d(2027, 5, 9)
    assert judge(fresh, apr_1, ListKind.BOOSTER) is None


def test_only_a_withdrawal_that_rules_out_a_sale_within_the_hold_ends_it() -> None:
    """CAL-BAKRID E ('sale expected within 60 days'), the kids' row 772
    ('withdrawals must end before sale'). (a) No hold, first market-ready day
    10 Mar, judged 1 Apr: a short withdrawal (20 Mar to 17 Apr) leaves him in
    the sale stream (owed list to 9 May, herd list to 31 May); a long one (to
    30 Jun) means no sale within 60 days: dosed now. (b) Held to 30 Apr and
    judged 15 Mar: withdrawals to 5 May or 12 May keep the hold (earliest sale
    13 May is 59 days away); one to 13 May (earliest sale 14 May, 60 days
    away) means no sale within the hold: dosed now.

    matrix: HRDS-T-RULE-MARKET-WITHDRAWAL
    """
    apr_1 = d(2027, 4, 1)
    base = ready(apr_1, market_ready_since=d(2027, 3, 10))
    short = replace(base, withdrawals=((d(2027, 3, 20), d(2027, 4, 17)),))
    long = replace(base, withdrawals=((d(2027, 3, 20), d(2027, 6, 30)),))
    owed = judge(short, apr_1, ListKind.OWED)
    assert owed is not None and owed.give_from == d(2027, 5, 9)
    herd = judge(short, apr_1, ListKind.HERD)
    assert herd is not None and herd.give_from == d(2027, 5, 31)
    assert judge(long, apr_1, ListKind.OWED) is None
    assert judge(long, apr_1, ListKind.HERD) is None
    mar_15 = d(2027, 3, 15)
    for until, held in (
        (d(2027, 5, 5), True),
        (d(2027, 5, 12), True),
        (d(2027, 5, 13), False),
    ):
        facts = chain_male(withdrawals=((d(2027, 3, 10), until),))
        for kind in MARKET_LISTS:
            found = judge(facts, mar_15, kind)
            if held:
                assert found is not None and found.give_from == d(2027, 4, 30), (until, kind)
            else:
                assert found is None, (until, kind)
    # A withdrawal dosed after the day judged is not yet running.
    later = chain_male(withdrawals=((d(2027, 3, 20), d(2027, 9, 1)),))
    found = judge(later, mar_15, ListKind.OWED)
    assert found is not None and found.give_from == d(2027, 4, 30)


def test_market_ready_since_is_the_first_ready_day_of_the_current_stay() -> None:
    """health_rounds._market_ready_since: a male born 1 Jul 2026 in MALE_KIDS
    from 1 Oct 2026 weighs 24.0 kg on 20 Feb 2027, 23.8 kg on 10 Mar and
    24.4 kg on 20 Mar; judged 15 Mar and 1 Apr his first market-ready day is
    1 Mar (8 months, 24.0 kg): neither the dip nor a withdrawal restarts it.
    Moved to BREEDING on 5 Apr (23.5 kg on 15 Apr) and back on 20 Apr, 24.1
    kg on 25 Apr: judged 1 May it is 25 Apr (a new stay). A male under 24 kg
    throughout has none.

    matrix: HRDS-MARKET-SINCE
    """
    from app.services.health_rounds import _market_ready_since

    born = d(2026, 7, 1)
    moves = [BucketMoveFact(d(2026, 10, 1), Bucket.FOUNDATION.value, Bucket.MALE_KIDS.value)]
    weights = [(d(2027, 2, 20), 24.0), (d(2027, 3, 10), 23.8), (d(2027, 3, 20), 24.4)]
    for day in (d(2027, 3, 15), d(2027, 4, 1)):
        assert _market_ready_since(
            dob=born, created_on=d(2026, 7, 1), moves=moves, weights=weights, day=day
        ) == d(2027, 3, 1), day
    later_moves = [
        *moves,
        BucketMoveFact(d(2027, 4, 5), Bucket.MALE_KIDS.value, Bucket.BREEDING.value),
        BucketMoveFact(d(2027, 4, 20), Bucket.BREEDING.value, Bucket.MALE_KIDS.value),
    ]
    later_weights = [*weights, (d(2027, 4, 15), 23.5), (d(2027, 4, 25), 24.1)]
    assert _market_ready_since(
        dob=born,
        created_on=d(2026, 7, 1),
        moves=later_moves,
        weights=later_weights,
        day=d(2027, 5, 1),
    ) == d(2027, 4, 25)
    # Out of MALE_KIDS on the day judged: no current stay.
    assert (
        _market_ready_since(
            dob=born,
            created_on=d(2026, 7, 1),
            moves=later_moves,
            weights=later_weights,
            day=d(2027, 4, 10),
        )
        is None
    )
    light = [(d(2027, 2, 20), 22.0), (d(2027, 4, 1), 23.9)]
    assert (
        _market_ready_since(
            dob=born, created_on=d(2026, 7, 1), moves=moves, weights=light, day=d(2027, 5, 1)
        )
        is None
    )
