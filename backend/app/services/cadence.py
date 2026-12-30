"""Recurring husbandry cadence materialized onto the task board.

The vaccination/deworming schedule computed from ``VaccineTemplates`` is an
animal-level read model; the recurring husbandry calendar (the whole-herd
vaccine rounds of herd_series.WHOLE_HERD_SERIES: FMD on 1 March and
1 September, ET on 1 May, PPR and Goat Pox on 15 December, and a farm's
first PPR and Goat Pox rounds until its first 15 December round; worm checks
and kid-pen worm counts, FAMACHA scoring, external-parasite checks, hoof
trimming, shed disinfection, weighing, feed-room routine, water checks and
buck rotation) is farm-level operational work. This module turns that calendar into actual
duties the morning of the day they are due, idempotently, from a
short-interval background sweep (``cadence_materialization_*`` settings) —
never from a request path: GET /api/tasks is read-only.

The young-stock course (health-03, services/young_stock.py) is the one part
of the template schedule put on the board: each month the sweep issues the
kids' first-dose rounds, the booster and repeat rounds and the kids' second
PPR and Goat Pox round as herd-level cohort rounds, after the whole-herd
rounds of the same sweep (see ensure_cadence_tasks). dated-repeats-and-
young-stock-guards (register Q6, H08-GAP): a kids' step holding FMD, PPR or
Goat Pox is issued from the 10th in the worm-check months (February, June,
August and October), due and snapshotted that day; the ET steps stay on the
1st; no second-dose round is issued in June to September.
"""

import calendar
import logging
from collections.abc import Callable
from datetime import date, timedelta
from typing import assert_never

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from ..models import (
    GOAT_PROFILE,
    MAX_BATCH_COUNT,
    Animal,
    AnimalStatus,
    Bucket,
    Farm,
    HealthRoundTarget,
    PurchaseBatch,
    Sex,
    Task,
    TaskCategory,
    TaskStatus,
)
from ..utils import DEFAULT_BUSINESS_TIMEZONE, business_date, today
from ._common import _add_task
from .bakrid_guard import BAKRID_CATCH_UP_DAYS, guarded_bakrid, no_fmd_from
from .feed_reorder import sync_feed_reorder_duty
from .health import (
    OWED_DOSE_SESSION_ROUND_KEY,
    PREMONSOON_ET_ROUND_TITLE,
    QUARANTINE_CATCH_UP_ROUND_KEY,
    VOID_CATCH_UP_ROUND_KEY,
    YOUNG_STOCK_ROUND_KEYS,
)
from .health_rounds import (
    DEWORM_GAP_PROGRAMMES,
    KID_PEN_WORM_COUNT_KEY,
    PRECREDIT_REACH_TOLERANCE_DAYS,
    PREKIDDING_WORM_CHECK_KEY,
    WORM_CHECK_PENS,
    WORM_CHECK_ROUND_KEY,
    WORM_CHECK_ROUND_KEYS,
    ensure_round_snapshot,
    farm_has_round_eligible_animals,
    list_owed_session_candidates,
    owed_session_title,
    refresh_round_deferrals,
    round_cohort_for_task,
    round_cohort_has_members,
    round_cohort_has_uncredited_member,
    round_eligibility_clause,
    round_is_complete,
)
from .herd_series import (
    FIRST_ROUND_KEYS,
    WHOLE_HERD_SERIES,
    has_whole_herd_series,
    next_whole_herd_round_date,
    series_round_programme,
)
from .tasks import complete_task, lock_manual_task_queue
from .vaccine_course import VACCINATION_SESSION_DAYS, next_vaccination_session
from .vaccine_deferrals import FMD_CLOSTRIDIAL_PROGRAMMES
from .young_stock import (
    KIDS_ROUND_GIVE_FROM_DAY,
    CourseStep,
    course_steps,
    give_from_day,
    load_course,
    month_anchor,
    next_month_round_takes,
    second_dose_issued_in,
    step_asking,
    with_early_courses,
    young_stock_round_identity,
)

_logger = logging.getLogger("goatfarm.cadence")

# Sweep safety bounds: every query this module runs is either an indexed
# LIMIT-1 existence probe or one bounded scan, because the background sweep
# walks every farm on a short interval.
_MAX_BUCK_SCAN = 500
_BUCK_ROTATION_LOOKBACK_DAYS = 365
# A missed seasonal round is only worth resurrecting while it is still the
# series' current cycle: an FMD gap from 18 months ago is stale history (the
# animal-level schedule has moved on), not an actionable duty.
_BACKFALL_MAX_AGE_DAYS = 365
# Interval-round dedupe probes this far AHEAD of today as well as back over
# the lookback: an operator-scheduled same-category round due next week must
# suppress today's auto round, or the board grows a duplicate pair.
_INTERVAL_FORWARD_DEDUPE_DAYS = 30
# The young-stock rounds share the kids' pens with each other and with kids
# just under the age: a kids' round and a booster round are declared on the
# same 1st, so a kid the kids' round doses has "had one" dose the next day
# though its booster is weeks off. Their titles name who to dose too.
_YOUNG_STOCK_FIRST_DOSE_TITLE = (
    "Kids' first vaccinations at {age_months} months ({month} {year}): {components}"
    " — listed kids only (younger kids get theirs in a later month's round)"
)
# dated-repeats-and-young-stock-guards (register KNOWN-GAP): the booster round
# is the 'booster and repeat round' (its key kept), which also lists the dated
# repeats of boosted FMD and ET courses; the second-dose round gives the kids'
# second PPR and Goat Pox at 7 months (register Q6, Q17). Each title fits
# MAX_TASK_TITLE_LENGTH with every month name and programme
# (tests/test_dated_repeats_young_stock.py).
_YOUNG_STOCK_BOOSTER_TITLE = (
    "Booster and repeat round ({month} {year}): {components} — listed animals only "
    "(their second dose or a dated repeat is due; animals first dosed in the last few "
    "weeks are not due yet)"
)
_YOUNG_STOCK_SECOND_DOSE_TITLE = (
    "Kids' second PPR and goat pox at {age_months} months ({month} {year}): {components}"
    " — listed kids only (first dosed young; a kid missing one of them gets its first dose)"
)

_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

# herd-vaccines-01-cadence (register Q1, Q5, Q17, CAL-FMD, CAL-ET-HS,
# CAL-GOAT-POX): the whole-herd vaccine rounds are herd_series
# .WHOLE_HERD_SERIES, one source for the calendar and the credit: a round on
# every series date of a programme the farm runs that has a round key, with
# that programme as its one server-owned component (calendar_round_args).
# FMD on 1 March and 1 September; the 1 May round asks ET only (its key,
# et_hs_premonsoon_round, kept for its identity; gated at ET's 2 months);
# PPR and Goat Pox on 15 December, issued from the 15th. There is no
# November Goat Pox round and no anniversary PPR round. The whole-herd rounds
# leave kids to the young-stock course (health-03: below the first-dose age,
# or due that dose in a kids' round), so their titles name who to dose: the
# listed animals, never a whole pen. No title names another programme, holds
# 'ET + TT' or 'vaccinate ' (the record form's target prefill reads them),
# and each fits 120 characters with every month name
# (tests/test_herd_vaccines_01_cadence.py).
_SERIES_ROUND_TITLES: dict[str, str] = {
    "fmd_vaccination_round": (
        "FMD vaccination round ({month} {year}) — listed animals only "
        "(young kids get it in the kids' rounds); "
        "close via a bucket/batch vaccine health event"
    ),
    "et_hs_premonsoon_round": (
        f"{PREMONSOON_ET_ROUND_TITLE} ({{year}}) — listed animals only "
        "(young kids get it in the kids' rounds); finish by 31 May"
    ),
    "ppr_vaccination_round": (
        "PPR round ({month} {year}) — listed animals only (young kids get it in the kids' rounds)"
    ),
    "goat_pox_round": (
        "Goat Pox round ({month} {year}) — listed animals only "
        "(young kids get it in the kids' rounds)"
    ),
}
# The PPR series' key (the gap report and the go-live repair read it).
_PPR_TITLE_KEY = "ppr_vaccination_round"
if WHOLE_HERD_SERIES["PPR"].round_key != _PPR_TITLE_KEY:  # pragma: no cover
    raise RuntimeError("the PPR series key moved: update _PPR_TITLE_KEY")

_CalendarRound = tuple[int, TaskCategory, str, str]


def series_calendar_rounds(enabled: frozenset[str] = frozenset()) -> tuple[_CalendarRound, ...]:
    """(month, VACCINE, round key, title template) for every series date of a
    programme the farm runs (has_whole_herd_series, the credit's own test:
    a conditional programme only when ``enabled`` names it) that has a round
    key, in WHOLE_HERD_SERIES order. herd-vaccines-02-conditional gives the
    conditional series their keys and titles with the farm's switch."""
    rounds: list[_CalendarRound] = []
    for programme, series in WHOLE_HERD_SERIES.items():
        if series.round_key is None or not has_whole_herd_series(programme, enabled=enabled):
            continue
        template = _SERIES_ROUND_TITLES[series.round_key]
        rounds.extend(
            (month, TaskCategory.VACCINE, series.round_key, template)
            for month, _day in series.dates
        )
    return tuple(rounds)


def calendar_round_day(title_key: str, month: int) -> int:
    """The day of ``month`` a calendar round of ``title_key`` comes: its
    series date's (15 for the December PPR and Goat Pox rounds), else the 1st
    (FMD, ET and every worm check)."""
    programme = series_round_programme(title_key)
    series = WHOLE_HERD_SERIES.get(programme) if programme is not None else None
    if series is not None and series.round_key == title_key:
        for series_month, day in series.dates:
            if series_month == month:
                return day
    return 1


def calendar_round_args(title_key: str, occurrence: date, due: date) -> dict[str, object]:
    """A calendar round's server-owned args: the occurrence's English month
    name and year (its identity: _herd_round_occurrence_exists), its due date,
    and for a series round its one component, the series' programme
    (services/health.programme_components_for_task holds it to the key)."""
    args: dict[str, object] = {
        "month": _MONTH_NAMES[occurrence.month - 1],
        "year": occurrence.year,
        "due_date": due.isoformat(),
    }
    programme = series_round_programme(title_key)
    if programme is not None and WHOLE_HERD_SERIES[programme].round_key == title_key:
        args["components"] = [programme]
    return args


