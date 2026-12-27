"""dated-repeats-and-young-stock-guards: the pure rules (register KNOWN-GAP,
Q6, Q17, Q2, CAL-ET-HS, CAL-BAKRID, H08-GAP; decided 18 December 2026).

* The farm protocol's dated ET repeats (et_protocol_due): meat males 3 months
  after the dose that completes their course, then every 4; young females in
  the kid and foundation pens every 4. Each date is the 1st of the month in
  which the latest group's first dose plus those months falls, never before
  the first 1st at least 15 days after the latest dose (owner sign-off R29),
  and an ET course completed below the valid window restarts the clock in the
  month the kid turns 2 months (ET_EARLY_COURSE_RESTARTS_PROTOCOL, R30).
* The protocol groups (et_protocol_group, R11).
* The kids' round days: steps with FMD, PPR or Goat Pox from the 10th in the
  worm-check months (give_from_day), ET always on the 1st.
* The Bakrid ET pull-forward month (et_pull_forward, R2, R31).
* The kids' and booster lists' 'FMD a month later' spacing and the owed
  second dose's June-September block (services/vaccine_deferrals).
* The constants equal the register.
"""

from datetime import date, timedelta

import pytest

from app.models import MAX_TASK_TITLE_LENGTH, DeferralReason
from app.models.enums import Bucket
from app.services import health as health_module
from app.services import health_rounds, young_stock
from app.services.cadence import (
    _YOUNG_STOCK_BOOSTER_TITLE,
    _YOUNG_STOCK_FIRST_DOSE_TITLE,
    _YOUNG_STOCK_SECOND_DOSE_TITLE,
)
from app.services.health import (
    DATED_REPEAT_MIN_DAYS,
    ET_EARLY_COURSE_RESTARTS_PROTOCOL,
    ET_FINISHER_FIRST_REPEAT_MONTHS,
    ET_FINISHER_NEXT_DUE_AUTHORITY,
    ET_FINISHER_REPEAT_MONTHS,
    ET_GROWER_NEXT_DUE_AUTHORITY,
    ET_GROWER_REPEAT_MONTHS,
    ET_PROTOCOL_FINISHER,
    ET_PROTOCOL_GROWER,
    ET_REPEAT_WINDOW_DAYS,
    DoseRecord,
    dated_repeat_of,
    et_protocol_due,
    et_protocol_group,
    first_day_on_or_after,
)
from app.services.vaccine_course import valid_dose_from
from app.services.vaccine_deferrals import (
    DeferralFacts,
    ListKind,
    deferral_for,
)
from app.services.young_stock import (
    JUVENILE_SECOND_DOSE_AGE_MONTHS,
    JUVENILE_SECOND_DOSE_BLOCKED_MONTHS,
    JUVENILE_SECOND_DOSE_MIN_GAP_DAYS,
    KIDS_ROUND_GIVE_FROM_DAY,
    KIDS_ROUND_GIVE_FROM_MONTHS,
    MONTH_NAMES,
    CourseProgramme,
    CourseStep,
    course_steps,
    et_pull_forward,
    give_from_day,
    kids_fmd_round_day,
    young_stock_round_of,
)
from app.utils import add_months

ET = "Enterotoxaemia (ET)"
D = date


def dose(
    event_id: int, day: date, next_due: date | None = None, authority: str | None = None
) -> DoseRecord:
    return DoseRecord(event_id, day, next_due, authority)


def protocol(
    doses: list[DoseRecord],
    *,
    born: date | None,
    group: str | None,
    restarts: bool | None = None,
    pre_kidding: frozenset[int] = frozenset(),
) -> tuple[date, str, int | None] | None:
    found = et_protocol_due(
        doses,
        valid_from=valid_dose_from(ET, 2, born),
        dob=born,
        et_first_dose_age_months=2,
        group_now=group,
        pre_kidding_ids=pre_kidding,
        restarts=restarts,
    )
    return None if found is None else (found.due, found.basis, found.months)


