"""hfu-08: the reach rule for herd-round credit, and the series table.

Register Q1 (decided 18 December 2026). Before hfu-08 a whole-herd round
credited any dose dated within half the programme's repeat interval before
its snapshot (PRECREDIT_REPEAT_FRACTION), so the next ask came a full cycle
later: an ET dose of 2 November 2025 was credited by the 1 May 2026 round,
and the next ET dose came 18 months after it; an FMD dose of 29 December was
credited by the 1 March round, a gap of about 9 months.

The reach rule: a round snapshotted on day S credits the latest dose only
while its repeat date reaches the programme's next whole-herd round after S
(WHOLE_HERD_SERIES: FMD 1 March and 1 September, ET 1 May, PPR and Goat Pox
15 December) less 28 days; a lone first dose of a booster programme only
while its booster date is after S; a dated repeat (a vet or protocol
next-due date) while its date is more than 28 days after S and, while no
duty asks on that date, reaches the next round less 28 days, or the dose is
from the 28 days before S and its own repeat reaches (verification round
1); a PPR or Goat Pox dose given under 6 months only while the animal is
under 7 months. Deworming gets no credit.

Every date is fixed in the past, so doses can be recorded against rounds
declared on those days.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

import httpx
import pytest

from app.models import PrecreditRule
from app.seed import VACCINE_TEMPLATE_METADATA
from app.services.health import (
    SEEDED_PROGRAMMES,
    DoseRecord,
    ProgrammeEvidence,
)
from app.services.health_rounds import (
    JUVENILE_CREDIT_MAX_AGE_MONTHS,
    JUVENILE_DOSE_MAX_AGE_MONTHS,
    OUTBREAK_CREDIT_DAYS,
    PRECREDIT_REACH_TOLERANCE_DAYS,
    earliest_reaching_dose_day,
    herd_window_credit,
    reach_threshold,
)
from app.services.herd_series import (
    WHOLE_HERD_SERIES,
    has_whole_herd_series,
    next_whole_herd_round_date,
)
from app.utils import add_months

from .conftest import owner_with_farm
from .test_cadence import make_animal
from .test_hfu_02_release_rounds import ET_HS_TITLE, PPR_TITLE, coverage, herd_round
from .test_young_stock_course import make_kid, seed_dose
from .type_helpers import json_int

ET = "Enterotoxaemia (ET)"
HS = "Haemorrhagic Septicaemia (HS)"
SPEC = {programme.name: programme for programme in SEEDED_PROGRAMMES}
FMD_TITLE = "FMD vaccination round ({year}) — listed animals only"
FMD_KEY = "fmd_vaccination_round"
ET_HS_KEY = "et_hs_premonsoon_round"
PPR_KEY = "ppr_vaccination_round"
ADULT = date(2022, 1, 1)


def doses(*history: tuple[date, date | None]) -> ProgrammeEvidence:
    """An animal's doses (date, vet-set next-due date), newest first."""
    records = tuple(
        sorted(
            (
                DoseRecord(index + 1, on, due, "Farm vet" if due is not None else None)
                for index, (on, due) in enumerate(history)
            ),
            key=lambda dose: (dose.event_date, dose.event_id),
            reverse=True,
        )
    )
    return ProgrammeEvidence(records, records[-1] if records else None)


def credited(
    programme: str,
    history: Sequence[date | tuple[date, date | None]],
    day: date,
    *,
    dob: date | None = ADULT,
) -> bool:
    entries = [item if isinstance(item, tuple) else (item, None) for item in history]
    return herd_window_credit(SPEC[programme], doses(*entries), day, dob=dob) is not None


