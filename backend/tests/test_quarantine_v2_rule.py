"""quarantine-v2 round A: the one deferral rule's quarantine rows (pure).

QV-R01 (QUARANTINE_DRENCH_SPACING, H08-GAP 'quarantine keeps 7 days'),
QV-R02 (the batch fitness re-check: 11 -> 25 -> 32 -> 39), QV-R03 (a ward
hold span holds a goat only while she is in QUARANTINE), RELEASED_TODAY
(OD-18 3.3), the 3-month line for bought females (design 4 (f)) and the
Bakrid rows on a batch list (R26). Herd lists of goats outside batch
quarantine judge exactly as before (QV-G01).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.models import Bucket, DeferralReason
from app.services.vaccine_deferrals import (
    DEFERRAL_ORDER,
    BucketMoveFact,
    DeferralFacts,
    HoldSpan,
    ListKind,
    Mark,
    all_deferrals,
    deferral_for,
)
from app.simulation import market as _market

QUARANTINE = Bucket.QUARANTINE.value
BOUGHT = date(2027, 3, 1)


def _day(number: int) -> date:
    return BOUGHT + timedelta(days=number - 1)


def _goat(**values: object) -> DeferralFacts:
    base: dict[str, object] = {
        "animal_id": 1,
        "sex": "M",
        "dob": date(2026, 3, 1),
        "current_bucket": QUARANTINE,
        "purchase_on": BOUGHT,
        "quarantine_batch_id": 7,
        "cohort_release_day": _day(45),
        "bucket_moves": (BucketMoveFact(BOUGHT, None, QUARANTINE),),
        "today": _day(11),
    }
    base.update(values)
    return DeferralFacts(**base)  # type: ignore[arg-type]


def _reasons(facts: DeferralFacts, programme: str | None, day: date, kind: ListKind) -> list[str]:
    return [deferral.reason.value for deferral in all_deferrals(facts, programme, day, kind)]


def test_the_two_rows_come_after_fmd_spacing_and_before_fitness() -> None:
    order = list(DEFERRAL_ORDER)
    spacing = order.index(DeferralReason.FMD_CLOSTRIDIAL_SPACING)
    assert order[spacing + 1 : spacing + 4] == [
        DeferralReason.QUARANTINE_DRENCH_SPACING,
        DeferralReason.RELEASED_TODAY,
        DeferralReason.FITNESS,
    ]


@pytest.mark.parametrize("kind", [ListKind.BATCH, ListKind.RECORD, ListKind.HERD])
def test_qv_r01_ppr_on_day_11_after_a_drench(kind: ListKind) -> None:
    """QV-R01: a drench on day 6 holds PPR on day 11 to day 13 on every list;
    the day-4 drench does not hold it; a drench the same day holds it to day
    18. ET is never held by it."""
    day11 = _day(11)
    on_day_6 = deferral_for(_goat(drench_days=(_day(6),)), "PPR", day11, kind)
    assert on_day_6 is not None
    assert on_day_6.reason == DeferralReason.QUARANTINE_DRENCH_SPACING
    assert on_day_6.give_from == _day(13)
    assert deferral_for(_goat(drench_days=(_day(4),)), "PPR", day11, kind) is None
    same_day = deferral_for(_goat(drench_days=(day11,)), "PPR", day11, kind)
    assert same_day is not None and same_day.give_from == _day(18)
    assert "QUARANTINE_DRENCH_SPACING" not in _reasons(
        _goat(drench_days=(day11,)), "Enterotoxaemia (ET)", day11, kind
    )


def test_qv_r01_a_herd_goat_is_never_held_by_it() -> None:
    """QV-R01 / QV-G01: a goat outside batch quarantine (a herd goat, or a
    released one) keeps the herd lists' judgement."""
    herd = _goat(
        quarantine_batch_id=None,
        current_bucket=Bucket.FOUNDATION.value,
        bucket_moves=(BucketMoveFact(BOUGHT, None, Bucket.FOUNDATION.value),),
        drench_days=(_day(9),),
    )
    for kind in (ListKind.HERD, ListKind.KIDS, ListKind.BOOSTER, ListKind.OWED, ListKind.RECORD):
        assert "QUARANTINE_DRENCH_SPACING" not in _reasons(herd, "PPR", _day(11), kind)
    released = _goat(
        current_bucket=Bucket.MALE_KIDS.value,
        bucket_moves=(
            BucketMoveFact(BOUGHT, None, QUARANTINE),
            BucketMoveFact(_day(45), QUARANTINE, Bucket.MALE_KIDS.value),
        ),
        drench_days=(_day(48),),
    )
    assert "QUARANTINE_DRENCH_SPACING" not in _reasons(released, "PPR", _day(50), ListKind.HERD)