# ---------------------------------------------------------------------------
# T23: the constants equal the register
# ---------------------------------------------------------------------------
def test_the_constants_equal_the_register() -> None:
    """Register KNOWN-GAP 3 / 4 / 4; Q6 the 10th of February, June, August
    and October, the second dose at 7 months never June-September; the
    early-course switch on (R30); the 28-day floor between live doses (R35)."""
    assert (
        ET_FINISHER_FIRST_REPEAT_MONTHS,
        ET_FINISHER_REPEAT_MONTHS,
        ET_GROWER_REPEAT_MONTHS,
    ) == (3, 4, 4)
    assert ET_FINISHER_NEXT_DUE_AUTHORITY == "Farm protocol: finisher ET"
    assert ET_GROWER_NEXT_DUE_AUTHORITY == "Farm protocol: grower ET"
    assert ET_EARLY_COURSE_RESTARTS_PROTOCOL is True
    assert DATED_REPEAT_MIN_DAYS == ET_REPEAT_WINDOW_DAYS + 1 == 15
    assert KIDS_ROUND_GIVE_FROM_DAY == 10
    assert frozenset({2, 6, 8, 10}) == KIDS_ROUND_GIVE_FROM_MONTHS
    assert JUVENILE_SECOND_DOSE_AGE_MONTHS == 7
    assert frozenset({6, 7, 8, 9}) == JUVENILE_SECOND_DOSE_BLOCKED_MONTHS
    assert JUVENILE_SECOND_DOSE_MIN_GAP_DAYS == 28
    # The juvenile second dose follows the herd credit's juvenile ages.
    assert young_stock.JUVENILE_DOSE_MAX_AGE_MONTHS == 6
    assert JUVENILE_SECOND_DOSE_AGE_MONTHS == health_rounds.JUVENILE_CREDIT_MAX_AGE_MONTHS


def test_the_moved_constants_are_one_object_re_exported() -> None:
    """DEWORM_GAP_PROGRAMMES moved to the leaf module services/health and
    JUVENILE_DOSE_MAX_AGE_MONTHS to services/young_stock: health_rounds
    re-exports the same objects (one definition each)."""
    assert health_rounds.DEWORM_GAP_PROGRAMMES is health_module.DEWORM_GAP_PROGRAMMES
    assert health_rounds.JUVENILE_DOSE_MAX_AGE_MONTHS is young_stock.JUVENILE_DOSE_MAX_AGE_MONTHS
    assert health_rounds.DATED_REPEAT_MIN_DAYS is health_module.DATED_REPEAT_MIN_DAYS
    assert young_stock.DATED_REPEAT_MIN_DAYS is health_module.DATED_REPEAT_MIN_DAYS


def test_the_give_from_months_are_the_worm_check_months() -> None:
    """The kids' steps with FMD, PPR or Goat Pox are given from the 10th in
    exactly the months a worm check is drenched by the 5th (H08-GAP)."""
    from app.services.cadence import WORM_CHECK_MONTHS

    assert frozenset(WORM_CHECK_MONTHS) == KIDS_ROUND_GIVE_FROM_MONTHS


# ---------------------------------------------------------------------------
# The protocol dates (KNOWN-GAP, CAL-ET-HS; R29, R30)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("label", "doses", "born", "group", "expected"),
    [
        # 20 Mar + 3 months = 20 Jun: the 1st of June (the plan's example).
        (
            "finisher-course",
            [dose(1, D(2027, 2, 20)), dose(2, D(2027, 3, 20))],
            D(2026, 12, 20),
            ET_PROTOCOL_FINISHER,
            (D(2027, 6, 1), "course", 3),
        ),
        # A third dose group: 4 months on.
        (
            "finisher-repeat",
            [dose(1, D(2026, 9, 1)), dose(2, D(2026, 10, 1)), dose(3, D(2026, 12, 15))],
            D(2026, 7, 1),
            ET_PROTOCOL_FINISHER,
            (D(2027, 4, 1), "course", 4),
        ),
        (
            "grower-course",
            [dose(1, D(2026, 9, 20)), dose(2, D(2026, 10, 20))],
            D(2026, 7, 1),
            ET_PROTOCOL_GROWER,
            (D(2027, 2, 1), "course", 4),
        ),
        # A dose on the 1st: exactly 3 months.
        (
            "finisher-on-the-1st",
            [dose(1, D(2027, 2, 1)), dose(2, D(2027, 3, 1))],
            D(2026, 12, 1),
            ET_PROTOCOL_FINISHER,
            (D(2027, 6, 1), "course", 3),
        ),
        # A lone first dose: its next date is its booster.
        ("lone-first-dose", [dose(1, D(2026, 9, 1))], D(2026, 7, 1), ET_PROTOCOL_FINISHER, None),
        # Doses under 14 days apart are one dose.
        (
            "near-duplicates",
            [dose(1, D(2026, 9, 1)), dose(2, D(2026, 9, 10))],
            D(2026, 7, 1),
            ET_PROTOCOL_FINISHER,
            None,
        ),
        # No protocol group: no date.
        ("no-group", [dose(1, D(2026, 9, 1)), dose(2, D(2026, 10, 1))], D(2026, 7, 1), None, None),
    ],
)
def test_the_protocol_date_rows(
    label: str,
    doses: list[DoseRecord],
    born: date,
    group: str | None,
    expected: tuple[date, str, int | None] | None,
) -> None:
    assert protocol(doses, born=born, group=group) == expected, label