# ---------------------------------------------------------------------------
# The series table
# ---------------------------------------------------------------------------
def test_the_series_table_is_the_registers() -> None:
    assert {name: series.dates for name, series in WHOLE_HERD_SERIES.items()} == {
        "FMD": ((3, 1), (9, 1)),
        ET: ((5, 1),),
        "PPR": ((12, 15),),
        "Goat Pox": ((12, 15),),
        HS: ((5, 1),),
        "CCPP": ((5, 1),),
        "Anthrax": ((5, 1),),
    }
    conditional = {name for name, series in WHOLE_HERD_SERIES.items() if series.conditional}
    assert conditional == {HS, "CCPP", "Anthrax"}
    # The conditional programmes are the CONDITIONAL tier's (register Q5).
    assert conditional == {
        name
        for name, meta in VACCINE_TEMPLATE_METADATA.items()
        if meta.programme_tier == "CONDITIONAL"
    }


@pytest.mark.parametrize(
    ("programme", "after", "expected"),
    [
        # The register's pins: May ET -> next May (never a growing-stock
        # round); March FMD -> September; September FMD -> next March;
        # 15 December PPR -> next 15 December.
        (ET, date(2027, 5, 1), date(2028, 5, 1)),
        ("FMD", date(2027, 3, 1), date(2027, 9, 1)),
        ("FMD", date(2027, 9, 1), date(2028, 3, 1)),
        ("FMD", date(2027, 2, 28), date(2027, 3, 1)),
        ("PPR", date(2027, 12, 15), date(2028, 12, 15)),
        ("Goat Pox", date(2027, 12, 15), date(2028, 12, 15)),
        # The anniversary PPR round, wherever it falls, looks to the coming
        # 15 December.
        ("PPR", date(2026, 12, 19), date(2027, 12, 15)),
        ("PPR", date(2027, 6, 20), date(2027, 12, 15)),
        ("Goat Pox", date(2027, 11, 1), date(2027, 12, 15)),
    ],
)
def test_next_whole_herd_round_date_reads_the_series(
    programme: str, after: date, expected: date
) -> None:
    repeat = SPEC[programme].repeat_months
    assert next_whole_herd_round_date(programme, after, repeat) == expected


def test_a_programme_with_no_series_on_the_farm_looks_one_repeat_ahead() -> None:
    # HS is CONDITIONAL and nothing enables it yet: no series, so a round
    # credits only its doses from the 28 days before it.
    assert not has_whole_herd_series(HS)
    assert next_whole_herd_round_date(HS, date(2027, 5, 1), 12) == date(2028, 5, 1)
    assert next_whole_herd_round_date(HS, date(2027, 6, 10), 12) == date(2028, 6, 10)
    # Where the farm enables it (herd-vaccines-02-conditional), its May series.
    assert has_whole_herd_series(HS, enabled={HS})
    assert next_whole_herd_round_date(HS, date(2027, 6, 10), 12, enabled={HS}) == date(2028, 5, 1)
    assert next_whole_herd_round_date("Tetanus (TT)", date(2027, 6, 10), 12) == date(2028, 6, 10)
    # Neither a series nor a repeat: nothing to reach.
    assert next_whole_herd_round_date("ET + TT pre-kidding", date(2027, 6, 10), None) is None


def test_the_reach_values_are_the_registers() -> None:
    assert PRECREDIT_REACH_TOLERANCE_DAYS == 28
    assert (JUVENILE_DOSE_MAX_AGE_MONTHS, JUVENILE_CREDIT_MAX_AGE_MONTHS) == (6, 7)
    assert dict(OUTBREAK_CREDIT_DAYS) == {"PPR": 365, "Goat Pox": 365, "FMD": 28, ET: 28}
    rules = {name: meta.precredit_rule for name, meta in VACCINE_TEMPLATE_METADATA.items()}
    assert {name for name, rule in rules.items() if rule == PrecreditRule.REACH.value} == {
        "FMD",
        "PPR",
        ET,
        HS,
        "Goat Pox",
        "CCPP",
        "Anthrax",
    }
    assert rules["Deworming"] == PrecreditRule.NONE.value