def test_qv_r01_the_listed_and_owed_variants() -> None:
    """R11 (b): on the farm's today, a drench step listing her due in the next
    6 days holds the gap vaccines to its due date + 7 (estimated); (c) while
    her quarantine drench is owed, no date foretells it. Never on a
    triggered list."""
    day1 = _day(1)
    listed = deferral_for(
        _goat(today=day1, listed_drench_dues=(_day(4),)), "FMD", day1, ListKind.HERD
    )
    assert listed is not None
    assert listed.reason == DeferralReason.QUARANTINE_DRENCH_SPACING
    assert listed.give_from == _day(11) and listed.estimated
    # The asks count only on the farm's today.
    assert (
        deferral_for(
            _goat(today=_day(2), listed_drench_dues=(_day(4),)), "FMD", day1, ListKind.HERD
        )
        is None
    )
    owed = deferral_for(_goat(drench_owed_from=_day(4)), "Goat Pox", _day(11), ListKind.BATCH)
    assert owed is not None
    assert owed.reason == DeferralReason.QUARANTINE_DRENCH_SPACING and owed.give_from is None
    done = _goat(drench_owed_from=_day(4), drench_owed_until=_day(6), drench_days=(_day(6),))
    later = deferral_for(done, "Goat Pox", _day(11), ListKind.BATCH)
    assert later is not None and later.give_from == _day(13)
    assert "QUARANTINE_DRENCH_SPACING" not in _reasons(
        _goat(drench_days=(_day(11),)), "PPR", _day(11), ListKind.TRIGGERED
    )


def test_qv_r02_batch_fitness_rechecks_11_25_32_39() -> None:
    """QV-R02 (R25 (4)): a FAMACHA mark on the day-11 PPR step holds PPR to day
    25; a second on day 25 (on a live batch step) to 32; a third on day 32 to
    39. A mark on the day-4 ET step does not make day 11 a re-check. A fever
    holds 7 days; a herd list keeps 14."""
    famacha = frozenset({"FAMACHA_4_5"})
    first = Mark(_day(11), famacha, 1, on_live_batch_duty=True)
    on_11 = deferral_for(_goat(marks=(first,)), "PPR", _day(11), ListKind.BATCH)
    assert on_11 is not None and on_11.give_from == _day(25)
    second = Mark(_day(25), famacha, 2, on_live_batch_duty=True)
    on_25 = deferral_for(_goat(marks=(first, second)), "PPR", _day(25), ListKind.BATCH)
    assert on_25 is not None and on_25.give_from == _day(32)
    third = Mark(_day(32), famacha, 3, on_live_batch_duty=True)
    on_32 = deferral_for(_goat(marks=(first, second, third)), "PPR", _day(32), ListKind.BATCH)
    assert on_32 is not None and on_32.give_from == _day(39)
    on_et = Mark(_day(4), famacha, 4, on_live_batch_duty=False)
    day11 = deferral_for(_goat(marks=(on_et, first)), "PPR", _day(11), ListKind.BATCH)
    assert day11 is not None and day11.give_from == _day(25)
    fever = Mark(_day(11), frozenset({"FEVER"}), 5, on_live_batch_duty=True)
    hot = deferral_for(_goat(marks=(fever,)), "PPR", _day(11), ListKind.BATCH)
    assert hot is not None and hot.give_from == _day(18)
    herd = deferral_for(_goat(marks=(first, second)), "PPR", _day(25), ListKind.HERD)
    assert herd is not None and herd.give_from == _day(25) + timedelta(days=14)


def test_qv_r02_famacha_never_holds_fmd() -> None:
    """OD-18 3.1: FMD dose 1 waits only for a fever or illness."""
    famacha = Mark(_day(11), frozenset({"FAMACHA_4_5"}), 1, on_live_batch_duty=True)
    assert deferral_for(_goat(marks=(famacha,)), "FMD", _day(11), ListKind.BATCH) is None