# (calendar month, task category, title key, title template). Herd-level
# rounds. A round's identity is server-owned: its title key plus the
# occurrence's ``year`` and ``month`` in title_args (see
# _herd_round_occurrence_exists). The English title also names the year
# (and, for the twice-yearly and December rounds, the month) for readers,
# but it is display text only — never the dedupe key. The title key + args
# let clients localize the duty while ``title`` stays the English fallback.
#
# The calendar has no January round (cadence-jan27, the owner's research
# register of 18 December 2026). The 1 January CCPP round is gone (CAL-CCPP,
# Q5): no CCPP vaccine is licensed in India, and the round listed every
# animal, newborns included; its key stays a herd series for history
# (RETIRED_HERD_ROUND_KEYS). The 1 January whole-herd drench is gone too
# (Q8, CAL-DEWORMING): no goat is drenched because a date has come.
#
# health-08-worm-checks (Q8, CAL-DEWORMING): worm checks, not calendar
# drenches. On 1 June, 1 August and 1 October every pen (the June round's
# old key, deworming_round, kept for its history and dedupe), and on
# 1 February the pre-kidding check of the late-pregnant, kidding, nursing and
# kid pens (health_rounds.WORM_CHECK_PENS): FAMACHA and the Five Point Check
# for every listed goat (2 months and older), one pooled dung sample per pen,
# and a drench only for the goats and pens the rules pick (the herd-round
# panel's worm-check guide gives the pen egg limits). From June to October a
# worm check is also that fortnight's FAMACHA scoring of every goat from
# 1 month (Q8, CAL-FAMACHA; _ensure_famacha_rounds): the kids under 2 months
# and the goats in purchase-batch quarantine it does not list are scored
# too, as its title, the guide and the round panel say, while it lists and
# pen-drenches goats from 2 months only. Each is worked by the 5th (kid pens
# by the 3rd), 24 or more days before the 1 March and 1 September FMD rounds
# (DEWORM_TO_VACCINE_PLAN_DAYS, 15). A worm check is issued only in its own
# month (WORM_CHECK_ROUND_KEYS in _ensure_calendar_rounds): a check of a
# month already past is history, never an overdue duty. The every-pen title
# fits MAX_TASK_TITLE_LENGTH with every month name (196 characters for
# September), so no future check month can overflow the title column and
# roll back the farm's sweep. The 1 October check's drench by the 5th is 71
# days before the 15 December PPR and Goat Pox rounds.
_WORM_CHECK_TITLE = (
    "Worm check ({month} {year}) — FAMACHA and Five Point Check, every goat from 1 month "
    "(list: 2 months+); one pooled dung sample per pen; deworm only by the rules: "
    "kid pens by the 3rd, all by the 5th"
)
_PREKIDDING_WORM_CHECK_TITLE = (
    "Pre-kidding worm check ({month} {year}) — late-pregnant, kidding, nursing and kid pens: "
    "FAMACHA, one pooled dung sample per pen; deworm at 200 eggs/g (kid pens 400): "
    "kid pens by the 3rd, all by the 5th"
)
_CALENDAR_ROUNDS: tuple[_CalendarRound, ...] = (
    # The whole-herd vaccine rounds: FMD 3 and 9, ET 5, PPR 12, Goat Pox 12.
    *series_calendar_rounds(),
    (2, TaskCategory.DEWORMING, PREKIDDING_WORM_CHECK_KEY, _PREKIDDING_WORM_CHECK_TITLE),
    (6, TaskCategory.DEWORMING, WORM_CHECK_ROUND_KEY, _WORM_CHECK_TITLE),
    (8, TaskCategory.DEWORMING, WORM_CHECK_ROUND_KEY, _WORM_CHECK_TITLE),
    (10, TaskCategory.DEWORMING, WORM_CHECK_ROUND_KEY, _WORM_CHECK_TITLE),
)

# health-08-worm-checks (CAL-ECTOPARASITE): the external-parasite check on
# 1 February (end of winter, before the heat) and 1 October (end of the
# monsoon's tick season, before winter's lice and mange), in place of the
# 182-day spray round of every goat ("ectoparasite_spray_round", which named
# Butox). Every goat is looked over; only infested goats and their pen-mates
# are treated, with a synthetic pyrethroid (deltamethrin, cypermethrin,
# flumethrin), never an organophosphate (levamisole's toxicity rises with
# them), on a dry, mild morning; a late-pregnant doe is only spot-treated.
# The title is the sprayer's only text on this plain duty, so it keeps the
# label cautions: ICAR-CIRG's 9-11 am, and IIL Tikkil's 'Do not treat ill,
# weak, exhausted or thirsty animals' (at most 199 characters for any
# month). The test dip, the organophosphate caution and the acaricide's
# withdrawal live in the medicine register (models/medicine_reference.py,
# services/medicines.py: a treatment record naming an acaricide shows the
# procedure and, for a pen, the test dip; an organophosphate or amitraz is
# cautioned; cypermethrin holds 3 days, others by the label rule). The duty
# carries a 'Record a treatment' link (api/_shared.task_treatment_record_url).
# A plain duty, not a herd round: no programme, no list. Issued in its own
# month only, like the worm checks it shares a handling with.
#
# medicine-fu-01 (OD-7, pa-27 part 2): a pen's treatment for ticks counts 5
# goats' ticks before treating and leaves a recheck duty for days 5 to 7
# (services/tick_checks); a recorded failure moves the farm's tick drug from
# the pyrethroids to amitraz, then to the drug the vet names. The title then
# names that drug ('amitraz only', 'vet's drug only'): the sweep stores the
# variant (title_args.acaricide) when it issues the duty, reading the tick
# state only then, and task_out shows the current variant on every PENDING
# check (ectoparasite_check_display; no refresh pass). The withdrawal floors
# of the acaricides and tick fever medicines live in the medicine register.
ECTOPARASITE_CHECK_ROUND_KEY = "ectoparasite_check_round"
_ECTOPARASITE_CHECK_TITLE = (
    "External parasite check ({month} {year}) — check every goat for ticks, lice and mange; "
    "pyrethroid only on infested goats + pen-mates, dry mild 9-11 am, not sick/thirsty; "
    "late-pregnant does: spot only"
)
# The weather, health and spot-only clauses are the register's rules for any
# acaricide (CAL-ECTOPARASITE; ICAR-CIRG 9-11 am); amitraz's own label limits
# are in the acaricide procedure ('by its label').
_ECTOPARASITE_CHECK_TITLE_AMITRAZ = (
    "External parasite check ({month} {year}) — check every goat for ticks, lice and mange; "
    "amitraz only on infested goats + pen-mates, dry mild 9-11 am, not sick/thirsty; "
    "late-pregnant does: spot only"
)
_ECTOPARASITE_CHECK_TITLE_VET = (
    "External parasite check ({month} {year}) — check every goat for ticks, lice and mange; "
    "vet's drug only on infested goats + pen-mates, dry mild 9-11 am, not sick/thirsty; "
    "late-pregnant does: spot only"
)


def ectoparasite_check_title(drug: str) -> tuple[str, str | None]:
    """The external-parasite check's title template for the farm's tick drug
    (PYRETHROID: the register's base title, byte for byte) and the
    title_args.acaricide it stores (None for the base)."""
    if drug == "AMITRAZ":
        return _ECTOPARASITE_CHECK_TITLE_AMITRAZ, "AMITRAZ"
    if drug == "VET":
        return _ECTOPARASITE_CHECK_TITLE_VET, "VET"
    return _ECTOPARASITE_CHECK_TITLE, None


def ectoparasite_check_display(
    task: Task, drug: str | None
) -> tuple[str, dict[str, object]] | None:
    """The title and args a PENDING external-parasite check shows in the
    farm's current tick state (``drug``; None: not read), or None to show the
    stored ones (another duty, a closed check, a row without its month)."""
    if (
        drug is None
        or task.title_key != ECTOPARASITE_CHECK_ROUND_KEY
        or task.status != TaskStatus.PENDING.value
    ):
        return None
    month = task.title_args.get("month")
    year = task.title_args.get("year")
    if month is None or year is None:
        return None
    template, acaricide = ectoparasite_check_title(drug)
    args = {key: value for key, value in task.title_args.items() if key != "acaricide"}
    if acaricide is not None:
        args["acaricide"] = acaricide
    return template.format(month=month, year=year), args


_CALENDAR_CHECKS: tuple[_CalendarRound, ...] = (
    (2, TaskCategory.SPRAYING, ECTOPARASITE_CHECK_ROUND_KEY, _ECTOPARASITE_CHECK_TITLE),
    (10, TaskCategory.SPRAYING, ECTOPARASITE_CHECK_ROUND_KEY, _ECTOPARASITE_CHECK_TITLE),
)

# (task category, lookback days, title key, title). Interval rounds fire when
# the farm has no duty of that category due inside the window (lookback days
# behind today through _INTERVAL_FORWARD_DEDUPE_DAYS ahead of it). The
# 182-day spray round became the external-parasite check above and the
# 30-day FAMACHA round the seasonal one below (health-08-worm-checks).
_IntervalRound = tuple[TaskCategory, int, str, str]
_INTERVAL_ROUNDS: tuple[_IntervalRound, ...] = (
    (
        TaskCategory.HOOF_TRIMMING,
        182,
        "hoof_trimming_round",
        "Hoof trimming round (6-monthly) — trim all ages, heel to toe",
    ),
    (
        TaskCategory.DISINFECTION,
        91,
        "shed_disinfection_round",
        "Shed disinfection round — disinfect + lime; extra attention to kidding pens",
    ),
    (
        TaskCategory.WEIGHING,
        30,
        "monthly_weighing_round",
        "Monthly weighing round — record weights; grow-out buckets first",
    ),
)