def test_earliest_reaching_dose_day_clamps_month_ends_like_add_months() -> None:
    for threshold in (date(2027, 8, 4), date(2027, 8, 31), date(2028, 2, 29), date(2027, 3, 1)):
        for months in (6, 12, 36):
            first = earliest_reaching_dose_day(threshold, months)
            assert add_months(first, months) >= threshold
            assert add_months(first - timedelta(days=1), months) < threshold


# ---------------------------------------------------------------------------
# The rule, pure (herd_window_credit)
# ---------------------------------------------------------------------------
def test_an_et_dose_of_2_november_is_not_credited_by_the_1_may_round() -> None:
    """Spec D1: a completed ET course's dose of 2025-11-02 was credited by the
    2026-05-01 round, and the next ET dose came 18 months after it."""
    may = date(2026, 5, 1)
    assert reach_threshold(ET, may, 12) == date(2027, 4, 3)
    assert not credited(ET, [date(2025, 9, 1), date(2025, 11, 2)], may)
    # A dose from the 28 days before the round is credited: its repeat date
    # reaches the next May round less 28 days.
    assert credited(ET, [date(2025, 9, 1), date(2026, 4, 3)], may)
    assert not credited(ET, [date(2025, 9, 1), date(2026, 4, 2)], may)


def test_an_fmd_dose_of_29_december_is_not_credited_by_the_1_march_round() -> None:
    march = date(2026, 3, 1)
    assert reach_threshold("FMD", march, 6) == date(2026, 8, 4)
    assert not credited("FMD", [date(2025, 11, 20), date(2025, 12, 29)], march)
    assert credited("FMD", [date(2025, 11, 20), date(2026, 2, 4)], march)
    assert not credited("FMD", [date(2025, 11, 20), date(2026, 2, 3)], march)
    # September looks to 1 March: a dose from early August is credited.
    september = date(2026, 9, 1)
    assert reach_threshold("FMD", september, 6) == date(2027, 2, 1)
    assert credited("FMD", [date(2026, 3, 1), date(2026, 8, 1)], september)
    assert not credited("FMD", [date(2026, 3, 1), date(2026, 7, 31)], september)


def test_a_ppr_dose_30_days_before_the_round_is_still_credited() -> None:
    december = date(2026, 12, 15)
    assert credited("PPR", [december - timedelta(days=30)], december)
    # Adult doses from about the last two years and 28 days count, so a
    # government camp dose is never repeated within the 3-year cycle.
    assert reach_threshold("PPR", december, 36) == date(2027, 11, 17)
    assert credited("PPR", [date(2024, 11, 17)], december)
    assert not credited("PPR", [date(2024, 11, 16)], december)
    assert credited("Goat Pox", [date(2024, 11, 17)], december)
    # The anniversary round of June credits against the coming 15 December.
    june = date(2027, 6, 20)
    assert credited("PPR", [date(2024, 11, 17)], june)
    assert not credited("PPR", [date(2024, 11, 16)], june)


def test_a_juvenile_dose_is_credited_at_six_and_a_half_months_not_at_seven() -> None:
    born = date(2026, 1, 10)
    four_months = date(2026, 5, 10)
    assert credited("PPR", [four_months], date(2026, 7, 25), dob=born)
    assert not credited("PPR", [four_months], date(2026, 8, 10), dob=born)
    assert not credited("Goat Pox", [four_months], date(2026, 8, 10), dob=born)
    # With no birth date on record the dose counts as an adult's.
    assert credited("PPR", [four_months], date(2026, 8, 10), dob=None)
    # A dose at 6 months or older is an adult's dose.
    assert credited("PPR", [date(2026, 7, 10)], date(2026, 12, 15), dob=born)
    # FMD and ET are not revaccinated by age.
    assert credited("FMD", [date(2026, 5, 1), date(2026, 8, 20)], date(2026, 9, 1), dob=born)