def test_qv_r03_a_ward_hold_holds_her_only_while_in_quarantine() -> None:
    """QV-R03 (R50, R51): a ward hold span placed on day 50 leaves a goat
    released on day 45 alone on herd lists, and holds a goat still in
    QUARANTINE on every list until it is cleared."""
    span = HoldSpan(_day(50), None, "PPR", ward=True)
    released = _goat(
        current_bucket=Bucket.MALE_KIDS.value,
        bucket_moves=(
            BucketMoveFact(BOUGHT, None, QUARANTINE),
            BucketMoveFact(_day(45), QUARANTINE, Bucket.MALE_KIDS.value),
        ),
        holds=(span,),
    )
    assert "DISEASE_HOLD" not in _reasons(released, "PPR", _day(52), ListKind.HERD)
    remaining = _goat(holds=(span,))
    for kind in (ListKind.BATCH, ListKind.RECORD, ListKind.HERD, ListKind.TRIGGERED):
        held = deferral_for(remaining, "PPR", _day(52), kind)
        assert held is not None and held.reason == DeferralReason.DISEASE_HOLD
    cleared = _goat(holds=(HoldSpan(_day(50), _day(80), "PPR", ward=True),))
    assert "DISEASE_HOLD" not in _reasons(cleared, "PPR", _day(80), ListKind.BATCH)


def test_released_today_holds_every_vaccine_that_day() -> None:
    """R32 (OD-18 3.3): a goat moved out of QUARANTINE on the day judged gets
    no vaccine that day on any list but a triggered one; owed the next day."""
    released = _goat(
        current_bucket=Bucket.MALE_KIDS.value,
        bucket_moves=(
            BucketMoveFact(BOUGHT, None, QUARANTINE),
            BucketMoveFact(_day(45), QUARANTINE, Bucket.MALE_KIDS.value),
        ),
    )
    for programme in ("PPR", "FMD", "Enterotoxaemia (ET)", None):
        for kind in (ListKind.HERD, ListKind.RECORD, ListKind.OWED, ListKind.DUTY):
            found = deferral_for(released, programme, _day(45), kind)
            assert found is not None and found.reason == DeferralReason.RELEASED_TODAY
            assert found.give_from == _day(46)
    assert deferral_for(released, "PPR", _day(46), ListKind.HERD) is None
    assert "RELEASED_TODAY" not in _reasons(released, "PPR", _day(45), ListKind.TRIGGERED)


def test_bought_females_three_months_or_more_may_be_in_kid() -> None:
    """Design 4 (f): a female bought at 3 months or older (or of unknown age)
    may be in kid for 213 days after her purchase: no goat pox; one bought
    younger may have it. The herd's 6-month line for the pens is unchanged."""
    four_months = _goat(sex="F", dob=BOUGHT - timedelta(days=125))
    found = deferral_for(four_months, "Goat Pox", _day(11), ListKind.BATCH)
    assert found is not None and found.reason == DeferralReason.LIVE_VACCINE_POSSIBLE_PREGNANCY
    unknown = _goat(sex="F", dob=None)
    assert deferral_for(unknown, "Goat Pox", _day(11), ListKind.BATCH) is not None
    young = _goat(sex="F", dob=BOUGHT - timedelta(days=80))
    assert deferral_for(young, "Goat Pox", _day(30), ListKind.BATCH) is None
    farm_born = _goat(
        sex="F",
        dob=BOUGHT - timedelta(days=125),
        purchase_on=None,
        quarantine_batch_id=None,
        current_bucket=Bucket.FEMALE_KIDS.value,
        bucket_moves=(BucketMoveFact(BOUGHT, None, Bucket.FEMALE_KIDS.value),),
    )
    assert deferral_for(farm_born, "Goat Pox", _day(11), ListKind.KIDS) is None


def test_the_bakrid_rows_hold_a_batch_list_only_before_its_release() -> None:
    """R26 (QV-X18's rule): with Bakrid on 17 May 2027, a Qurbani-age male of
    a batch released on 15 May has no FMD on a batch list from Bakrid - 60;
    one of a batch released on 24 May (after Bakrid + 6) is dosed. Other
    lists keep the guard."""
    assert _market.BAKRID_DATES_BY_YEAR[2027] == ((5, 17),)
    lot = frozenset({date(2027, 5, 17)})
    early = _goat(cohort_release_day=date(2027, 5, 15), qurbani_lots=lot)
    held = deferral_for(early, "FMD", date(2027, 4, 11), ListKind.BATCH)
    assert held is not None and held.reason == DeferralReason.BAKRID_FMD
    late = _goat(cohort_release_day=date(2027, 5, 24), qurbani_lots=lot)
    assert "BAKRID_FMD" not in _reasons(late, "FMD", date(2027, 4, 20), ListKind.BATCH)
    assert "BAKRID_FMD" in _reasons(late, "FMD", date(2027, 4, 20), ListKind.RECORD)