# health-08-worm-checks (CAL-FAMACHA, decided 18 December 2026): FAMACHA and
# the Five Point Check (eyelid, jaw, body score, tail and nose) every
# FAMACHA_ROUND_DAYS. From 1 June to 31 October (FAMACHA_WET_SEASON_MONTHS,
# Nizamabad's rains and the barber's pole worm season) every goat from 1
# month of age; from 1 November to 31 May the late-pregnant, kidding and
# nursing pens (FAMACHA_DOE_PENS) every 14 days and every pen every
# FAMACHA_ALL_PENS_DRY_SEASON_DAYS, from 2 months. A worm check that was not
# skipped is that fortnight's scoring (a skipped one scored nobody):
# deworming_round for every pen, from June to October every goat from
# 1 month, the ones it does not list too; the pre-kidding check for the doe
# pens. ACSRPC/WormX: every 2 weeks in the peak season, 3-4 weeks outside
# it, and does around kidding more often. The titles carry the drench rules,
# the doe pens' levamisole ban and the nose rule (a FAMACHA duty's title is
# the only text the scorer sees on the tablet); stored scores, the weekly
# rescore of a pen with more than 10% at 4-5, the cull list and the Bakrid
# males' last routine scoring 28 days before Bakrid are tst-scores'. The VET
# preset gets the duty (permissions.TASK_CATEGORY_ROLE_MAP), as before.
FAMACHA_ROUND_DAYS = 14
FAMACHA_ALL_PENS_DRY_SEASON_DAYS = 28
FAMACHA_WET_SEASON_MONTHS: frozenset[int] = frozenset({6, 7, 8, 9, 10})
FAMACHA_DOE_PENS: tuple[str, ...] = (
    Bucket.PREGNANCY_LATE.value,
    Bucket.DELIVERY.value,
    Bucket.RECOVERY.value,
)
# A scoring already due within this many days ahead (a restored or
# hand-moved row) stands for today's: FAMACHA duties are never created by
# hand (the manual-duty endpoint takes FEED, CLEANING and OTHER only).
_FAMACHA_FORWARD_DAYS = 7
FAMACHA_ROUND_KEY = "famacha_round"
FAMACHA_WET_SEASON_ROUND_KEY = "famacha_wet_season_round"
FAMACHA_DOE_PENS_ROUND_KEY = "famacha_doe_pens_round"
# CAL-FAMACHA: a runny nose with fever may be PPR, a scheduled disease
# under the PCICDA Act 2009, reported the same day: isolate the goat and tell
# the owner at once. Every FAMACHA title ends with it, and the worm-check
# guide gives the full rule (temperature, mouth sores, scours). Never write
# PPR in a FAMACHA title: health.template_names_for_task would then map the
# duty to the PPR programme.
FAMACHA_NOSE_RULE = "runny nose + fever: isolate, report"
_FAMACHA_TITLES: dict[str, str] = {
    # From 1 June to 31 October: every goat from 1 month. A kid under 2
    # months is drenched only at 4-5 or with bottle jaw (CAL-FAMACHA).
    FAMACHA_WET_SEASON_ROUND_KEY: (
        "FAMACHA and Five Point Check, from 1 month: deworm 4-5, bottle jaw; 2 months+: "
        "body score under 2, 3 if under 18 months, buck, near kidding/nursing, thin, "
        f"scouring; {FAMACHA_NOSE_RULE}"
    ),
    # From 1 November to 31 May, every 28 days: every goat from 2 months.
    FAMACHA_ROUND_KEY: (
        "FAMACHA and Five Point Check, from 2 months: deworm 4-5, bottle jaw or body score "
        "under 2; 3 only if under 18 months, a buck, near kidding/nursing, thin, scouring; "
        f"{FAMACHA_NOSE_RULE}"
    ),
    # From 1 November to 31 May, between the all-pen rounds: the does' pens,
    # every goat of which is in a class drenched at 3. 'near kidding' is the
    # late-pregnant and kidding does, from day 100 (the register: no
    # levamisole for PREGNANCY_LATE or DELIVERY does); a nursing doe may still
    # have levamisole.
    FAMACHA_DOE_PENS_ROUND_KEY: (
        "FAMACHA and Five Point Check, late-pregnant, kidding and nursing pens, 2 months+: "
        "deworm 3-5, bottle jaw or body score under 2, no levamisole near kidding; "
        f"{FAMACHA_NOSE_RULE}"
    ),
}


def _famacha_title(title_key: str) -> str:
    """The English title of one of the FAMACHA rounds."""
    return _FAMACHA_TITLES[title_key]


# health-08-worm-checks (LITTER-CHECKS, Q6): kid-pen counts in place of a
# per-litter day-100 check. On the 15th of a month whose next month's kids'
# round gives a kid in a kid pen its 4-month vaccines (the course's first-dose
# step with FMD, PPR and Goat Pox), when the kid pens were last counted (a
# worm check, of any kind, that listed a goat now in a kid pen) more than
# KID_PEN_COUNT_MAX_AGE_DAYS before that 15th: one pooled dung sample per kid
# pen, so a pen at its 400 eggs per gram is drenched at least 7 days before
# the live vaccines (H08-GAP). A herd round of the kid pens' goats from 2
# months, credited with nothing earlier, like every worm check.
KID_PEN_COUNT_DAY = 15
KID_PEN_COUNT_MAX_AGE_DAYS = 75
_KID_PEN_WORM_COUNT_TITLE = (
    "Kid-pen worm count ({month} {year}) — FAMACHA and one pooled dung sample per kid pen; "
    "deworm a pen at 400 eggs/g or more, at least 7 days before next month's 4-month vaccines"
)


def _kid_pen_worm_count_title(month_name: str, year: int) -> str:
    return _KID_PEN_WORM_COUNT_TITLE.format(month=month_name, year=year)


# Programme identities of the herd-level vaccination/deworming rounds this
# module issues. Retention keeps herd-level rows with these keys (and their
# health-round target/coverage/exclusion evidence) past the ordinary
# terminal-task purge, until ``retention_cadence_round_days``: they are the
# only record that an occurrence already happened, so purging one re-issues
# a round the herd already received. Every new herd round series must be
# registered here, including the young-stock course rounds (health-03): they
# are the kids' vaccination evidence (targets, coverage, exclusion reasons).
# A purchase batch's quarantine catch-up round (hfu-02, issued by its
# release in services/health_rounds.py) is the batch's CCPP/HS evidence and
# the record that its catch-up was issued, so it is kept the same way, and
# so is the catch-up round a voided health record issues (hfu-09,
# services/health_void.py): it is the evidence of the dose asked again.
#
# A series the cadence no longer issues stays registered, by name, in
# RETIRED_HERD_ROUND_KEYS: its rows on a farm's board are still the record
# of the rounds that ran and of the animals dosed or excluded in them.
# ccpp_round is the January CCPP round removed by cadence-jan27 (register
# CAL-CCPP: "key kept for history").
RETIRED_HERD_ROUND_KEYS: frozenset[str] = frozenset({"ccpp_round"})
CADENCE_HERD_ROUND_KEYS: frozenset[str] = frozenset(
    {title_key for _month, _category, title_key, _template in _CALENDAR_ROUNDS}
    # herd-vaccines-01-cadence: every round key of the series table, a
    # conditional series' included (its rounds come with
    # herd-vaccines-02-conditional's switch), and a farm's first PPR and Goat
    # Pox rounds (the record of which goats they listed: no later first
    # round asks them again).
    | {series.round_key for series in WHOLE_HERD_SERIES.values() if series.round_key is not None}
    | set(FIRST_ROUND_KEYS.values())
    # health-08-worm-checks: the kid-pen count is a herd worm-check series
    # too (its targets and the drenches or exclusions recorded on them).
    | {KID_PEN_WORM_COUNT_KEY}
    | RETIRED_HERD_ROUND_KEYS
    | YOUNG_STOCK_ROUND_KEYS
    | {QUARANTINE_CATCH_UP_ROUND_KEY, VOID_CATCH_UP_ROUND_KEY}
    # herd-round-deferrals-and-spacing: the owed-dose rounds are a cadence
    # herd series too (their targets, doses and exclusions are the record of
    # who was owed what).
    | {OWED_DOSE_SESSION_ROUND_KEY}
)
# herd-round-deferrals-and-spacing (R27): the worm-check months (the
# DEWORMING calendar rounds': February, June, August and October). On the 1st
# of one of them the owed PPR, Goat Pox, FMD, HS and CCPP doses wait for the
# 15th, at least 10 days after the drench-by-the-5th (register H08-GAP).
WORM_CHECK_MONTHS: frozenset[int] = frozenset(
    month
    for month, category, _key, _title in _CALENDAR_ROUNDS
    if category == TaskCategory.DEWORMING
)

_DAILY_MORNING_FEED_TITLE_KEY = "morning_feed_routine"
_DAILY_MORNING_FEED_TITLE = (
    "Morning routine: sweep bunks before the 6:30 AM feeding; check and refill water troughs"
)
# Deccan summer: lactating does drink 10–15 L/day, so the troughs are checked
# on their own daily duty, not just as a line inside the feed routine.
_DAILY_WATER_CHECK_TITLE_KEY = "daily_water_check"
_DAILY_WATER_CHECK_TITLE = (
    "Water check: clean and fill all troughs morning and evening (lactating does need 10–15 L/day)"
)


def _month_bounds(reference: date) -> tuple[date, date]:
    """First and last calendar day of ``reference``'s month."""
    last_day = calendar.monthrange(reference.year, reference.month)[1]
    return reference.replace(day=1), reference.replace(day=last_day)


def _latest_occurrence(round_month: int, reference: date, day: int = 1) -> date:
    """The date of a round series' most recent occurrence.

    Each calendar entry is a yearly series (FMD-March, FMD-September, the May
    ET round, the 15 December PPR and Goat Pox rounds, …) on ``day`` of
    ``round_month`` (calendar_round_day): its latest occurrence is this
    year's once ``reference`` has reached that day, otherwise last year's.
    From 1 to 14 December the December rounds' latest occurrence is last
    year's.
    """
    year = (
        reference.year
        if (reference.month, reference.day) >= (round_month, day)
        else (reference.year - 1)
    )
    return date(year, round_month, day)