def test_a_lone_first_dose_counts_only_until_its_booster_date() -> None:
    march = date(2026, 3, 1)
    # A lone FMD dose of 10 February: booster 10 March, still ahead.
    assert credited("FMD", [date(2026, 2, 10)], march)
    # A lone dose of 1 February: booster 1 March, due on the round's day.
    assert not credited("FMD", [date(2026, 2, 1)], march)
    # A second dose 5 days after the first is no booster: the course is
    # still one dose, whose booster date runs from the first.
    assert not credited("FMD", [date(2026, 1, 25), date(2026, 1, 30)], march)
    assert credited("FMD", [date(2026, 2, 6), date(2026, 2, 11)], march)
    # A second dose 14 days after the first completes the course.
    assert credited("FMD", [date(2026, 1, 21), date(2026, 2, 4)], march)


def test_a_dated_repeat_counts_only_over_28_days_ahead_and_reaching_the_next_round() -> None:
    """A dated repeat (a vet or protocol next-due date on a completed
    course's latest dose, or on a dose of a programme with no booster), for
    PPR and Goat Pox, is asked by the programme's next whole-herd round, and
    the reach test applies to the date (register Q1, hfu-08 verification
    round 1): credited once the date reaches the next round less 28 days
    (and is more than 28 days after S). A dose from the 28 days before the
    round whose own repeat reaches keeps its credit while its date is more
    than 28 days ahead.

    dated-repeats-and-young-stock-guards re-baseline (the seam, register Q1
    and KNOWN-GAP): the booster and repeat round asks a completed FMD or ET
    course's vet date on its date, so a whole-herd round credits it while
    the date is more than 28 days after S, however old the dose."""
    may = date(2026, 5, 1)  # the next ET round 1 May 2027, T = 3 April 2027
    course = (date(2025, 9, 1), None)
    # A vet's 4-month repeat on a dose of 20 April: 20 August is more than
    # 28 days on.
    assert credited(ET, [course, (date(2026, 4, 20), date(2026, 8, 20))], may)
    # An older dose: its date counts once more than 28 days after the round
    # (before the seam it had to reach 3 April 2027, and the round gave a
    # dose the booster and repeat round now gives on its date).
    assert not credited(ET, [course, (date(2025, 11, 20), date(2026, 5, 29))], may)
    assert credited(ET, [course, (date(2025, 11, 20), date(2026, 5, 30))], may)
    assert credited(ET, [course, (date(2025, 11, 20), date(2027, 4, 2))], may)
    assert credited(ET, [course, (date(2025, 11, 20), date(2027, 4, 3))], may)
    assert credited(ET, [course, (date(2026, 4, 3), date(2026, 11, 3))], may)
    assert credited(ET, [course, (date(2026, 4, 2), date(2026, 11, 2))], may)
    # The 15 December 2026 PPR round looks to 15 December 2027
    # (T = 17 November 2027).
    december = date(2026, 12, 15)
    assert not credited("PPR", [(date(2025, 12, 1), date(2027, 1, 13))], december)
    assert credited("PPR", [(date(2025, 12, 1), date(2027, 11, 17))], december)
    assert credited("PPR", [(date(2026, 12, 1), date(2027, 6, 1))], december)
    # A vet's booster date on a lone first dose replaces the computed one
    # (10 February + 28 days = 10 March).
    march = date(2026, 3, 1)
    assert credited("FMD", [(date(2026, 2, 10), date(2026, 3, 20))], march)
    assert not credited("FMD", [(date(2026, 2, 10), date(2026, 3, 1))], march)
    # Its repeat date must still reach the next round: a lone dose of 20
    # January is given its booster by the March round, whatever the vet's
    # later booster date.
    assert not credited("FMD", [(date(2026, 1, 20), date(2026, 3, 10))], march)


def test_worm_checks_and_unruled_programmes_get_no_credit() -> None:
    assert not credited("Deworming", [date(2026, 5, 20)], date(2026, 6, 1))
    assert not credited("ET + TT pre-kidding", [date(2026, 4, 20)], date(2026, 5, 1))
    assert not credited("Tetanus (TT)", [date(2026, 4, 20)], date(2026, 5, 1))