def test_a_vet_date_wins_and_a_stamp_keeps_its_group() -> None:
    """The latest group's vet date wins over the protocol; a stamped group
    keeps its group whatever the animal's pen now (R20); a protocol date is
    never a vet's date."""
    vet = [dose(1, D(2026, 9, 1)), dose(2, D(2026, 10, 1), D(2027, 3, 3), "Farm vet")]
    assert protocol(vet, born=D(2026, 7, 1), group=ET_PROTOCOL_FINISHER) is None
    stamped = [
        dose(1, D(2026, 9, 1)),
        dose(2, D(2026, 10, 1), D(2027, 1, 1), ET_FINISHER_NEXT_DUE_AUTHORITY),
    ]
    found = et_protocol_due(
        stamped,
        valid_from=valid_dose_from(ET, 2, D(2026, 7, 1)),
        dob=D(2026, 7, 1),
        et_first_dose_age_months=2,
        group_now=None,
    )
    assert found is not None
    assert (found.due, found.group, found.stamped) == (D(2027, 1, 1), ET_PROTOCOL_FINISHER, True)
    repeat = dated_repeat_of(
        ET,
        stamped,
        valid_from=valid_dose_from(ET, 2, D(2026, 7, 1)),
        dob=D(2026, 7, 1),
        et_first_dose_age_months=2,
        group_now=None,
    )
    assert repeat is not None and repeat.kind == "protocol" and repeat.stamped


def test_a_pre_kidding_group_gets_no_protocol_date() -> None:
    """The pregnancy planner dates a doe's ET + TT pre-kidding dose."""
    doses = [dose(1, D(2026, 9, 1)), dose(2, D(2026, 10, 1))]
    assert (
        protocol(doses, born=D(2025, 7, 1), group=ET_PROTOCOL_GROWER, pre_kidding=frozenset({2}))
        is None
    )


@pytest.mark.parametrize(
    ("restarts", "group", "expected_day35", "expected_third"),
    [
        (
            True,
            ET_PROTOCOL_FINISHER,
            (D(2027, 5, 1), "early_course", None),
            (D(2027, 8, 1), "course", 3),
        ),
        (
            True,
            ET_PROTOCOL_GROWER,
            (D(2027, 5, 1), "early_course", None),
            (D(2027, 9, 1), "course", 4),
        ),
        (False, ET_PROTOCOL_FINISHER, (D(2027, 7, 1), "course", 3), (D(2027, 9, 1), "course", 4)),
        (False, ET_PROTOCOL_GROWER, (D(2027, 8, 1), "course", 4), (D(2027, 9, 1), "course", 4)),
    ],
)
def test_an_early_course_restarts_the_clock_in_the_kids_two_month_month(
    restarts: bool,
    group: str,
    expected_day35: tuple[date, str, int | None],
    expected_third: tuple[date, str, int | None],
) -> None:
    """T21 (R30): a kid of an unprotected dam born 1 Mar 2027, ET on day 7
    (8 Mar) and day 35 (5 Apr). Below the valid window (17 Apr), the day-35
    dose's date is the month the kid turns 2 (May); its May dose then counts
    as the one completing the course (male +3, female +4). With the switch
    off the day-35 dose completes it."""
    born = D(2027, 3, 1)
    course = [dose(1, D(2027, 3, 8)), dose(2, D(2027, 4, 5))]
    assert protocol(course, born=born, group=group, restarts=restarts) == expected_day35
    third = [*course, dose(3, D(2027, 5, 3))]
    assert protocol(third, born=born, group=group, restarts=restarts) == expected_third