async def _task_exists(db: AsyncSession, farm_id: int, *conditions: ColumnElement[bool]) -> bool:
    """Bounded indexed existence probe for one dedupe key."""
    probe = (
        await db.execute(select(Task.id).where(Task.farm_id == farm_id, *conditions).limit(1))
    ).scalar_one_or_none()
    return probe is not None


async def _farm_has_active_animals(db: AsyncSession, farm_id: int) -> bool:
    probe = (
        await db.execute(
            select(Animal.id)
            .where(Animal.farm_id == farm_id, Animal.status == AnimalStatus.ACTIVE.value)
            .limit(1)
        )
    ).scalar_one_or_none()
    return probe is not None


async def _farm_earliest_introduction(
    db: AsyncSession, farm_id: int, timezone_name: str = DEFAULT_BUSINESS_TIMEZONE
) -> date | None:
    """Earliest farm-local date the farm provably held animals, or ``None``.

    One statement, two indexed scalar subqueries (the same sweep pass, no
    per-round probing): ``min(Animal.created_at)`` over every historical
    status — a since-sold or dead animal still proves stock stood — and
    ``min(PurchaseBatch.date)``, because a recorded batch can predate its
    animal rows when the animals are written asynchronously after the
    purchase. ``created_at`` is a naive-UTC instant while the sweep decides
    in the farm's business calendar, so it is converted with
    ``business_date`` in ``timezone_name`` (the farm's zone): an animal
    registered at 01:30 IST on 1 April is UTC 31 March, and taking the plain
    UTC date put the farm's first stock in March, handing the new herd
    March's round as an overdue duty. The batch date is already a farm date.
    """
    first_animal_at, first_batch_on = (
        await db.execute(
            select(
                select(func.min(Animal.created_at))
                .where(Animal.farm_id == farm_id)
                .scalar_subquery()
                .label("first_animal"),
                select(func.min(PurchaseBatch.date))
                .where(PurchaseBatch.farm_id == farm_id)
                .scalar_subquery()
                .label("first_batch"),
            )
        )
    ).one()
    first_animal_on = (
        business_date(first_animal_at, timezone_name) if first_animal_at is not None else None
    )
    candidates = [day for day in (first_animal_on, first_batch_on) if day is not None]
    return min(candidates) if candidates else None


async def _herd_round_occurrence_exists(
    db: AsyncSession,
    farm_id: int,
    *,
    category: TaskCategory,
    title_key: str,
    occurrence: date,
) -> bool:
    """Whether the farm already holds this herd round occurrence, in any status.

    The identity is server-owned, never free text: a herd-level row (no
    animal, no purchase batch) of the same category and programme
    ``title_key`` whose title_args name the occurrence's year and month, due
    inside that month. The args are compared as text (``->>``), never cast,
    so a malformed legacy value cannot fail the sweep. Any status counts: a
    round the farm SKIPPED still stands for its occurrence and is not
    re-issued.

    Legacy fallback: herd-level rows from before title keys existed
    (``title_key IS NULL``) keep the historical rule — same category, due in
    the month, title containing the year — which preserves pre-key history
    and restored operator rows. Per-animal duties (the pre-kidding ET+TT
    duty names the doe's tag, e.g. 'NZB-2026-014'), purchase-batch duties
    ('[Batch #2026] …') and other keyed programmes (a farm's first PPR round
    carries the year in its session date) can therefore never stand in for
    a herd round: under the old substring rule any of them silently removed
    the whole herd's FMD, ET, Goat Pox, CCPP or deworming round, and the late
    backfill re-ran the same probe so the round never came back.
    """
    month_start, month_end = _month_bounds(occurrence)
    return await _task_exists(
        db,
        farm_id,
        Task.category == category.value,
        Task.animal_id.is_(None),
        Task.purchase_batch_id.is_(None),
        Task.due_date >= month_start,
        Task.due_date <= month_end,
        or_(
            and_(
                Task.title_key == title_key,
                Task.title_args["year"].as_string() == str(occurrence.year),
                Task.title_args["month"].as_string() == _MONTH_NAMES[occurrence.month - 1],
            ),
            and_(
                Task.title_key.is_(None),
                Task.title.contains(str(occurrence.year), autoescape=True),
            ),
        ),
    )


async def _materialize_herd_round(
    db: AsyncSession,
    farm_id: int,
    title: str,
    due: date,
    category: TaskCategory,
    *,
    title_key: str,
    title_args: dict[str, object],
    snapshot_day: date,
) -> Task | None:
    """Add one herd-level round duty and snapshot the animals it covers.

    The single creation path for every cadence herd round (calendar, a
    farm's first PPR and Goat Pox rounds, the young-stock course and the
    owed-dose sessions): the declared target snapshot is taken under the
    caller's per-farm sweep lock in the same transaction as the duty itself.
    Nothing is created (``None``) while the round's own cohort is empty — no
    animal outside batch quarantine (health-02), or only kids below its
    course programmes' first-dose age and animals the young-stock course
    takes care of (health-03): such a round could never be completed. A
    calendar occurrence is then picked up by the late backfill, a first
    round by a later session, and a young-stock step by next month's window.

    Recent qualifying doses are pre-credited at the snapshot. A round every
    target of which is already covered — a batch released after its
    protocol PPR or deworming dose, say — is closed at once, attributed to
    nobody: it anchors its occurrence without asking the crew to dose the
    same animals again, and its coverage rows
    point at the real events that satisfied it. A lone priming dose of a
    booster programme (the protocol's FMD, ET+TT or Goat Pox) is credited
    only while its booster date is still ahead; from that date the round's
    dose is that animal's booster. A vet-set next-due date on the animal's
    latest dose likewise ends its credit on that date, as on the schedule,
    and on a completed course lengthens it only up to the programme's next
    whole-herd round less 28 days: no duty asks a dated repeat on its date
    yet, so a date short of that round is asked now (hfu-08 verification
    round 1; see precredit_recent_coverage). A dose dated on the snapshot
    day itself is the round's own dose and counts whatever its date, and so
    does one given while the round is open (credit_open_rounds; round 2);
    a juvenile PPR or Goat Pox dose's date counts while it is after the
    snapshot day, until the animal is 7 months old.
    """
    # The cohort rule reads only the duty's server-owned identity, so an
    # unsaved row describes it exactly (the same rule the snapshot applies).
    planned = Task(
        farm_id=farm_id,
        title=title,
        due_date=due,
        category=category.value,
        title_key=title_key,
        title_args=dict(title_args),
    )
    if not await round_cohort_has_members(
        db, await round_cohort_for_task(db, planned), snapshot_day
    ):
        return None
    task = await _add_task(
        db, farm_id, title, due, category, title_key=title_key, title_args=title_args
    )
    await db.flush()
    round_ = await ensure_round_snapshot(db, task, snapshot_day=snapshot_day)
    if await round_is_complete(db, round_):
        await complete_task(db, task, None)
    return task


async def _ensure_calendar_rounds(
    db: AsyncSession,
    farm_id: int,
    reference: date,
    backfill_floor: date,
    *,
    round_eligible: bool = True,
) -> bool:
    """Seasonal vaccination/deworming rounds due in ``reference``'s month.

    Nothing is created while the farm has no round-eligible animal (its only
    stock is a purchase batch still in quarantine, which the batch protocol
    covers): such a round could never be completed. The occurrence is not
    lost — once animals leave quarantine, the late-backfill path below
    materializes it and pre-credits the protocol doses that complete a
    course (PPR, deworming), and a booster programme's lone protocol dose
    while its booster date is still ahead; a round declared on or after
    that date gives the released animals their booster instead. Likewise a
    round whose own cohort is empty (health-03: only kids below its course
    programmes' first-dose age, or animals the young-stock course takes care
    of) is not created yet; the late backfill issues it once someone can
    join it.

    Dedupe is the round's server-owned identity (see
    _herd_round_occurrence_exists): one herd-level row per (programme
    title_key, month, year), in any status, so a round appears once per
    occurrence across every sweep, last year's round never blocks this one,
    and no per-animal, per-batch or other-programme duty can stand in for it.

    A round whose month passed without a sweep visit is not silently dropped:
    the series' latest occurrence is materialized late (due at that month's
    end, so it surfaces as overdue) when it is still inside the backfill
    window and the farm already had animals. Rounds older than that — or from
    before the farm's first animal was introduced — stay history; one late
    round per series is ever pending, because the probe finds the late copy
    on the next load. The probe reads only task rows, so these rows must
    outlive their cycle: retention keeps CADENCE_HERD_ROUND_KEYS herd rows
    until ``retention_cadence_round_days`` (docs/data-retention.md).

    A worm check (WORM_CHECK_ROUND_KEYS, health-08-worm-checks) is issued in
    its own month only, never late: it is a check of the pens as they stand
    before a kidding window or in the rains, and a check of a month already
    past (a June check found in September) is history, not an overdue duty.
    The month's check still comes on the first sweep that finds someone to
    list, so a new farm gets it the day it records its first goats.

    herd-vaccines-01-cadence: a round comes on its series day of the month
    (calendar_round_day): the December PPR and Goat Pox rounds from the
    15th, never on the 1st to the 14th (then their latest occurrence is last
    year's, issued late only by the backfill rule above). Each series round
    declares its one component (calendar_round_args).
    """
    if not round_eligible:
        return False
    created = False
    for round_month, category, title_key, title_template in _CALENDAR_ROUNDS:
        occurrence = _latest_occurrence(
            round_month, reference, calendar_round_day(title_key, round_month)
        )
        is_current_month = (occurrence.year, occurrence.month) == (
            reference.year,
            reference.month,
        )
        _month_start, month_end = _month_bounds(occurrence)
        if not is_current_month and (
            month_end < backfill_floor or title_key in WORM_CHECK_ROUND_KEYS
        ):
            continue
        if await _herd_round_occurrence_exists(
            db, farm_id, category=category, title_key=title_key, occurrence=occurrence
        ):
            continue
        month_name = _MONTH_NAMES[occurrence.month - 1]
        title = title_template.format(month=month_name, year=occurrence.year)
        due = reference if is_current_month else month_end
        materialized = await _materialize_herd_round(
            db,
            farm_id,
            title,
            due,
            category,
            title_key=title_key,
            title_args=calendar_round_args(title_key, occurrence, due),
            snapshot_day=reference,
        )
        created |= materialized is not None
    return created