def test_the_fraction_rule_is_gone_and_a_worm_check_credits_only_its_own_drench() -> None:
    """health-08-worm-checks re-baseline (register Q1: "the fraction is
    deleted"): no template can carry the 'fraction' rule. Deworming's 'none'
    credits no earlier drench, only one dated on the day the rule judges (a
    drench given while the worm check is open, judged as of its own day)."""
    assert {rule.value for rule in PrecreditRule} == {"reach", "none"}
    day = date(2026, 6, 1)
    assert not credited("Deworming", [date(2026, 5, 31)], day)
    assert credited("Deworming", [date(2026, 5, 31), day], day)


# ---------------------------------------------------------------------------
# The rule in the rounds (precredit_recent_coverage)
# ---------------------------------------------------------------------------
async def adult_goat(client: httpx.AsyncClient, headers: dict[str, str], tag: str) -> int:
    return json_int((await make_animal(client, headers, tag, estimated_dob="2022-01-01"))["id"])


async def test_the_may_round_credits_only_et_doses_whose_repeat_reaches_next_may(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    november = await adult_goat(client, headers, "ET-NOV")
    april = await adult_goat(client, headers, "ET-APR")
    await seed_dose(farm_id, november, ET, date(2025, 9, 1))
    await seed_dose(farm_id, november, ET, date(2025, 11, 2))
    await seed_dose(farm_id, april, ET, date(2025, 9, 1))
    recent = await seed_dose(farm_id, april, ET, date(2026, 4, 10))
    task_id = await herd_round(
        farm_id, title_key=ET_HS_KEY, title=ET_HS_TITLE, snapshot_day=date(2026, 5, 1)
    )
    credits = await coverage(task_id)
    assert (november, ET) not in credits
    assert credits[(april, ET)] == recent


async def test_the_march_round_does_not_credit_an_fmd_dose_of_29_december(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    december = await adult_goat(client, headers, "FMD-DEC")
    february = await adult_goat(client, headers, "FMD-FEB")
    await seed_dose(farm_id, december, "FMD", date(2025, 11, 20))
    await seed_dose(farm_id, december, "FMD", date(2025, 12, 29))
    await seed_dose(farm_id, february, "FMD", date(2025, 11, 20))
    reaching = await seed_dose(farm_id, february, "FMD", date(2026, 2, 4))
    task_id = await herd_round(
        farm_id, title_key=FMD_KEY, title=FMD_TITLE, snapshot_day=date(2026, 3, 1)
    )
    credits = await coverage(task_id)
    assert (december, "FMD") not in credits
    assert credits[(february, "FMD")] == reaching


async def test_a_ppr_round_credits_adult_doses_from_the_last_two_years_and_28_days(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    recent, camp, older = [
        await adult_goat(client, headers, tag) for tag in ("PPR-30", "PPR-CAMP", "PPR-OLD")
    ]
    recent_dose = await seed_dose(farm_id, recent, "PPR", date(2025, 11, 15))
    camp_dose = await seed_dose(farm_id, camp, "PPR", date(2023, 11, 17))
    await seed_dose(farm_id, older, "PPR", date(2023, 11, 16))
    # An anniversary round declared on 15 December 2025 credits against the
    # 15 December 2026 round: doses from 17 November 2023.
    task_id = await herd_round(
        farm_id,
        title_key=PPR_KEY,
        title=PPR_TITLE,
        snapshot_day=date(2025, 12, 15),
        title_args={"year": 2025, "due_date": "2025-12-15"},
    )
    credits = await coverage(task_id)
    assert credits[(recent, "PPR")] == recent_dose
    assert credits[(camp, "PPR")] == camp_dose
    assert (older, "PPR") not in credits


async def test_a_ppr_round_credits_a_juvenile_dose_only_until_seven_months(
    client: httpx.AsyncClient,
) -> None:
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    born = date(2025, 1, 10)
    kid = json_int((await make_kid(client, headers, "JUV-1", sex="F", born=born))["id"])
    unknown = json_int((await make_animal(client, headers, "JUV-NODOB"))["id"])
    kid_dose = await seed_dose(farm_id, kid, "PPR", date(2025, 5, 10))
    unknown_dose = await seed_dose(farm_id, unknown, "PPR", date(2025, 5, 10))
    early = await herd_round(
        farm_id,
        title_key=PPR_KEY,
        title=PPR_TITLE,
        snapshot_day=date(2025, 7, 25),
        title_args={"year": 2025, "due_date": "2025-07-25"},
    )
    assert (await coverage(early))[(kid, "PPR")] == kid_dose
    late = await herd_round(
        farm_id,
        title_key=PPR_KEY,
        title=PPR_TITLE,
        snapshot_day=date(2025, 8, 10),
        title_args={"year": 2025, "due_date": "2025-08-10"},
    )
    credits = await coverage(late)
    assert (kid, "PPR") not in credits
    # No birth date on record: an adult's dose.
    assert credits[(unknown, "PPR")] == unknown_dose


async def test_a_round_reads_doses_under_14_days_apart_as_one_dose(
    client: httpx.AsyncClient,
) -> None:
    """Register H07-VALUES: a second FMD dose 5 days after the first is no
    booster, so the course is still one dose whose booster date runs from
    the first (25 January + 28 days = 22 February, passed by 1 March): the
    March round asks. A dose 14 days after the first completes the course.
    Before hfu-08 any earlier dose primed the later one."""
    headers = await owner_with_farm(client)
    farm_id = int(headers["X-Farm-Id"])
    near = await adult_goat(client, headers, "FMD-NEAR")
    boosted = await adult_goat(client, headers, "FMD-14")
    await seed_dose(farm_id, near, "FMD", date(2026, 1, 25))
    await seed_dose(farm_id, near, "FMD", date(2026, 1, 30))
    await seed_dose(farm_id, boosted, "FMD", date(2026, 1, 21))
    completing = await seed_dose(farm_id, boosted, "FMD", date(2026, 2, 4))
    task_id = await herd_round(
        farm_id, title_key=FMD_KEY, title=FMD_TITLE, snapshot_day=date(2026, 3, 1)
    )
    credits = await coverage(task_id)
    assert (near, "FMD") not in credits
    assert credits[(boosted, "FMD")] == completing


def test_the_cadence_issues_fmd_and_et_rounds_on_their_series_months() -> None:
    """The cadence's calendar rounds and the series table the credit looks to
    agree for FMD (March and September) and ET (May). Goat Pox (November) and
    PPR (an anniversary round) wait for herd-vaccines-01-cadence, which moves
    them to 15 December and makes _CALENDAR_ROUNDS read WHOLE_HERD_SERIES;
    until then their rounds credit against the coming 15 December.

    herd-vaccines-01-cadence re-baseline: it did; both now come in December
    on the 15th, the series day (calendar_round_day)."""
    from app.services.cadence import _CALENDAR_ROUNDS, _PPR_TITLE_KEY, calendar_round_day
    from app.services.health import template_names_for_task

    months: dict[str, set[int]] = {}
    for month, category, _key, title in _CALENDAR_ROUNDS:
        for name in template_names_for_task(title.format(month="May", year=2027), category.value):
            months.setdefault(name, set()).add(month)
    assert months["FMD"] == {month for month, _day in WHOLE_HERD_SERIES["FMD"].dates}
    assert months[ET] == {month for month, _day in WHOLE_HERD_SERIES[ET].dates}
    assert all(day == 1 for name in ("FMD", ET) for _month, day in WHOLE_HERD_SERIES[name].dates)
    # The two this cluster moved.
    assert months["Goat Pox"] == months["PPR"] == {12}
    assert WHOLE_HERD_SERIES["Goat Pox"].dates == WHOLE_HERD_SERIES["PPR"].dates == ((12, 15),)
    assert calendar_round_day("goat_pox_round", 12) == calendar_round_day(_PPR_TITLE_KEY, 12) == 15
    assert _PPR_TITLE_KEY == "ppr_vaccination_round"