def test_an_early_course_date_never_falls_within_15_days_of_the_dose() -> None:
    """T21 edge: born 31 Jan 2027, day-35 dose 7 Mar: the 2-month month is
    March, but 1 Mar is under 15 days after the dose, so 1 April."""
    course = [dose(1, D(2027, 2, 7)), dose(2, D(2027, 3, 7))]
    assert protocol(course, born=D(2027, 1, 31), group=ET_PROTOCOL_FINISHER) == (
        D(2027, 4, 1),
        "early_course",
        None,
    )


def test_a_protocol_date_is_always_a_first_at_least_15_days_after_the_dose() -> None:
    """Every date the rule gives is a 1st, never sooner than 15 days after
    the latest dose and never later than the group's first dose plus its
    months (the register's upper ends: R29)."""
    born = D(2025, 1, 1)
    for start in (D(2026, 1, 1) + timedelta(days=offset) for offset in range(0, 400, 3)):
        for gap in (14, 20, 28, 60):
            for group in (ET_PROTOCOL_FINISHER, ET_PROTOCOL_GROWER):
                doses = [dose(1, start), dose(2, start + timedelta(days=gap))]
                found = et_protocol_due(
                    doses,
                    valid_from=None,
                    dob=born,
                    et_first_dose_age_months=2,
                    group_now=group,
                )
                assert found is not None
                latest = doses[-1].event_date
                assert found.due.day == 1
                assert found.due >= latest + timedelta(days=DATED_REPEAT_MIN_DAYS)
                assert found.due == max(
                    add_months(latest, found.months or 0).replace(day=1),
                    first_day_on_or_after(latest + timedelta(days=DATED_REPEAT_MIN_DAYS)),
                )


# ---------------------------------------------------------------------------
# T06 (pure part): the protocol groups (R11)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("label", "facts", "expected"),
    [
        ("male kid", {"sex": "M", "bucket": Bucket.MALE_KIDS.value}, ET_PROTOCOL_FINISHER),
        ("male with his dam", {"sex": "M", "bucket": Bucket.RECOVERY.value}, ET_PROTOCOL_FINISHER),
        ("bought male", {"sex": "M", "bucket": Bucket.QUARANTINE.value}, ET_PROTOCOL_FINISHER),
        ("sire in BREEDING", {"sex": "M", "bucket": Bucket.BREEDING.value}, None),
        (
            "served buck in QUARANTINE",
            {"sex": "M", "bucket": Bucket.QUARANTINE.value, "served_as_buck": True},
            None,
        ),
        ("doeling", {"sex": "F", "bucket": Bucket.FEMALE_KIDS.value}, ET_PROTOCOL_GROWER),
        ("foundation female", {"sex": "F", "bucket": Bucket.FOUNDATION.value}, ET_PROTOCOL_GROWER),
        (
            "foundation female served",
            {
                "sex": "F",
                "bucket": Bucket.FOUNDATION.value,
                "open_service": True,
                "bred_as_doe": True,
            },
            None,
        ),
        (
            "served doeling scanned open, back in FOUNDATION",
            {"sex": "F", "bucket": Bucket.FOUNDATION.value, "bred_as_doe": True},
            ET_PROTOCOL_GROWER,
        ),
        ("doeling in BREEDING", {"sex": "F", "bucket": Bucket.BREEDING.value}, None),
        (
            "female kid with her dam",
            {"sex": "F", "bucket": Bucket.RECOVERY.value, "dam_id": 7},
            ET_PROTOCOL_GROWER,
        ),
        (
            "doe in RECOVERY who kidded",
            {"sex": "F", "bucket": Bucket.RECOVERY.value, "dam_id": 7, "bred_as_doe": True},
            None,
        ),
        ("adult in QUARANTINE, no dam", {"sex": "F", "bucket": Bucket.QUARANTINE.value}, None),
        ("doe in PREGNANCY_LATE", {"sex": "F", "bucket": Bucket.PREGNANCY_LATE.value}, None),
    ],
)
def test_the_protocol_groups(label: str, facts: dict[str, object], expected: str | None) -> None:
    values: dict[str, object] = {
        "dam_id": None,
        "served_as_buck": False,
        "open_service": False,
        "bred_as_doe": False,
        **facts,
    }
    assert et_protocol_group(**values) == expected, label  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# The kids' round days (Q6, H08-GAP) and the Bakrid pull-forward (R2, R31)