# herd-vaccines-01-cadence (register Q17, CAL-GOAT-POX, Q1): a farm's first
# PPR and Goat Pox rounds, until its first 15 December round of each. The
# English title carries the session's ISO date, as the owed-dose rounds' do
# (the frontend formats it); each fits 120 characters.
_FIRST_ROUND_TITLES: dict[str, str] = {
    "ppr_first_round": (
        "First PPR round ({session}) — listed animals only "
        "(young kids get it in the kids' rounds); next: 15 December"
    ),
    "goat_pox_first_round": (
        "First Goat Pox round ({session}) — listed animals only "
        "(young kids get it in the kids' rounds); next: 15 December"
    ),
}
if set(_FIRST_ROUND_TITLES) != set(FIRST_ROUND_KEYS.values()):  # pragma: no cover
    raise RuntimeError("every first-round key needs its title")
if not set(FIRST_ROUND_KEYS) <= set(DEWORM_GAP_PROGRAMMES):  # pragma: no cover
    # first_round_session's worm-month rule reads DEWORM_GAP_PROGRAMMES.
    raise RuntimeError("a first-round programme is not a drench-gap programme")


def first_round_session(day: date, programme: str) -> bool:
    """A farm's first round of ``programme`` may come on ``day``
    (herd-vaccines-01-cadence): a vaccination session (the 1st or the 15th,
    VACCINATION_SESSION_DAYS), except the 1st of a worm-check month for a
    programme a drench is kept away from (WORM_CHECK_MONTHS,
    DEWORM_GAP_PROGRAMMES: the worm check's drench by the 5th comes first,
    as for the owed doses), and never while the programme's coming
    whole-herd round (next_whole_herd_round_date from the day before, so a
    series day is its own) is PRECREDIT_REACH_TOLERANCE_DAYS (28) days away
    or less: from 17 November to 14 December the 15 December round takes
    the goats. A missed session is not made up: the next one asks."""
    if day.day not in VACCINATION_SESSION_DAYS:
        return False
    if (
        day.day == VACCINATION_SESSION_DAYS[0]
        and day.month in WORM_CHECK_MONTHS
        and programme in DEWORM_GAP_PROGRAMMES
    ):
        return False
    coming = next_whole_herd_round_date(programme, day - timedelta(days=1), None)
    return coming is None or (coming - day).days > PRECREDIT_REACH_TOLERANCE_DAYS


def next_first_round_day(day: date, programme: str) -> date | None:
    """The first day on or after ``day`` a farm's first round of
    ``programme`` may come (first_round_session), or None when the
    programme's coming whole-herd round comes first (the gap report reads
    it: tests tie it to the sweep)."""
    coming = next_whole_herd_round_date(programme, day - timedelta(days=1), None)
    session = next_vaccination_session(day)
    while coming is None or session < coming:
        if first_round_session(session, programme):
            return session
        session = next_vaccination_session(session + timedelta(days=1))
    return None


async def _ensure_first_rounds(
    db: AsyncSession, farm_id: int, reference: date, *, round_eligible: bool = True
) -> bool:
    """A farm's first PPR and Goat Pox rounds (herd-vaccines-01-cadence;
    register Q17, CAL-GOAT-POX).

    Until the farm holds a 15 December round of the programme (its series
    key, a herd-level VACCINE row in any status), each session day
    (first_round_session) issues at most one first round per programme
    (identity: its key and title_args.session, any status). Its list is the
    programme's whole-herd cohort less the goats the first rounds hold
    (health_rounds.first_round_hold_clause: her latest first-round listing
    is on a round nobody skipped, or a person's 'Not eligible' or 'No dose
    owed' about her dose still stands) and the goats another open round
    still asks for the vaccine (health_rounds.first_round_clause), so a herd
    recorded in parts is asked as it is recorded and no goat twice. It is
    issued only when some member is not already covered by the reach rule
    (round_cohort_has_uncredited_member): a herd whose goats are all covered
    gets no round closed at once. Credit, the one deferral rule and the
    close-at-once rule are every herd list's. It is never a 'next' round
    (herd_series.next_whole_herd_round_date).

    Runs after this sweep's calendar and young-stock rounds (a goat a kids'
    round asks this month is left to it) and before the owed-dose sessions
    (which leave goats another open round asks to that round).
    """
    if not round_eligible:
        return False
    created = False
    for programme, title_key in FIRST_ROUND_KEYS.items():
        if not first_round_session(reference, programme):
            continue
        series_key = WHOLE_HERD_SERIES[programme].round_key
        herd_level = (
            Task.category == TaskCategory.VACCINE.value,
            Task.animal_id.is_(None),
            Task.purchase_batch_id.is_(None),
        )
        if await _task_exists(db, farm_id, *herd_level, Task.title_key == series_key):
            continue
        if await _task_exists(
            db,
            farm_id,
            *herd_level,
            Task.title_key == title_key,
            Task.title_args["session"].as_string() == reference.isoformat(),
        ):
            continue
        title = _FIRST_ROUND_TITLES[title_key].format(session=reference.isoformat())
        title_args: dict[str, object] = {
            "session": reference.isoformat(),
            "due_date": reference.isoformat(),
            "components": [programme],
        }
        planned = Task(
            farm_id=farm_id,
            title=title,
            due_date=reference,
            category=TaskCategory.VACCINE.value,
            title_key=title_key,
            title_args=dict(title_args),
        )
        if not await round_cohort_has_uncredited_member(
            db, await round_cohort_for_task(db, planned), reference
        ):
            continue
        materialized = await _materialize_herd_round(
            db,
            farm_id,
            title,
            reference,
            TaskCategory.VACCINE,
            title_key=title_key,
            title_args=title_args,
            snapshot_day=reference,
        )
        created |= materialized is not None
    return created


async def _ensure_interval_rounds(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """Husbandry rounds whose cadence is a lookback window, not a calendar month.

    Dedupe: any task of the category (any status/title) due inside the window
    — the lookback ending today, extended _INTERVAL_FORWARD_DEDUPE_DAYS ahead
    — counts as the round having been scheduled, so completed history
    suppresses regeneration for the whole interval AND an operator-scheduled
    same-category round due in the coming weeks suppresses today's auto round
    instead of becoming its duplicate.
    """
    created = False
    forward_edge = reference + timedelta(days=_INTERVAL_FORWARD_DEDUPE_DAYS)
    for category, lookback_days, title_key, title in _INTERVAL_ROUNDS:
        window_start = reference - timedelta(days=lookback_days)
        already = await _task_exists(
            db,
            farm_id,
            Task.category == category.value,
            Task.due_date >= window_start,
            Task.due_date <= forward_edge,
        )
        if already:
            continue
        await _add_task(
            db,
            farm_id,
            title,
            reference,
            category,
            title_key=title_key,
            title_args={"due_date": reference.isoformat()},
        )
        created = True
    return created


async def _ensure_calendar_checks(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """The calendar's plain checks due in ``reference``'s month (_CALENDAR_CHECKS:
    the external-parasite check on 1 February and 1 October).

    One herd-level duty per (title key, month, year), in any status: the same
    server-owned identity as a herd round's (_herd_round_occurrence_exists),
    so no other spraying duty stands in for it and a skipped check is not
    issued again. Issued in its own month only, due on the sweep's day; a
    month already past is never issued late.
    """
    created = False
    for round_month, category, title_key, title_template in _CALENDAR_CHECKS:
        if round_month != reference.month:
            continue
        occurrence = reference.replace(day=1)
        if await _herd_round_occurrence_exists(
            db, farm_id, category=category, title_key=title_key, occurrence=occurrence
        ):
            continue
        month_name = _MONTH_NAMES[reference.month - 1]
        args: dict[str, object] = {
            "month": month_name,
            "year": reference.year,
            "due_date": reference.isoformat(),
        }
        if title_key == ECTOPARASITE_CHECK_ROUND_KEY:
            # medicine-fu-01: the farm's tick drug, read only when the check
            # is issued (a sweep that issues nothing reads no tick state).
            from .tick_checks import farm_tick_drug_for

            title_template, acaricide = ectoparasite_check_title(
                await farm_tick_drug_for(db, farm_id)
            )
            if acaricide is not None:
                args["acaricide"] = acaricide
        await _add_task(
            db,
            farm_id,
            title_template.format(month=month_name, year=reference.year),
            reference,
            category,
            title_key=title_key,
            title_args=args,
        )
        created = True
    return created


def _herd_worm_check_clause(title_keys: frozenset[str]) -> ColumnElement[bool]:
    """A herd-level worm-check round of one of ``title_keys``."""
    return and_(
        Task.category == TaskCategory.DEWORMING.value,
        Task.animal_id.is_(None),
        Task.purchase_batch_id.is_(None),
        Task.title_key.in_(sorted(title_keys)),
    )


async def _kid_pens_last_counted(db: AsyncSession, farm_id: int, upto: date) -> date | None:
    """The due date of the latest worm check of any kind, not skipped and due
    on or before ``upto`` (the sweep's day), that listed a goat now in a kid
    pen: the last time the kid pens gave a pooled sample. A check that listed
    no kid-pen goat (every kid under 2 months then) did not count them."""
    kid_pens = list(WORM_CHECK_PENS[KID_PEN_WORM_COUNT_KEY])
    return (
        await db.execute(
            select(func.max(Task.due_date)).where(
                Task.farm_id == farm_id,
                _herd_worm_check_clause(WORM_CHECK_ROUND_KEYS),
                Task.status != TaskStatus.SKIPPED.value,
                Task.due_date <= upto,
                exists(
                    select(HealthRoundTarget.task_id)
                    .join(Animal, Animal.id == HealthRoundTarget.animal_id)
                    .where(
                        HealthRoundTarget.task_id == Task.id,
                        Animal.current_bucket.in_(kid_pens),
                    )
                ),
            )
        )
    ).scalar_one_or_none()


async def _kid_due_live_vaccines_next_month(
    db: AsyncSession, farm_id: int, reference: date
) -> bool:
    """Next month's kids' round would give a round-eligible goat in a kid pen
    its first dose of FMD, PPR or Goat Pox (the course's 4-month step: its
    programmes among DEWORM_GAP_PROGRAMMES), as next_month_round_takes
    decides it on ``reference``."""
    course = await load_course(db)
    names = sorted(
        {
            programme.name
            for step in course_steps(course)
            if step.kind == "first_dose"
            for programme in step.programmes
            if programme.name in DEWORM_GAP_PROGRAMMES
        }
    )
    if not names:
        return False
    loaded = await with_early_courses(db, farm_id, course, names=names)
    # dated-repeats-and-young-stock-guards: next month's 4-month step, on its
    # own round day (the 10th in a worm-check month).
    takes = [
        next_month_round_takes(step_asking(loaded, programme, "first_dose"), programme, reference)
        for programme in loaded
        if programme.name in names
    ]
    probe = (
        await db.execute(
            select(Animal.id)
            .where(
                round_eligibility_clause(farm_id),
                Animal.current_bucket.in_(list(WORM_CHECK_PENS[KID_PEN_WORM_COUNT_KEY])),
                or_(*takes),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return probe is not None


async def _ensure_kid_pen_worm_count(
    db: AsyncSession, farm_id: int, reference: date, *, round_eligible: bool = True
) -> bool:
    """The kid-pen count (KID_PEN_WORM_COUNT_KEY; register LITTER-CHECKS, Q6).

    From the KID_PEN_COUNT_DAY of a month, once per month (the server-owned
    identity, in any status): when the kid pens were last counted more than
    KID_PEN_COUNT_MAX_AGE_DAYS before that day (never, on a new farm) and
    next month's kids' round would give a goat in a kid pen its 4-month
    vaccines. Measured on the 15th, so a later sweep that month does not
    issue the count once a check turns 76 days old. The checks read are
    those due up to the sweep's day: a worm check due after the 15th (a new
    farm's first August check, say) counted the kid pens this month, so no
    count asks them for a second pooled sample. A herd round of the kid pens'
    goats from 2 months, due on the sweep's day; no earlier drench is
    credited. Deferred, like every herd round, while no animal is
    round-eligible.
    """
    if not round_eligible or reference.day < KID_PEN_COUNT_DAY:
        return False
    if await _herd_round_occurrence_exists(
        db,
        farm_id,
        category=TaskCategory.DEWORMING,
        title_key=KID_PEN_WORM_COUNT_KEY,
        occurrence=reference.replace(day=1),
    ):
        return False
    counted_on = reference.replace(day=KID_PEN_COUNT_DAY)
    last = await _kid_pens_last_counted(db, farm_id, reference)
    if last is not None and (counted_on - last).days <= KID_PEN_COUNT_MAX_AGE_DAYS:
        return False
    if not await _kid_due_live_vaccines_next_month(db, farm_id, reference):
        return False
    month_name = _MONTH_NAMES[reference.month - 1]
    materialized = await _materialize_herd_round(
        db,
        farm_id,
        _kid_pen_worm_count_title(month_name, reference.year),
        reference,
        TaskCategory.DEWORMING,
        title_key=KID_PEN_WORM_COUNT_KEY,
        title_args={"month": month_name, "year": reference.year, "due_date": reference.isoformat()},
        snapshot_day=reference,
    )
    return materialized is not None


async def _latest_scoring(
    db: AsyncSession, farm_id: int, scoring: ColumnElement[bool], upto: date
) -> date | None:
    return (
        await db.execute(
            select(func.max(Task.due_date)).where(
                Task.farm_id == farm_id, scoring, Task.due_date <= upto
            )
        )
    ).scalar_one_or_none()


async def _doe_pens_occupied(db: AsyncSession, farm_id: int) -> bool:
    probe = (
        await db.execute(
            select(Animal.id)
            .where(
                Animal.farm_id == farm_id,
                Animal.status == AnimalStatus.ACTIVE.value,
                Animal.current_bucket.in_(list(FAMACHA_DOE_PENS)),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return probe is not None


async def _ensure_famacha_rounds(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """The seasonal FAMACHA round (CAL-FAMACHA), at most one per sweep.

    A scoring is a FAMACHA duty in any status (a skipped round still stands
    for its fortnight, as every interval round's does) or a worm check that
    was not skipped (a skipped check scored nobody), due on or before
    ``reference`` plus _FAMACHA_FORWARD_DAYS. Every pen is scored by an
    all-pen FAMACHA round (a key-less legacy one too) and by the worm check
    of every pen, which from June to October scores every goat from 1 month,
    the young kids and the goats in purchase-batch quarantine it does not
    list too, as its title, the worm-check guide and the round panel say; the
    doe pens also by a doe-pen round and the pre-kidding check. From June to
    October an all-pen round from 1 month comes FAMACHA_ROUND_DAYS after
    every pen was last scored; from November to May an all-pen round from
    2 months comes FAMACHA_ALL_PENS_DRY_SEASON_DAYS after it, and in between
    a doe-pen round FAMACHA_ROUND_DAYS after the doe pens were last scored,
    while a goat stands in one of them. Issued in the worm checks' sweep
    after them, so a worm check declared today is today's scoring.
    """
    horizon = reference + timedelta(days=_FAMACHA_FORWARD_DAYS)
    famacha = Task.category == TaskCategory.FAMACHA.value
    every_pen = or_(
        and_(
            famacha,
            or_(Task.title_key.is_(None), Task.title_key != FAMACHA_DOE_PENS_ROUND_KEY),
        ),
        and_(
            _herd_worm_check_clause(frozenset({WORM_CHECK_ROUND_KEY})),
            Task.status != TaskStatus.SKIPPED.value,
        ),
    )
    last_every_pen = await _latest_scoring(db, farm_id, every_pen, horizon)
    since_every_pen = (reference - last_every_pen).days if last_every_pen is not None else None
    due_key: str | None = None
    if reference.month in FAMACHA_WET_SEASON_MONTHS:
        if since_every_pen is None or since_every_pen >= FAMACHA_ROUND_DAYS:
            due_key = FAMACHA_WET_SEASON_ROUND_KEY
    elif since_every_pen is None or since_every_pen >= FAMACHA_ALL_PENS_DRY_SEASON_DAYS:
        due_key = FAMACHA_ROUND_KEY
    else:
        doe_pens = or_(
            famacha,
            and_(
                _herd_worm_check_clause(
                    frozenset({WORM_CHECK_ROUND_KEY, PREKIDDING_WORM_CHECK_KEY})
                ),
                Task.status != TaskStatus.SKIPPED.value,
            ),
        )
        last_doe_pens = await _latest_scoring(db, farm_id, doe_pens, horizon)
        if (
            last_doe_pens is None or (reference - last_doe_pens).days >= FAMACHA_ROUND_DAYS
        ) and await _doe_pens_occupied(db, farm_id):
            due_key = FAMACHA_DOE_PENS_ROUND_KEY
    if due_key is None:
        return False
    await _add_task(
        db,
        farm_id,
        _famacha_title(due_key),
        reference,
        TaskCategory.FAMACHA,
        title_key=due_key,
        title_args={"due_date": reference.isoformat()},
    )
    return True


async def _young_stock_occurrence_exists(
    db: AsyncSession, farm_id: int, step: CourseStep, anchor: date
) -> bool:
    """Whether this month's round of one course step exists, in any status.

    The identity is server-owned, like the calendar rounds': a herd-level
    VACCINE row with the step's title_key, the month and year in title_args
    (compared as text) and exactly the step's component list (JSONB
    equality), due inside the month. A skipped round still stands for its
    month and is not re-issued.
    """
    return await _task_exists(db, farm_id, *young_stock_round_identity(step, anchor))


async def _ensure_young_stock_rounds(
    db: AsyncSession, farm_id: int, reference: date, *, round_eligible: bool = True
) -> bool:
    """This month's young-stock course rounds (services/young_stock.py).

    One round per course step and month: the first doses due at each
    first-dose age, then one booster and repeat round per boosted programme,
    then the kids' second PPR and Goat Pox dose. Only the current month is
    issued, never backfilled: the cohort window already reaches
    COHORT_CATCH_UP_DAYS back, and a round is declared only when its cohort
    has a member (a step with nobody due this month creates nothing).
    dated-repeats-and-young-stock-guards (register Q6, H08-GAP): a step is
    issued from its give-from day (young_stock.give_from_day: the 10th in a
    worm-check month for a step holding FMD, PPR or Goat Pox, else the 1st),
    due and snapshotted on the day of the sweep that issues it, and the
    second-dose step never in June to September (October's round, from the
    10th, takes those kids).
    Runs after the whole-herd rounds of the same sweep, so an animal a
    whole-herd round already asks for every dose a young-stock round would
    — an older kid due its ET booster in the May ET round, say — is
    left out of the young-stock round instead of being asked twice; the
    whole-herd round in turn leaves out kids whose first doses fall in next
    month's young-stock window, which this month's round gives first. Either
    way only while next month's round could still take the animal back, so
    a skipped round or an exclusion never leaves it unasked
    (health_rounds.RoundCohort).
    """
    if not round_eligible:
        return False
    anchor = month_anchor(reference)
    month_name = _MONTH_NAMES[anchor.month - 1]
    created = False
    for step in course_steps(await load_course(db)):
        if reference < give_from_day(step, anchor):
            continue
        if step.kind == "second_dose" and not second_dose_issued_in(anchor.month):
            continue
        if await _young_stock_occurrence_exists(db, farm_id, step, anchor):
            continue
        components = list(step.components)
        title_args: dict[str, object] = {
            "components": components,
            "month": month_name,
            "year": anchor.year,
            "due_date": reference.isoformat(),
        }
        match step.kind:
            case "first_dose":
                title_args["age_months"] = step.age_months
                title = _YOUNG_STOCK_FIRST_DOSE_TITLE.format(
                    age_months=step.age_months,
                    month=month_name,
                    year=anchor.year,
                    components=", ".join(components),
                )
            case "second_dose":
                title_args["age_months"] = step.age_months
                title = _YOUNG_STOCK_SECOND_DOSE_TITLE.format(
                    age_months=step.age_months,
                    month=month_name,
                    year=anchor.year,
                    components=", ".join(components),
                )
            case "booster":
                title = _YOUNG_STOCK_BOOSTER_TITLE.format(
                    month=month_name, year=anchor.year, components=", ".join(components)
                )
            case _:
                assert_never(step.kind)
        materialized = await _materialize_herd_round(
            db,
            farm_id,
            title,
            reference,
            TaskCategory.VACCINE,
            title_key=step.title_key,
            title_args=title_args,
            snapshot_day=reference,
        )
        created |= materialized is not None
    return created


async def _ensure_daily_feed_routine(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """The feed-room morning routine, once per business day.

    Dedupe is any-status on the stable (title_key, due date). Yesterday's
    completed routine has a different due date, so it never stops today's
    copy — but a routine already completed (or skipped) today does, where a
    PENDING-only probe would re-mint a same-day duplicate on every later
    sweep visit. The key is the server-owned title_key, never the free-text
    title: manual duties may reuse category FEED, and an operator-titled
    copy of the routine's English fallback must not suppress the auto round.
    """
    already = await _task_exists(
        db,
        farm_id,
        Task.category == TaskCategory.FEED.value,
        Task.due_date == reference,
        Task.title_key == _DAILY_MORNING_FEED_TITLE_KEY,
    )
    if already:
        return False
    await _add_task(
        db,
        farm_id,
        _DAILY_MORNING_FEED_TITLE,
        reference,
        TaskCategory.FEED,
        title_key=_DAILY_MORNING_FEED_TITLE_KEY,
        title_args={"due_date": reference.isoformat()},
    )
    return True


async def _ensure_daily_water_check(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """The twice-daily trough round, once per business day.

    Same any-status (title_key, due date) dedupe as the feed routine: today's
    completed/skipped copy must not be re-minted, yesterday's must not block
    today's — and a manually titled lookalike never suppresses the auto round.
    """
    already = await _task_exists(
        db,
        farm_id,
        Task.category == TaskCategory.WATER.value,
        Task.due_date == reference,
        Task.title_key == _DAILY_WATER_CHECK_TITLE_KEY,
    )
    if already:
        return False
    await _add_task(
        db,
        farm_id,
        _DAILY_WATER_CHECK_TITLE,
        reference,
        TaskCategory.WATER,
        title_key=_DAILY_WATER_CHECK_TITLE_KEY,
        title_args={"due_date": reference.isoformat()},
    )
    return True


async def _ensure_buck_rotations(db: AsyncSession, farm_id: int, reference: date) -> bool:
    """Rotate/replace reminders for aged ACTIVE bucks (inbreeding management).

    One duty per buck per 365 days (any status inside the lookback counts);
    bucks are scanned oldest-first so the bounded scan always reaches the
    rotation-relevant animals first. Each duty's FK check takes KEY SHARE on
    its buck at flush, so the duties are added in ascending animal id — the
    canonical ANIMAL(id) lock order of the lifecycle writers (health-13).
    """
    rotation_floor = reference - timedelta(days=_BUCK_ROTATION_LOOKBACK_DAYS)
    rotated_rows = (
        (
            await db.execute(
                select(Task.animal_id)
                .where(
                    Task.farm_id == farm_id,
                    Task.category == TaskCategory.BUCK_ROTATION.value,
                    Task.due_date >= rotation_floor,
                    Task.animal_id.is_not(None),
                )
                .limit(_MAX_BUCK_SCAN)
            )
        )
        .scalars()
        .all()
    )
    rotated_ids = {animal_id for animal_id in rotated_rows if animal_id is not None}
    bucks = (
        (
            await db.execute(
                select(Animal)
                .where(
                    Animal.farm_id == farm_id,
                    Animal.sex == Sex.M.value,
                    Animal.status == AnimalStatus.ACTIVE.value,
                    or_(
                        Animal.date_of_birth.is_not(None),
                        Animal.estimated_dob.is_not(None),
                    ),
                )
                .order_by(func.coalesce(Animal.date_of_birth, Animal.estimated_dob), Animal.id)
                .limit(_MAX_BUCK_SCAN)
            )
        )
        .scalars()
        .all()
    )
    due_bucks: list[tuple[Animal, int]] = []
    for buck in bucks:
        age_months = buck.age_months_on(reference)
        if age_months is None or age_months < GOAT_PROFILE.buck_rotation_age_months:
            continue
        if buck.id in rotated_ids:
            continue
        due_bucks.append((buck, age_months))
    created = False
    for buck, age_months in sorted(due_bucks, key=lambda item: item[0].id):
        await _add_task(
            db,
            farm_id,
            (
                f"Rotate/replace buck {buck.tag_number} — {age_months} months old "
                "(inbreeding management)"
            ),
            reference,
            TaskCategory.BUCK_ROTATION,
            animal_id=buck.id,
            title_key="buck_rotation",
            title_args={
                "tag": buck.tag_number,
                "age_months": age_months,
                "due_date": reference.isoformat(),
            },
        )
        created = True
    return created


async def _owed_session_exists(
    db: AsyncSession, farm_id: int, session: date, components: list[str]
) -> bool:
    """Whether an owed round of this session day and vaccines exists, in any
    status (its server-owned identity: the key, the session, the
    components). A SKIPPED one still stands for its session."""
    return await _task_exists(
        db,
        farm_id,
        Task.category == TaskCategory.VACCINE.value,
        Task.animal_id.is_(None),
        Task.purchase_batch_id.is_(None),
        Task.title_key == OWED_DOSE_SESSION_ROUND_KEY,
        Task.title_args["session"].as_string() == session.isoformat(),
        Task.title_args["components"] == components,
    )


def _catch_up_festival(today: date) -> date | None:
    """The Bakrid whose catch-up day ``today`` is (Bakrid + 7), or None."""
    festival = guarded_bakrid(today - timedelta(days=1))
    if festival is not None and festival + timedelta(days=BAKRID_CATCH_UP_DAYS) == today:
        return festival
    return None


def _regular_fmd_session(day: date) -> bool:
    """An owed-dose session that asks owed FMD (repair 1, R37): a 1st or 15th
    (VACCINATION_SESSION_DAYS), except the 1st of a worm-check month, whose
    FMD groups wait for the 15th (H08-GAP)."""
    return day.day in VACCINATION_SESSION_DAYS and not (
        day.day == VACCINATION_SESSION_DAYS[0] and day.month in WORM_CHECK_MONTHS
    )


def _next_regular_fmd_session(day: date) -> date:
    """The first regular FMD session (_regular_fmd_session) on or after ``day``."""
    session = next_vaccination_session(day)
    while not _regular_fmd_session(session):
        session = next_vaccination_session(session + timedelta(days=1))
    return session


def _pre_hold_fmd_festival(today: date) -> date | None:
    """The Bakrid F whose lot gets a pre-hold FMD list on ``today``, or None
    (repair 1, owner research item R37).

    ``today`` is a pre-hold day of F = guarded_bakrid(today) when it is
    before F's no-FMD day D (bakrid_guard.no_fmd_from: Bakrid - 60), is no
    regular FMD session, and the next regular FMD session after it is on or
    after D (so an owed FMD dose with a give_from after the last regular
    session before D would otherwise never be asked before the hold); in a
    worm-check month it is the 10th or later (KIDS_ROUND_GIVE_FROM_DAY: the
    drench comes first, H08-GAP), unless D falls on or before that 10th. So
    every owed FMD dose of a lot male with a give_from up to Bakrid - 61 has
    a listing day before the hold: 16-17 March 2027, 2-5 March 2028, 16-22
    February 2029 (docs/clinical-signoff.md, KNOWN-GAP, R37)."""
    festival = guarded_bakrid(today)
    if festival is None:
        return None
    deadline = no_fmd_from(festival)
    if today >= deadline or _regular_fmd_session(today):
        return None
    if _next_regular_fmd_session(today + timedelta(days=1)) < deadline:
        return None
    give_from = today.replace(day=KIDS_ROUND_GIVE_FROM_DAY)
    if today.month in WORM_CHECK_MONTHS and today < give_from and deadline > give_from:
        return None
    return festival


async def _ensure_owed_dose_sessions(db: AsyncSession, farm_id: int, today: date) -> bool:
    """The owed-dose rounds of ``today`` (herd-round-deferrals-and-spacing, R27).

    Issued only on a session day (VACCINATION_SESSION_DAYS: the 1st and the
    15th), a Bakrid catch-up day or a pre-hold FMD day, judged that day with
    every fact and every ask (health_rounds.list_owed_session_candidates), so
    no owed round is ever issued mid-half-month: a goat that becomes listable
    later waits for the next session. On the 1st of a worm-check month
    (WORM_CHECK_MONTHS) the groups of DEWORM_GAP_PROGRAMMES wait for the 15th.
    A catch-up day lists only the doses the Bakrid guard held for that
    festival, unless it is a session day too (then one key, the union). One
    round per (session, group, part), in any status; the clostridial groups
    are issued first, so an FMD dose is judged against the ET or tetanus dose
    listed the same day (FMD_CLOSTRIDIAL_SPACING), then the others, then FMD.

    Repair 1 (owner research item R37): on a pre-hold FMD day of Bakrid F
    (_pre_hold_fmd_festival: the days after the last regular FMD session
    before Bakrid - 60, up to Bakrid - 61; in a worm-check month from the
    10th) one more, lot-only stage lists the owed FMD doses of F's lot males
    that the rule lists that day (``lot_of``), also on a worm-check month's
    1st, where the regular FMD stage waits. Its rounds carry the festival
    and the last FMD day (``fmd_by``) in their args, with the same identity.
    """
    session_day = today.day in VACCINATION_SESSION_DAYS
    festival = _catch_up_festival(today)
    pre_hold = _pre_hold_fmd_festival(today)
    if not session_day and festival is None and pre_hold is None:
        return False
    worm_first = today.day == VACCINATION_SESSION_DAYS[0] and today.month in WORM_CHECK_MONTHS
    clostridial = set(FMD_CLOSTRIDIAL_PROGRAMMES)

    def worm_allowed(group: tuple[str, ...]) -> bool:
        return not (worm_first and set(group) & set(DEWORM_GAP_PROGRAMMES))

    def clostridial_stage(group: tuple[str, ...]) -> bool:
        return bool(set(group) & clostridial) and worm_allowed(group)

    def other_stage(group: tuple[str, ...]) -> bool:
        return not set(group) & clostridial and "FMD" not in group and worm_allowed(group)

    def fmd_stage(group: tuple[str, ...]) -> bool:
        return "FMD" in group and worm_allowed(group)

    def pre_hold_stage(group: tuple[str, ...]) -> bool:
        return "FMD" in group

    # (stage, catch-up festival, catch-up only, lot of a pre-hold day)
    stages: list[tuple[Callable[[tuple[str, ...]], bool], date | None, bool, date | None]] = []
    if session_day or festival is not None:
        stages.extend(
            (stage, festival, not session_day, None)
            for stage in (clostridial_stage, other_stage, fmd_stage)
        )
    if pre_hold is not None:
        stages.append((pre_hold_stage, None, False, pre_hold))
    created = False
    for stage, stage_festival, festival_only, lot_of in stages:
        groups = await list_owed_session_candidates(
            db,
            farm_id,
            today,
            group_filter=stage,
            festival=stage_festival,
            festival_only=festival_only,
            lot_of=lot_of,
        )
        for group in groups:
            components = list(group.components)
            if await _owed_session_exists(db, farm_id, today, components):
                continue
            ids = list(group.animal_ids)
            chunks = [ids[at : at + MAX_BATCH_COUNT] for at in range(0, len(ids), MAX_BATCH_COUNT)]
            for part, chunk in enumerate(chunks, start=1):
                title_args: dict[str, object] = {
                    "session": today.isoformat(),
                    "components": components,
                    "animal_ids": chunk,
                    "part": part,
                    "parts": len(chunks),
                    "due_date": today.isoformat(),
                }
                if stage_festival is not None:
                    title_args["festival"] = stage_festival.isoformat()
                if lot_of is not None:
                    title_args["festival"] = lot_of.isoformat()
                    title_args["fmd_by"] = (no_fmd_from(lot_of) - timedelta(days=1)).isoformat()
                materialized = await _materialize_herd_round(
                    db,
                    farm_id,
                    owed_session_title(components, today, part, len(chunks)),
                    today,
                    TaskCategory.VACCINE,
                    title_key=OWED_DOSE_SESSION_ROUND_KEY,
                    title_args=title_args,
                    snapshot_day=today,
                )
                created |= materialized is not None
        await db.flush()
    return created


async def ensure_cadence_tasks(db: AsyncSession, farm: Farm) -> None:
    """Bring the farm's recurring husbandry calendar onto the task board.

    Idempotent and safe to invoke repeatedly. The whole run is serialized by
    the same per-farm manual-duty queue advisory lock the recurrence path
    uses (``lock_manual_task_queue``), so two concurrent sweeps cannot
    double-create and a serialized second caller sees the winner's committed
    rows when re-probing. Every date decision uses the farm's business
    ``today``. A farm with no ACTIVE animals is a full no-op — there is
    nothing to dose, feed, weigh or rotate, and a newly created farm must
    not start life with a pile of overdue duties.

    Called from the background cadence sweep (and directly by tests). It
    commits only when it actually created rows, leaving a no-op sweep's
    transaction untouched.
    """
    await lock_manual_task_queue(db, farm)
    business_today = today(farm.timezone)
    if not await _farm_has_active_animals(db, farm.id):
        return
    # A round missed before the farm had any animals (or beyond one cycle
    # ago) is history, not a duty: late materialization never reaches past
    # this date. The floor is the farm's earliest animal-introduction fact —
    # first animal row or purchase batch — not merely farm creation: a farm
    # registered months before its first goat arrived otherwise materialized
    # every round since registration as "overdue", dosing a herd that never
    # stood. A farm with no introduction fact at all falls back to creation
    # (the active-animal gate above makes that path defensive only). Both
    # facts are farm-local calendar dates: created_at is naive UTC, and a
    # registration between 00:00 and 05:30 IST on the 1st is still that
    # month on the farm, not the previous one.
    creation_day = (
        business_date(farm.created_at, farm.timezone)
        if farm.created_at is not None
        else business_today
    )
    earliest_stock = await _farm_earliest_introduction(db, farm.id, farm.timezone)
    backfill_floor = max(
        business_today - timedelta(days=_BACKFALL_MAX_AGE_DAYS),
        creation_day,
        earliest_stock if earliest_stock is not None else creation_day,
    )
    # One eligibility probe per sweep (health-02): a farm whose only stock is
    # a purchase batch in quarantine gets no herd vaccination/deworming
    # round yet — the batch protocol schedules those doses, and a round with
    # no eligible member could never be completed.
    round_eligible = await farm_has_round_eligible_animals(db, farm.id)
    created = False
    created |= await _ensure_calendar_rounds(
        db, farm.id, business_today, backfill_floor, round_eligible=round_eligible
    )
    # After the whole-herd rounds: see _ensure_young_stock_rounds.
    created |= await _ensure_young_stock_rounds(
        db, farm.id, business_today, round_eligible=round_eligible
    )
    # herd-vaccines-01-cadence: a farm's first PPR and Goat Pox rounds, after
    # the kids' rounds (a goat one asks this month is left to it) and before
    # the owed-dose sessions.
    created |= await _ensure_first_rounds(
        db, farm.id, business_today, round_eligible=round_eligible
    )
    # herd-round-deferrals-and-spacing: the owed-dose rounds of a session day,
    # a Bakrid catch-up day or (repair 1, R37) a pre-hold FMD day for the
    # Bakrid lot (the refresh of the open rounds' rows runs last, below).
    created |= await _ensure_owed_dose_sessions(db, farm.id, business_today)
    # health-08-worm-checks: the kid-pen count, the external-parasite check
    # and, after every worm check of the sweep, the seasonal FAMACHA round.
    created |= await _ensure_kid_pen_worm_count(
        db, farm.id, business_today, round_eligible=round_eligible
    )
    created |= await _ensure_calendar_checks(db, farm.id, business_today)
    created |= await _ensure_interval_rounds(db, farm.id, business_today)
    created |= await _ensure_famacha_rounds(db, farm.id, business_today)
    created |= await _ensure_daily_feed_routine(db, farm.id, business_today)
    created |= await _ensure_daily_water_check(db, farm.id, business_today)
    # feeding-05: one grouped reorder duty for the Farm Manager, closed when
    # the stock is back above every alert level (services/feed_reorder.py).
    # The stock paths keep it in step too; the sweep catches anything else.
    created |= await sync_feed_reorder_duty(
        db, farm.id, business_today, timezone_name=farm.timezone
    )
    created |= await _ensure_buck_rotations(db, farm.id, business_today)
    # herd-round-deferrals-and-spacing (RI11): rows for the reasons that began
    # after an open vaccine round took its goats in (a hold placed mid-round,
    # a doe entering her quiet period, a mark on another list), committed with
    # the sweep (MC1). It is the sweep's last lock-taking step: its task locks
    # are SKIP LOCKED, and nothing after it waits on another lock while it
    # holds a round task. The owed listing above judges each goat live and
    # skips goats another open list asks, so running this last changes no
    # listing (repair 1, R37: a Bakrid sale male owing both doses in his
    # FMD-first week has his ET held at the clostridial stage by his owed
    # FMD, so no owed ET round is issued and closed here in one sweep); the
    # rounds it completes close DONE, attributed to nobody.
    inserted, completed_rounds = await refresh_round_deferrals(db, farm.id, business_today)
    for finished in completed_rounds:
        await complete_task(db, finished, None)
    created |= inserted > 0 or bool(completed_rounds)
    # quarantine-v2 (R25; round B, repair 5): the one settle step of the farm's
    # quarantine, the safety net of every write (a day passing, a mark
    # expiring, a goat another request held). One statement for a farm with
    # nothing to settle; it never waits for a row a writer holds: the next
    # sweep takes it.
    from .quarantine_settle import settle_quarantine

    settled = await settle_quarantine(db, farm.id, day=business_today, sweep=True)
    created |= settled.total > 0
    if created:
        await db.flush()
        await db.commit()


async def ensure_cadence_farm_batch(
    db: AsyncSession, *, batch_size: int, after_farm_id: int = 0
) -> tuple[int, int]:
    """Materialize one bounded keyset page of farms through the cadence sweep.

    Returns ``(farms_visited, last_farm_id)`` so the caller can page the
    whole tenant list with ``after_farm_id`` and stop on a short page. Farm
    rows are deliberately NOT locked here (a Farm row lock would add the
    inverse Farm -> Animal lock-order edge); the per-farm advisory lock
    inside ``ensure_cadence_tasks`` serializes any overlap between sweeps or
    with a concurrent recurrence run.
    """
    if not 1 <= batch_size <= 1000:
        raise ValueError("batch_size must be between 1 and 1000")
    farm_ids = list(
        (
            await db.execute(
                select(Farm.id).where(Farm.id > after_farm_id).order_by(Farm.id).limit(batch_size)
            )
        )
        .scalars()
        .all()
    )
    # A rollback expires every ORM instance. Fetch each farm afresh after the
    # previous transaction finishes, including after a poisoned earlier farm.
    for farm_id in farm_ids:
        try:
            farm = await db.get(Farm, farm_id, populate_existing=True)
            if farm is None:
                continue
            await ensure_cadence_tasks(db, farm)
            # Release the advisory lock even for a farm with no new duties.
            await db.commit()
        except Exception:
            # Roll back only this farm's work and keep advancing the cursor,
            # so a failing farm cannot starve later tenants. Return the fetched
            # count to preserve the caller's short-page completion check.
            await db.rollback()
            _logger.exception(
                "cadence materialization failed for farm_id=%s; skipping to "
                "the next farm (cursor still advances)",
                farm_id,
            )
    return len(farm_ids), (farm_ids[-1] if farm_ids else after_farm_id)