# ---------------------------------------------------------------------------
def _step(kind: str, *names: str) -> CourseStep:
    programmes = tuple(
        CourseProgramme(
            name=name,
            template_id=index,
            first_dose_age_months=2 if name == ET else 4,
            booster_days=28 if name in ("FMD", ET) else None,
            juvenile_revaccination=name in ("PPR", "Goat Pox"),
        )
        for index, name in enumerate(names, start=1)
    )
    return CourseStep(kind, programmes)  # type: ignore[arg-type]


def test_the_give_from_day_of_each_step() -> None:
    """ET steps on the 1st every month; FMD, PPR and Goat Pox steps from the
    10th in February, June, August and October, else the 1st."""
    four_month = _step("first_dose", "FMD", "PPR", "Goat Pox")
    et_step = _step("first_dose", ET)
    fmd_booster = _step("booster", "FMD")
    et_booster = _step("booster", ET)
    second = _step("second_dose", "PPR", "Goat Pox")
    for month in range(1, 13):
        anchor = D(2027, month, 1)
        gap = D(2027, month, 10) if month in (2, 6, 8, 10) else anchor
        assert give_from_day(four_month, anchor) == gap
        assert give_from_day(fmd_booster, anchor) == gap
        assert give_from_day(second, anchor) == gap
        assert give_from_day(et_step, anchor) == anchor
        assert give_from_day(et_booster, anchor) == anchor
    assert kids_fmd_round_day(D(2027, 1, 20)) == D(2027, 2, 10)
    assert kids_fmd_round_day(D(2027, 3, 1)) == D(2027, 4, 1)


def test_the_course_has_five_steps_and_round_of_parses_strictly() -> None:
    """As seeded: ET at 2, the 4-month step, the FMD and ET booster and
    repeat steps, and the second dose of PPR and Goat Pox at 7 months; a
    second-dose round naming a programme a young dose of is not repeated is
    no round of the course."""
    course = tuple(
        programme
        for step in (_step("first_dose", "FMD", "PPR", "Goat Pox"), _step("first_dose", ET))
        for programme in step.programmes
    )
    steps = course_steps(course)
    assert [(step.kind, step.components) for step in steps] == [
        ("first_dose", (ET,)),
        ("first_dose", ("FMD", "PPR", "Goat Pox")),
        ("booster", ("FMD",)),
        ("booster", (ET,)),
        ("second_dose", ("PPR", "Goat Pox")),
    ]
    assert steps[-1].age_months == 7
    args = {"components": ["PPR", "Goat Pox"], "month": "October", "year": 2027}
    found = young_stock_round_of(course, "young_stock_second_dose_round", args)
    assert found is not None and found.step.kind == "second_dose"
    assert found.anchor == D(2027, 10, 1)
    bad = {"components": ["FMD", "PPR"], "month": "October", "year": 2027}
    assert young_stock_round_of(course, "young_stock_second_dose_round", bad) is None


@pytest.fixture()
def bakrid_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import bakrid_guard
    from app.simulation import market

    monkeypatch.setattr(market, "BAKRID_DATES_BY_YEAR", dict(market.BAKRID_DATES_BY_YEAR))
    monkeypatch.setattr(young_stock, "vaccine_hold_bakrid", bakrid_guard.vaccine_hold_bakrid)


def test_the_pull_forward_month_is_the_last_clear_round_before_the_hold(
    bakrid_calendar: None,
) -> None:
    """2027 (Bakrid 17 May, no vaccine from 19 April): April's round week is
    clear and May's inside the hold, so April pulls the lot's ET forward,
    up to the last date May's round would list (8 May). 2028 (Bakrid about
    5 May, hold from 7 April): April's round week reaches the hold, so March
    pulls it, up to 8 May."""
    from app.services.dashboard import next_bakrid_date

    bakrid_2027 = next_bakrid_date(D(2027, 1, 1))
    assert bakrid_2027 == D(2027, 5, 17)
    april = et_pull_forward(D(2027, 4, 1))
    assert april is not None and (april.festival, april.last_due) == (bakrid_2027, D(2027, 5, 8))
    assert et_pull_forward(D(2027, 3, 1)) is None
    assert et_pull_forward(D(2027, 5, 1)) is None
    bakrid_2028 = next_bakrid_date(D(2028, 1, 1))
    assert bakrid_2028 is not None
    march = et_pull_forward(D(2028, 3, 1))
    assert march is not None and march.festival == bakrid_2028
    assert et_pull_forward(D(2028, 4, 1)) is None


# ---------------------------------------------------------------------------
# The one deferral rule's new rows (services/vaccine_deferrals)
# ---------------------------------------------------------------------------
def test_kids_lists_hold_fmd_to_next_months_round_after_an_et_dose_this_month() -> None:
    """Register Q6: 'a kid listed for an ET step in a month gets its FMD the
    next month'. On the kids' and booster lists an ET dose given this month
    (even 9 days before a 10 February round) holds FMD to next month's kids'
    FMD round day; the herd list keeps the 7-day spacing (CAL-FMD (3))."""
    facts = DeferralFacts(animal_id=1, sex="M", clostridial_dose_days=(D(2027, 2, 1),))
    for kind in (ListKind.KIDS, ListKind.BOOSTER):
        found = deferral_for(facts, "FMD", D(2027, 2, 10), kind)
        assert found is not None
        assert found.reason == DeferralReason.FMD_CLOSTRIDIAL_SPACING
        assert found.give_from == D(2027, 3, 1)
        assert found.detail["variant"] == "month_dose"
    assert deferral_for(facts, "FMD", D(2027, 2, 10), ListKind.HERD) is None
    near = DeferralFacts(animal_id=1, sex="M", clostridial_dose_days=(D(2027, 2, 6),))
    herd = deferral_for(near, "FMD", D(2027, 2, 10), ListKind.HERD)
    assert herd is not None and herd.give_from == D(2027, 2, 13)
    # A dose in the last days of last month: the 7-day rule (it is already
    # next month for that ET step).
    late = DeferralFacts(animal_id=1, sex="M", clostridial_dose_days=(D(2027, 1, 28),))
    found = deferral_for(late, "FMD", D(2027, 2, 1), ListKind.KIDS)
    assert found is not None and found.give_from == D(2027, 2, 4)
    assert found.detail["variant"] == "dose"
    # The next month's round day is the 10th in a worm-check month.
    may = DeferralFacts(animal_id=1, sex="M", clostridial_dose_days=(D(2027, 5, 1),))
    found = deferral_for(may, "FMD", D(2027, 5, 1), ListKind.KIDS)
    assert found is not None and found.give_from == D(2027, 6, 10)


def test_the_month_hold_holds_fmd_on_every_list_from_its_deferral_day_to_its_round() -> None:
    """Register Q6, once per due dose: an FMD owed from a kids' list's month
    hold (``fmd_spacing_owed``) takes the 7-day spacing on the kids' lists,
    and no list gives it before the hold's round day (variant 'month_hold'),
    from the day the hold began; a dose recorded for a day before that (an
    off-app dose given before the round asked ET) is not held."""
    facts = DeferralFacts(
        animal_id=1,
        sex="F",
        fmd_spacing_owed=True,
        fmd_spacing_hold=D(2026, 12, 1),
        fmd_spacing_hold_from=D(2026, 11, 1),
    )
    for kind in (ListKind.OWED, ListKind.HERD, ListKind.KIDS, ListKind.RECORD):
        found = deferral_for(facts, "FMD", D(2026, 11, 15), kind)
        assert found is not None, kind
        assert (found.reason, found.give_from) == (
            DeferralReason.FMD_CLOSTRIDIAL_SPACING,
            D(2026, 12, 1),
        )
        assert found.detail["variant"] == "month_hold"
        assert deferral_for(facts, "FMD", D(2026, 12, 1), kind) is None, kind
    assert deferral_for(facts, "FMD", D(2026, 10, 25), ListKind.RECORD) is None
    # Once only: an ET dose this month no longer moves the owed FMD again.
    again = DeferralFacts(
        animal_id=1,
        sex="F",
        clostridial_dose_days=(D(2026, 12, 2),),
        fmd_spacing_owed=True,
        fmd_spacing_hold=D(2026, 12, 1),
        fmd_spacing_hold_from=D(2026, 11, 1),
    )
    found = deferral_for(again, "FMD", D(2026, 12, 15), ListKind.KIDS)
    assert found is None


# test_an_owed_second_dose_waits_out_june_to_september is replaced by repair 1's
# RT-19 (tests/test_dated_repeats_repair1.py): the season is judged by the dose
# on its dose day (vaccine_deferrals.juvenile_second_dose) on every herd-type
# list, no longer by an owed dose's anchor list (second_dose_owed is gone).


# ---------------------------------------------------------------------------
# T25: the round titles
# ---------------------------------------------------------------------------
PROGRAMMES = ("FMD", ET, "Haemorrhagic Septicaemia (HS)", "PPR, Goat Pox")


def test_the_round_titles_fit_and_name_the_new_rounds() -> None:
    """The booster and repeat round's and the second-dose round's English
    titles (the cadence's; the frontend renders taskGen.<key>), at most
    MAX_TASK_TITLE_LENGTH with every month name and programme."""
    longest = 0
    for month in MONTH_NAMES:
        for components in PROGRAMMES:
            for template in (_YOUNG_STOCK_BOOSTER_TITLE, _YOUNG_STOCK_FIRST_DOSE_TITLE):
                title = template.format(month=month, year=2027, components=components, age_months=4)
                longest = max(longest, len(title))
            title = _YOUNG_STOCK_SECOND_DOSE_TITLE.format(
                month=month, year=2027, components="PPR, Goat Pox", age_months=7
            )
            longest = max(longest, len(title))
    assert longest <= MAX_TASK_TITLE_LENGTH, longest
    assert _YOUNG_STOCK_BOOSTER_TITLE.startswith("Booster and repeat round ({month} {year})")
    assert "their second dose or a dated repeat is due" in _YOUNG_STOCK_BOOSTER_TITLE
    assert _YOUNG_STOCK_SECOND_DOSE_TITLE.startswith(
        "Kids' second PPR and goat pox at {age_months} months ({month} {year})"
    )
    assert "a kid missing one of them gets its first dose" in _YOUNG_STOCK_SECOND_DOSE_TITLE


# ---------------------------------------------------------------------------
# T53 (REQ-21, REQ-26): one timing sentence, one crew procedure
# ---------------------------------------------------------------------------
TIMING_SENTENCE = (
    "The booster and repeat round of that date's month lists the animal (the next month's "
    "round if the date is after the 8th), never sooner than two weeks after the dose."
)
PROTOCOL_DAY_SENTENCE = "A farm-protocol date is always the 1st of a month."


def _squashed(text: str) -> str:
    return " ".join(text.split())


def test_the_timing_sentence_is_written_once_and_repeated_word_for_word() -> None:
    """T53. The one timing sentence of a dated next dose appears word for
    word in the field guide's dated-repeats item and its recording step, in
    the domain model's 'The vet's date' bullet and in both English booster
    warnings of the health form; the field guide and the domain model also say
    a farm-protocol date is always the 1st. Procedure item 10 keeps the
    label's high-neck site for a Bakrid male's early ET and the register's
    lump trigger, and item 5 the live vaccines' sites."""
    from .test_hfu_16_dose_entry_guards import REPO_ROOT, _english

    guide = (REPO_ROOT / "docs" / "field-workflows.md").read_text(encoding="utf-8")
    kids = guide.split("\n## Kids' vaccinations and parasite checks\n", 1)[1].split("\n## ", 1)[0]
    year, recording = kids.split("**Recording a kids' or repeat dose and its next date:**", 1)
    items = {
        int(line.split(".", 1)[0]): _squashed(line.split(". ", 1)[1])
        for line in year.splitlines()
        if line[:2].rstrip(".").isdigit() and ". " in line
    }
    steps = {
        int(line.split(".", 1)[0]): _squashed(line.split(". ", 1)[1])
        for line in recording.split("The duties and pages, in short:", 1)[0].splitlines()
        if line[:1].isdigit() and ". " in line
    }
    assert sorted(items) == list(range(1, 14))
    assert sorted(steps) == list(range(1, 6))
    assert TIMING_SENTENCE in items[7] and PROTOCOL_DAY_SENTENCE in items[7]
    assert TIMING_SENTENCE in steps[4]
    assert "under the skin high on the neck" in items[10]
    assert "injection lumps" in items[10] and "start the no-vaccine weeks earlier" in items[10]
    # herd-vaccines-01-cadence re-baseline (pa-23 part 1): item 5 points to
    # 'Before you vaccinate' step 5, the one wording of the injection sites.
    assert "(#before-you-vaccinate) step 5" in items[5] and "deep into the neck muscle" in items[5]
    assert 'Leave "Next due" empty unless the vet wrote a date.' in steps[2]
    assert TIMING_SENTENCE in _squashed(guide) and _squashed(guide).count(TIMING_SENTENCE) == 2

    domain = (REPO_ROOT / "docs" / "domain.md").read_text(encoding="utf-8")
    (vet_bullet,) = [
        _squashed(item) for item in domain.split("\n- ") if item.startswith("**The vet's date.**")
    ]
    assert TIMING_SENTENCE in vet_bullet and PROTOCOL_DAY_SENTENCE in vet_bullet
    for key in ("health.form.nextDueShortWarning", "health.form.nextDueShortWarningOne"):
        assert TIMING_SENTENCE in _english(key), key


# ---------------------------------------------------------------------------
# T34 (REQ-01, R21): a dated repeat is listed from day 15 after the dose
# ---------------------------------------------------------------------------
def test_a_dated_repeat_is_listed_from_15_days_after_the_latest_dose() -> None:
    """T34. The record route refuses an ET dose within 14 days of another
    (ET_REPEAT, inclusive), so a round lists a dated repeat only from day 15
    after the latest dose: listed at round day - 15, not at round day - 14
    (next month's round takes it). An unstamped protocol date is listed only
    while the animal is in its protocol group now; a stamped one and a vet's
    date whatever the pen."""
    from app.services.health import DatedRepeat

    round_day = D(2027, 7, 1)

    class Inputs:
        def __init__(self, group: str | None) -> None:
            self.group = group

        def group_now(self, animal_id: int) -> str | None:
            return self.group

    def repeat(kind: str, latest: date, *, stamped: bool = False) -> DatedRepeat:
        return DatedRepeat(
            programme=ET,
            due=D(2027, 7, 5),
            kind=kind,
            stamped=stamped,
            group="finisher" if kind == "protocol" else None,
            basis="course" if kind == "protocol" else None,
            months=4 if kind == "protocol" else None,
            age_months=None,
            latest_dose=latest,
            group_first=latest,
        )

    listed = young_stock._repeat_listed
    day_15 = round_day - timedelta(days=DATED_REPEAT_MIN_DAYS)
    day_14 = round_day - timedelta(days=DATED_REPEAT_MIN_DAYS - 1)
    assert DATED_REPEAT_MIN_DAYS == health_module.ET_REPEAT_WINDOW_DAYS + 1 == 15
    for kind in ("vet", "protocol"):
        assert listed(Inputs("finisher"), 1, repeat(kind, day_15), round_day)  # type: ignore[arg-type]
        assert not listed(Inputs("finisher"), 1, repeat(kind, day_14), round_day)  # type: ignore[arg-type]
    # Scope: an unstamped protocol date follows the current group only.
    assert not listed(Inputs(None), 1, repeat("protocol", day_15), round_day)  # type: ignore[arg-type]
    assert listed(Inputs(None), 1, repeat("protocol", day_15, stamped=True), round_day)  # type: ignore[arg-type]
    assert listed(Inputs(None), 1, repeat("vet", day_15), round_day)  # type: ignore[arg-type]
